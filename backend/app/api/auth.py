from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select

from app.api.deps import CurrentMember, DbSession, is_guest
from app.api.schemas_auth import (
    LoginIn,
    MeOut,
    SwitchWorkspaceIn,
    TokenOut,
    WorkspaceMembershipOut,
)
from app.core.config import get_settings
from app.core.ratelimit import rate_limit
from app.core.security import create_access_token, verify_password
from app.db.models import Membership, User
from app.services import audit

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _memberships(db: DbSession, user_id: int) -> list[Membership]:
    return list(
        db.scalars(select(Membership).where(Membership.user_id == user_id).order_by(Membership.id))
    )


def _token(membership: Membership, *, guest: bool = False) -> TokenOut:
    token, expires_in = create_access_token(
        membership.user_id, membership.workspace_id, guest=guest
    )
    return TokenOut(
        access_token=token,
        expires_in=expires_in,
        workspace_id=membership.workspace_id,
        role=membership.role,
    )


@router.post(
    "/login",
    response_model=TokenOut,
    dependencies=[Depends(rate_limit("login", lambda: get_settings().login_rate_limit_per_minute))],
)
def login(body: LoginIn, db: DbSession) -> TokenOut:
    invalid = HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    user = db.scalar(select(User).where(func.lower(User.email) == body.email.strip().lower()))
    ok = verify_password(body.password, user.password_hash if user else None)
    if user is None or not ok or not user.is_active:
        audit.record(
            db, workspace_id=None, actor_id=None, action="auth.login_failed", entity_type="user"
        )
        db.commit()
        raise invalid
    chosen = next(
        (
            m
            for m in _memberships(db, user.id)
            if body.workspace_id is None or m.workspace_id == body.workspace_id
        ),
        None,
    )
    if chosen is None:  # no membership, or not a member of the requested workspace
        audit.record(
            db,
            workspace_id=None,
            actor_id=user.id,
            action="auth.login_failed",
            entity_type="user",
            entity_id=user.id,
            details={"reason": "workspace"},
        )
        db.commit()
        raise invalid
    audit.record(
        db,
        workspace_id=chosen.workspace_id,
        actor_id=user.id,
        action="auth.login",
        entity_type="user",
        entity_id=user.id,
    )
    db.commit()
    return _token(chosen)


@router.get("/guest")
def guest_status() -> dict[str, bool]:
    """Whether the read-only guest demo is available (the sign-in page shows a button)."""
    return {"enabled": get_settings().guest_demo_enabled}


@router.post(
    "/guest",
    response_model=TokenOut,
    dependencies=[Depends(rate_limit("guest", lambda: get_settings().guest_rate_limit_per_minute))],
)
def guest_login(db: DbSession) -> TokenOut:
    """Sign in as the configured read-only demo member, without a password.

    Refused unless guest mode is on and the account is a plain reader everywhere, so a
    misconfiguration can never hand out an editor or admin session.
    """
    s = get_settings()
    if not s.guest_demo_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    unavailable = HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="The guest demo is not available."
    )
    user = db.scalar(select(User).where(func.lower(User.email) == s.guest_demo_email.lower()))
    if user is None or not user.is_active or user.is_platform_admin:
        raise unavailable
    memberships = _memberships(db, user.id)
    if not memberships or any(m.role != "reader" for m in memberships):
        raise unavailable
    chosen = memberships[0]
    audit.record(
        db,
        workspace_id=chosen.workspace_id,
        actor_id=user.id,
        action="auth.guest_login",
        entity_type="user",
        entity_id=user.id,
    )
    db.commit()
    return _token(chosen, guest=True)


@router.post("/switch-workspace", response_model=TokenOut)
def switch_workspace(body: SwitchWorkspaceIn, member: CurrentMember, db: DbSession) -> TokenOut:
    membership = db.scalar(
        select(Membership).where(
            Membership.user_id == member.user_id, Membership.workspace_id == body.workspace_id
        )
    )
    if membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")
    audit.record(
        db,
        workspace_id=membership.workspace_id,
        actor_id=member.user_id,
        action="auth.switch_workspace",
        entity_type="workspace",
        entity_id=membership.workspace_id,
        details={"from_workspace_id": member.workspace_id},
    )
    db.commit()
    return _token(membership)


@router.get("/me", response_model=MeOut)
def me(member: CurrentMember, db: DbSession, request: Request) -> MeOut:
    return MeOut(
        is_guest=is_guest(request),
        id=member.user.id,
        email=member.user.email,
        full_name=member.user.full_name,
        is_platform_admin=member.user.is_platform_admin,
        workspace_id=member.workspace_id,
        workspace_name=member.workspace.name,
        role=member.role,
        memberships=[
            WorkspaceMembershipOut(
                workspace_id=m.workspace_id,
                workspace_name=m.workspace.name,
                workspace_slug=m.workspace.slug,
                role=m.role,
            )
            for m in _memberships(db, member.user_id)
        ],
    )
