import { useEffect, useRef } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { qs, request } from "../api/client";
import type { PageText } from "../api/types";
import { ErrorState, Loading, Notice } from "../components/States";
import { useAsync } from "../hooks/useAsync";

/** Shows the normalised text of one page, with the cited span highlighted. Raw files are never served. */
export function SourcePage() {
  const { id, page } = useParams();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const versionId = params.get("version_id");
  const start = params.get("start") !== null ? Number(params.get("start")) : null;
  const end = params.get("end") !== null ? Number(params.get("end")) : null;
  const state = useAsync(
    () => request<PageText>(`/api/v1/documents/${id}/pages/${page}${qs({ version_id: versionId })}`),
    [id, page, versionId],
  );
  const markRef = useRef<HTMLElement>(null);

  const data = state.data;
  const valid =
    data !== null && start !== null && end !== null && start >= 0 && end > start && end <= data.text.length;

  useEffect(() => {
    markRef.current?.scrollIntoView?.({ block: "center" });
    markRef.current?.focus();
  }, [data, start, end]);

  if (state.loading && !data) return <Loading />;
  if (state.error) return <ErrorState message={state.error} onRetry={state.reload} />;
  if (!data) return null;

  const pageLink = (n: number) => `/documents/${data.document_id}/pages/${n}${qs({ version_id: data.version_id })}`;
  return (
    <div className="page">
      <div className="row-between">
        <div>
          <h1>{data.document_title}</h1>
          <p className="muted small">
            Version {data.version_no} · {data.file_type.toUpperCase()} · page {data.page_number} of {data.page_count}
            {" · "}
            <Link to={`/documents/${data.document_id}`}>document details</Link>
          </p>
        </div>
        <div className="actions">
          <button type="button" className="btn" onClick={() => navigate(-1)}>
            Back
          </button>
          {data.page_number > 1 && (
            <Link className="btn" to={pageLink(data.page_number - 1)}>
              Previous page
            </Link>
          )}
          {data.page_number < data.page_count && (
            <Link className="btn" to={pageLink(data.page_number + 1)}>
              Next page
            </Link>
          )}
        </div>
      </div>
      {start !== null && !valid && <Notice kind="warn">The cited range is not on this version of the page.</Notice>}
      <pre className="source-text" aria-label="Page text">
        {valid ? (
          <>
            {data.text.slice(0, start)}
            <mark ref={markRef} tabIndex={-1} data-testid="citation-highlight">
              {data.text.slice(start, end)}
            </mark>
            {data.text.slice(end)}
          </>
        ) : (
          data.text
        )}
      </pre>
    </div>
  );
}
