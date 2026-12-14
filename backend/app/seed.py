"""Idempotent demo seed and database reset.

Two workspaces, so isolation can be demonstrated:

* **Quillmoor Field Robotics** (``quillmoor``): one user per role. Gets the fictional knowledge
  pack (``sample_data/knowledge_pack``) once ingestion exists.
* **Tidewater Sandbox** (``tidewater``): its own admin. The Quillmoor admin is a reader here, to
  demonstrate switching workspaces.

Demo users share the password from DEMO_PASSWORD (env). They exist only for local or demo use.
"""

from __future__ import annotations

import logging

from alembic.config import Config
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import BACKEND_DIR, get_settings
from app.core.security import hash_password
from app.db.models import Membership, User, Workspace
from app.db.session import get_engine, get_sessionmaker
from app.services.workspaces import create_workspace

logger = logging.getLogger(__name__)

WORKSPACES = {
    "quillmoor": "Quillmoor Field Robotics (fictional)",
    "tidewater": "Tidewater Sandbox (fictional)",
}
DEMO_USERS = [
    # email, full name, platform admin, {workspace slug: role}
    ("admin@demo.local", "Demo Admin", True, {"quillmoor": "admin", "tidewater": "reader"}),
    ("editor@demo.local", "Demo Editor", False, {"quillmoor": "editor"}),
    ("reader@demo.local", "Demo Reader", False, {"quillmoor": "reader"}),
    ("admin@tidewater.local", "Tidewater Admin", False, {"tidewater": "admin"}),
]


def alembic_config(database_url: str | None = None) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    if database_url:
        cfg.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return cfg


def seed_base(db: Session, password: str) -> dict[str, Workspace]:
    """Users and workspaces. Safe to run repeatedly."""
    users: dict[str, User] = {}
    for email, name, platform_admin, _ in DEMO_USERS:
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            user = User(email=email, full_name=name, password_hash=hash_password(password))
            db.add(user)
        user.is_platform_admin = platform_admin
        users[email] = user
    db.flush()

    owner = users[DEMO_USERS[0][0]]
    workspaces: dict[str, Workspace] = {}
    for slug, name in WORKSPACES.items():
        ws = db.scalar(select(Workspace).where(Workspace.slug == slug))
        if ws is None:
            # The first demo user creates every workspace; roles are corrected below.
            ws = create_workspace(db, slug=slug, name=name, owner_id=owner.id)
            db.flush()
        workspaces[slug] = ws

    for email, _, _, roles in DEMO_USERS:
        user = users[email]
        for slug, role in roles.items():
            ws = workspaces[slug]
            m = db.scalar(
                select(Membership).where(
                    Membership.user_id == user.id, Membership.workspace_id == ws.id
                )
            )
            if m is None:
                db.add(Membership(user_id=user.id, workspace_id=ws.id, role=role))
            else:
                m.role = role
    db.flush()
    return workspaces


def _password(explicit: str | None) -> str:
    configured = get_settings().demo_password
    password = explicit or (configured.get_secret_value() if configured else None)
    if not password:
        raise SystemExit("DEMO_PASSWORD is not set (see .env.example)")
    return password


def seed_all(demo_password: str | None = None) -> None:
    with get_sessionmaker()() as db:
        seed_base(db, _password(demo_password))
        db.commit()
    logger.info("seed complete")
    print("seed complete: 2 workspaces, 4 demo users")


def reset_database() -> None:
    """Drop everything in the public schema, re-run migrations, re-seed."""
    with get_engine().begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    command.upgrade(alembic_config(), "head")
    seed_all()
