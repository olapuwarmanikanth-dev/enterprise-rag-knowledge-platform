"""Shared API dependencies: DB session, workspace context, role checks, pagination.

Every authenticated request resolves to a ``Member``: the user, the active workspace (from the
token) and the role (re-read from the membership, never trusted from the token). Routers filter
every query by ``member.workspace_id`` and by ``member.visible_levels``; objects of another
workspace or above the caller's access level are reported as 404 so their existence is not
disclosed.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Query, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import decode_access_token
from app.db.models import Membership, User, Workspace
from app.db.session import get_db
from app.services.access import visible_access_levels

DbSession = Annotated[Session, Depends(get_db)]
_bearer = HTTPBearer(auto_error=False)

EDIT_ROLES = ("admin", "editor")
ADMIN_ROLES = ("admin",)

# A guest token may only read. These are the only writes it may make: asking a question,
# which is answered but not stored for guests (see api/chat.py).
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
GUEST_WRITES = frozenset({("POST", "/api/v1/chat/query")})


@dataclass(frozen=True)
class Member:
    user: User
    workspace: Workspace
    role: str

    @property
    def workspace_id(self) -> int:
        return self.workspace.id

    @property
    def user_id(self) -> int:
        return self.user.id

    @property
    def visible_levels(self) -> tuple[str, ...]:
        return visible_access_levels(self.role)


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )


def is_guest(request: Request) -> bool:
    """True when the request was authenticated with a read-only guest token."""
    return bool(getattr(request.state, "guest", False))


def get_current_user(
    request: Request,
    db: DbSession,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> tuple[User, int]:
    if creds is None:
        raise _unauthorized()
    try:
        payload = decode_access_token(creds.credentials)
        user_id = int(payload["sub"])
        workspace_id = int(payload["ws"])
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        raise _unauthorized() from None
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise _unauthorized()
    if payload.get("guest") is True:
        s = get_settings()
        # Turning guest mode off, or pointing it at another account, revokes guest tokens.
        if not s.guest_demo_enabled or user.email.lower() != s.guest_demo_email.lower():
            raise _unauthorized()
        if request.method not in SAFE_METHODS and (
            (request.method, request.url.path) not in GUEST_WRITES
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="The guest demo is read-only. Run the project locally to make changes.",
            )
        request.state.guest = True
    return user, workspace_id


CurrentUser = Annotated[tuple[User, int], Depends(get_current_user)]


def get_member(db: DbSession, current: CurrentUser) -> Member:
    user, workspace_id = current
    membership = db.scalar(
        select(Membership).where(
            Membership.user_id == user.id, Membership.workspace_id == workspace_id
        )
    )
    if membership is None:  # removed from the workspace after the token was issued
        raise _unauthorized()
    return Member(user=user, workspace=membership.workspace, role=membership.role)


CurrentMember = Annotated[Member, Depends(get_member)]


def require_roles(*roles: str) -> Callable[[Member], Member]:
    def _check(member: CurrentMember) -> Member:
        if member.role not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"This action needs one of the roles: {', '.join(roles)}",
            )
        return member

    return _check


Editor = Annotated[Member, Depends(require_roles(*EDIT_ROLES))]
Admin = Annotated[Member, Depends(require_roles(*ADMIN_ROLES))]


def not_found(what: str = "Resource") -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


@dataclass(frozen=True)
class Page:
    limit: int
    offset: int


def pagination(
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> Page:
    return Page(limit=limit, offset=offset)


PageParams = Annotated[Page, Depends(pagination)]
