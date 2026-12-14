import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { qs, request, upload } from "../api/client";
import type { AccessLevel, DocumentSummary, List, UploadResult } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { Empty, ErrorState, Loading, Notice, StatusBadge } from "../components/States";
import { ACCESS_LABELS, bytes, when } from "../format";
import { useAsync } from "../hooks/useAsync";

const PAGE = 25;
const IN_PROGRESS = new Set(["queued", "processing"]);
const ACCEPT = ".pdf,.docx,.md,.markdown,.txt,.csv";

function UploadForm({ onDone }: { onDone: (r: UploadResult) => void }) {
  const { can } = useAuth();
  const levels: AccessLevel[] = can("admin")
    ? ["all_members", "editors_and_admins", "admins_only"]
    : ["all_members", "editors_and_admins"];
  const [title, setTitle] = useState("");
  const [level, setLevel] = useState<AccessLevel>("all_members");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const file = fileRef.current?.files?.[0];
    if (!file) {
      setError("Choose a file to upload.");
      return;
    }
    const form = new FormData();
    form.append("file", file);
    if (title.trim()) form.append("title", title.trim());
    form.append("access_level", level);
    setBusy(true);
    setError(null);
    try {
      onDone(await upload<UploadResult>("/api/v1/documents", form));
      setTitle("");
      if (fileRef.current) fileRef.current.value = "";
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card dropzone" onSubmit={(e) => void submit(e)} aria-labelledby="upload-title">
      <h2 id="upload-title">Upload a document</h2>
      <p className="muted small">PDF (with a text layer), DOCX, Markdown, plain text or CSV. Indexing runs in the background.</p>
      <label htmlFor="file">File</label>
      <input id="file" ref={fileRef} type="file" accept={ACCEPT} />
      <label htmlFor="title">Title (optional, defaults to the file name)</label>
      <input id="title" value={title} maxLength={300} onChange={(e) => setTitle(e.target.value)} />
      <label htmlFor="access">Who can read it</label>
      <select id="access" value={level} onChange={(e) => setLevel(e.target.value as AccessLevel)}>
        {levels.map((l) => (
          <option key={l} value={l}>
            {ACCESS_LABELS[l]}
          </option>
        ))}
      </select>
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
      <div>
        <button type="submit" className="btn btn-primary" disabled={busy}>
          {busy ? "Uploading…" : "Upload"}
        </button>
      </div>
    </form>
  );
}

export function DocumentsPage() {
  const { can } = useAuth();
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [notice, setNotice] = useState<string | null>(null);
  const docs = useAsync(
    () => request<List<DocumentSummary>>(`/api/v1/documents${qs({ q: query, limit: PAGE, offset })}`),
    [query, offset],
  );
  const pending = docs.data?.items.some((d) => d.latest && IN_PROGRESS.has(d.latest.status)) ?? false;
  const { reload } = docs;

  // Poll while something is being indexed.
  useEffect(() => {
    if (!pending) return;
    const t = setInterval(reload, 2000);
    return () => clearInterval(t);
  }, [pending, reload]);

  return (
    <div className="page">
      <h1>Documents</h1>
      {can("admin", "editor") && (
        <UploadForm
          onDone={(r) => {
            setNotice(`“${r.document.title}” was uploaded and queued for indexing.`);
            reload();
          }}
        />
      )}
      {notice && <Notice kind="success">{notice}</Notice>}
      <div className="filters">
        <label>
          Search titles
          <input
            type="search"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setOffset(0);
            }}
          />
        </label>
      </div>
      {docs.error && <ErrorState message={docs.error} onRetry={reload} />}
      {docs.loading && !docs.data && <Loading />}
      {docs.data && docs.data.total === 0 && <Empty title="No documents">Upload one to start asking questions.</Empty>}
      {docs.data && docs.data.total > 0 && (
        <div className="card table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th scope="col">Title</th>
                <th scope="col">Status</th>
                <th scope="col">Access</th>
                <th scope="col">Type</th>
                <th scope="col">Pages</th>
                <th scope="col">Size</th>
                <th scope="col">Uploaded</th>
              </tr>
            </thead>
            <tbody>
              {docs.data.items.map((d) => (
                <tr key={d.id}>
                  <td>
                    <Link to={`/documents/${d.id}`}>{d.title}</Link>
                  </td>
                  <td>
                    {d.latest ? <StatusBadge status={d.latest.status} /> : "—"}
                    {d.latest?.failure_reason && <div className="small muted">{d.latest.failure_reason}</div>}
                  </td>
                  <td>{ACCESS_LABELS[d.access_level]}</td>
                  <td>{d.latest?.file_type.toUpperCase() ?? "—"}</td>
                  <td>{d.latest?.page_count ?? "—"}</td>
                  <td>{d.latest ? bytes(d.latest.size_bytes) : "—"}</td>
                  <td>{when(d.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="pager">
            <span className="muted small">
              {offset + 1}–{Math.min(offset + PAGE, docs.data.total)} of {docs.data.total}
            </span>
            <button type="button" className="btn" disabled={offset === 0} onClick={() => setOffset(offset - PAGE)}>
              Previous
            </button>
            <button
              type="button"
              className="btn"
              disabled={offset + PAGE >= docs.data.total}
              onClick={() => setOffset(offset + PAGE)}
            >
              Next
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
