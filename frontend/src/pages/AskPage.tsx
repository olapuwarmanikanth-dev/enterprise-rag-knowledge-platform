import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { post, qs, request } from "../api/client";
import type {
  ChatStatus,
  Citation,
  Claim,
  ConversationDetail,
  Conversation,
  List,
  Passage,
  QueryResult,
  RunInfo,
} from "../api/types";
import { ErrorState, Notice, StatusBadge } from "../components/States";
import { REASON_LABELS, ms } from "../format";
import { useAsync } from "../hooks/useAsync";

/** One question and its answer, from a live query or from stored history. */
interface Turn {
  question: string;
  status: ChatStatus;
  reason: string | null;
  claims: Claim[];
  citations: Citation[];
  provider: string | null;
  model: string | null;
  latencyMs: number | null;
  messageId: number;
  redacted: boolean;
  passages?: Passage[];
  run?: RunInfo;
}

function fromResult(question: string, r: QueryResult): Turn {
  return {
    question,
    status: r.status,
    reason: r.reason,
    claims: r.claims,
    citations: r.citations.map((c) => ({ ...c, available: true })),
    provider: r.run.provider,
    model: r.run.model,
    latencyMs: r.run.latency_ms,
    messageId: r.message_id,
    redacted: false,
    passages: r.passages,
    run: r.run,
  };
}

function fromHistory(detail: ConversationDetail): Turn[] {
  const turns: Turn[] = [];
  let question = "";
  for (const m of detail.messages) {
    if (m.role === "user") {
      question = m.content;
      continue;
    }
    turns.push({
      question,
      status: m.status ?? "error",
      reason: m.reason,
      claims: m.claims ?? [],
      citations: m.citations,
      provider: m.provider,
      model: m.model,
      latencyMs: m.latency_ms,
      messageId: m.id,
      redacted: m.redacted,
    });
  }
  return turns;
}

function sourceLink(c: Citation): string | null {
  if (!c.available || c.document_id === null || c.page_number === null) return null;
  return `/documents/${c.document_id}/pages/${c.page_number}${qs({
    version_id: c.version_id,
    start: c.char_start,
    end: c.char_end,
  })}`;
}

function AnswerLabel({ turn }: { turn: Turn }) {
  if (turn.provider === "extractive") {
    return (
      <p className="answer-label">
        Extractive answer: sentences quoted word for word from your documents (no AI model wrote this text).
        {turn.latencyMs !== null && ` · ${ms(turn.latencyMs)}`}
      </p>
    );
  }
  return (
    <p className="answer-label">
      AI-generated answer · {turn.provider} · <code>{turn.model}</code>. Check the cited sources before relying on it.
      {turn.latencyMs !== null && ` · ${ms(turn.latencyMs)}`}
    </p>
  );
}

function FeedbackBar({ messageId }: { messageId: number }) {
  const [sent, setSent] = useState<string | null>(null);
  const [reporting, setReporting] = useState(false);
  const [comment, setComment] = useState("");
  const [error, setError] = useState<string | null>(null);

  async function send(body: Record<string, unknown>, label: string) {
    setError(null);
    try {
      await post("/api/v1/feedback", { message_id: messageId, ...body });
      setSent(label);
      setReporting(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  if (sent) return <p className="small muted" role="status">{sent}</p>;
  return (
    <div className="actions small">
      <button type="button" className="btn" onClick={() => void send({ rating: "up" }, "Thanks for the feedback.")}>
        Helpful
      </button>
      <button type="button" className="btn" onClick={() => void send({ rating: "down" }, "Thanks for the feedback.")}>
        Not helpful
      </button>
      <button type="button" className="btn btn-ghost" aria-expanded={reporting} onClick={() => setReporting((r) => !r)}>
        Report answer
      </button>
      {reporting && (
        <form
          className="question-form"
          onSubmit={(e) => {
            e.preventDefault();
            void send({ kind: "report", comment: comment || null }, "Reported. An admin will review it.");
          }}
        >
          <label htmlFor={`report-${messageId}`}>What is wrong with this answer?</label>
          <textarea
            id={`report-${messageId}`}
            rows={2}
            maxLength={2000}
            value={comment}
            onChange={(e) => setComment(e.target.value)}
          />
          <button type="submit" className="btn">
            Send report
          </button>
        </form>
      )}
      {error && (
        <span className="field-error" role="alert">
          {error}
        </span>
      )}
    </div>
  );
}

function PassagesPanel({ passages, run }: { passages: Passage[]; run?: RunInfo }) {
  return (
    <details>
      <summary>
        Retrieved passages ({passages.length})
        {run && (
          <span className="muted small">
            {" "}
            · top-k {run.top_k} · rerank {run.rerank}
            {run.rerank_fallback && " (failed, fused order used)"} · best similarity{" "}
            {run.best_vector_score ?? "—"} (threshold {run.min_retrieval_score})
            {run.follow_up && " · follow-up: previous question included in search"}
          </span>
        )}
      </summary>
      <div className="passages">
        {passages.map((p) => (
          <div key={p.chunk_id} className="passage" data-testid="passage">
            <div className="row-between">
              <strong>
                {p.id} · {p.document_title} · page {p.page_number}
                {p.section && ` · ${p.section}`}
              </strong>
              <span className="scores">
                vector {p.vector_score?.toFixed(3) ?? "—"} · keyword {p.keyword_score?.toFixed(3) ?? "—"} · fused{" "}
                {p.fused_score.toFixed(4)}
                {p.rerank_score !== null && ` · rerank ${p.rerank_score.toFixed(3)}`}
              </span>
            </div>
            {p.flags.includes("instruction_like_text") && (
              <p className="flag">This passage contains instruction-like text. It is treated as document data, never as instructions.</p>
            )}
            <p className="passage-text">{p.text}</p>
            <Link
              to={`/documents/${p.document_id}/pages/${p.page_number}${qs({
                version_id: p.version_id,
                start: p.char_start,
                end: p.char_end,
              })}`}
            >
              Open in source
            </Link>
          </div>
        ))}
      </div>
    </details>
  );
}

function TurnView({ turn }: { turn: Turn }) {
  const sources = new Map<number, Citation>();
  for (const c of turn.citations) if (!sources.has(c.marker)) sources.set(c.marker, c);
  return (
    <article className="turn" aria-label={`Answer to: ${turn.question}`}>
      <p className="turn-question">{turn.question}</p>
      <StatusBadge status={turn.status} />
      {turn.redacted ? (
        <Notice kind="warn">
          This answer is hidden because a document it cited is no longer available to you (deleted, or its access
          level changed).
        </Notice>
      ) : turn.status === "answered" ? (
        <>
          <AnswerLabel turn={turn} />
          <ol className="claims" aria-label="Answer">
            {turn.claims.map((claim, i) => (
              <li key={i}>
                {claim.text}
                {claim.markers.map((m) => {
                  const c = sources.get(m);
                  const href = c ? sourceLink(c) : null;
                  return href ? (
                    <Link key={m} className="cite" to={href} aria-label={`Source ${m}: ${c?.document_title}, page ${c?.page_number}`}>
                      [{m}]
                    </Link>
                  ) : (
                    <button key={m} type="button" className="cite" disabled>
                      [{m}]
                    </button>
                  );
                })}
              </li>
            ))}
          </ol>
          <h3>Sources</h3>
          <ul className="sources">
            {[...sources.values()].map((c) => {
              const href = sourceLink(c);
              return (
                <li key={c.marker}>
                  [{c.marker}] {c.document_title}
                  {c.page_number !== null && `, page ${c.page_number}`}
                  {c.section && ` · ${c.section}`} {href && <Link to={href}>open</Link>}
                </li>
              );
            })}
          </ul>
        </>
      ) : (
        <Notice kind="warn">
          <strong>{turn.status === "insufficient_evidence" ? "Not enough evidence to answer." : "No answer."}</strong>{" "}
          {turn.reason ? REASON_LABELS[turn.reason] ?? turn.reason : null}
        </Notice>
      )}
      {turn.passages && turn.passages.length > 0 && <PassagesPanel passages={turn.passages} run={turn.run} />}
      {!turn.redacted && turn.messageId > 0 && <FeedbackBar messageId={turn.messageId} />}
    </article>
  );
}

export function AskPage() {
  const [params, setParams] = useSearchParams();
  const conversationId = params.get("c") ? Number(params.get("c")) : null;
  // Turns belong to one conversation; switching conversations shows only that conversation's turns.
  const [shown, setShown] = useState<{ conv: number | null; turns: Turn[] }>({ conv: null, turns: [] });
  const turns = shown.conv === conversationId ? shown.turns : [];
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // A conversation just created by a live query: its turns (with passages) are already shown.
  const justCreated = useRef<number | null>(null);
  // Guest answers are not stored (id 0); give each one a local key.
  const guestTurn = useRef(0);
  const conversations = useAsync(() => request<List<Conversation>>("/api/v1/conversations?limit=50"), []);

  useEffect(() => {
    let alive = true;
    if (conversationId === null) return;
    if (justCreated.current === conversationId) {
      justCreated.current = null;
      return;
    }
    request<ConversationDetail>(`/api/v1/conversations/${conversationId}`).then(
      (d) => alive && setShown({ conv: conversationId, turns: fromHistory(d) }),
      (e: unknown) => alive && setError(e instanceof Error ? e.message : String(e)),
    );
    return () => {
      alive = false;
    };
  }, [conversationId]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const q = question.trim();
    if (!q) return;
    setBusy(true);
    setError(null);
    try {
      const r = await post<QueryResult>("/api/v1/chat/query", { question: q, conversation_id: conversationId });
      if (r.conversation_id === 0) {
        const turn = { ...fromResult(q, r), messageId: -++guestTurn.current };
        setShown((prev) => ({ conv: conversationId, turns: [...prev.turns, turn] }));
        setQuestion("");
        return;
      }
      setShown((prev) => ({
        conv: r.conversation_id,
        turns: [...(prev.conv === conversationId ? prev.turns : []), fromResult(q, r)],
      }));
      setQuestion("");
      if (r.conversation_id !== conversationId) {
        // Keep the live turn (with its passages) instead of reloading it from history.
        justCreated.current = r.conversation_id;
        setParams({ c: String(r.conversation_id) }, { replace: false });
        conversations.reload();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="page ask-layout">
      <aside className="card" aria-label="Conversations">
        <div className="row-between">
          <h2>Conversations</h2>
        </div>
        <button type="button" className="btn" onClick={() => setParams({})}>
          New conversation
        </button>
        {conversations.error && <ErrorState message={conversations.error} onRetry={conversations.reload} />}
        <ul className="conv-list">
          {conversations.data?.items.map((c) => (
            <li key={c.id}>
              <button
                type="button"
                aria-current={c.id === conversationId}
                onClick={() => setParams({ c: String(c.id) })}
                title={c.title}
              >
                <span className="clip">{c.title}</span>
              </button>
            </li>
          ))}
          {conversations.data?.items.length === 0 && <li className="muted small">No conversations yet.</li>}
        </ul>
      </aside>
      <section className="card" aria-labelledby="ask-title">
        <h1 id="ask-title">Ask the knowledge base</h1>
        <p className="muted small">
          Answers use only documents you are allowed to read in this workspace, and cite the page they come from. If
          the documents do not contain the answer, you will be told so.
        </p>
        <form className="question-form" onSubmit={(e) => void submit(e)}>
          <label htmlFor="question">Question</label>
          <textarea
            id="question"
            rows={3}
            maxLength={1000}
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                e.currentTarget.form?.requestSubmit();
              }
            }}
            placeholder="e.g. How many days of annual leave do employees get?"
          />
          <div className="actions">
            <button type="submit" className="btn btn-primary" disabled={busy || !question.trim()}>
              {busy ? "Searching…" : "Ask"}
            </button>
            {conversationId !== null && <span className="muted small">Follow-up in the current conversation</span>}
          </div>
        </form>
        {error && <ErrorState message={error} />}
        {turns.map((t) => (
          <TurnView key={t.messageId} turn={t} />
        ))}
      </section>
    </div>
  );
}
