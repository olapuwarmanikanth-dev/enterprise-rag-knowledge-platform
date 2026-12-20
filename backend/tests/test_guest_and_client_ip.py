"""F-14 (forged X-Forwarded-For must not reset rate limits) and the read-only guest demo."""

from __future__ import annotations

from typing import Any

import pytest
from api_fixtures import Api
from sqlalchemy import func, select
from starlette.requests import Request
from test_chat import pack  # noqa: F401  (fixture)
from test_ingestion import EDITOR, READER

from app.core.client_ip import UNRESOLVED, client_ip
from app.core.config import get_settings
from app.db.models import Conversation, Message

PROXY = "198.51.100.1"  # the address the last trusted proxy appends


def _request(*xff: str, peer: str = "10.0.0.9") -> Request:
    headers = [(b"x-forwarded-for", v.encode()) for v in xff]
    return Request({"type": "http", "headers": headers, "client": (peer, 1234)})


# --- client address -------------------------------------------------------------------------


def test_header_is_ignored_without_trusted_proxies() -> None:
    assert client_ip(_request("203.0.113.7"), 0) == "10.0.0.9"


def test_client_is_counted_from_the_right_so_forged_entries_are_skipped() -> None:
    assert client_ip(_request(f"203.0.113.7, {PROXY}"), 2) == "203.0.113.7"
    forged = _request(f"1.1.1.1, 9.9.9.9, 203.0.113.7, {PROXY}")
    assert client_ip(forged, 2) == "203.0.113.7"


def test_several_header_lines_are_one_list() -> None:
    assert client_ip(_request("1.1.1.1", f"203.0.113.7, {PROXY}"), 2) == "203.0.113.7"


def test_malformed_or_short_headers_share_one_bucket() -> None:
    assert client_ip(_request(f"not-an-ip, {PROXY}"), 2) == UNRESOLVED
    assert client_ip(_request(f", {PROXY}"), 2) == UNRESOLVED
    assert client_ip(_request(PROXY), 2) == UNRESOLVED
    assert client_ip(_request(), 2) == UNRESOLVED


def test_ipv6_is_normalised() -> None:
    assert client_ip(_request(f"2001:DB8::0001, {PROXY}"), 2) == "2001:db8::1"


def _bad_login(api: Api, xff: str | None = None) -> int:
    headers = {"X-Forwarded-For": xff} if xff else {}
    body = {"email": "nobody@example.com", "password": "wrong-password"}
    return api.client.post("/api/v1/auth/login", json=body, headers=headers).status_code


def test_forged_headers_do_not_reset_the_login_limit(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "trusted_proxy_hops", 2)
    limit = get_settings().login_rate_limit_per_minute
    codes = [_bad_login(api, f"10.0.{i}.1, 203.0.113.7, {PROXY}") for i in range(limit + 2)]
    assert codes[:limit] == [401] * limit
    assert codes[limit:] == [429, 429]
    # another real client is not affected
    assert _bad_login(api, f"203.0.113.8, {PROXY}") == 401


def test_forged_header_is_ignored_when_no_proxy_is_trusted(api: Api) -> None:
    limit = get_settings().login_rate_limit_per_minute
    codes = [_bad_login(api, f"10.1.{i}.1") for i in range(limit + 1)]
    assert codes[-1] == 429


# --- guest demo -----------------------------------------------------------------------------


@pytest.fixture
def guest_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "guest_demo_enabled", True)


def _guest(api: Api) -> dict[str, str]:
    r = api.client.post("/api/v1/auth/guest")
    assert r.status_code == 200, r.text
    assert r.json()["role"] == "reader"
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_guest_mode_is_off_by_default(api: Api) -> None:
    assert api.client.get("/api/v1/auth/guest").json() == {"enabled": False}
    assert api.client.post("/api/v1/auth/guest").status_code == 404


def test_guest_can_read_but_not_write(api: Api, guest_on: None) -> None:
    assert api.client.get("/api/v1/auth/guest").json() == {"enabled": True}
    h = _guest(api)
    me = api.client.get("/api/v1/auth/me", headers=h).json()
    assert me["is_guest"] is True and me["email"] == READER
    assert api.client.get("/api/v1/documents", headers=h).status_code == 200
    refused: list[tuple[str, str, dict[str, Any]]] = [
        ("POST", "/api/v1/documents", {"files": {"file": ("a.txt", b"hello", "text/plain")}}),
        ("POST", "/api/v1/feedback", {"json": {"message_id": 1, "rating": "up"}}),
        ("POST", "/api/v1/auth/switch-workspace", {"json": {"workspace_id": 1}}),
        ("POST", "/api/v1/workspaces", {"json": {"slug": "x-ws", "name": "X"}}),
        ("PATCH", "/api/v1/feedback/1", {"json": {"status": "resolved"}}),
        ("DELETE", "/api/v1/documents/1", {}),
    ]
    for method, path, kw in refused:
        r = api.client.request(method, path, headers=h, **kw)
        assert r.status_code == 403, (method, path, r.status_code)
    # admin-only reads stay closed through the reader role
    assert api.client.get("/api/v1/feedback", headers=h).status_code == 403


def test_password_login_of_the_same_account_is_not_a_guest(api: Api, guest_on: None) -> None:
    me = api.client.get("/api/v1/auth/me", headers=api.login(READER)).json()
    assert me["is_guest"] is False


def test_guest_questions_are_answered_but_not_stored(
    api: Api,
    guest_on: None,
    pack: dict[str, int],  # noqa: F811
) -> None:
    h = _guest(api)
    r = api.client.post(
        "/api/v1/chat/query",
        json={"question": "How many days of annual leave do employees get?", "conversation_id": 7},
        headers=h,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["conversation_id"] == 0 and body["message_id"] == 0
    assert body["answer"]
    with api.session() as db:
        assert db.scalar(select(func.count()).select_from(Message)) == 0
        assert db.scalar(select(func.count()).select_from(Conversation)) == 0
    assert api.client.get("/api/v1/conversations", headers=h).json()["items"] == []


def test_guest_token_dies_when_guest_mode_is_turned_off(
    api: Api, monkeypatch: pytest.MonkeyPatch, guest_on: None
) -> None:
    h = _guest(api)
    monkeypatch.setattr(get_settings(), "guest_demo_enabled", False)
    assert api.client.get("/api/v1/documents", headers=h).status_code == 401


def test_guest_mode_refuses_an_account_that_can_edit(
    api: Api, monkeypatch: pytest.MonkeyPatch, guest_on: None
) -> None:
    monkeypatch.setattr(get_settings(), "guest_demo_email", EDITOR)
    assert api.client.post("/api/v1/auth/guest").status_code == 503


def test_guest_logins_are_rate_limited(
    api: Api, monkeypatch: pytest.MonkeyPatch, guest_on: None
) -> None:
    monkeypatch.setattr(get_settings(), "guest_rate_limit_per_minute", 2)
    codes = [api.client.post("/api/v1/auth/guest").status_code for _ in range(3)]
    assert codes == [200, 200, 429]
