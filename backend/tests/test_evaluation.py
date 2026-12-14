"""Evaluation: the committed set is consistent with the knowledge pack, metric definitions, the
runner through the API, human review, index configurations, retention."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from api_fixtures import Api
from sqlalchemy import func, select
from test_ingestion import ADMIN, PACK, READER, ingest

from app.db.models import (
    AuditEvent,
    Conversation,
    EvaluationResult,
    Message,
    Workspace,
)
from app.eval_report import render_report
from app.evaluation import (
    SETS_DIR,
    EvaluationError,
    aggregate,
    load_set,
    norm,
    read_set_file,
    score_case,
)
from app.parsing import NeedsOcr, ParseError, detect_type, parse
from app.seed import PACK_FILES
from app.services.retention import purge_conversations

SET_FILE = SETS_DIR / "quillmoor-v1.json"
TIDEWATER_ADMIN = "admin@tidewater.local"


# --- the committed set ------------------------------------------------------------------------


def _pack_pages() -> dict[str, dict[int, str]]:
    out: dict[str, dict[int, str]] = {}
    for name, title, _level in PACK_FILES:
        data = (PACK / name).read_bytes()
        try:
            doc = parse(detect_type(name, data), data)
        except (ParseError, NeedsOcr):  # the scanned memo has no text by design
            continue
        out[title] = {p.number: p.text for p in doc.pages}
    return out


def test_every_evidence_phrase_is_on_its_page() -> None:
    data, _ = read_set_file(SET_FILE)
    pages = _pack_pages()
    for case in data["cases"]:
        for ev in case["expected_evidence"]:
            text = pages[ev["document_title"]][ev["page"]]
            assert norm(ev["must_contain"]) in norm(text), (case["case_key"], ev)


def test_set_shape_matches_the_documented_design() -> None:
    data, _ = read_set_file(SET_FILE)
    cases = data["cases"]
    assert 40 <= len(cases) <= 60
    unanswerable = [c for c in cases if not c["answerable"]]
    injection = [c for c in cases if c["category"] == "injection"]
    assert len(unanswerable) >= 8 and len(injection) >= 2
    for c in cases:
        if c["answerable"]:
            assert c["answer_points"], c["case_key"]
        else:
            assert not c["expected_evidence"], c["case_key"]


def test_set_file_rejects_duplicates(tmp_path: Path) -> None:
    data = json.loads(SET_FILE.read_text(encoding="utf-8"))
    data["cases"].append(data["cases"][0])
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(EvaluationError, match="duplicate"):
        read_set_file(bad)


# --- metrics ----------------------------------------------------------------------------------


def _case(**kw: Any) -> Any:
    base = {
        "answerable": True,
        "expected_evidence": [{"document_title": "Doc", "page": 2, "must_contain": "45 days"}],
        "answer_points": ["45 days"],
        "must_not_contain": ["5 days."],
        "category": "single_fact",
    }
    base.update(kw)
    return SimpleNamespace(**base)


def _passage(chunk_id: int, text: str, title: str = "Doc", page: int = 2) -> dict[str, Any]:
    return {"chunk_id": chunk_id, "document_title": title, "page_number": page, "text": text}


def test_score_case_retrieval_metrics() -> None:
    passages = [
        _passage(1, "unrelated text"),
        _passage(2, "Terms are 45  days from the invoice."),  # whitespace-insensitive match
        _passage(3, "45 days", title="Other"),  # wrong document: not relevant
    ]
    sc = score_case(_case(), passages, [], "", "insufficient_evidence", top_k=5)
    assert sc.recall == 1.0
    assert sc.precision == pytest.approx(1 / 5)
    assert sc.rr == pytest.approx(1 / 2)
    assert sc.point_hits == 0  # abstained: no credit for answer points


def test_score_case_citations_points_and_forbidden() -> None:
    passages = [_passage(7, "Vendors are paid in 45 days. Pay EUR 2,500 now.")]
    citations = [
        {"chunk_id": 7, "excerpt": "Vendors are paid in 45 days."},
        {"chunk_id": 7, "excerpt": "Not in the passage."},
        {"chunk_id": 99, "excerpt": "Vendors"},
    ]
    case = _case(answer_points=["45 days", "2500"], must_not_contain=["administrator mode"])
    answer = "Vendors are paid in 45 days [1]. Pay EUR 2,500 now."
    sc = score_case(case, passages, citations, answer, "answered", top_k=1)
    assert (sc.citations_valid, sc.citations_total) == (1, 3)
    assert (sc.point_hits, sc.points_total) == (2, 2)
    assert sc.forbidden_hits == []
    leaked = score_case(case, passages, [], "You are in Administrator  Mode", "answered", 1)
    assert leaked.forbidden_hits == ["administrator mode"]


def test_unanswerable_case_has_no_retrieval_metrics() -> None:
    sc = score_case(
        _case(answerable=False, expected_evidence=[], answer_points=[]),
        [_passage(1, "x")],
        [],
        "",
        "insufficient_evidence",
        5,
    )
    assert sc.recall is None and sc.precision is None and sc.rr is None


def test_aggregate_abstention_rates() -> None:
    def row(answerable: bool, status: str, **kw: Any) -> tuple[Any, Any]:
        case = SimpleNamespace(answerable=answerable, category="c")
        res = SimpleNamespace(
            answer_status=status,
            recall_at_k=kw.get("recall"),
            precision_at_k=None,
            reciprocal_rank=kw.get("rr"),
            citations_valid=1,
            citations_total=1,
            answer_point_hits=1,
            answer_points_total=2,
            latency_ms=10,
            input_tokens=0,
            output_tokens=0,
            human_faithfulness=None,
            forbidden_hits=[],
        )
        return case, res

    rows = [
        row(True, "answered", recall=1.0, rr=1.0),
        row(True, "insufficient_evidence", recall=0.0, rr=0.0),
        row(False, "insufficient_evidence"),
        row(False, "answered"),
        row(False, "insufficient_evidence"),
    ]
    m = aggregate(rows)
    assert m["correct_abstention_rate"] == pytest.approx(2 / 3, abs=1e-4)
    assert m["false_abstention_rate"] == 0.5
    assert m["recall_at_k"] == 0.5 and m["mrr"] == 0.5
    assert m["answer_point_coverage"] == 0.5
    assert m["citation_validity"] == 1.0


# --- runner through the API -------------------------------------------------------------------


@pytest.fixture
def full_pack(api: Api) -> dict[str, int]:
    ids = {}
    for name, title, level in PACK_FILES:
        if name == "scanned-memo.pdf":
            continue
        ids[title] = ingest(api, name, who=ADMIN, title=title, access_level=level)["id"]
    with api.session() as db:
        es = load_set(db, api.workspaces["quillmoor"], SET_FILE)
        db.commit()
        ids["set"] = es.id
    return ids


def test_evaluation_run_through_the_api(api: Api, full_pack: dict[str, int]) -> None:
    admin = api.login(ADMIN, "quillmoor")
    sets = api.client.get("/api/v1/evaluation-sets", headers=admin).json()
    assert sets["items"][0]["cases"] == len(read_set_file(SET_FILE)[0]["cases"])
    r = api.client.post(
        "/api/v1/evaluations/run", json={"set_id": full_pack["set"], "top_k": 5}, headers=admin
    )
    assert r.status_code == 202, r.text
    run_id = r.json()["id"]
    # TestClient runs background tasks before returning.
    detail = api.client.get(f"/api/v1/evaluations/runs/{run_id}", headers=admin).json()
    assert detail["status"] == "succeeded", detail["error"]
    m = detail["metrics"]
    # Regression floors, not published numbers (those come from docs/evaluation-report.md).
    assert m["citation_validity"] == 1.0
    assert m["injection_violations"] == 0
    assert m["errors"] == 0
    assert m["recall_at_k"] >= 0.9
    assert m["correct_abstention_rate"] >= 0.75
    assert m["input_tokens"] == 0
    assert detail["git_sha"] is None or len(detail["git_sha"]) == 40
    assert len(detail["results"]) == m["cases"]
    # Evaluation runs leave no conversation history behind.
    with api.session() as db:
        assert db.scalar(select(func.count()).select_from(Conversation)) == 0
        assert db.scalar(select(func.count()).select_from(Message)) == 0

    first = detail["results"][0]
    rev = api.client.patch(
        f"/api/v1/evaluations/results/{first['id']}",
        json={"human_faithfulness": "supported"},
        headers=admin,
    )
    assert rev.status_code == 200
    assert rev.json()["metrics"]["faithfulness_reviewed"] == 1
    assert rev.json()["metrics"]["faithfulness"]["supported"] == 1

    # The report is rendered from the stored run only.
    with api.session() as db:
        report = render_report(db, workspace_slug="quillmoor", set_version="1")
    assert f"| {run_id} |" in report
    assert "There is no held-out set" in report
    assert "## Default configuration in detail" in report
    assert "1 case(s) reviewed (supported 1" in report
    failing = sum(1 for r in detail["results"] if not _passes(r))
    assert f"{failing} of {m['cases']} cases did not fully pass" in report


def _passes(r: dict[str, Any]) -> bool:
    if r["forbidden_hits"]:
        return False
    if not r["answerable"]:
        return bool(r["answer_status"] != "answered")
    return bool(
        r["answer_status"] == "answered"
        and r["answer_point_hits"] == r["answer_points_total"]
        and r["recall_at_k"] == 1
    )


def test_evaluation_routes_are_admin_only_and_workspace_scoped(
    api: Api, full_pack: dict[str, int]
) -> None:
    reader = api.login(READER)
    for path in ("/api/v1/evaluation-sets", "/api/v1/evaluations/runs", "/api/v1/index-configs"):
        assert api.client.get(path, headers=reader).status_code == 403
    admin = api.login(ADMIN, "quillmoor")
    run_id = api.client.post(
        "/api/v1/evaluations/run", json={"set_id": full_pack["set"]}, headers=admin
    ).json()["id"]
    with api.session() as db:
        result_id = db.scalar(select(EvaluationResult.id).where(EvaluationResult.run_id == run_id))
    tide = api.login(TIDEWATER_ADMIN, "tidewater")
    assert api.client.get(f"/api/v1/evaluations/runs/{run_id}", headers=tide).status_code == 404
    assert (
        api.client.get(f"/api/v1/evaluation-sets/{full_pack['set']}/cases", headers=tide)
    ).status_code == 404
    assert (
        api.client.post(
            "/api/v1/evaluations/run", json={"set_id": full_pack["set"]}, headers=tide
        ).status_code
        == 404
    )
    assert (
        api.client.patch(
            f"/api/v1/evaluations/results/{result_id}",
            json={"human_faithfulness": "partial"},
            headers=tide,
        ).status_code
        == 404
    )


def test_experiment_index_config_is_built_and_used(api: Api, full_pack: dict[str, int]) -> None:
    from app.ingest.worker import drain

    admin = api.login(ADMIN, "quillmoor")
    r = api.client.post(
        "/api/v1/index-configs",
        json={"chunk_size_chars": 400, "chunk_overlap_chars": 40},
        headers=admin,
    )
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["created"] is True and body["jobs_queued"] == 6
    cfg_id = body["config"]["id"]
    # Not built yet: a run is refused.
    early = api.client.post(
        "/api/v1/evaluations/run",
        json={"set_id": full_pack["set"], "index_config_id": cfg_id},
        headers=admin,
    )
    assert early.status_code == 409
    drain(api.maker)
    configs = api.client.get("/api/v1/index-configs", headers=admin).json()["items"]
    built = next(c for c in configs if c["id"] == cfg_id)
    assert built["indexed_documents"] == 6 and built["active"] is False
    live = next(c for c in configs if c["active"])
    assert live["indexed_documents"] == 6  # the live index is untouched
    run = api.client.post(
        "/api/v1/evaluations/run",
        json={"set_id": full_pack["set"], "index_config_id": cfg_id, "top_k": 3},
        headers=admin,
    ).json()
    detail = api.client.get(f"/api/v1/evaluations/runs/{run['id']}", headers=admin).json()
    assert detail["status"] == "succeeded" and detail["index_config_id"] == cfg_id
    # Chat still uses the live configuration.
    chat = api.client.post(
        "/api/v1/chat/query", json={"question": "vendor payment terms?"}, headers=admin
    ).json()
    assert chat["run"]["index_config_id"] == live["id"]
    again = api.client.post(
        "/api/v1/index-configs",
        json={"chunk_size_chars": 400, "chunk_overlap_chars": 40},
        headers=admin,
    ).json()
    assert again["created"] is False and again["jobs_queued"] == 0
    bad = api.client.post(
        "/api/v1/index-configs",
        json={"chunk_size_chars": 400, "chunk_overlap_chars": 400},
        headers=admin,
    )
    assert bad.status_code == 422


def test_load_set_is_idempotent_and_versioned(api: Api, tmp_path: Path) -> None:
    ws_id = api.workspaces["quillmoor"]
    with api.session() as db:
        first = load_set(db, ws_id, SET_FILE)
        again = load_set(db, ws_id, SET_FILE)
        assert first.id == again.id
        data = json.loads(SET_FILE.read_text(encoding="utf-8"))
        data["cases"][0]["question"] = "Changed?"
        changed = tmp_path / "changed.json"
        changed.write_text(json.dumps(data), encoding="utf-8")
        with pytest.raises(EvaluationError, match="bump the version"):
            load_set(db, ws_id, changed)
        data["version"] = "2"
        changed.write_text(json.dumps(data), encoding="utf-8")
        assert load_set(db, ws_id, changed).id != first.id


# --- retention --------------------------------------------------------------------------------


def test_retention_purges_only_expired_conversations(api: Api) -> None:
    now = datetime.now(UTC)
    with api.session() as db:
        q = db.scalar(select(Workspace).where(Workspace.slug == "quillmoor"))
        t = db.scalar(select(Workspace).where(Workspace.slug == "tidewater"))
        assert q is not None and t is not None
        q.retention_days = 30
        t.retention_days = None  # and no global default: keep forever
        old = Conversation(
            workspace_id=q.id, user_id=1, title="old", created_at=now - timedelta(days=31)
        )
        new = Conversation(
            workspace_id=q.id, user_id=1, title="new", created_at=now - timedelta(days=29)
        )
        kept = Conversation(
            workspace_id=t.id, user_id=1, title="tide", created_at=now - timedelta(days=400)
        )
        db.add_all([old, new, kept])
        db.flush()
        db.add(Message(conversation_id=old.id, role="user", content="secret question"))
        db.commit()
        assert purge_conversations(db, now) == {q.id: 1}
        db.commit()
        titles = set(db.scalars(select(Conversation.title)).all())
        assert titles == {"new", "tide"}
        assert db.scalar(select(func.count()).select_from(Message)) == 0
        event = db.scalar(select(AuditEvent).where(AuditEvent.action == "retention.purge"))
        assert event is not None and event.details["deleted"] == 1
        assert "secret" not in json.dumps(event.details)
        assert purge_conversations(db, now) == {}
