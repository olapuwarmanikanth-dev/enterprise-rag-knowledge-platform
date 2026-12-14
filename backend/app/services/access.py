"""The one visibility rule used by every read path: document list, page viewer, retrieval,
citations and evaluation results (docs/security.md, "Roles").

A member sees a document when its access level is in ``visible_access_levels(role)``.
"""

from __future__ import annotations

from sqlalchemy import Select, select

from app.db.models import Document

_VISIBLE: dict[str, tuple[str, ...]] = {
    "reader": ("all_members",),
    "editor": ("all_members", "editors_and_admins"),
    "admin": ("all_members", "editors_and_admins", "admins_only"),
}


def visible_access_levels(role: str) -> tuple[str, ...]:
    """Unknown roles see nothing (fail closed)."""
    return _VISIBLE.get(role, ())


def visible_documents(workspace_id: int, role: str) -> Select[Document]:
    """Live documents of the workspace the role may read."""
    return select(Document).where(
        Document.workspace_id == workspace_id,
        Document.deleted_at.is_(None),
        Document.access_level.in_(visible_access_levels(role)),
    )
