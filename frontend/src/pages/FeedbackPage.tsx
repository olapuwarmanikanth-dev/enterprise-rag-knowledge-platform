import { useState } from "react";
import { patch, qs, request } from "../api/client";
import type { Feedback, List } from "../api/types";
import { Empty, ErrorState, Loading, StatusBadge } from "../components/States";
import { when } from "../format";
import { useAsync } from "../hooks/useAsync";

function ReviewRow({ item, onDone }: { item: Feedback; onDone: () => void }) {
  const [note, setNote] = useState(item.review_note ?? "");
  const [error, setError] = useState<string | null>(null);
  const next = item.status === "open" ? "reviewed" : "open";
  return (
    <tr>
      <td>{when(item.created_at)}</td>
      <td>{item.kind === "report" ? <strong>report</strong> : "feedback"}</td>
      <td>{item.rating ?? "—"}</td>
      <td className="small">{item.comment ?? ""}</td>
      <td>
        Message {item.message_id} · user {item.user_id}
      </td>
      <td>
        <StatusBadge status={item.status} />
      </td>
      <td>
        <label className="sr-only" htmlFor={`note-${item.id}`}>
          Review note
        </label>
        <input id={`note-${item.id}`} value={note} maxLength={2000} onChange={(e) => setNote(e.target.value)} />
        <button
          type="button"
          className="btn"
          onClick={() =>
            patch(`/api/v1/feedback/${item.id}`, { status: next, review_note: note || null }).then(onDone, (e: unknown) =>
              setError(e instanceof Error ? e.message : String(e)),
            )
          }
        >
          {next === "reviewed" ? "Mark reviewed" : "Reopen"}
        </button>
        {error && (
          <span className="field-error" role="alert">
            {error}
          </span>
        )}
      </td>
    </tr>
  );
}

export function FeedbackPage() {
  const [status, setStatus] = useState("open");
  const [kind, setKind] = useState("");
  const list = useAsync(
    () => request<List<Feedback>>(`/api/v1/feedback${qs({ status, kind, limit: 100 })}`),
    [status, kind],
  );
  return (
    <div className="page">
      <h1>Feedback review</h1>
      <p className="muted small">Ratings and reported answers from members of this workspace. Reports are also written to the audit log.</p>
      <div className="filters">
        <label>
          Status
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="open">open</option>
            <option value="reviewed">reviewed</option>
            <option value="">any</option>
          </select>
        </label>
        <label>
          Kind
          <select value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">any</option>
            <option value="report">report</option>
            <option value="feedback">feedback</option>
          </select>
        </label>
      </div>
      {list.error && <ErrorState message={list.error} onRetry={list.reload} />}
      {list.loading && !list.data && <Loading />}
      {list.data && list.data.total === 0 && <Empty title="Nothing to review" />}
      {list.data && list.data.total > 0 && (
        <div className="card table-wrap">
          <table className="table compact">
            <thead>
              <tr>
                <th scope="col">When</th>
                <th scope="col">Kind</th>
                <th scope="col">Rating</th>
                <th scope="col">Comment</th>
                <th scope="col">Answer</th>
                <th scope="col">Status</th>
                <th scope="col">Review</th>
              </tr>
            </thead>
            <tbody>
              {list.data.items.map((f) => (
                <ReviewRow key={f.id} item={f} onDone={list.reload} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
