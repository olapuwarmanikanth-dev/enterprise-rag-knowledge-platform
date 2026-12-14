"""Workspace creation and the default index configuration."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.config import EMBEDDING_DIM, get_settings
from app.db.models import IndexConfig, Membership, Workspace
from app.services import audit

CHUNKER_VERSION = "sections-v1"


def embedding_identity() -> tuple[str, str]:
    """(provider, model) of the configured embedder, recorded on every index configuration."""
    s = get_settings()
    if s.embedding_provider == "voyage":
        return "voyage", s.voyage_embedding_model
    return "hash", f"hash-v1-{EMBEDDING_DIM}"


def new_index_config(workspace_id: int, name: str, chunk_size: int, overlap: int) -> IndexConfig:
    provider, model = embedding_identity()
    return IndexConfig(
        workspace_id=workspace_id,
        name=name,
        chunk_size_chars=chunk_size,
        chunk_overlap_chars=overlap,
        chunker_version=CHUNKER_VERSION,
        embedding_provider=provider,
        embedding_model=model,
        embedding_dim=EMBEDDING_DIM,
    )


def create_workspace(db: Session, *, slug: str, name: str, owner_id: int) -> Workspace:
    """Create a workspace, make ``owner_id`` its admin and give it an active index config."""
    s = get_settings()
    ws = Workspace(slug=slug, name=name)
    db.add(ws)
    db.flush()
    cfg = new_index_config(
        ws.id, "default", s.default_chunk_size_chars, s.default_chunk_overlap_chars
    )
    db.add(cfg)
    db.flush()
    ws.active_index_config_id = cfg.id
    db.add(Membership(user_id=owner_id, workspace_id=ws.id, role="admin"))
    audit.record(
        db,
        workspace_id=ws.id,
        actor_id=owner_id,
        action="workspace.create",
        entity_type="workspace",
        entity_id=ws.id,
        details={"slug": slug},
    )
    return ws
