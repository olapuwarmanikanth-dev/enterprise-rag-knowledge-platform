"""Login, workspace switching, membership isolation and member administration."""

from __future__ import annotations

import jwt
from api_fixtures import PASSWORD, Api
from sqlalchemy import select

from app.core.config import get_settings
from app.db.models import AuditEvent, Membership


def test_login_returns_token_for_first_membership(api: Api) -> None:
    r = api.client.post(
        "/api/v1/auth/login", json={"email": "reader@demo.local", "password": PASSWORD}
    )
    assert r.status_code == 200
    body = r.json()
    assert body["role"] == "reader"
    assert body["workspace_id"] == api.workspaces["quillmoor"]


def test_login_failure_is_generic_and_audited(api: Api) -> None:
    for email in ("reader@demo.local", "nobody@demo.local"):
        r = api.client.post("/api/v1/auth/login", json={"email": email, "password": "wrong"})
        assert r.status_code == 401
        assert r.json()["detail"] == "Invalid credentials"
    with api.session() as db:
        failed = db.scalars(select(AuditEvent).where(AuditEvent.action == "auth.login_failed"))
        assert len(list(failed)) == 2


def test_login_to_a_workspace_without_membership_fails(api: Api) -> None:
    r = api.client.post(
        "/api/v1/auth/login",
        json={
            "email": "reader@demo.local",
            "password": PASSWORD,
            "workspace_id": api.workspaces["tidewater"],
        },
    )
    assert r.status_code == 401


def test_login_rate_limit(api: Api) -> None:
    codes = [
        api.client.post(
            "/api/v1/auth/login", json={"email": "x@demo.local", "password": "bad"}
        ).status_code
        for _ in range(get_settings().login_rate_limit_per_minute + 1)
    ]
    assert codes[-1] == 429


def test_me_lists_memberships(api: Api) -> None:
    r = api.client.get("/api/v1/auth/me", headers=api.login("admin@demo.local"))
    assert r.status_code == 200
    me = r.json()
    assert me["is_platform_admin"] is True
    assert {m["workspace_slug"]: m["role"] for m in me["memberships"]} == {
        "quillmoor": "admin",
        "tidewater": "reader",
    }


def test_switch_workspace_changes_role(api: Api) -> None:
    h = api.login("admin@demo.local")
    r = api.client.post(
        "/api/v1/auth/switch-workspace",
        json={"workspace_id": api.workspaces["tidewater"]},
        headers=h,
    )
    assert r.status_code == 200 and r.json()["role"] == "reader"
    h2 = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert api.client.get("/api/v1/workspace", headers=h2).json()["slug"] == "tidewater"


def test_switch_to_foreign_workspace_is_404(api: Api) -> None:
    r = api.client.post(
        "/api/v1/auth/switch-workspace",
        json={"workspace_id": api.workspaces["tidewater"]},
        headers=api.login("editor@demo.local"),
    )
    assert r.status_code == 404


def test_missing_bad_and_forged_tokens_are_rejected(api: Api) -> None:
    assert api.client.get("/api/v1/workspace").status_code == 401
    bad = {"Authorization": "Bearer not-a-token"}
    assert api.client.get("/api/v1/workspace", headers=bad).status_code == 401
    forged = jwt.encode(
        {"sub": "1", "ws": api.workspaces["tidewater"], "exp": 9999999999},
        "a-different-secret-that-is-long-enough-for-hs256",
        algorithm="HS256",
    )
    h = {"Authorization": f"Bearer {forged}"}
    assert api.client.get("/api/v1/workspace", headers=h).status_code == 401


def test_removed_member_loses_access_immediately(api: Api) -> None:
    h = api.login("reader@demo.local")
    assert api.client.get("/api/v1/workspace", headers=h).status_code == 200
    with api.session() as db:
        m = db.scalar(select(Membership).where(Membership.role == "reader"))
        assert m is not None
        db.delete(m)
        db.commit()
    assert api.client.get("/api/v1/workspace", headers=h).status_code == 401


def test_only_admin_updates_settings(api: Api) -> None:
    body = {"retention_days": 30, "daily_token_budget": 1000}
    r = api.client.patch("/api/v1/workspace", json=body, headers=api.login("editor@demo.local"))
    assert r.status_code == 403
    r = api.client.patch("/api/v1/workspace", json=body, headers=api.login("admin@demo.local"))
    assert r.status_code == 200
    assert r.json()["retention_days"] == 30
    r = api.client.patch(
        "/api/v1/workspace",
        json={"clear_retention": True},
        headers=api.login("admin@demo.local"),
    )
    assert r.json()["retention_days"] is None


def test_cannot_activate_another_workspaces_index_config(api: Api) -> None:
    with api.session() as db:
        from app.db.models import Workspace

        tide = db.get(Workspace, api.workspaces["tidewater"])
        assert tide is not None
        foreign_cfg = tide.active_index_config_id
    r = api.client.patch(
        "/api/v1/workspace",
        json={"active_index_config_id": foreign_cfg},
        headers=api.login("admin@demo.local"),
    )
    assert r.status_code == 404


def test_member_admin_flow(api: Api) -> None:
    h = api.login("admin@tidewater.local")
    r = api.client.post(
        "/api/v1/workspace/members",
        json={"email": "editor@demo.local", "role": "reader"},
        headers=h,
    )
    assert r.status_code == 201
    again = api.client.post(
        "/api/v1/workspace/members",
        json={"email": "editor@demo.local", "role": "reader"},
        headers=h,
    )
    assert again.status_code == 409
    uid = r.json()["user_id"]
    r = api.client.patch(f"/api/v1/workspace/members/{uid}", json={"role": "editor"}, headers=h)
    assert r.status_code == 200 and r.json()["role"] == "editor"
    members = api.client.get("/api/v1/workspace/members", headers=h).json()
    assert members["total"] == 3
    assert api.client.delete(f"/api/v1/workspace/members/{uid}", headers=h).status_code == 204


def test_last_admin_cannot_be_demoted_or_removed(api: Api) -> None:
    h = api.login("admin@tidewater.local")
    me = api.client.get("/api/v1/auth/me", headers=h).json()["id"]
    r = api.client.patch(f"/api/v1/workspace/members/{me}", json={"role": "reader"}, headers=h)
    assert r.status_code == 409
    assert api.client.delete(f"/api/v1/workspace/members/{me}", headers=h).status_code == 409


def test_members_of_other_workspace_are_invisible(api: Api) -> None:
    h = api.login("admin@tidewater.local")
    with api.session() as db:
        editor = db.scalar(select(Membership).where(Membership.role == "editor"))
        assert editor is not None
        quill_editor = editor.user_id
    r = api.client.patch(
        f"/api/v1/workspace/members/{quill_editor}", json={"role": "admin"}, headers=h
    )
    assert r.status_code == 404


def test_create_workspace_requires_platform_admin(api: Api) -> None:
    body = {"slug": "new-space", "name": "New"}
    r = api.client.post("/api/v1/workspaces", json=body, headers=api.login("editor@demo.local"))
    assert r.status_code == 403
    r = api.client.post("/api/v1/workspaces", json=body, headers=api.login("admin@demo.local"))
    assert r.status_code == 201
    assert r.json()["active_index_config_id"] is not None
    r = api.client.post("/api/v1/workspaces", json=body, headers=api.login("admin@demo.local"))
    assert r.status_code == 409
