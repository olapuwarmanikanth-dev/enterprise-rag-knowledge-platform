"""API test fixtures: clean DB per test, the two seeded workspaces, a login helper."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.ratelimit import limiter
from app.db.base import Base
from app.db.session import get_db, get_maker
from app.main import app
from app.seed import seed_base

PASSWORD = "test-password-123"


def truncate_all(engine: Engine) -> None:
    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))


@dataclass
class Api:
    client: TestClient
    maker: sessionmaker[Session]
    workspaces: dict[str, int]
    _tokens: dict[tuple[str, int | None], str] = field(default_factory=dict)

    def login(self, email: str, workspace: str | None = None) -> dict[str, str]:
        ws_id = self.workspaces[workspace] if workspace else None
        key = (email, ws_id)
        if key not in self._tokens:
            body: dict[str, Any] = {"email": email, "password": PASSWORD}
            if ws_id is not None:
                body["workspace_id"] = ws_id
            r = self.client.post("/api/v1/auth/login", json=body)
            assert r.status_code == 200, r.text
            self._tokens[key] = r.json()["access_token"]
        return {"Authorization": f"Bearer {self._tokens[key]}"}

    def session(self) -> Session:
        return self.maker()


@pytest.fixture
def api(migrated_engine: Engine) -> Iterator[Api]:
    truncate_all(migrated_engine)
    limiter.reset()
    maker = sessionmaker(bind=migrated_engine, expire_on_commit=False)
    with maker() as db:
        ws = seed_base(db, PASSWORD)
        db.commit()
        ids = {slug: w.id for slug, w in ws.items()}

    def _get_db() -> Iterator[Session]:
        with maker() as s:
            yield s

    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_maker] = lambda: maker
    try:
        with TestClient(app) as client:
            yield Api(client=client, maker=maker, workspaces=ids)
    finally:
        app.dependency_overrides.clear()
