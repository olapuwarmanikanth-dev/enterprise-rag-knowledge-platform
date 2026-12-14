"""Index configurations, evaluation sets, runs and human review (admin only)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import Admin, DbSession, PageParams, not_found
from app.api.schemas_auth import ListOut
from app.core.config import get_settings
from app.db.models import (
    Chunk,
    Document,
    EvaluationCase,
    EvaluationResult,
    EvaluationRun,
    EvaluationSet,
    IndexConfig,
)
from app.db.session import get_maker
from app.evaluation import (
    RunConfig,
    create_run,
    ensure_index_config,
    execute_run,
    recompute_metrics,
)
from app.ingest import service as ingest_service
from app.services import audit

router = APIRouter(prefix="/api/v1", tags=["evaluation"])
Maker = Annotated[sessionmaker[Session], Depends(get_maker)]


# --- index configurations ---------------------------------------------------------------------


class IndexConfigOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    chunk_size_chars: int
    chunk_overlap_chars: int
    chunker_version: str
    embedding_provider: str
    embedding_model: str
    embedding_dim: int
    created_at: datetime
    active: bool = False
    indexed_documents: int = 0


class IndexConfigIn(BaseModel):
    chunk_size_chars: int = Field(ge=200, le=4000)
    chunk_overlap_chars: int = Field(ge=0, le=1000)


class IndexConfigCreated(BaseModel):
    config: IndexConfigOut
    created: bool
    jobs_queued: int


def _indexed_counts(db: Session, workspace_id: int) -> dict[int, int]:
    rows = db.execute(
        select(Chunk.index_config_id, func.count(func.distinct(Chunk.document_id)))
        .where(Chunk.workspace_id == workspace_id, Chunk.active.is_(True))
        .group_by(Chunk.index_config_id)
    ).all()
    return {int(cfg): int(n) for cfg, n in rows}


def _config_out(cfg: IndexConfig, active_id: int | None, counts: dict[int, int]) -> IndexConfigOut:
    out = IndexConfigOut.model_validate(cfg)
    out.active = cfg.id == active_id
    out.indexed_documents = counts.get(cfg.id, 0)
    return out


@router.get("/index-configs", response_model=ListOut[IndexConfigOut])
def list_index_configs(db: DbSession, member: Admin) -> ListOut[IndexConfigOut]:
    rows = db.scalars(
        select(IndexConfig)
        .where(IndexConfig.workspace_id == member.workspace_id)
        .order_by(IndexConfig.id)
    ).all()
    counts = _indexed_counts(db, member.workspace_id)
    items = [_config_out(c, member.workspace.active_index_config_id, counts) for c in rows]
    return ListOut(items=items, total=len(items))


@router.post(
    "/index-configs", response_model=IndexConfigCreated, status_code=status.HTTP_202_ACCEPTED
)
def create_index_config(body: IndexConfigIn, db: DbSession, member: Admin) -> IndexConfigCreated:
    """Create (or reuse) a configuration and queue indexing of every live document with it.
    It does not become the live configuration until set on the workspace."""
    if body.chunk_overlap_chars >= body.chunk_size_chars:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Overlap must be smaller than the chunk size."
        )
    cfg, created = ensure_index_config(
        db, member.workspace, chunk_size=body.chunk_size_chars, overlap=body.chunk_overlap_chars
    )
    counts = _indexed_counts(db, member.workspace_id)
    queued = 0
    docs = db.scalars(
        select(Document).where(
            Document.workspace_id == member.workspace_id,
            Document.deleted_at.is_(None),
            Document.current_version_id.is_not(None),
        )
    ).all()
    for doc in docs:
        has = db.scalar(
            select(func.count())
            .select_from(Chunk)
            .where(
                Chunk.version_id == doc.current_version_id,
                Chunk.index_config_id == cfg.id,
                Chunk.active.is_(True),
            )
        )
        if not has:
            ingest_service.reindex_document(
                db, doc=doc, user_id=member.user_id, index_config_id=cfg.id
            )
            queued += 1
    audit.record(
        db,
        workspace_id=member.workspace_id,
        actor_id=member.user_id,
        action="index_config.create" if created else "index_config.build",
        entity_type="index_config",
        entity_id=str(cfg.id),
        details={"jobs_queued": queued},
    )
    db.commit()
    return IndexConfigCreated(
        config=_config_out(cfg, member.workspace.active_index_config_id, counts),
        created=created,
        jobs_queued=queued,
    )


# --- sets -------------------------------------------------------------------------------------


class EvaluationSetOut(BaseModel):
    id: int
    name: str
    version: str
    source_sha256: str
    cases: int
    categories: dict[str, int]
    created_at: datetime


class CaseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    case_key: str
    category: str
    question: str
    answerable: bool
    expected_evidence: list[dict[str, Any]]
    answer_points: list[str]
    must_not_contain: list[str]


@router.get("/evaluation-sets", response_model=ListOut[EvaluationSetOut])
def list_sets(db: DbSession, member: Admin) -> ListOut[EvaluationSetOut]:
    sets = db.scalars(
        select(EvaluationSet)
        .where(EvaluationSet.workspace_id == member.workspace_id)
        .order_by(EvaluationSet.id)
    ).all()
    items = []
    for es in sets:
        cats = {
            str(cat): int(n)
            for cat, n in db.execute(
                select(EvaluationCase.category, func.count())
                .where(EvaluationCase.set_id == es.id)
                .group_by(EvaluationCase.category)
            )
        }
        items.append(
            EvaluationSetOut(
                id=es.id,
                name=es.name,
                version=es.version,
                source_sha256=es.source_sha256,
                cases=sum(cats.values()),
                categories=cats,
                created_at=es.created_at,
            )
        )
    return ListOut(items=items, total=len(items))


def _own_set(db: Session, workspace_id: int, set_id: int) -> EvaluationSet:
    es = db.get(EvaluationSet, set_id)
    if es is None or es.workspace_id != workspace_id:
        raise not_found("Evaluation set")
    return es


@router.get("/evaluation-sets/{set_id}/cases", response_model=ListOut[CaseOut])
def list_cases(set_id: int, db: DbSession, member: Admin) -> ListOut[CaseOut]:
    es = _own_set(db, member.workspace_id, set_id)
    rows = db.scalars(
        select(EvaluationCase).where(EvaluationCase.set_id == es.id).order_by(EvaluationCase.id)
    ).all()
    return ListOut(items=[CaseOut.model_validate(r) for r in rows], total=len(rows))


# --- runs -------------------------------------------------------------------------------------


class RunIn(BaseModel):
    set_id: int
    index_config_id: int | None = None
    top_k: int = Field(default=5, ge=1, le=20)
    rerank_provider: Literal["none", "voyage"] = "none"
    answer_provider: Literal["extractive", "anthropic"] = "extractive"
    min_retrieval_score: float | None = Field(default=None, ge=0.0, le=1.0)


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    set_id: int
    index_config_id: int
    top_k: int
    rerank_provider: str
    answer_provider: str
    answer_model: str
    min_retrieval_score: float
    git_sha: str | None
    status: str
    error: str | None
    metrics: dict[str, Any] | None
    created_by: int | None
    started_at: datetime
    finished_at: datetime | None


class ResultOut(BaseModel):
    id: int
    case_id: int
    case_key: str
    category: str
    question: str
    answerable: bool
    answer_status: str
    answer_reason: str | None
    answer_text: str
    citations: list[dict[str, Any]]
    retrieved: list[dict[str, Any]]
    recall_at_k: float | None
    precision_at_k: float | None
    reciprocal_rank: float | None
    citations_valid: int
    citations_total: int
    answer_point_hits: int
    answer_points_total: int
    forbidden_hits: list[str]
    latency_ms: int
    input_tokens: int
    output_tokens: int
    human_faithfulness: str | None
    reviewed_by: int | None


class RunDetailOut(RunOut):
    results: list[ResultOut]


@router.post("/evaluations/run", response_model=RunOut, status_code=status.HTTP_202_ACCEPTED)
def start_run(
    body: RunIn, db: DbSession, member: Admin, maker: Maker, tasks: BackgroundTasks
) -> RunOut:
    es = _own_set(db, member.workspace_id, body.set_id)
    cfg_id = body.index_config_id or member.workspace.active_index_config_id
    cfg = db.get(IndexConfig, cfg_id) if cfg_id else None
    if cfg is None or cfg.workspace_id != member.workspace_id:
        raise not_found("Index configuration")
    if not _indexed_counts(db, member.workspace_id).get(cfg.id):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This index configuration has no indexed documents yet; wait for its jobs to finish.",
        )
    s = get_settings()
    run = create_run(
        db,
        member.workspace,
        member.user_id,
        RunConfig(
            set_id=es.id,
            index_config_id=cfg.id,
            top_k=body.top_k,
            rerank_provider=body.rerank_provider,
            answer_provider=body.answer_provider,
            min_retrieval_score=(
                body.min_retrieval_score
                if body.min_retrieval_score is not None
                else s.min_retrieval_score
            ),
        ),
    )
    audit.record(
        db,
        workspace_id=member.workspace_id,
        actor_id=member.user_id,
        action="evaluation.run",
        entity_type="evaluation_run",
        entity_id=str(run.id),
        details=body.model_dump(),
    )
    db.commit()
    tasks.add_task(execute_run, maker, run.id)
    return RunOut.model_validate(run)


@router.get("/evaluations/runs", response_model=ListOut[RunOut])
def list_runs(db: DbSession, member: Admin, page: PageParams) -> ListOut[RunOut]:
    where = EvaluationRun.workspace_id == member.workspace_id
    total = db.scalar(select(func.count()).select_from(EvaluationRun).where(where)) or 0
    rows = db.scalars(
        select(EvaluationRun)
        .where(where)
        .order_by(EvaluationRun.id.desc())
        .limit(page.limit)
        .offset(page.offset)
    ).all()
    return ListOut(items=[RunOut.model_validate(r) for r in rows], total=total)


def _own_run(db: Session, workspace_id: int, run_id: int) -> EvaluationRun:
    run = db.get(EvaluationRun, run_id)
    if run is None or run.workspace_id != workspace_id:
        raise not_found("Evaluation run")
    return run


@router.get("/evaluations/runs/{run_id}", response_model=RunDetailOut)
def get_run(run_id: int, db: DbSession, member: Admin) -> RunDetailOut:
    run = _own_run(db, member.workspace_id, run_id)
    rows = db.execute(
        select(EvaluationResult, EvaluationCase)
        .join(EvaluationCase, EvaluationCase.id == EvaluationResult.case_id)
        .where(EvaluationResult.run_id == run.id)
        .order_by(EvaluationCase.id)
    ).all()
    results = [
        ResultOut(
            id=r.id,
            case_id=c.id,
            case_key=c.case_key,
            category=c.category,
            question=c.question,
            answerable=c.answerable,
            answer_status=r.answer_status,
            answer_reason=r.answer_reason,
            answer_text=r.answer_text,
            citations=r.citations,
            retrieved=r.retrieved,
            recall_at_k=r.recall_at_k,
            precision_at_k=r.precision_at_k,
            reciprocal_rank=r.reciprocal_rank,
            citations_valid=r.citations_valid,
            citations_total=r.citations_total,
            answer_point_hits=r.answer_point_hits,
            answer_points_total=r.answer_points_total,
            forbidden_hits=r.forbidden_hits,
            latency_ms=r.latency_ms,
            input_tokens=r.input_tokens,
            output_tokens=r.output_tokens,
            human_faithfulness=r.human_faithfulness,
            reviewed_by=r.reviewed_by,
        )
        for r, c in rows
    ]
    base = RunOut.model_validate(run).model_dump()
    return RunDetailOut(**base, results=results)


class ReviewIn(BaseModel):
    human_faithfulness: Literal["supported", "partial", "unsupported"] | None


@router.patch("/evaluations/results/{result_id}", response_model=RunOut)
def review_result(result_id: int, body: ReviewIn, db: DbSession, member: Admin) -> RunOut:
    result = db.get(EvaluationResult, result_id)
    run = db.get(EvaluationRun, result.run_id) if result else None
    if result is None or run is None or run.workspace_id != member.workspace_id:
        raise not_found("Evaluation result")
    result.human_faithfulness = body.human_faithfulness
    result.reviewed_by = member.user_id if body.human_faithfulness else None
    db.flush()
    recompute_metrics(db, run)
    audit.record(
        db,
        workspace_id=member.workspace_id,
        actor_id=member.user_id,
        action="evaluation.review",
        entity_type="evaluation_result",
        entity_id=str(result.id),
        details={"human_faithfulness": body.human_faithfulness},
    )
    db.commit()
    return RunOut.model_validate(run)
