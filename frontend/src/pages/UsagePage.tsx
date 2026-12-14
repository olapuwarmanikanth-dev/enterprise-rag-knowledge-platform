import { useState } from "react";
import { qs, request } from "../api/client";
import type { AuditEvent, List, Usage } from "../api/types";
import { Empty, ErrorState, Loading } from "../components/States";
import { when } from "../format";
import { useAsync } from "../hooks/useAsync";

export function UsagePage() {
  const [days, setDays] = useState(30);
  const [offset, setOffset] = useState(0);
  const usage = useAsync(() => request<Usage>(`/api/v1/usage${qs({ days })}`), [days]);
  const audit = useAsync(() => request<List<AuditEvent>>(`/api/v1/audit${qs({ limit: 50, offset })}`), [offset]);
  const u = usage.data;
  const share = u && u.daily_token_budget > 0 ? Math.min(100, Math.round((u.tokens_used_today / u.daily_token_budget) * 100)) : 0;

  return (
    <div className="page">
      <h1>Usage &amp; audit</h1>
      {usage.error && <ErrorState message={usage.error} onRetry={usage.reload} />}
      {usage.loading && !u && <Loading />}
      {u && (
        <>
          <div className="stats">
            <div className="card stat">
              <div className="stat-value">{u.tokens_used_today.toLocaleString()}</div>
              <div className="stat-label">tokens used today</div>
            </div>
            <div className="card stat">
              <div className="stat-value">{u.daily_token_budget.toLocaleString()}</div>
              <div className="stat-label">daily token budget ({share}% used)</div>
            </div>
          </div>
          <div className="card table-wrap">
            <div className="row-between">
              <h2>Provider usage</h2>
              <label className="inline">
                Last
                <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
                  {[7, 30, 90].map((d) => (
                    <option key={d} value={d}>
                      {d} days
                    </option>
                  ))}
                </select>
              </label>
            </div>
            {u.rows.length === 0 ? (
              <Empty title="No paid provider calls">
                The default offline mode (hash embeddings, extractive answers) uses no tokens.
              </Empty>
            ) : (
              <table className="table compact">
                <thead>
                  <tr>
                    <th scope="col">Day</th>
                    <th scope="col">Kind</th>
                    <th scope="col">Provider</th>
                    <th scope="col">Model</th>
                    <th scope="col">Calls</th>
                    <th scope="col">Input tokens</th>
                    <th scope="col">Output tokens</th>
                    <th scope="col">Cost (USD)</th>
                  </tr>
                </thead>
                <tbody>
                  {u.rows.map((r, i) => (
                    <tr key={i}>
                      <td>{r.day}</td>
                      <td>{r.kind}</td>
                      <td>{r.provider}</td>
                      <td>{r.model}</td>
                      <td>{r.calls}</td>
                      <td>{r.input_tokens.toLocaleString()}</td>
                      <td>{r.output_tokens.toLocaleString()}</td>
                      <td>{r.cost_usd === null ? "not configured" : r.cost_usd.toFixed(4)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </>
      )}
      <div className="card table-wrap">
        <h2>Audit log</h2>
        {audit.error && <ErrorState message={audit.error} onRetry={audit.reload} />}
        {audit.data && (
          <>
            <table className="table compact">
              <thead>
                <tr>
                  <th scope="col">When</th>
                  <th scope="col">Actor</th>
                  <th scope="col">Action</th>
                  <th scope="col">Entity</th>
                  <th scope="col">Details</th>
                </tr>
              </thead>
              <tbody>
                {audit.data.items.map((e) => (
                  <tr key={e.id}>
                    <td>{when(e.created_at)}</td>
                    <td>{e.actor_id ?? "system"}</td>
                    <td>
                      <code>{e.action}</code>
                    </td>
                    <td>
                      {e.entity_type} {e.entity_id}
                    </td>
                    <td className="small mono">{Object.keys(e.details).length ? JSON.stringify(e.details) : ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="pager">
              <span className="muted small">{audit.data.total} events</span>
              <button type="button" className="btn" disabled={offset === 0} onClick={() => setOffset(offset - 50)}>
                Newer
              </button>
              <button
                type="button"
                className="btn"
                disabled={offset + 50 >= audit.data.total}
                onClick={() => setOffset(offset + 50)}
              >
                Older
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
