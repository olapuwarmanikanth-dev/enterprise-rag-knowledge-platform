"""Document lifecycle: upload, replace, re-index, delete (docs/architecture.md, "Ingestion").

The API calls these functions; the worker (``app/ingest/worker.py``) does the parsing and
indexing. Every function takes the caller's ``workspace_id`` and never loads rows of another
workspace.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.db.models import (
    Chunk,
    Document,
    DocumentPage,
    DocumentVersion,
    IngestionJob,
    Workspace,
)
from app.parsing import MIME_TYPES, detect_type
from app.services import audit, storage


class DuplicateFile(Exception):
    def __init__(self, document_id: int, version_id: int) -> None:
        super().__init__("This file is already in the workspace.")
        self.document_id = document_id
        self.version_id = version_id


class NoActiveIndex(Exception):
    """The workspace has no active index configuration."""


@dataclass(frozen=True)
class Upload:
    filename: str
    data: bytes


def _safe_filename(name: str) -> str:
    """Keep only the last path component and printable characters (metadata only)."""
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = "".join(ch for ch in base if ch.isprintable()).strip()
    return cleaned[:255] or "upload"


def _check_duplicate(db: Session, workspace_id: int, sha256: str) -> None:
    existing = db.scalar(
        select(DocumentVersion).where(
            DocumentVersion.workspace_id == workspace_id,
            DocumentVersion.sha256 == sha256,
            DocumentVersion.status != "deleted",
        )
    )
    if existing is not None:
        raise DuplicateFile(existing.document_id, existing.id)


def _active_index(db: Session, workspace_id: int) -> int:
    ws = db.get(Workspace, workspace_id)
    if ws is None or ws.active_index_config_id is None:
        raise NoActiveIndex("The workspace has no active index configuration.")
    return ws.active_index_config_id


def _new_version(
    db: Session, doc: Document, upload: Upload, file_type: str, user_id: int | None
) -> DocumentVersion:
    sha = storage.sha256_hex(upload.data)
    _check_duplicate(db, doc.workspace_id, sha)
    key = storage.put(upload.data)
    last = db.scalar(
        select(func.max(DocumentVersion.version_no)).where(DocumentVersion.document_id == doc.id)
    )
    version = DocumentVersion(
        document_id=doc.id,
        workspace_id=doc.workspace_id,
        version_no=(last or 0) + 1,
        original_filename=_safe_filename(upload.filename),
        file_type=file_type,
        mime_type=MIME_TYPES[file_type],
        size_bytes=len(upload.data),
        sha256=sha,
        storage_key=key,
        status="queued",
        scan_status="pending",
        uploaded_by=user_id,
    )
    db.add(version)
    db.flush()
    return version


def enqueue(db: Session, version: DocumentVersion, index_config_id: int, kind: str) -> IngestionJob:
    job = IngestionJob(
        workspace_id=version.workspace_id,
        version_id=version.id,
        index_config_id=index_config_id,
        kind=kind,
        status="queued",
    )
    db.add(job)
    db.flush()
    return job


def upload_document(
    db: Session,
    *,
    workspace_id: int,
    user_id: int,
    upload: Upload,
    title: str | None,
    access_level: str,
) -> tuple[Document, DocumentVersion, IngestionJob]:
    """Validate, store and queue a new document. Raises ParseError or DuplicateFile."""
    file_type = detect_type(upload.filename, upload.data)
    index_id = _active_index(db, workspace_id)
    doc = Document(
        workspace_id=workspace_id,
        title=(title or _safe_filename(upload.filename).rsplit(".", 1)[0])[:300],
        access_level=access_level,
        created_by=user_id,
    )
    db.add(doc)
    db.flush()
    version = _new_version(db, doc, upload, file_type, user_id)
    job = enqueue(db, version, index_id, "ingest")
    audit.record(
        db,
        workspace_id=workspace_id,
        actor_id=user_id,
        action="document.upload",
        entity_type="document",
        entity_id=doc.id,
        details={"version_id": version.id, "sha256": version.sha256, "type": file_type},
    )
    return doc, version, job


def replace_document(
    db: Session, *, doc: Document, user_id: int, upload: Upload
) -> tuple[DocumentVersion, IngestionJob]:
    file_type = detect_type(upload.filename, upload.data)
    index_id = _active_index(db, doc.workspace_id)
    version = _new_version(db, doc, upload, file_type, user_id)
    job = enqueue(db, version, index_id, "ingest")
    audit.record(
        db,
        workspace_id=doc.workspace_id,
        actor_id=user_id,
        action="document.replace",
        entity_type="document",
        entity_id=doc.id,
        details={"version_id": version.id, "sha256": version.sha256},
    )
    return version, job


def latest_version(db: Session, doc: Document) -> DocumentVersion | None:
    return db.scalar(
        select(DocumentVersion)
        .where(DocumentVersion.document_id == doc.id, DocumentVersion.status != "deleted")
        .order_by(DocumentVersion.version_no.desc())
        .limit(1)
    )


def reindex_document(
    db: Session, *, doc: Document, user_id: int, index_config_id: int | None = None
) -> IngestionJob:
    """Re-parse and re-index the current version (or the newest one if none is ready yet)."""
    version = (
        db.get(DocumentVersion, doc.current_version_id)
        if doc.current_version_id
        else latest_version(db, doc)
    )
    if version is None:
        raise NoActiveIndex("The document has no version to index.")
    index_id = index_config_id or _active_index(db, doc.workspace_id)
    job = enqueue(db, version, index_id, "reindex")
    audit.record(
        db,
        workspace_id=doc.workspace_id,
        actor_id=user_id,
        action="document.reindex",
        entity_type="document",
        entity_id=doc.id,
        details={"version_id": version.id, "index_config_id": index_id},
    )
    return job


def delete_document(db: Session, *, doc: Document, user_id: int | None, reason: str) -> None:
    """Remove pages, chunks and stored files; keep metadata rows for audit and citations."""
    versions = list(
        db.scalars(select(DocumentVersion).where(DocumentVersion.document_id == doc.id))
    )
    version_ids = [v.id for v in versions]
    db.execute(delete(Chunk).where(Chunk.document_id == doc.id))
    if version_ids:
        db.execute(delete(DocumentPage).where(DocumentPage.version_id.in_(version_ids)))
        db.execute(
            update(IngestionJob)
            .where(IngestionJob.version_id.in_(version_ids), IngestionJob.status == "queued")
            .values(status="failed", error="document deleted", finished_at=utcnow())
        )
    for v in versions:
        v.status = "deleted"
    doc.deleted_at = utcnow()
    doc.current_version_id = None
    db.flush()
    # A file is shared by content hash; remove it only when no live version still uses it.
    for v in versions:
        still_used = db.scalar(
            select(func.count())
            .select_from(DocumentVersion)
            .where(
                DocumentVersion.storage_key == v.storage_key, DocumentVersion.status != "deleted"
            )
        )
        if not still_used:
            storage.delete(v.storage_key)
    audit.record(
        db,
        workspace_id=doc.workspace_id,
        actor_id=user_id,
        action="document.delete",
        entity_type="document",
        entity_id=doc.id,
        details={"versions": version_ids, "reason": reason},
    )
