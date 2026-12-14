"""Migrations, seed, health/readiness and configuration guards."""

from __future__ import annotations

import pytest
from api_fixtures import Api
from pydantic import ValidationError
from sqlalchemy import Engine, func, inspect, select, text

from alembic import command
from app.core.config import Settings
from app.db.models import IndexConfig, Membership, User, Workspace
from app.seed import alembic_config, seed_base


def test_migration_creates_pgvector_and_indexes(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as conn:
        assert conn.scalar(text("SELECT 1 FROM pg_extension WHERE extname='vector'")) == 1
        indexes = {i["name"] for i in inspect(conn).get_indexes("chunks")}
    assert {"ix_chunks_embedding_hnsw", "ix_chunks_tsv", "ix_chunks_filter"} <= indexes


def test_migration_round_trip(db_url: str, migrated_engine: Engine) -> None:
    cfg = alembic_config(db_url)
    cfg.attributes["configure_logger"] = False
    command.downgrade(cfg, "base")
    with migrated_engine.connect() as conn:
        assert "chunks" not in inspect(conn).get_table_names()
    command.upgrade(cfg, "head")
    with migrated_engine.connect() as conn:
        assert "chunks" in inspect(conn).get_table_names()


def test_cyclic_foreign_keys_exist(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as conn:
        insp = inspect(conn)
        ws_fks = {fk["referred_table"] for fk in insp.get_foreign_keys("workspaces")}
        doc_fks = {fk["referred_table"] for fk in insp.get_foreign_keys("documents")}
    assert "index_configs" in ws_fks
    assert "document_versions" in doc_fks


def test_seed_is_idempotent(api: Api) -> None:
    with api.session() as db:
        seed_base(db, "another-password")
        db.commit()
        assert db.scalar(select(func.count()).select_from(Workspace)) == 2
        assert db.scalar(select(func.count()).select_from(User)) == 4
        assert db.scalar(select(func.count()).select_from(Membership)) == 5
        # Every workspace has an active index configuration with the fixed dimension.
        for ws in db.scalars(select(Workspace)):
            cfg = db.get(IndexConfig, ws.active_index_config_id)
            assert cfg is not None and cfg.embedding_dim == 512
            assert cfg.chunker_version == "sections-v1"


def test_health_and_ready(api: Api) -> None:
    assert api.client.get("/health").json() == {"status": "ok"}
    r = api.client.get("/ready")
    assert r.status_code == 200
    assert r.json() == {"status": "ready", "database": "ok", "pgvector": "ok", "storage": "ok"}


def test_production_guard_rejects_weak_settings() -> None:
    with pytest.raises(ValidationError):
        Settings(app_env="production", jwt_secret="short")
    with pytest.raises(ValidationError):
        Settings(
            app_env="production",
            jwt_secret="x" * 40,
            cors_origins=["*"],
        )


def test_overlap_must_be_smaller_than_chunk_size() -> None:
    with pytest.raises(ValidationError):
        Settings(default_chunk_size_chars=200, default_chunk_overlap_chars=200)


def test_postgres_urls_use_psycopg_driver() -> None:
    s = Settings(database_url="postgres://u:p@h/db")
    assert s.database_url.startswith("postgresql+psycopg://")


def test_slug_constraint_in_database(api: Api) -> None:
    with api.session() as db:
        db.add(Workspace(slug="Bad Slug!", name="x"))
        with pytest.raises(Exception, match="slug_format"):
            db.flush()
