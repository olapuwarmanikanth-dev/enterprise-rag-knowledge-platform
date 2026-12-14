import { useEffect, useState } from "react";
import { qs, request } from "../api/client";
import type { Job, List } from "../api/types";
import { Empty, ErrorState, Loading, StatusBadge } from "../components/States";
import { when } from "../format";
import { useAsync } from "../hooks/useAsync";

const STATUSES = ["", "queued", "running", "succeeded", "failed"];

export function JobsPage() {
  const [status, setStatus] = useState("");
  const jobs = useAsync(() => request<List<Job>>(`/api/v1/ingestion-jobs${qs({ status, limit: 100 })}`), [status]);
  const { reload } = jobs;
  const active = jobs.data?.items.some((j) => j.status === "queued" || j.status === "running") ?? false;

  useEffect(() => {
    if (!active) return;
    const t = setInterval(reload, 2000);
    return () => clearInterval(t);
  }, [active, reload]);

  return (
    <div className="page">
      <h1>Ingestion jobs</h1>
      <p className="muted small">Parsing, chunking and embedding run in a background worker. Failed jobs are retried up to the configured limit.</p>
      <div className="filters">
        <label>
          Status
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {s || "any"}
              </option>
            ))}
          </select>
        </label>
      </div>
      {jobs.error && <ErrorState message={jobs.error} onRetry={reload} />}
      {jobs.loading && !jobs.data && <Loading />}
      {jobs.data && jobs.data.total === 0 && <Empty title="No jobs" />}
      {jobs.data && jobs.data.total > 0 && (
        <div className="card table-wrap">
          <table className="table compact">
            <thead>
              <tr>
                <th scope="col">Job</th>
                <th scope="col">Kind</th>
                <th scope="col">Status</th>
                <th scope="col">Version</th>
                <th scope="col">Index config</th>
                <th scope="col">Attempts</th>
                <th scope="col">Chunks</th>
                <th scope="col">Error</th>
                <th scope="col">Created</th>
                <th scope="col">Finished</th>
              </tr>
            </thead>
            <tbody>
              {jobs.data.items.map((j) => (
                <tr key={j.id}>
                  <td>{j.id}</td>
                  <td>{j.kind}</td>
                  <td>
                    <StatusBadge status={j.status} />
                  </td>
                  <td>{j.version_id}</td>
                  <td>{j.index_config_id}</td>
                  <td>{j.attempts}</td>
                  <td>{j.chunk_count ?? "—"}</td>
                  <td className="small">{j.error ?? ""}</td>
                  <td>{when(j.created_at)}</td>
                  <td>{when(j.finished_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
