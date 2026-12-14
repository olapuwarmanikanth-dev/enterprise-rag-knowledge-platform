import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { del, patch, post, qs, request, upload } from "../api/client";
import type { AccessLevel, DocumentDetail, Job, UploadResult } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { ErrorState, Loading, Notice, StatusBadge } from "../components/States";
import { ACCESS_LABELS, bytes, when } from "../format";
import { useAsync } from "../hooks/useAsync";

const IN_PROGRESS = new Set(["queued", "processing"]);

export function DocumentDetailPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const { can } = useAuth();
  const canEdit = can("admin", "editor");
  const doc = useAsync(() => request<DocumentDetail>(`/api/v1/documents/${id}`), [id]);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const { reload } = doc;
  const pending = doc.data?.versions.some((v) => IN_PROGRESS.has(v.status)) ?? false;

  useEffect(() => {
    if (!pending) return;
    const t = setInterval(reload, 2000);
    return () => clearInterval(t);
  }, [pending, reload]);

  async function act(fn: () => Promise<string>) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      setNotice(await fn());
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  if (doc.loading && !doc.data) return <Loading />;
  if (doc.error && !doc.data) return <ErrorState message={doc.error} onRetry={reload} />;
  const d = doc.data;
  if (!d) return null;
  const current = d.versions.find((v) => v.id === d.current_version_id) ?? null;
  const levels: AccessLevel[] = can("admin")
    ? ["all_members", "editors_and_admins", "admins_only"]
    : ["all_members", "editors_and_admins"];

  function replace(e: FormEvent) {
    e.preventDefault();
    const file = fileRef.current?.files?.[0];
    if (!file) {
      setError("Choose a file to upload.");
      return;
    }
    const form = new FormData();
    form.append("file", file);
    void act(async () => {
      const r = await upload<UploadResult>(`/api/v1/documents/${d!.id}/versions`, form);
      if (fileRef.current) fileRef.current.value = "";
      return `New version queued (job ${r.job.id}). The current version stays searchable until it is ready.`;
    });
  }

  return (
    <div className="page">
      <div className="row-between">
        <div>
          <h1>{d.title}</h1>
          <p className="muted small">
            {ACCESS_LABELS[d.access_level]} · created {when(d.created_at)}
          </p>
        </div>
        {current && current.page_count && (
          <Link className="btn" to={`/documents/${d.id}/pages/1${qs({ version_id: current.id })}`}>
            Read extracted text
          </Link>
        )}
      </div>
      {notice && <Notice kind="success">{notice}</Notice>}
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}

      <div className="card table-wrap">
        <h2>Versions</h2>
        <table className="table compact">
          <thead>
            <tr>
              <th scope="col">#</th>
              <th scope="col">Status</th>
              <th scope="col">File</th>
              <th scope="col">Pages</th>
              <th scope="col">Size</th>
              <th scope="col">Parser</th>
              <th scope="col">Malware scan</th>
              <th scope="col">SHA-256</th>
              <th scope="col">Uploaded</th>
            </tr>
          </thead>
          <tbody>
            {d.versions.map((v) => (
              <tr key={v.id} className={v.id === d.current_version_id ? "selected" : undefined}>
                <td>
                  {v.version_no}
                  {v.id === d.current_version_id && <span className="badge st-ready">current</span>}
                </td>
                <td>
                  <StatusBadge status={v.status} />
                  {v.failure_reason && <div className="small muted">{v.failure_reason}</div>}
                </td>
                <td className="clip" title={v.original_filename}>
                  {v.original_filename}
                </td>
                <td>{v.page_count ?? "—"}</td>
                <td>{bytes(v.size_bytes)}</td>
                <td>{v.parser ? `${v.parser} ${v.parser_version ?? ""}` : "—"}</td>
                <td>{v.scan_status}</td>
                <td className="hash mono">{v.sha256.slice(0, 16)}…</td>
                <td>{when(v.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {canEdit && (
        <div className="grid-2">
          <form className="card form-grid" onSubmit={replace}>
            <h2>Replace with a new version</h2>
            <label htmlFor="replace-file">File</label>
            <input id="replace-file" ref={fileRef} type="file" accept=".pdf,.docx,.md,.markdown,.txt,.csv" />
            <div>
              <button type="submit" className="btn" disabled={busy}>
                Upload new version
              </button>
            </div>
          </form>
          <div className="card form-grid">
            <h2>Settings</h2>
            <label htmlFor="doc-access">Who can read it</label>
            <select
              id="doc-access"
              value={d.access_level}
              disabled={busy}
              onChange={(e) =>
                void act(async () => {
                  await patch(`/api/v1/documents/${d.id}`, { access_level: e.target.value });
                  return `Access changed to “${ACCESS_LABELS[e.target.value]}”.`;
                })
              }
            >
              {levels.map((l) => (
                <option key={l} value={l}>
                  {ACCESS_LABELS[l]}
                </option>
              ))}
            </select>
            <div className="actions">
              <button
                type="button"
                className="btn"
                disabled={busy || !current}
                onClick={() =>
                  void act(async () => {
                    const job = await post<Job>(`/api/v1/documents/${d.id}/reindex`, {});
                    return `Re-index queued (job ${job.id}) with the workspace's active index configuration.`;
                  })
                }
              >
                Re-index
              </button>
              <button
                type="button"
                className="btn"
                disabled={busy}
                onClick={() => {
                  if (!window.confirm(`Delete “${d.title}”? Its file, pages and search index are removed; the audit log is kept.`)) return;
                  setBusy(true);
                  del(`/api/v1/documents/${d.id}`)
                    .then(() => navigate("/documents", { replace: true }))
                    .catch((e: unknown) => {
                      setError(e instanceof Error ? e.message : String(e));
                      setBusy(false);
                    });
                }}
              >
                Delete document
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
