"""Workspace settings and membership. The workspace is always the one in the caller's token."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import Admin, CurrentMember, CurrentUser, DbSession, not_found
from app.api.schemas_auth import (
    ListOut,
    MemberIn,
    MemberOut,
    MemberRoleIn,
    WorkspaceIn,
    WorkspaceOut,
    WorkspaceSettingsIn,
)
from app.db.models import IndexConfig, Membership, User
from app.services import audit
from app.services.workspaces import create_workspace

router = APIRouter(prefix="/api/v1", tags=["workspaces"])


@router.post("/workspaces", response_model=WorkspaceOut, status_code=201)
def create(body: WorkspaceIn, current: CurrentUser, db: DbSession) -> WorkspaceOut:
    user, _ = current
    if not user.is_platform_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a platform admin can do this")
    try:
        ws = create_workspace(db, slug=body.slug, name=body.name, owner_id=user.id)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Slug already in use") from None
    return WorkspaceOut.model_validate(ws)


@router.get("/workspace", response_model=WorkspaceOut)
def get_current(member: CurrentMember) -> WorkspaceOut:
    return WorkspaceOut.model_validate(member.workspace)


@router.patch("/workspace", response_model=WorkspaceOut)
def update_settings(body: WorkspaceSettingsIn, member: Admin, db: DbSession) -> WorkspaceOut:
    ws = member.workspace
    changes: dict[str, object] = {}
    if body.name is not None:
        ws.name = changes["name"] = body.name
    if body.clear_retention:
        ws.retention_days = None
        changes["retention_days"] = None
    elif body.retention_days is not None:
        ws.retention_days = changes["retention_days"] = body.retention_days
    if body.daily_token_budget is not None:
        ws.daily_token_budget = changes["daily_token_budget"] = body.daily_token_budget
    if body.active_index_config_id is not None:
        cfg = db.get(IndexConfig, body.active_index_config_id)
        if cfg is None or cfg.workspace_id != ws.id:
            raise not_found("Index configuration")
        ws.active_index_config_id = changes["active_index_config_id"] = cfg.id
    db.add(ws)
    audit.record(
        db,
        workspace_id=ws.id,
        actor_id=member.user_id,
        action="workspace.update",
        entity_type="workspace",
        entity_id=ws.id,
        details=changes,
    )
    db.commit()
    return WorkspaceOut.model_validate(ws)


def _member_out(m: Membership) -> MemberOut:
    return MemberOut(
        user_id=m.user_id,
        email=m.user.email,
        full_name=m.user.full_name,
        role=m.role,
    )


@router.get("/workspace/members", response_model=ListOut[MemberOut])
def list_members(member: Admin, db: DbSession) -> ListOut[MemberOut]:
    rows = list(
        db.scalars(
            select(Membership)
            .where(Membership.workspace_id == member.workspace_id)
            .order_by(Membership.id)
        )
    )
    return ListOut(items=[_member_out(m) for m in rows], total=len(rows))


@router.post("/workspace/members", response_model=MemberOut, status_code=201)
def add_member(body: MemberIn, member: Admin, db: DbSession) -> MemberOut:
    """Adds an existing user. Invitations by email are out of scope (no mail integration)."""
    user = db.scalar(select(User).where(func.lower(User.email) == body.email.strip().lower()))
    if user is None or not user.is_active:
        raise not_found("User")
    m = Membership(user_id=user.id, workspace_id=member.workspace_id, role=body.role)
    db.add(m)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Already a member") from None
    audit.record(
        db,
        workspace_id=member.workspace_id,
        actor_id=member.user_id,
        action="member.add",
        entity_type="user",
        entity_id=user.id,
        details={"role": body.role},
    )
    db.commit()
    db.refresh(m)
    return _member_out(m)


def _get_membership(db: DbSession, workspace_id: int, user_id: int) -> Membership:
    m = db.scalar(
        select(Membership).where(
            Membership.workspace_id == workspace_id, Membership.user_id == user_id
        )
    )
    if m is None:
        raise not_found("Member")
    return m


def _admin_count(db: DbSession, workspace_id: int) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(Membership)
            .where(Membership.workspace_id == workspace_id, Membership.role == "admin")
        )
        or 0
    )


@router.patch("/workspace/members/{user_id}", response_model=MemberOut)
def change_role(user_id: int, body: MemberRoleIn, member: Admin, db: DbSession) -> MemberOut:
    m = _get_membership(db, member.workspace_id, user_id)
    if m.role == "admin" and body.role != "admin" and _admin_count(db, member.workspace_id) <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, "A workspace needs at least one admin")
    old = m.role
    m.role = body.role
    audit.record(
        db,
        workspace_id=member.workspace_id,
        actor_id=member.user_id,
        action="member.role_change",
        entity_type="user",
        entity_id=user_id,
        details={"from": old, "to": body.role},
    )
    db.commit()
    return _member_out(m)


@router.delete("/workspace/members/{user_id}", status_code=204)
def remove_member(user_id: int, member: Admin, db: DbSession) -> None:
    m = _get_membership(db, member.workspace_id, user_id)
    if m.role == "admin" and _admin_count(db, member.workspace_id) <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, "A workspace needs at least one admin")
    db.delete(m)
    audit.record(
        db,
        workspace_id=member.workspace_id,
        actor_id=member.user_id,
        action="member.remove",
        entity_type="user",
        entity_id=user_id,
    )
    db.commit()
