"""The question-answering pipeline (docs/architecture.md, "Query path").

``ask`` runs: budget check → hybrid retrieval with the caller's access filter → optional rerank
→ evidence gate → answerer → grounding validator → store messages, citations and retrieval
results → response. Every outcome, including abstentions and errors, is stored so the history
and the evaluation runner see exactly what the user saw.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.answering import Answerer, AnswerError, Draft
from app.answering.anthropic_answerer import get_answerer
from app.answering.grounding import Validation, validate
from app.answering.injection import looks_like_injection
from app.core.config import get_settings
from app.db.models import (
    Citation,
    Conversation,
    IndexConfig,
    Message,
    RetrievalResult,
    UsageRecord,
    Workspace,
)
from app.embeddings import EmbeddingError, get_embedder
from app.rerank import Reranker, get_reranker
from app.retrieval import Passage, search

log = logging.getLogger("app.chat")


@dataclass
class AskOptions:
    top_k: int | None = None
    index_config_id: int | None = None  # evaluation runs may pin a configuration
    rerank_provider: str | None = None
    answer_provider: str | None = None
    min_retrieval_score: float | None = None


@dataclass
class AskResult:
    status: str
    reason: str | None
    answer: str
    claims: list[dict[str, Any]]
    citations: list[dict[str, Any]]
    passages: list[dict[str, Any]]
    run: dict[str, Any]
    conversation_id: int | None  # None for evaluation runs, which store nothing in history
    message_id: int | None
    dropped_claims: list[dict[str, str]] = field(default_factory=list)


def tokens_used_today(db: Session, workspace_id: int) -> int:
    since = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    used = db.scalar(
        select(
            func.coalesce(func.sum(UsageRecord.input_tokens + UsageRecord.output_tokens), 0)
        ).where(UsageRecord.workspace_id == workspace_id, UsageRecord.created_at >= since)
    )
    return int(used or 0)


def daily_budget(workspace: Workspace) -> int:
    if workspace.daily_token_budget is not None:
        return workspace.daily_token_budget
    return get_settings().daily_token_budget


def _cost(input_tokens: int, output_tokens: int) -> float | None:
    s = get_settings()
    if s.llm_input_usd_per_mtok is None or s.llm_output_usd_per_mtok is None:
        return None
    return round(
        input_tokens / 1e6 * s.llm_input_usd_per_mtok
        + output_tokens / 1e6 * s.llm_output_usd_per_mtok,
        6,
    )


def _passage_out(p: Passage) -> dict[str, Any]:
    return {
        "id": p.marker,
        "chunk_id": p.chunk_id,
        "document_id": p.document_id,
        "version_id": p.version_id,
        "document_title": p.document_title,
        "page_number": p.page_number,
        "section": p.section,
        "char_start": p.char_start,
        "char_end": p.char_end,
        "text": p.text,
        "vector_score": p.vector_score,
        "keyword_score": p.keyword_score,
        "fused_score": p.fused_score,
        "rerank_score": p.rerank_score,
        "flags": p.flags,
    }


def get_or_create_conversation(
    db: Session, *, workspace_id: int, user_id: int, conversation_id: int | None, question: str
) -> Conversation | None:
    """None when the id does not belong to this user in this workspace (caller returns 404)."""
    if conversation_id is not None:
        conv = db.get(Conversation, conversation_id)
        if conv is None or conv.workspace_id != workspace_id or conv.user_id != user_id:
            return None
        return conv
    title = " ".join(question.split())[:120] or "Conversation"
    conv = Conversation(workspace_id=workspace_id, user_id=user_id, title=title)
    db.add(conv)
    db.flush()
    return conv


def ask(
    db: Session,
    *,
    workspace: Workspace,
    user_id: int,
    levels: tuple[str, ...],
    conversation: Conversation | None,
    question: str,
    options: AskOptions | None = None,
    answerer: Answerer | None = None,
    reranker: Reranker | None = None,
) -> AskResult:
    s = get_settings()
    opts = options or AskOptions()
    started = time.perf_counter()
    top_k = opts.top_k or s.default_top_k
    min_score = (
        opts.min_retrieval_score if opts.min_retrieval_score is not None else s.min_retrieval_score
    )
    cfg_id = opts.index_config_id or workspace.active_index_config_id
    cfg = db.get(IndexConfig, cfg_id) if cfg_id else None
    if answerer is None:
        answerer = get_answerer(s, opts.answer_provider)
    if reranker is None:
        reranker = get_reranker(opts.rerank_provider)

    # Follow-ups ("and for contractors?") are retrieved together with the previous question of
    # the conversation; the answerer and the validator still see only the new question.
    previous = (
        db.scalar(
            select(Message.content)
            .where(Message.conversation_id == conversation.id, Message.role == "user")
            .order_by(Message.id.desc())
            .limit(1)
        )
        if conversation is not None
        else None
    )
    retrieval_query = f"{previous}\n{question}" if previous else question
    run_follow_up = previous is not None
    if conversation is not None:
        db.add(Message(conversation_id=conversation.id, role="user", content=question))
    run: dict[str, Any] = {
        "provider": answerer.provider,
        "model": answerer.model,
        "index_config_id": cfg.id if cfg else None,
        "embedding": f"{cfg.embedding_provider}/{cfg.embedding_model}" if cfg else None,
        "top_k": top_k,
        "rerank": reranker.provider,
        "rerank_fallback": False,
        "min_retrieval_score": min_score,
        "best_vector_score": None,
        "candidates": 0,
        "follow_up": run_follow_up,
        "latency_ms": 0,
        "input_tokens": 0,
        "output_tokens": 0,
    }

    status, reason = "answered", None
    passages: list[Passage] = []
    draft: Draft | None = None
    validation = Validation(claims=[])

    if cfg is None or cfg.workspace_id != workspace.id:
        status, reason = "error", "no_active_index"
    elif answerer.provider != "extractive" and tokens_used_today(db, workspace.id) >= daily_budget(
        workspace
    ):
        status, reason = "refused", "daily_token_budget"
    else:
        try:
            embedder = get_embedder(cfg.embedding_provider, cfg.embedding_model)
            found = search(
                db,
                workspace_id=workspace.id,
                index_config_id=cfg.id,
                levels=levels,
                question=retrieval_query,
                top_k=top_k,
                embedder=embedder,
            )
        except EmbeddingError:
            status, reason = "error", "embedding_unavailable"
        else:
            run["candidates"] = found.candidates
            outcome = reranker.rerank(question, found.passages, top_k)
            passages = outcome.passages
            run["rerank_fallback"] = outcome.fallback
            if outcome.tokens:
                db.add(
                    UsageRecord(
                        workspace_id=workspace.id,
                        kind="rerank",
                        provider=outcome.provider,
                        model=get_settings().voyage_rerank_model,
                        input_tokens=outcome.tokens,
                    )
                )
            for i, p in enumerate(passages, start=1):
                p.marker = f"P{i}"
                if looks_like_injection(p.text):
                    p.flags.append("instruction_like_text")
            best = max((p.vector_score or 0.0 for p in passages), default=0.0)
            run["best_vector_score"] = round(best, 4)
            if not passages:
                status, reason = "insufficient_evidence", "no_passages"
            elif best < min_score:
                status, reason = "insufficient_evidence", "low_retrieval_score"
            else:
                try:
                    draft = answerer.answer(question, passages)
                except AnswerError as exc:
                    log.warning("answer provider failed", extra={"error": str(exc)})
                    status, reason = "error", "answer_provider_unavailable"
                else:
                    run["model"] = draft.model
                    run["input_tokens"] = draft.input_tokens
                    run["output_tokens"] = draft.output_tokens
                    if draft.input_tokens or draft.output_tokens:
                        db.add(
                            UsageRecord(
                                workspace_id=workspace.id,
                                kind="answer",
                                provider=draft.provider,
                                model=draft.model,
                                input_tokens=draft.input_tokens,
                                output_tokens=draft.output_tokens,
                                cost_usd=_cost(draft.input_tokens, draft.output_tokens),
                            )
                        )
                    if draft.status == "insufficient_evidence":
                        status, reason = "insufficient_evidence", "model_abstained"
                    else:
                        validation = validate(draft, passages)
                        if not validation.claims:
                            status, reason = "insufficient_evidence", "no_supported_claims"

    # Citation markers: one number per cited passage, in order of first use.
    marker_of: dict[int, int] = {}
    claims_out: list[dict[str, Any]] = []
    citations_out: list[dict[str, Any]] = []
    answer_parts: list[str] = []
    if status == "answered":
        for ci, claim in enumerate(validation.claims):
            nums = []
            for sup in claim.supports:
                n = marker_of.setdefault(sup.passage.chunk_id, len(marker_of) + 1)
                nums.append(n)
                citations_out.append(
                    {
                        "marker": n,
                        "claim_index": ci,
                        "passage_id": sup.passage.marker,
                        "chunk_id": sup.passage.chunk_id,
                        "document_id": sup.passage.document_id,
                        "version_id": sup.passage.version_id,
                        "document_title": sup.passage.document_title,
                        "page_number": sup.passage.page_number,
                        "section": sup.passage.section,
                        "char_start": sup.char_start,
                        "char_end": sup.char_end,
                        "excerpt": sup.excerpt,
                    }
                )
            claims_out.append({"text": claim.text, "markers": sorted(set(nums))})
            answer_parts.append(claim.text + "".join(f" [{n}]" for n in sorted(set(nums))))
    answer = " ".join(answer_parts)

    run["latency_ms"] = int((time.perf_counter() - started) * 1000)
    message_id: int | None = None
    if conversation is not None:
        msg = Message(
            conversation_id=conversation.id,
            role="assistant",
            content=answer,
            status=status,
            reason=reason,
            provider=run["provider"],
            model=run["model"],
            index_config_id=run["index_config_id"],
            top_k=top_k,
            rerank_provider=reranker.provider,
            rerank_fallback=run["rerank_fallback"],
            latency_ms=run["latency_ms"],
            input_tokens=run["input_tokens"],
            output_tokens=run["output_tokens"],
            claims=claims_out,
        )
        db.add(msg)
        db.flush()
        for c in citations_out:
            db.add(
                Citation(
                    message_id=msg.id,
                    chunk_id=c["chunk_id"],
                    document_id=c["document_id"],
                    version_id=c["version_id"],
                    document_title=c["document_title"],
                    page_number=c["page_number"],
                    section=c["section"],
                    char_start=c["char_start"],
                    char_end=c["char_end"],
                    excerpt=c["excerpt"],
                    claim_index=c["claim_index"],
                    marker=c["marker"],
                )
            )
        for rank, p in enumerate(passages, start=1):
            db.add(
                RetrievalResult(
                    message_id=msg.id,
                    chunk_id=p.chunk_id,
                    rank=rank,
                    vector_score=p.vector_score,
                    keyword_score=p.keyword_score,
                    fused_score=p.fused_score,
                    rerank_score=p.rerank_score,
                )
            )
        message_id = msg.id
    db.flush()
    if s.log_content:
        log.info("chat question", extra={"question": question, "status": status})
    log.info(
        "chat answered",
        extra={
            "status": status,
            "reason": reason,
            "workspace_id": workspace.id,
            "latency_ms": run["latency_ms"],
            "passages": len(passages),
            "claims": len(claims_out),
        },
    )
    return AskResult(
        status=status,
        reason=reason,
        answer=answer,
        claims=claims_out,
        citations=citations_out,
        passages=[_passage_out(p) for p in passages],
        run=run,
        conversation_id=conversation.id if conversation is not None else None,
        message_id=message_id,
        dropped_claims=validation.dropped,
    )
