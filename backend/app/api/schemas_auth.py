"""Request/response models for auth and workspace administration."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Role = Literal["admin", "editor", "reader"]


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=200)
    workspace_id: int | None = None


class SwitchWorkspaceIn(BaseModel):
    workspace_id: int


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth2 token type, not a secret
    expires_in: int
    workspace_id: int
    role: Role


class WorkspaceMembershipOut(BaseModel):
    workspace_id: int
    workspace_name: str
    workspace_slug: str
    role: Role


class MeOut(BaseModel):
    id: int
    email: str
    full_name: str
    is_platform_admin: bool
    workspace_id: int
    workspace_name: str
    role: Role
    memberships: list[WorkspaceMembershipOut]
    is_guest: bool = False


class WorkspaceIn(BaseModel):
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")
    name: str = Field(min_length=1, max_length=200)


class WorkspaceSettingsIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    retention_days: int | None = Field(default=None, ge=1, le=3650)
    clear_retention: bool = False
    daily_token_budget: int | None = Field(default=None, ge=0, le=100_000_000)
    active_index_config_id: int | None = None


class WorkspaceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    slug: str
    name: str
    active_index_config_id: int | None
    retention_days: int | None
    daily_token_budget: int | None
    created_at: datetime


class MemberIn(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    role: Role


class MemberRoleIn(BaseModel):
    role: Role


class MemberOut(BaseModel):
    user_id: int
    email: str
    full_name: str
    role: Role


class ListOut[T](BaseModel):
    items: list[T]
    total: int
