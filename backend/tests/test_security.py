"""Security sweep: every id-based route refuses objects from another workspace with 404 (not 403,
so ids do not leak existence), nothing is changed by the refused calls, logs never carry the
question text (unless content logging is switched on) or bearer tokens, and security headers are
set on API responses."""

from __future__ import annotations

import json
import logging

import pytest
from api_fixtures import Api
from sqlalchemy import select
from test_ingestion import ADMIN, upload

from app.core.config import get_settings
from app.core.logging import JsonFormatter
from app.db.models import Conversation, Document, Feedback, Membership, User
from app.ingest.worker import drain

TIDE = "admin@tidewater.local"


@pytest.fixture
def tide_objects(api: Api) -> dict[str, int]:
    """Objects owned by the Tidewater workspace, created by its own admin."""
    h = api.login(TIDE, "tidewater")
    r = upload(api, "employee-handbook.md", who=TIDE, workspace="tidewater", title="Tide Doc")
    assert r.status_code == 202, r.text
    drain(api.maker)
    doc = r.json()["document"]
    q = api.client.post(
        "/api/v1/chat/query", json={"question": "How many days of annual leave?"}, headers=h
    )
    assert q.status_code == 200, q.text
    fb = api.client.post(
        "/api/v1/feedback",
        json={"message_id": q.json()["message_id"], "kind": "report", "comment": "check"},
        headers=h,
    )
    assert fb.status_code == 201, fb.text
    with api.session() as db:
        tide_user = db.scalar(select(User).where(User.email == TIDE))
        assert tide_user is not None
    return {
        "document": doc["id"],
        "version": doc["current_version_id"] or 0,
        "conversation": q.json()["conversation_id"],
        "message": q.json()["message_id"],
        "feedback": fb.json()["id"],
        "user": tide_user.id,
    }


def test_cross_workspace_ids_are_404(api: Api, tide_objects: dict[str, int]) -> None:
    """The Quillmoor admin (the most privileged Quillmoor role) probes every Tidewater object."""
    h = api.login(ADMIN, "quillmoor")
    o = tide_objects
    calls = [
        ("GET", f"/api/v1/documents/{o['document']}", None),
        ("PATCH", f"/api/v1/documents/{o['document']}", {"title": "pwned"}),
        ("POST", f"/api/v1/documents/{o['document']}/reindex", {}),
        ("GET", f"/api/v1/documents/{o['document']}/pages/1", None),
        ("DELETE", f"/api/v1/documents/{o['document']}", None),
        ("GET", f"/api/v1/conversations/{o['conversation']}", None),
        ("DELETE", f"/api/v1/conversations/{o['conversation']}", None),
        ("POST", "/api/v1/feedback", {"message_id": o["message"], "rating": "down"}),
        ("PATCH", f"/api/v1/feedback/{o['feedback']}", {"status": "reviewed"}),
        ("PATCH", f"/api/v1/workspace/members/{o['user']}", {"role": "reader"}),
        ("DELETE", f"/api/v1/workspace/members/{o['user']}", None),
    ]
    for method, url, body in calls:
        r = api.client.request(method, url, json=body, headers=h)
        assert r.status_code == 404, f"{method} {url} -> {r.status_code} {r.text}"

    # A new version upload into the foreign document is refused too.
    r = api.client.post(
        f"/api/v1/documents/{o['document']}/versions",
        files={"file": ("x.md", b"# x\n\nhello", "text/markdown")},
        headers=h,
    )
    assert r.status_code == 404

    # A conversation id from another workspace cannot be continued.
    r = api.client.post(
        "/api/v1/chat/query",
        json={"question": "And sick leave?", "conversation_id": o["conversation"]},
        headers=h,
    )
    assert r.status_code == 404

    # Nothing changed.
    with api.session() as db:
        doc = db.get(Document, o["document"])
        assert doc is not None and doc.title == "Tide Doc" and doc.deleted_at is None
        assert db.get(Conversation, o["conversation"]) is not None
        fb = db.get(Feedback, o["feedback"])
        assert fb is not None and fb.status == "open"
        m = db.scalar(select(Membership).where(Membership.user_id == o["user"]))
        assert m is not None and m.role == "admin"
        assert db.scalars(select(Feedback)).all() == [fb]


def test_lists_never_show_other_workspaces(api: Api, tide_objects: dict[str, int]) -> None:
    h = api.login(ADMIN, "quillmoor")
    for url in (
        "/api/v1/documents",
        "/api/v1/conversations",
        "/api/v1/feedback",
        "/api/v1/ingestion-jobs",
        "/api/v1/audit",
    ):
        r = api.client.get(url, headers=h)
        assert r.status_code == 200, url
        assert "Tide Doc" not in r.text, url
    ids = {d["id"] for d in api.client.get("/api/v1/documents", headers=h).json()["items"]}
    assert tide_objects["document"] not in ids


def _formatted(caplog: pytest.LogCaptureFixture) -> str:
    fmt = JsonFormatter()
    return "\n".join(fmt.format(r) for r in caplog.records)


QUESTION = "Secret probe zebra-42: how many leave days do I get? mail me at someone@example.org"


def test_question_and_token_are_not_logged(api: Api, caplog: pytest.LogCaptureFixture) -> None:
    h = api.login(ADMIN)
    token = h["Authorization"].split()[1]
    with caplog.at_level(logging.INFO):
        r = api.client.post("/api/v1/chat/query", json={"question": QUESTION}, headers=h)
    assert r.status_code == 200
    out = _formatted(caplog)
    assert "chat answered" in out  # the metadata line is logged
    assert "zebra-42" not in out and "someone@example.org" not in out
    assert token not in out
    for line in out.splitlines():
        json.loads(line)  # every line is valid JSON


def test_content_logging_is_opt_in_and_still_redacted(
    api: Api, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "log_content", True)
    with caplog.at_level(logging.INFO):
        r = api.client.post(
            "/api/v1/chat/query", json={"question": QUESTION}, headers=api.login(ADMIN)
        )
    assert r.status_code == 200
    out = _formatted(caplog)
    assert "zebra-42" in out  # switched on: the question is logged ...
    assert "someone@example.org" not in out and "[EMAIL]" in out  # ... with PII redacted


def test_bearer_tokens_in_messages_are_redacted(caplog: pytest.LogCaptureFixture) -> None:
    log = logging.getLogger("app.test")
    with caplog.at_level(logging.INFO, logger="app.test"):
        log.info("header was Bearer abc.def.ghi", extra={"auth": "Bearer xyz.123"})
    out = _formatted(caplog)
    assert "abc.def.ghi" not in out and "xyz.123" not in out


def test_security_headers_and_no_stack_traces(api: Api) -> None:
    r = api.client.get("/api/v1/documents", headers=api.login(ADMIN))
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    assert r.headers["X-Request-ID"]
    bad = api.client.get("/api/v1/documents", headers={"Authorization": "Bearer nope"})
    assert bad.status_code == 401 and "Traceback" not in bad.text
