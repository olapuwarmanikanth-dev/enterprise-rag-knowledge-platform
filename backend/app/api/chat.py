"""Chat, conversation history, feedback, usage and audit routes."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Date, cast, func, select

from app.api.deps import (
    Admin,
    CurrentMember,
    DbSession,
    Member,
    PageParams,
    is_guest,
    not_found,
)
from app.api.schemas_auth import ListOut
from app.core.client_ip import client_ip
from app.core.config import get_settings
from app.core.ratelimit import limiter
from app.db.models import (
    AuditEvent,
    Citation,
    Conversation,
    Document,
    Feedback,
    Message,
    UsageRecord,
)
from app.services import audit
from app.services.chat import (
    AskOptions,
    ask,
    daily_budget,
    get_or_create_conversation,
    tokens_used_today,
)

router = APIRouter(prefix="/api/v1", tags=["chat"])


class QueryIn(BaseModel):
    question: str = Field(min_length=1)
    conversation_id: int | None = None
    top_k: int | None = Field(default=None, ge=1, le=20)


class QueryOut(BaseModel):
    status: str
    reason: str | None
    answer: str
    claims: list[dict[str, Any]]
    citations: list[dict[str, Any]]
    passages: list[dict[str, Any]]
    run: dict[str, Any]
    conversation_id: int
    message_id: int


@router.post("/chat/query", response_model=QueryOut)
def chat_query(body: QueryIn, db: DbSession, member: CurrentMember, request: Request) -> QueryOut:
    s = get_settings()
    guest = is_guest(request)
    question = body.question.strip()
    if not question:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The question is empty.")
    if len(question) > s.max_question_chars:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"The question is longer than {s.max_question_chars} characters.",
        )
    # Guests share one account, so they are limited per client address instead.
    if guest:
        key = f"chat:guest:{client_ip(request, s.trusted_proxy_hops)}"
    else:
        key = f"chat:{member.user_id}"
    if not limiter.check(key, s.chat_per_minute, 60):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many questions, try again in a minute.",
            headers={"Retry-After": "60"},
        )
    conv = get_or_create_conversation(
        db,
        workspace_id=member.workspace_id,
        user_id=member.user_id,
        conversation_id=None if guest else body.conversation_id,
        question=question,
    )
    if conv is None:
        raise not_found("Conversation")
    result = ask(
        db,
        workspace=member.workspace,
        user_id=member.user_id,
        levels=member.visible_levels,
        conversation=conv,
        question=question,
        options=AskOptions(top_k=body.top_k),
    )
    assert result.conversation_id is not None and result.message_id is not None
    if guest:
        # Answered but not stored: guests share an account and must not see each other's
        # questions. Id 0 tells the client there is no saved conversation or message.
        db.rollback()
        conversation_id, message_id = 0, 0
    else:
        db.commit()
        conversation_id, message_id = result.conversation_id, result.message_id
    return QueryOut(
        status=result.status,
        reason=result.reason,
        answer=result.answer,
        claims=result.claims,
        citations=result.citations,
        passages=result.passages,
        run=result.run,
        conversation_id=conversation_id,
        message_id=message_id,
    )


# --- Conversations --------------------------------------------------------------------------


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    title: str
    created_at: datetime


class CitationOut(BaseModel):
    marker: int
    claim_index: int
    available: bool
    document_id: int | None
    version_id: int | None
    document_title: str
    page_number: int | None
    section: str | None
    char_start: int | None
    char_end: int | None
    excerpt: str


class MessageOut(BaseModel):
    id: int
    role: str
    content: str
    status: str | None
    reason: str | None
    provider: str | None
    model: str | None
    top_k: int | None
    latency_ms: int | None
    claims: list[dict[str, Any]] | None
    citations: list[CitationOut]
    redacted: bool
    created_at: datetime


class ConversationDetailOut(ConversationOut):
    messages: list[MessageOut]


def _own_conversation(db: DbSession, member: Member, conversation_id: int) -> Conversation:
    conv = db.get(Conversation, conversation_id)
    if conv is None or conv.workspace_id != member.workspace_id or conv.user_id != member.user_id:
        raise not_found("Conversation")
    return conv


@router.get("/conversations", response_model=ListOut[ConversationOut])
def list_conversations(
    db: DbSession, member: CurrentMember, page: PageParams
) -> ListOut[ConversationOut]:
    where = (
        Conversation.workspace_id == member.workspace_id,
        Conversation.user_id == member.user_id,
    )
    total = db.scalar(select(func.count()).select_from(Conversation).where(*where)) or 0
    rows = db.scalars(
        select(Conversation)
        .where(*where)
        .order_by(Conversation.created_at.desc(), Conversation.id.desc())
        .limit(page.limit)
        .offset(page.offset)
    ).all()
    return ListOut(items=[ConversationOut.model_validate(r) for r in rows], total=total)


@router.get("/conversations/{conversation_id}", response_model=ConversationDetailOut)
def get_conversation(
    conversation_id: int, db: DbSession, member: CurrentMember
) -> ConversationDetailOut:
    """History with citations re-checked against the caller's *current* access.

    If a cited document was deleted, or its access level or the caller's role changed so the
    caller may no longer read it, the citation is withheld and so is the answer text that
    relied on it (docs/security.md T2).
    """
    conv = _own_conversation(db, member, conversation_id)
    messages = db.scalars(
        select(Message).where(Message.conversation_id == conv.id).order_by(Message.id)
    ).all()
    ids = [m.id for m in messages]
    citations = (
        db.scalars(
            select(Citation)
            .where(Citation.message_id.in_(ids))
            .order_by(Citation.message_id, Citation.marker, Citation.claim_index)
        ).all()
        if ids
        else []
    )
    doc_ids = {c.document_id for c in citations if c.document_id is not None}
    visible = (
        set(
            db.scalars(
                select(Document.id).where(
                    Document.id.in_(doc_ids),
                    Document.workspace_id == member.workspace_id,
                    Document.deleted_at.is_(None),
                    Document.access_level.in_(member.visible_levels),
                )
            ).all()
        )
        if doc_ids
        else set()
    )
    by_message: dict[int, list[CitationOut]] = {}
    hidden_messages: set[int] = set()
    for c in citations:
        ok = c.document_id is not None and c.document_id in visible
        if not ok:
            hidden_messages.add(c.message_id)
        by_message.setdefault(c.message_id, []).append(
            CitationOut(
                marker=c.marker,
                claim_index=c.claim_index,
                available=ok,
                document_id=c.document_id if ok else None,
                version_id=c.version_id if ok else None,
                document_title=c.document_title if ok else "Source no longer available",
                page_number=c.page_number if ok else None,
                section=c.section if ok else None,
                char_start=c.char_start if ok else None,
                char_end=c.char_end if ok else None,
                excerpt=c.excerpt if ok else "",
            )
        )
    out = []
    for m in messages:
        redacted = m.id in hidden_messages
        out.append(
            MessageOut(
                id=m.id,
                role=m.role,
                content="" if redacted else m.content,
                status=m.status,
                reason=m.reason,
                provider=m.provider,
                model=m.model,
                top_k=m.top_k,
                latency_ms=m.latency_ms,
                claims=None if redacted else m.claims,
                citations=by_message.get(m.id, []),
                redacted=redacted,
                created_at=m.created_at,
            )
        )
    return ConversationDetailOut(
        id=conv.id, title=conv.title, created_at=conv.created_at, messages=out
    )


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(conversation_id: int, db: DbSession, member: CurrentMember) -> None:
    conv = _own_conversation(db, member, conversation_id)
    db.delete(conv)
    db.commit()


# --- Feedback ---------------------------------------------------------------------------------


class FeedbackIn(BaseModel):
    message_id: int
    rating: Literal["up", "down"] | None = None
    kind: Literal["feedback", "report"] = "feedback"
    comment: str | None = Field(default=None, max_length=2000)


class FeedbackOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    message_id: int
    user_id: int
    rating: str | None
    kind: str
    comment: str | None
    status: str
    reviewed_by: int | None
    review_note: str | None
    created_at: datetime


class FeedbackPatch(BaseModel):
    status: Literal["open", "reviewed"]
    review_note: str | None = Field(default=None, max_length=2000)


@router.post("/feedback", response_model=FeedbackOut, status_code=status.HTTP_201_CREATED)
def create_feedback(body: FeedbackIn, db: DbSession, member: CurrentMember) -> FeedbackOut:
    if body.kind == "feedback" and body.rating is None and not body.comment:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Give a rating or a comment.")
    msg = db.get(Message, body.message_id)
    conv = db.get(Conversation, msg.conversation_id) if msg else None
    if (
        msg is None
        or msg.role != "assistant"
        or conv is None
        or conv.workspace_id != member.workspace_id
        or conv.user_id != member.user_id
    ):
        raise not_found("Message")
    fb = Feedback(
        workspace_id=member.workspace_id,
        message_id=msg.id,
        user_id=member.user_id,
        rating=body.rating,
        kind=body.kind,
        comment=body.comment,
    )
    db.add(fb)
    db.flush()
    if body.kind == "report":
        audit.record(
            db,
            workspace_id=member.workspace_id,
            actor_id=member.user_id,
            action="answer.reported",
            entity_type="message",
            entity_id=str(msg.id),
            details={"feedback_id": fb.id},
        )
    db.commit()
    return FeedbackOut.model_validate(fb)


@router.get("/feedback", response_model=ListOut[FeedbackOut])
def list_feedback(
    db: DbSession,
    member: Admin,
    page: PageParams,
    status_filter: Annotated[Literal["open", "reviewed"] | None, Query(alias="status")] = None,
    kind: Literal["feedback", "report"] | None = None,
) -> ListOut[FeedbackOut]:
    where = [Feedback.workspace_id == member.workspace_id]
    if status_filter:
        where.append(Feedback.status == status_filter)
    if kind:
        where.append(Feedback.kind == kind)
    total = db.scalar(select(func.count()).select_from(Feedback).where(*where)) or 0
    rows = db.scalars(
        select(Feedback)
        .where(*where)
        .order_by(Feedback.created_at.desc(), Feedback.id.desc())
        .limit(page.limit)
        .offset(page.offset)
    ).all()
    return ListOut(items=[FeedbackOut.model_validate(r) for r in rows], total=total)


@router.patch("/feedback/{feedback_id}", response_model=FeedbackOut)
def review_feedback(
    feedback_id: int, body: FeedbackPatch, db: DbSession, member: Admin
) -> FeedbackOut:
    fb = db.get(Feedback, feedback_id)
    if fb is None or fb.workspace_id != member.workspace_id:
        raise not_found("Feedback")
    fb.status = body.status
    fb.review_note = body.review_note
    fb.reviewed_by = member.user_id if body.status == "reviewed" else None
    audit.record(
        db,
        workspace_id=member.workspace_id,
        actor_id=member.user_id,
        action="feedback.reviewed" if body.status == "reviewed" else "feedback.reopened",
        entity_type="feedback",
        entity_id=str(fb.id),
    )
    db.commit()
    return FeedbackOut.model_validate(fb)


# --- Usage and audit (admin) ------------------------------------------------------------------


class UsageRow(BaseModel):
    day: date
    kind: str
    provider: str
    model: str
    calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: float | None


class UsageOut(BaseModel):
    days: int
    daily_token_budget: int
    tokens_used_today: int
    rows: list[UsageRow]


@router.get("/usage", response_model=UsageOut)
def usage(db: DbSession, member: Admin, days: Annotated[int, Query(ge=1, le=365)] = 30) -> UsageOut:
    since = datetime.now(UTC) - timedelta(days=days)
    day = cast(UsageRecord.created_at, Date)
    rows = db.execute(
        select(
            day.label("day"),
            UsageRecord.kind,
            UsageRecord.provider,
            UsageRecord.model,
            func.count().label("calls"),
            func.sum(UsageRecord.input_tokens).label("input_tokens"),
            func.sum(UsageRecord.output_tokens).label("output_tokens"),
            func.sum(UsageRecord.cost_usd).label("cost_usd"),
        )
        .where(UsageRecord.workspace_id == member.workspace_id, UsageRecord.created_at >= since)
        .group_by(day, UsageRecord.kind, UsageRecord.provider, UsageRecord.model)
        .order_by(day.desc(), UsageRecord.kind, UsageRecord.provider)
    ).all()
    return UsageOut(
        days=days,
        daily_token_budget=daily_budget(member.workspace),
        tokens_used_today=tokens_used_today(db, member.workspace_id),
        rows=[
            UsageRow(
                day=r.day,
                kind=r.kind,
                provider=r.provider,
                model=r.model,
                calls=int(r.calls),
                input_tokens=int(r.input_tokens or 0),
                output_tokens=int(r.output_tokens or 0),
                cost_usd=float(r.cost_usd) if r.cost_usd is not None else None,
            )
            for r in rows
        ],
    )


class AuditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    actor_id: int | None
    action: str
    entity_type: str
    entity_id: str | None
    details: dict[str, Any]
    created_at: datetime


@router.get("/audit", response_model=ListOut[AuditOut])
def list_audit(
    db: DbSession, member: Admin, page: PageParams, action: str | None = None
) -> ListOut[AuditOut]:
    where = [AuditEvent.workspace_id == member.workspace_id]
    if action:
        where.append(AuditEvent.action == action)
    total = db.scalar(select(func.count()).select_from(AuditEvent).where(*where)) or 0
    rows = db.scalars(
        select(AuditEvent)
        .where(*where)
        .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
        .limit(page.limit)
        .offset(page.offset)
    ).all()
    return ListOut(items=[AuditOut.model_validate(r) for r in rows], total=total)
