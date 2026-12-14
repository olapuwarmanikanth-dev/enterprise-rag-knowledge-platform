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
from app.db.models import Document, Membership, User, Workspace
from app.db.session import get_engine, get_sessionmaker
from app.ingest import service as ingest
from app.ingest.worker import drain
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


PACK_DIR = BACKEND_DIR.parent / "sample_data" / "knowledge_pack"
# file, title, access level (one admins_only file shows role filtering)
PACK_FILES = [
    ("employee-handbook.md", "Employee Handbook", "all_members"),
    ("it-security-policy.pdf", "IT Security Policy", "all_members"),
    ("travel-and-expenses.docx", "Travel and Expenses Policy", "all_members"),
    ("product-faq.txt", "Product FAQ", "all_members"),
    ("spare-parts-pricelist.csv", "Spare Parts Price List", "editors_and_admins"),
    ("vendor-onboarding-notes.md", "Vendor Onboarding Notes", "all_members"),
    ("scanned-memo.pdf", "Warehouse Memo (scanned)", "all_members"),
]
TIDEWATER_NOTE = (
    b"# Tidewater sandbox note\n\nFictional. The Tidewater office closes at 16:00 on Fridays. "
    b"This text must never appear in answers for the Quillmoor workspace.\n"
)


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


def seed_documents(db: Session, workspaces: dict[str, Workspace]) -> int:
    """Queue the knowledge pack (and one Tidewater note) once; returns jobs queued."""
    admin = db.scalar(select(User).where(User.email == DEMO_USERS[0][0]))
    tide_admin = db.scalar(select(User).where(User.email == "admin@tidewater.local"))
    assert admin is not None and tide_admin is not None
    queued = 0
    plan = [
        (workspaces["quillmoor"], admin.id, name, (PACK_DIR / name).read_bytes(), title, level)
        for name, title, level in PACK_FILES
    ]
    plan.append(
        (
            workspaces["tidewater"],
            tide_admin.id,
            "tidewater-note.md",
            TIDEWATER_NOTE,
            "Tidewater Note",
            "all_members",
        )
    )
    for ws, user_id, name, data, title, level in plan:
        exists = db.scalar(
            select(Document.id).where(
                Document.workspace_id == ws.id,
                Document.title == title,
                Document.deleted_at.is_(None),
            )
        )
        if exists is not None:
            continue
        ingest.upload_document(
            db,
            workspace_id=ws.id,
            user_id=user_id,
            upload=ingest.Upload(filename=name, data=data),
            title=title,
            access_level=level,
        )
        queued += 1
    return queued


def _password(explicit: str | None) -> str:
    configured = get_settings().demo_password
    password = explicit or (configured.get_secret_value() if configured else None)
    if not password:
        raise SystemExit("DEMO_PASSWORD is not set (see .env.example)")
    return password


def seed_all(demo_password: str | None = None) -> None:
    maker = get_sessionmaker()
    with maker() as db:
        workspaces = seed_base(db, _password(demo_password))
        queued = seed_documents(db, workspaces)
        from app.evaluation import SETS_DIR, load_set

        load_set(db, workspaces["quillmoor"].id, SETS_DIR / "quillmoor-v1.json")
        db.commit()
    processed = drain(maker)  # index now, so the demo works without a running worker
    logger.info("seed complete")
    print(
        f"seed complete: 2 workspaces, 4 demo users, {queued} document(s) queued, "
        f"{processed} ingestion job(s) processed"
    )


def reset_database() -> None:
    """Drop everything in the public schema, re-run migrations, re-seed."""
    with get_engine().begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    command.upgrade(alembic_config(), "head")
    seed_all()
