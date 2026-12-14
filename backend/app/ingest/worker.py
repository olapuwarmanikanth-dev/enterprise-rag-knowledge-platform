"""Ingestion worker: a Postgres queue (``FOR UPDATE SKIP LOCKED``) and the job processor.

A job: scan → parse (with a time limit) → store pages → chunk → embed → insert inactive chunks →
activate them in one transaction. Permanent problems (unsupported, damaged, scanned, infected)
fail the job at once with a user-facing reason; transient ones (provider or scanner down) are
retried up to ``WORKER_MAX_ATTEMPTS``.
"""

from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import timedelta

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.chunking import CHUNKER_VERSION, chunk_pages
from app.core.config import get_settings
from app.db.base import utcnow
from app.db.models import (
    Chunk,
    Document,
    DocumentPage,
    DocumentVersion,
    IndexConfig,
    IngestionJob,
    Workspace,
)
from app.embeddings import EmbeddingError, get_embedder
from app.ingest.scan import InfectedFile, ScannerUnavailable, scan
from app.parsing import PARSER_VERSION, Limits, NeedsOcr, ParsedDocument, ParseError, parse
from app.services import audit, storage

logger = logging.getLogger(__name__)
EMBED_BATCH = 64
_parse_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="parse")


class PermanentError(Exception):
    def __init__(self, message: str, status: str = "failed") -> None:
        super().__init__(message)
        self.status = status


class TransientError(Exception):
    pass


# --------------------------------------------------------------------------- queue


def claim_job(db: Session) -> IngestionJob | None:
    s = get_settings()
    now = utcnow()
    job = db.scalar(
        select(IngestionJob)
        .where(
            or_(
                IngestionJob.status == "queued",
                (IngestionJob.status == "running") & (IngestionJob.lease_until < now),
            )
        )
        .order_by(IngestionJob.created_at, IngestionJob.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        return None
    job.status = "running"
    job.attempts += 1
    job.lease_until = now + timedelta(seconds=s.worker_lease_seconds)
    job.started_at = job.started_at or now
    db.commit()
    return job


def run_once(maker: sessionmaker[Session]) -> bool:
    """Claim and process one job. Returns False when the queue is empty."""
    with maker() as db:
        job = claim_job(db)
        if job is None:
            return False
        process_job(db, job)
    return True


def drain(maker: sessionmaker[Session], limit: int = 10_000) -> int:
    n = 0
    while n < limit and run_once(maker):
        n += 1
    return n


RETENTION_INTERVAL_S = 3600.0


def _purge(maker: sessionmaker[Session]) -> None:
    """Apply conversation retention (hourly, from the worker; also ``python -m app.cli purge``)."""
    from app.services.retention import purge_conversations

    with maker() as db:
        deleted = purge_conversations(db)
        db.commit()
    if deleted:
        logger.info("retention purge", extra={"deleted": sum(deleted.values())})


def run_worker(maker: sessionmaker[Session], stop: object | None = None) -> None:
    s = get_settings()
    logger.info("ingestion worker started")
    next_purge = 0.0
    while stop is None or not getattr(stop, "is_set", lambda: False)():
        try:
            if time.monotonic() >= next_purge:
                _purge(maker)
                next_purge = time.monotonic() + RETENTION_INTERVAL_S
            if not run_once(maker):
                time.sleep(s.worker_poll_seconds)
        except Exception:
            logger.exception("worker loop error")
            time.sleep(s.worker_poll_seconds)


# --------------------------------------------------------------------------- processing


def _parse_with_timeout(file_type: str, data: bytes) -> ParsedDocument:
    s = get_settings()
    limits = Limits(
        max_pages=s.max_pages_per_document,
        max_zip_entries=s.max_docx_zip_entries,
        max_uncompressed_bytes=s.max_docx_uncompressed_mb * 1024 * 1024,
    )
    future = _parse_pool.submit(parse, file_type, data, limits)
    try:
        return future.result(timeout=s.parse_timeout_seconds)
    except FutureTimeout:
        raise PermanentError("Parsing took too long; the file was not indexed.") from None
    except NeedsOcr as exc:
        raise PermanentError(str(exc), status="needs_ocr") from exc
    except ParseError as exc:
        raise PermanentError(str(exc)) from exc


def _store_pages(db: Session, version: DocumentVersion, parsed: ParsedDocument) -> None:
    db.execute(delete(DocumentPage).where(DocumentPage.version_id == version.id))
    for page in parsed.pages:
        db.add(
            DocumentPage(
                version_id=version.id,
                page_number=page.number,
                text=page.text,
                char_count=len(page.text),
            )
        )
    version.parser = parsed.parser
    version.parser_version = PARSER_VERSION
    version.page_count = len(parsed.pages)


def _build_chunks(
    db: Session, version: DocumentVersion, doc: Document, cfg: IndexConfig, parsed: ParsedDocument
) -> int:
    s = get_settings()
    if cfg.chunker_version != CHUNKER_VERSION:
        raise PermanentError(f"Unknown chunker version {cfg.chunker_version}.")
    spans = chunk_pages(parsed.pages, cfg.chunk_size_chars, cfg.chunk_overlap_chars)
    if not spans:
        raise PermanentError("No text could be extracted from the file.")
    if len(spans) > s.max_chunks_per_document:
        raise PermanentError(
            f"The document produced {len(spans)} chunks; the limit is {s.max_chunks_per_document}."
        )
    try:
        embedder = get_embedder(cfg.embedding_provider, cfg.embedding_model)
        vectors: list[list[float]] = []
        for i in range(0, len(spans), EMBED_BATCH):
            batch = spans[i : i + EMBED_BATCH]
            vectors.extend(embedder.embed([c.text for c in batch], "document"))
    except EmbeddingError as exc:
        raise TransientError(str(exc)) from exc
    # Replace any earlier (inactive or active) chunk set of this version + configuration.
    db.execute(delete(Chunk).where(Chunk.version_id == version.id, Chunk.index_config_id == cfg.id))
    db.add_all(
        Chunk(
            workspace_id=version.workspace_id,
            document_id=doc.id,
            version_id=version.id,
            index_config_id=cfg.id,
            ordinal=span.ordinal,
            page_number=span.page_number,
            section=(span.section or None) and span.section[:300],
            char_start=span.char_start,
            char_end=span.char_end,
            text=span.text,
            token_estimate=span.token_estimate,
            access_level=doc.access_level,
            active=False,
            embedding=vec,
        )
        for span, vec in zip(spans, vectors, strict=True)
    )
    return len(spans)


def _activate(db: Session, version: DocumentVersion, doc: Document, cfg: IndexConfig) -> None:
    """Make this version's chunks searchable for ``cfg`` unless a newer version already is."""
    newer_ready = db.scalar(
        select(DocumentVersion.id).where(
            DocumentVersion.document_id == doc.id,
            DocumentVersion.version_no > version.version_no,
            DocumentVersion.status == "ready",
        )
    )
    ws = db.get(Workspace, version.workspace_id)
    live = ws is not None and ws.active_index_config_id == cfg.id
    if newer_ready is not None:
        if live:
            version.status = "superseded"
        return
    # Older versions stop being searchable; their chunks stay for old citations.
    db.execute(
        update(Chunk)
        .where(Chunk.document_id == doc.id, Chunk.version_id != version.id)
        .values(active=False)
    )
    db.execute(
        update(Chunk)
        .where(Chunk.version_id == version.id, Chunk.index_config_id == cfg.id)
        .values(active=True)
    )
    if live:
        version.status = "ready"
        doc.current_version_id = version.id
        db.execute(
            update(DocumentVersion)
            .where(
                DocumentVersion.document_id == doc.id,
                DocumentVersion.id != version.id,
                DocumentVersion.status == "ready",
            )
            .values(status="superseded")
        )


def _finish(db: Session, job: IngestionJob, status: str, error: str | None = None) -> None:
    job.status = status
    job.error = error
    job.lease_until = None
    job.finished_at = utcnow()
    db.commit()


def process_job(db: Session, job: IngestionJob) -> None:
    s = get_settings()
    version = db.get(DocumentVersion, job.version_id)
    cfg = db.get(IndexConfig, job.index_config_id)
    if version is None or cfg is None or version.status == "deleted":
        _finish(db, job, "failed", "document or index configuration no longer exists")
        return
    doc = version.document
    ws = db.get(Workspace, version.workspace_id)
    is_live_index = ws is not None and ws.active_index_config_id == cfg.id
    if is_live_index and version.status in ("queued", "failed"):
        version.status = "processing"
        db.commit()
    try:
        data = storage.get(version.storage_key)
        try:
            version.scan_status = scan(data)
        except InfectedFile as exc:
            raise PermanentError(f"The malware scanner flagged the file ({exc}).") from exc
        except ScannerUnavailable as exc:
            raise TransientError(str(exc)) from exc
        parsed = _parse_with_timeout(version.file_type, data)
        _store_pages(db, version, parsed)
        count = _build_chunks(db, version, doc, cfg, parsed)
        _activate(db, version, doc, cfg)
        version.failure_reason = None
        job.chunk_count = count
        audit.record(
            db,
            workspace_id=version.workspace_id,
            actor_id=None,
            action="document.indexed",
            entity_type="document",
            entity_id=doc.id,
            details={"version_id": version.id, "index_config_id": cfg.id, "chunks": count},
        )
        _finish(db, job, "succeeded")
        logger.info("ingestion job done", extra={"job_id": job.id, "chunks": count})
    except PermanentError as exc:
        db.rollback()
        if is_live_index:
            version.status = exc.status
            version.failure_reason = str(exc)
        _finish(db, job, "failed", str(exc))
        logger.info("ingestion job failed", extra={"job_id": job.id, "status": exc.status})
    except TransientError as exc:
        db.rollback()
        if job.attempts >= s.worker_max_attempts:
            if is_live_index:
                version.status = "failed"
                version.failure_reason = f"Indexing failed after {job.attempts} attempts."
            _finish(db, job, "failed", str(exc))
        else:
            job.status = "queued"
            job.error = str(exc)
            job.lease_until = None
            db.commit()
        logger.warning("ingestion job transient error", extra={"job_id": job.id})
