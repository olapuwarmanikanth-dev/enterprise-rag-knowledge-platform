"""Documents: upload, list, detail, replace, re-index, delete, page text, ingestion jobs.

Visibility: a document the caller's role may not read is reported as 404 on every route,
including the write routes (an editor cannot modify an ``admins_only`` document).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, update

from app.api.deps import CurrentMember, DbSession, Editor, Member, PageParams, not_found
from app.api.schemas_auth import ListOut
from app.core.config import get_settings
from app.core.ratelimit import limiter
from app.db.models import Chunk, Document, DocumentPage, DocumentVersion, IngestionJob
from app.ingest import service
from app.parsing import ParseError
from app.services import audit
from app.services.access import visible_documents

router = APIRouter(prefix="/api/v1", tags=["documents"])
AccessLevel = Literal["all_members", "editors_and_admins", "admins_only"]


class VersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    version_no: int
    original_filename: str
    file_type: str
    size_bytes: int
    sha256: str
    parser: str | None
    parser_version: str | None
    page_count: int | None
    status: str
    failure_reason: str | None
    scan_status: str
    created_at: datetime


class DocumentOut(BaseModel):
    id: int
    title: str
    access_level: str
    current_version_id: int | None
    created_at: datetime
    latest: VersionOut | None


class DocumentDetailOut(DocumentOut):
    versions: list[VersionOut]


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    version_id: int
    index_config_id: int
    kind: str
    status: str
    attempts: int
    error: str | None
    chunk_count: int | None
    created_at: datetime
    finished_at: datetime | None


class UploadOut(BaseModel):
    document: DocumentOut
    job: JobOut


class DocumentPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    access_level: AccessLevel | None = None


class PageOut(BaseModel):
    document_id: int
    document_title: str
    version_id: int
    version_no: int
    page_number: int
    page_count: int
    file_type: str
    text: str


class ReindexIn(BaseModel):
    index_config_id: int | None = None


# --------------------------------------------------------------------------- helpers


def _get_visible(db: DbSession, member: Member, document_id: int) -> Document:
    doc = db.scalar(
        visible_documents(member.workspace_id, member.role).where(Document.id == document_id)
    )
    if doc is None:
        raise not_found("Document")
    return doc


def _versions(db: DbSession, doc: Document) -> list[DocumentVersion]:
    return list(
        db.scalars(
            select(DocumentVersion)
            .where(DocumentVersion.document_id == doc.id)
            .order_by(DocumentVersion.version_no.desc())
        )
    )


def _doc_out(doc: Document, latest: DocumentVersion | None) -> DocumentOut:
    return DocumentOut(
        id=doc.id,
        title=doc.title,
        access_level=doc.access_level,
        current_version_id=doc.current_version_id,
        created_at=doc.created_at,
        latest=VersionOut.model_validate(latest) if latest else None,
    )


async def _read_upload(file: UploadFile) -> service.Upload:
    limit = get_settings().max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE,
            f"The file is larger than {get_settings().max_upload_mb} MB.",
        )
    return service.Upload(filename=file.filename or "upload", data=data)


def _upload_rate_limit(member: Member) -> None:
    if not limiter.check(f"upload:{member.user_id}", get_settings().uploads_per_hour, 3600):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Upload limit reached, try again later.",
            headers={"Retry-After": "3600"},
        )


def _validation(exc: ParseError) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc))


def _duplicate(exc: service.DuplicateFile) -> HTTPException:
    return HTTPException(
        status.HTTP_409_CONFLICT,
        {
            "message": str(exc),
            "document_id": exc.document_id,
            "version_id": exc.version_id,
        },
    )


# --------------------------------------------------------------------------- routes


@router.post("/documents", response_model=UploadOut, status_code=202)
async def upload(
    member: Editor,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    title: Annotated[str | None, Form(max_length=300)] = None,
    access_level: Annotated[AccessLevel, Form()] = "all_members",
) -> UploadOut:
    if access_level not in member.visible_levels:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You cannot create documents at this level")
    _upload_rate_limit(member)
    up = await _read_upload(file)
    try:
        doc, version, job = service.upload_document(
            db,
            workspace_id=member.workspace_id,
            user_id=member.user_id,
            upload=up,
            title=title.strip() if title and title.strip() else None,
            access_level=access_level,
        )
    except ParseError as exc:
        db.rollback()
        raise _validation(exc) from None
    except service.DuplicateFile as exc:
        db.rollback()
        raise _duplicate(exc) from None
    db.commit()
    return UploadOut(document=_doc_out(doc, version), job=JobOut.model_validate(job))


@router.get("/documents", response_model=ListOut[DocumentOut])
def list_documents(
    member: CurrentMember,
    db: DbSession,
    page: PageParams,
    q: Annotated[str | None, Query(max_length=100)] = None,
) -> ListOut[DocumentOut]:
    query = visible_documents(member.workspace_id, member.role)
    if q:
        query = query.where(Document.title.ilike(f"%{q.replace('%', '').replace('_', '')}%"))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    docs = list(
        db.scalars(
            query.order_by(Document.created_at.desc(), Document.id.desc())
            .limit(page.limit)
            .offset(page.offset)
        )
    )
    latest: dict[int, DocumentVersion] = {}
    if docs:
        for v in db.scalars(
            select(DocumentVersion)
            .where(DocumentVersion.document_id.in_([d.id for d in docs]))
            .order_by(DocumentVersion.version_no)
        ):
            latest[v.document_id] = v  # ordered ascending, so the last one wins
    return ListOut(items=[_doc_out(d, latest.get(d.id)) for d in docs], total=total)


@router.get("/documents/{document_id}", response_model=DocumentDetailOut)
def get_document(document_id: int, member: CurrentMember, db: DbSession) -> DocumentDetailOut:
    doc = _get_visible(db, member, document_id)
    versions = _versions(db, doc)
    base = _doc_out(doc, versions[0] if versions else None)
    return DocumentDetailOut(
        **base.model_dump(), versions=[VersionOut.model_validate(v) for v in versions]
    )


@router.patch("/documents/{document_id}", response_model=DocumentOut)
def update_document(
    document_id: int, body: DocumentPatch, member: Editor, db: DbSession
) -> DocumentOut:
    doc = _get_visible(db, member, document_id)
    changes: dict[str, str] = {}
    if body.title is not None:
        doc.title = changes["title"] = body.title.strip()
    if body.access_level is not None and body.access_level != doc.access_level:
        if body.access_level not in member.visible_levels:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You cannot set this access level")
        doc.access_level = changes["access_level"] = body.access_level
        # The level is denormalised on chunks for the retrieval filter: keep it in step.
        db.execute(
            update(Chunk).where(Chunk.document_id == doc.id).values(access_level=body.access_level)
        )
    audit.record(
        db,
        workspace_id=member.workspace_id,
        actor_id=member.user_id,
        action="document.update",
        entity_type="document",
        entity_id=doc.id,
        details=changes,
    )
    db.commit()
    versions = _versions(db, doc)
    return _doc_out(doc, versions[0] if versions else None)


@router.post("/documents/{document_id}/versions", response_model=UploadOut, status_code=202)
async def replace(
    document_id: int, member: Editor, db: DbSession, file: Annotated[UploadFile, File()]
) -> UploadOut:
    doc = _get_visible(db, member, document_id)
    _upload_rate_limit(member)
    up = await _read_upload(file)
    try:
        version, job = service.replace_document(db, doc=doc, user_id=member.user_id, upload=up)
    except ParseError as exc:
        db.rollback()
        raise _validation(exc) from None
    except service.DuplicateFile as exc:
        db.rollback()
        raise _duplicate(exc) from None
    db.commit()
    return UploadOut(document=_doc_out(doc, version), job=JobOut.model_validate(job))


@router.post("/documents/{document_id}/reindex", response_model=JobOut, status_code=202)
def reindex(
    document_id: int, member: Editor, db: DbSession, body: ReindexIn | None = None
) -> JobOut:
    doc = _get_visible(db, member, document_id)
    cfg_id = body.index_config_id if body else None
    if cfg_id is not None:
        from app.db.models import IndexConfig

        cfg = db.get(IndexConfig, cfg_id)
        if cfg is None or cfg.workspace_id != member.workspace_id:
            raise not_found("Index configuration")
    try:
        job = service.reindex_document(db, doc=doc, user_id=member.user_id, index_config_id=cfg_id)
    except service.NoActiveIndex as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    db.commit()
    return JobOut.model_validate(job)


@router.delete("/documents/{document_id}", status_code=204)
def delete(document_id: int, member: Editor, db: DbSession) -> None:
    doc = _get_visible(db, member, document_id)
    service.delete_document(db, doc=doc, user_id=member.user_id, reason="user request")
    db.commit()


@router.get("/documents/{document_id}/pages/{page_number}", response_model=PageOut)
def get_page(
    document_id: int,
    page_number: int,
    member: CurrentMember,
    db: DbSession,
    version_id: Annotated[int | None, Query()] = None,
) -> PageOut:
    doc = _get_visible(db, member, document_id)
    vid = version_id or doc.current_version_id
    version = db.get(DocumentVersion, vid) if vid else None
    if version is None or version.document_id != doc.id or version.status == "deleted":
        raise not_found("Document version")
    page = db.scalar(
        select(DocumentPage).where(
            DocumentPage.version_id == version.id, DocumentPage.page_number == page_number
        )
    )
    if page is None:
        raise not_found("Page")
    return PageOut(
        document_id=doc.id,
        document_title=doc.title,
        version_id=version.id,
        version_no=version.version_no,
        page_number=page.page_number,
        page_count=version.page_count or 0,
        file_type=version.file_type,
        text=page.text,
    )


@router.get("/ingestion-jobs", response_model=ListOut[JobOut])
def list_jobs(
    member: Editor,
    db: DbSession,
    page: PageParams,
    job_status: Annotated[str | None, Query(alias="status", max_length=16)] = None,
) -> ListOut[JobOut]:
    visible = visible_documents(member.workspace_id, member.role).with_only_columns(Document.id)
    query = (
        select(IngestionJob)
        .join(DocumentVersion, DocumentVersion.id == IngestionJob.version_id)
        .where(
            IngestionJob.workspace_id == member.workspace_id,
            DocumentVersion.document_id.in_(visible),
        )
    )
    if job_status:
        query = query.where(IngestionJob.status == job_status)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    jobs = db.scalars(query.order_by(IngestionJob.id.desc()).limit(page.limit).offset(page.offset))
    return ListOut(items=[JobOut.model_validate(j) for j in jobs], total=total)
