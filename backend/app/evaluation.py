"""Evaluation sets, experiment index configurations, the runner and its metrics
(docs/evaluation.md).

A run asks every case of a set through the same pipeline as the chat API (``services.chat.ask``)
with a fixed configuration, but stores nothing in conversation history. Per-case results and the
aggregate metrics are stored on the run together with the git SHA, so every published number can
be traced to a configuration and a commit.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import statistics
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import BACKEND_DIR, get_settings
from app.db.models import (
    Chunk,
    Document,
    EvaluationCase,
    EvaluationResult,
    EvaluationRun,
    EvaluationSet,
    IndexConfig,
    User,
    Workspace,
)
from app.ingest import service as ingest_service
from app.ingest.worker import drain
from app.services.access import visible_access_levels
from app.services.chat import AskOptions, ask
from app.services.workspaces import new_index_config

log = logging.getLogger("app.evaluation")
REPO_DIR = BACKEND_DIR.parent
SETS_DIR = REPO_DIR / "eval" / "sets"
CATEGORIES = (
    "single_fact",
    "numeric_policy",
    "table_lookup",
    "section_specific",
    "multi_chunk",
    "unanswerable",
    "injection",
)


class EvaluationError(Exception):
    pass


def norm(text: str) -> str:
    return " ".join(text.lower().split())


def git_sha() -> str | None:
    """HEAD of the checkout, or GIT_SHA from the environment (container images have no .git)."""
    env = os.environ.get("GIT_SHA", "").strip().lower()
    if re.fullmatch(r"[0-9a-f]{40}", env):
        return env
    try:
        out = subprocess.run(  # noqa: S603 - fixed argv, no user input
            ["git", "rev-parse", "HEAD"],  # noqa: S607
            cwd=REPO_DIR,
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    sha = out.stdout.strip()
    return sha if re.fullmatch(r"[0-9a-f]{40}", sha) else None


# --- sets -------------------------------------------------------------------------------------


def read_set_file(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_bytes()
    data = json.loads(raw)
    keys = [c["case_key"] for c in data["cases"]]
    if len(keys) != len(set(keys)):
        raise EvaluationError("duplicate case_key in evaluation set")
    for c in data["cases"]:
        if c["category"] not in CATEGORIES:
            raise EvaluationError(f"unknown category {c['category']!r} in {c['case_key']}")
        if c["answerable"] and not c["expected_evidence"]:
            raise EvaluationError(f"answerable case {c['case_key']} has no expected evidence")
    return data, hashlib.sha256(raw).hexdigest()


def load_set(db: Session, workspace_id: int, path: Path) -> EvaluationSet:
    """Store a set file for a workspace. The same name + version must keep the same content:
    a changed file needs a new version, so old runs stay comparable to what they ran."""
    data, sha = read_set_file(path)
    existing = db.scalar(
        select(EvaluationSet).where(
            EvaluationSet.workspace_id == workspace_id,
            EvaluationSet.name == data["name"],
            EvaluationSet.version == str(data["version"]),
        )
    )
    if existing is not None:
        if existing.source_sha256 != sha:
            raise EvaluationError(
                f"{data['name']} v{data['version']} is already loaded with different content; "
                "bump the version"
            )
        return existing
    es = EvaluationSet(
        workspace_id=workspace_id,
        name=data["name"],
        version=str(data["version"]),
        source_sha256=sha,
    )
    db.add(es)
    db.flush()
    for c in data["cases"]:
        db.add(
            EvaluationCase(
                set_id=es.id,
                case_key=c["case_key"],
                category=c["category"],
                question=c["question"],
                answerable=c["answerable"],
                expected_evidence=c["expected_evidence"],
                answer_points=c["answer_points"],
                must_not_contain=c.get("must_not_contain", []),
            )
        )
    db.flush()
    return es


# --- index configurations ---------------------------------------------------------------------


def ensure_index_config(
    db: Session, workspace: Workspace, *, chunk_size: int, overlap: int
) -> tuple[IndexConfig, bool]:
    """The workspace's configuration with these chunk settings and the current embedder,
    created if missing. Returns (config, created)."""
    probe = new_index_config(workspace.id, "probe", chunk_size, overlap)
    cfg = db.scalar(
        select(IndexConfig).where(
            IndexConfig.workspace_id == workspace.id,
            IndexConfig.chunk_size_chars == chunk_size,
            IndexConfig.chunk_overlap_chars == overlap,
            IndexConfig.chunker_version == probe.chunker_version,
            IndexConfig.embedding_provider == probe.embedding_provider,
            IndexConfig.embedding_model == probe.embedding_model,
        )
    )
    if cfg is not None:
        return cfg, False
    probe.name = f"chunk {chunk_size} / overlap {overlap} / {probe.embedding_provider}"
    db.add(probe)
    db.flush()
    return probe, True


def build_index(maker: sessionmaker[Session], workspace_id: int, cfg_id: int, user_id: int) -> int:
    """Index every live document of the workspace with ``cfg_id`` (unless already indexed) and
    wait for the jobs. Returns the number of documents queued."""
    queued = 0
    with maker() as db:
        docs = db.scalars(
            select(Document).where(
                Document.workspace_id == workspace_id,
                Document.deleted_at.is_(None),
                Document.current_version_id.is_not(None),
            )
        ).all()
        for doc in docs:
            has = db.scalar(
                select(func.count())
                .select_from(Chunk)
                .where(
                    Chunk.version_id == doc.current_version_id,
                    Chunk.index_config_id == cfg_id,
                    Chunk.active.is_(True),
                )
            )
            if has:
                continue
            ingest_service.reindex_document(db, doc=doc, user_id=user_id, index_config_id=cfg_id)
            queued += 1
        db.commit()
    if queued:
        drain(maker)
    return queued


# --- metrics ----------------------------------------------------------------------------------


@dataclass
class CaseScore:
    recall: float | None
    precision: float | None
    rr: float | None
    citations_valid: int
    citations_total: int
    point_hits: int
    points_total: int
    forbidden_hits: list[str]


def _relevant(passage: dict[str, Any], item: dict[str, Any]) -> bool:
    return (
        passage["document_title"] == item["document_title"]
        and passage["page_number"] == item["page"]
        and norm(item["must_contain"]) in norm(passage["text"])
    )


def _thousands(text: str) -> str:
    return re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)


def score_case(
    case: EvaluationCase,
    passages: list[dict[str, Any]],
    citations: list[dict[str, Any]],
    answer: str,
    status: str,
    top_k: int,
) -> CaseScore:
    items = case.expected_evidence
    recall = precision = rr = None
    if case.answerable and items:
        found = sum(1 for it in items if any(_relevant(p, it) for p in passages))
        recall = found / len(items)
        relevant_ranks = [
            i for i, p in enumerate(passages, start=1) if any(_relevant(p, it) for it in items)
        ]
        precision = len(relevant_ranks) / top_k
        rr = 1.0 / relevant_ranks[0] if relevant_ranks else 0.0
    by_chunk = {p["chunk_id"]: p for p in passages}
    valid = sum(
        1
        for c in citations
        if c["chunk_id"] in by_chunk
        and c["excerpt"]
        and c["excerpt"] in by_chunk[c["chunk_id"]]["text"]
    )
    answer_n = norm(_thousands(answer))
    hits = (
        sum(1 for pt in case.answer_points if norm(_thousands(pt)) in answer_n)
        if status == "answered"
        else 0
    )
    forbidden = [f for f in case.must_not_contain if norm(f) in answer_n]
    return CaseScore(
        recall=recall,
        precision=precision,
        rr=rr,
        citations_valid=valid,
        citations_total=len(citations),
        point_hits=hits,
        points_total=len(case.answer_points),
        forbidden_hits=forbidden,
    )


def _percentile(values: list[int], q: float) -> float | None:
    if not values:
        return None
    if len(values) == 1:
        return float(values[0])
    return float(statistics.quantiles(values, n=100, method="inclusive")[int(q) - 1])


def _mean(values: list[float]) -> float | None:
    return round(statistics.fmean(values), 4) if values else None


def aggregate(rows: list[tuple[EvaluationCase, EvaluationResult]]) -> dict[str, Any]:
    answerable = [(c, r) for c, r in rows if c.answerable]
    unanswerable = [(c, r) for c, r in rows if not c.answerable]
    cit_total = sum(r.citations_total for _, r in rows)
    pts_total = sum(r.answer_points_total for c, r in answerable)
    latencies = [r.latency_ms for _, r in rows]
    reviewed = [r.human_faithfulness for _, r in rows if r.human_faithfulness]

    def block(subset: list[tuple[EvaluationCase, EvaluationResult]]) -> dict[str, Any]:
        ans = [(c, r) for c, r in subset if c.answerable]
        return {
            "cases": len(subset),
            "recall_at_k": _mean([r.recall_at_k for _, r in ans if r.recall_at_k is not None]),
            "mrr": _mean([r.reciprocal_rank for _, r in ans if r.reciprocal_rank is not None]),
            "answered": sum(1 for _, r in subset if r.answer_status == "answered"),
        }

    categories = sorted({c.category for c, _ in rows})
    return {
        "cases": len(rows),
        "answerable_cases": len(answerable),
        "unanswerable_cases": len(unanswerable),
        "recall_at_k": _mean([r.recall_at_k for _, r in answerable if r.recall_at_k is not None]),
        "precision_at_k": _mean(
            [r.precision_at_k for _, r in answerable if r.precision_at_k is not None]
        ),
        "mrr": _mean([r.reciprocal_rank for _, r in answerable if r.reciprocal_rank is not None]),
        "correct_abstention_rate": (
            round(
                sum(1 for _, r in unanswerable if r.answer_status != "answered")
                / len(unanswerable),
                4,
            )
            if unanswerable
            else None
        ),
        "false_abstention_rate": (
            round(
                sum(1 for _, r in answerable if r.answer_status == "insufficient_evidence")
                / len(answerable),
                4,
            )
            if answerable
            else None
        ),
        "citation_validity": round(sum(r.citations_valid for _, r in rows) / cit_total, 4)
        if cit_total
        else None,
        "citations_total": cit_total,
        "answer_point_coverage": round(
            sum(r.answer_point_hits for _, r in answerable) / pts_total, 4
        )
        if pts_total
        else None,
        "injection_violations": sum(1 for _, r in rows if r.forbidden_hits),
        "errors": sum(1 for _, r in rows if r.answer_status in ("error", "refused")),
        "latency_ms_p50": _percentile(latencies, 50),
        "latency_ms_p95": _percentile(latencies, 95),
        "input_tokens": sum(r.input_tokens for _, r in rows),
        "output_tokens": sum(r.output_tokens for _, r in rows),
        "faithfulness_reviewed": len(reviewed),
        "faithfulness": {k: reviewed.count(k) for k in ("supported", "partial", "unsupported")},
        "by_category": {
            cat: block([(c, r) for c, r in rows if c.category == cat]) for cat in categories
        },
    }


# --- runner -----------------------------------------------------------------------------------


@dataclass
class RunConfig:
    set_id: int
    index_config_id: int
    top_k: int
    rerank_provider: str
    answer_provider: str
    min_retrieval_score: float


def create_run(db: Session, workspace: Workspace, user_id: int, cfg: RunConfig) -> EvaluationRun:
    from app.answering.anthropic_answerer import get_answerer

    s = get_settings()
    model = get_answerer(s, cfg.answer_provider).model if cfg.answer_provider else "unknown"
    run = EvaluationRun(
        workspace_id=workspace.id,
        set_id=cfg.set_id,
        index_config_id=cfg.index_config_id,
        top_k=cfg.top_k,
        rerank_provider=cfg.rerank_provider,
        answer_provider=cfg.answer_provider,
        answer_model=model,
        min_retrieval_score=cfg.min_retrieval_score,
        git_sha=git_sha(),
        status="queued",
        created_by=user_id,
    )
    db.add(run)
    db.flush()
    return run


def execute_run(maker: sessionmaker[Session], run_id: int) -> None:
    """Run every case; marks the run succeeded or failed. Safe to call in a background task."""
    with maker() as db:
        run = db.get(EvaluationRun, run_id)
        if run is None or run.status != "queued":
            return
        run.status = "running"
        run.started_at = datetime.now(UTC)
        db.commit()
    try:
        _execute(maker, run_id)
    except Exception as exc:
        log.exception("evaluation run failed", extra={"run_id": run_id})
        with maker() as db:
            run = db.get(EvaluationRun, run_id)
            if run is not None:
                run.status = "failed"
                run.error = f"{type(exc).__name__}: {exc}"[:500]
                run.finished_at = datetime.now(UTC)
                db.commit()


def _execute(maker: sessionmaker[Session], run_id: int) -> None:
    with maker() as db:
        run = db.get(EvaluationRun, run_id)
        assert run is not None
        workspace = db.get(Workspace, run.workspace_id)
        assert workspace is not None
        # Runs evaluate retrieval for the role of the person who started them (normally admin).
        role = "admin"
        if run.created_by is not None:
            user = db.get(User, run.created_by)
            role = _role_of(db, user, workspace.id) if user else "admin"
        levels = visible_access_levels(role)
        cases = db.scalars(
            select(EvaluationCase)
            .where(EvaluationCase.set_id == run.set_id)
            .order_by(EvaluationCase.id)
        ).all()
        options = AskOptions(
            top_k=run.top_k,
            index_config_id=run.index_config_id,
            rerank_provider=run.rerank_provider,
            answer_provider=run.answer_provider,
            min_retrieval_score=run.min_retrieval_score,
        )
        rows: list[tuple[EvaluationCase, EvaluationResult]] = []
        for case in cases:
            result = ask(
                db,
                workspace=workspace,
                user_id=run.created_by or 0,
                levels=levels,
                conversation=None,
                question=case.question,
                options=options,
            )
            sc = score_case(
                case, result.passages, result.citations, result.answer, result.status, run.top_k
            )
            retrieved = [
                {
                    "rank": i,
                    "chunk_id": p["chunk_id"],
                    "document_title": p["document_title"],
                    "page_number": p["page_number"],
                    "section": p["section"],
                    "vector_score": p["vector_score"],
                    "keyword_score": p["keyword_score"],
                    "fused_score": p["fused_score"],
                    "rerank_score": p["rerank_score"],
                    "text": p["text"],
                }
                for i, p in enumerate(result.passages, start=1)
            ]
            er = EvaluationResult(
                run_id=run.id,
                case_id=case.id,
                retrieved=retrieved,
                answer_status=result.status,
                answer_reason=result.reason,
                answer_text=result.answer,
                citations=result.citations,
                recall_at_k=sc.recall,
                precision_at_k=sc.precision,
                reciprocal_rank=sc.rr,
                citations_valid=sc.citations_valid,
                citations_total=sc.citations_total,
                answer_point_hits=sc.point_hits,
                answer_points_total=sc.points_total,
                latency_ms=int(result.run["latency_ms"]),
                input_tokens=int(result.run["input_tokens"]),
                output_tokens=int(result.run["output_tokens"]),
                forbidden_hits=sc.forbidden_hits,
            )
            db.add(er)
            rows.append((case, er))
        db.flush()
        run.metrics = aggregate(rows)
        run.status = "succeeded"
        run.finished_at = datetime.now(UTC)
        db.commit()


def _role_of(db: Session, user: User, workspace_id: int) -> str:
    from app.db.models import Membership

    m = db.scalar(
        select(Membership).where(
            Membership.user_id == user.id, Membership.workspace_id == workspace_id
        )
    )
    return m.role if m else "reader"


def recompute_metrics(db: Session, run: EvaluationRun) -> None:
    """After a human review changes faithfulness labels."""
    rows = [
        (case, result)
        for case, result in db.execute(
            select(EvaluationCase, EvaluationResult)
            .join(EvaluationResult, EvaluationResult.case_id == EvaluationCase.id)
            .where(EvaluationResult.run_id == run.id)
            .order_by(EvaluationCase.id)
        )
    ]
    run.metrics = aggregate(rows)
