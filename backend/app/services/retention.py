"""Conversation retention (docs/security.md T11).

A workspace's ``retention_days`` (or the ``RETENTION_DAYS`` setting when the workspace has none)
deletes conversations older than that many days, with their messages, citations, retrieval
results and feedback. Documents are not affected; their deletion is explicit. Each purge that
deletes something leaves an audit event with the count (no content).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import Conversation, Workspace
from app.services import audit


def purge_conversations(db: Session, now: datetime | None = None) -> dict[int, int]:
    """Delete expired conversations in every workspace. Returns {workspace_id: deleted}."""
    now = now or datetime.now(UTC)
    default_days = get_settings().retention_days
    out: dict[int, int] = {}
    for ws in db.scalars(select(Workspace).order_by(Workspace.id)).all():
        days = ws.retention_days if ws.retention_days is not None else default_days
        if days is None:
            continue
        cutoff = now - timedelta(days=days)
        where = (Conversation.workspace_id == ws.id, Conversation.created_at < cutoff)
        count = db.scalar(select(func.count()).select_from(Conversation).where(*where)) or 0
        if not count:
            continue
        db.execute(delete(Conversation).where(*where))
        audit.record(
            db,
            workspace_id=ws.id,
            actor_id=None,
            action="retention.purge",
            entity_type="conversation",
            details={"deleted": count, "retention_days": days, "cutoff": cutoff.isoformat()},
        )
        out[ws.id] = count
    return out
