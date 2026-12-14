"""Hybrid retrieval: vector search + Postgres full-text search, fused with reciprocal rank fusion.

The workspace, the index configuration, the ``active`` flag and the caller's allowed access
levels are part of the ``WHERE`` clause of *both* queries (docs/security.md T1/T2). Nothing is
filtered after the database returns rows, so a passage the caller may not read never leaves
Postgres.

Scores kept for each passage:

* ``vector_score``: cosine similarity (1 - cosine distance) of the query and chunk embeddings.
* ``keyword_score``: ``ts_rank_cd`` of the chunk for an OR-query over the question's words.
* ``fused_score``: RRF, ``sum(1 / (RRF_K + rank))`` over the lists the chunk appears in.
* ``rerank_score``: only when a reranker ran.

The evidence gate (``best_vector_score``) uses the cosine score, because RRF scores depend only
on ranks and say nothing about whether *anything* relevant was found.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy import Float, bindparam, cast, func, literal, select, text
from sqlalchemy.orm import Session

from app.db.models import Chunk, Document
from app.embeddings import Embedder

RRF_K = 60
CANDIDATES_PER_LIST = 4  # candidates fetched per list = top_k * this (at least 20)
_LEXEME = re.compile(r"[a-z0-9]+")


@dataclass
class Passage:
    chunk_id: int
    document_id: int
    version_id: int
    document_title: str
    page_number: int
    section: str | None
    char_start: int
    char_end: int
    text: str
    access_level: str
    vector_score: float | None = None
    keyword_score: float | None = None
    vector_rank: int | None = None
    keyword_rank: int | None = None
    fused_score: float = 0.0
    rerank_score: float | None = None
    flags: list[str] = field(default_factory=list)
    marker: str = ""  # "P1", "P2", ... in final order

    @property
    def location(self) -> str:
        where = f"page {self.page_number}"
        return f"{where}, {self.section}" if self.section else where


@dataclass
class RetrievalResult:
    passages: list[Passage]
    candidates: int  # distinct chunks seen before the top-k cut

    @property
    def best_vector_score(self) -> float:
        scores = [p.vector_score for p in self.passages if p.vector_score is not None]
        return max(scores, default=0.0)


def keyword_query(question: str) -> str:
    """A ``to_tsquery`` OR-expression built only from ``[a-z0-9]`` runs of the question.

    Building it ourselves (rather than ``websearch_to_tsquery``) gives OR semantics, so a
    question does not need every word to appear in one chunk, and leaves no operator syntax
    from user input in the query. Postgres still applies the English stop list and stemming.
    """
    words = list(dict.fromkeys(_LEXEME.findall(question.lower())))[:32]
    return " | ".join(words)


def _base_filter(workspace_id: int, index_config_id: int, levels: tuple[str, ...]):  # type: ignore[no-untyped-def]
    return (
        Chunk.workspace_id == workspace_id,
        Chunk.index_config_id == index_config_id,
        Chunk.active.is_(True),
        Chunk.access_level.in_(levels),
        Document.deleted_at.is_(None),
    )


def search(
    db: Session,
    *,
    workspace_id: int,
    index_config_id: int,
    levels: tuple[str, ...],
    question: str,
    top_k: int,
    embedder: Embedder,
) -> RetrievalResult:
    if not levels:  # unknown role: fail closed without touching the index
        return RetrievalResult(passages=[], candidates=0)
    n = max(20, top_k * CANDIDATES_PER_LIST)
    where = _base_filter(workspace_id, index_config_id, levels)
    columns = (
        Chunk.id,
        Chunk.document_id,
        Chunk.version_id,
        Document.title,
        Chunk.page_number,
        Chunk.section,
        Chunk.char_start,
        Chunk.char_end,
        Chunk.text,
        Chunk.access_level,
    )

    # pgvector >= 0.8: keep scanning the HNSW graph until enough rows pass the filter,
    # instead of returning fewer than LIMIT rows when the filter is selective.
    db.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
    db.execute(text("SET LOCAL hnsw.ef_search = 100"))
    query_vec = embedder.embed([question], "query")[0]
    distance = Chunk.embedding.cosine_distance(query_vec)
    vector_rows = db.execute(
        select(*columns, (literal(1.0) - distance).label("score"))
        .join(Document, Document.id == Chunk.document_id)
        .where(*where)
        .order_by(distance, Chunk.id)
        .limit(n)
    ).all()

    keyword_rows: list = []  # type: ignore[type-arg]
    expr = keyword_query(question)
    if expr:
        tsq = func.to_tsquery("english", bindparam("tsq", expr))
        rank = cast(func.ts_rank_cd(Chunk.tsv, tsq), Float)
        keyword_rows = list(
            db.execute(
                select(*columns, rank.label("score"))
                .join(Document, Document.id == Chunk.document_id)
                .where(*where, Chunk.tsv.op("@@")(tsq))
                .order_by(rank.desc(), Chunk.id)
                .limit(n)
            ).all()
        )

    by_id: dict[int, Passage] = {}

    def _passage(row) -> Passage:  # type: ignore[no-untyped-def]
        p = by_id.get(row.id)
        if p is None:
            p = Passage(
                chunk_id=row.id,
                document_id=row.document_id,
                version_id=row.version_id,
                document_title=row.title,
                page_number=row.page_number,
                section=row.section,
                char_start=row.char_start,
                char_end=row.char_end,
                text=row.text,
                access_level=row.access_level,
            )
            by_id[row.id] = p
        return p

    for rank_no, row in enumerate(vector_rows, start=1):
        p = _passage(row)
        p.vector_score = float(row.score)
        p.vector_rank = rank_no
        p.fused_score += 1.0 / (RRF_K + rank_no)
    for rank_no, row in enumerate(keyword_rows, start=1):
        p = _passage(row)
        p.keyword_score = float(row.score)
        p.keyword_rank = rank_no
        p.fused_score += 1.0 / (RRF_K + rank_no)

    # Chunks found only by keyword still get a cosine score, so the evidence gate and the
    # stored retrieval results are complete.
    missing = [p for p in by_id.values() if p.vector_score is None]
    if missing:
        rows = db.execute(
            select(Chunk.id, (literal(1.0) - distance).label("score")).where(
                Chunk.id.in_([p.chunk_id for p in missing])
            )
        ).all()
        for row in rows:
            by_id[row.id].vector_score = float(row.score)

    ranked = sorted(by_id.values(), key=lambda p: (-p.fused_score, p.chunk_id))
    return RetrievalResult(passages=ranked, candidates=len(ranked))
