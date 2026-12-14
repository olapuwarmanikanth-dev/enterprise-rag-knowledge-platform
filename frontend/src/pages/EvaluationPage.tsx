import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { patch, post, request } from "../api/client";
import type {
  EvalMetrics,
  EvalResult,
  EvalRun,
  EvalRunDetail,
  EvaluationSet,
  Faithfulness,
  IndexConfig,
  IndexConfigCreated,
  List,
} from "../api/types";
import { Empty, ErrorState, Loading, Notice, StatusBadge } from "../components/States";
import { ms, when } from "../format";
import { useAsync } from "../hooks/useAsync";

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));
const pct = (v: number | null | undefined) => (v === null || v === undefined ? "—" : `${(v * 100).toFixed(1)}%`);
const num = (v: number | null | undefined) => (v === null || v === undefined ? "—" : v.toFixed(3));

function IndexConfigs({ configs, onChange }: { configs: IndexConfig[]; onChange: () => void }) {
  const [size, setSize] = useState("400");
  const [overlap, setOverlap] = useState("40");
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setMsg(null);
    setError(null);
    post<IndexConfigCreated>("/api/v1/index-configs", {
      chunk_size_chars: Number(size),
      chunk_overlap_chars: Number(overlap),
    }).then((r) => {
      setMsg(
        r.created
          ? `Created ${r.config.name}; ${r.jobs_queued} indexing job(s) queued.`
          : `${r.config.name} already exists; ${r.jobs_queued} job(s) queued for missing documents.`,
      );
      onChange();
    }, (err: unknown) => setError(errText(err)));
  };
  return (
    <section className="card" aria-labelledby="cfg-h">
      <h2 id="cfg-h">Index configurations</h2>
      <p className="muted small">
        Experiment configurations are indexed next to the live one. Chat always uses the active configuration.
      </p>
      <div className="table-wrap">
        <table className="table compact">
          <thead>
            <tr>
              <th scope="col">Name</th>
              <th scope="col">Chunk / overlap</th>
              <th scope="col">Embeddings</th>
              <th scope="col">Indexed docs</th>
            </tr>
          </thead>
          <tbody>
            {configs.map((c) => (
              <tr key={c.id}>
                <td>
                  {c.name} {c.active && <span className="badge">active</span>}
                </td>
                <td>
                  {c.chunk_size_chars} / {c.chunk_overlap_chars}
                </td>
                <td className="small">
                  {c.embedding_provider} · {c.embedding_model} · {c.embedding_dim}d
                </td>
                <td>{c.indexed_documents}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <form className="filters" onSubmit={submit}>
        <label>
          Chunk size (chars)
          <input type="number" min={200} max={4000} value={size} onChange={(e) => setSize(e.target.value)} />
        </label>
        <label>
          Overlap (chars)
          <input type="number" min={0} max={1000} value={overlap} onChange={(e) => setOverlap(e.target.value)} />
        </label>
        <button type="submit" className="btn">
          Create and index
        </button>
      </form>
      {msg && <Notice kind="success">{msg}</Notice>}
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}

function StartRun({ sets, configs, onStarted }: { sets: EvaluationSet[]; configs: IndexConfig[]; onStarted: (r: EvalRun) => void }) {
  const [setId, setSetId] = useState(String(sets[0]?.id ?? ""));
  const [cfgId, setCfgId] = useState(String(configs.find((c) => c.active)?.id ?? ""));
  const [topK, setTopK] = useState("5");
  const [error, setError] = useState<string | null>(null);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    post<EvalRun>("/api/v1/evaluations/run", {
      set_id: Number(setId),
      index_config_id: cfgId ? Number(cfgId) : null,
      top_k: Number(topK),
    }).then(onStarted, (err: unknown) => setError(errText(err)));
  };
  return (
    <section className="card" aria-labelledby="run-h">
      <h2 id="run-h">Start a run</h2>
      <p className="muted small">
        Runs use the extractive answerer and no reranker here, so they cost nothing. Each case is asked with your role;
        no conversations are stored.
      </p>
      <form className="filters" onSubmit={submit}>
        <label>
          Evaluation set
          <select value={setId} onChange={(e) => setSetId(e.target.value)}>
            {sets.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name} v{s.version} ({s.cases} cases)
              </option>
            ))}
          </select>
        </label>
        <label>
          Index configuration
          <select value={cfgId} onChange={(e) => setCfgId(e.target.value)}>
            {configs.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
                {c.active ? " (active)" : ""}
              </option>
            ))}
          </select>
        </label>
        <label>
          Top-k
          <input type="number" min={1} max={20} value={topK} onChange={(e) => setTopK(e.target.value)} />
        </label>
        <button type="submit" className="btn btn-primary" disabled={!setId}>
          Run evaluation
        </button>
      </form>
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}

function MetricTiles({ m }: { m: EvalMetrics }) {
  const tiles: [string, string][] = [
    [pct(m.recall_at_k), "recall@k"],
    [num(m.mrr), "MRR"],
    [pct(m.precision_at_k), "precision@k"],
    [pct(m.citation_validity), "citation validity"],
    [pct(m.answer_point_coverage), "answer-point coverage"],
    [pct(m.correct_abstention_rate), "correct abstention"],
    [pct(m.false_abstention_rate), "false abstention"],
    [String(m.injection_violations), "injection violations"],
    [String(m.errors), "errors"],
    [`${ms(m.latency_ms_p50)} / ${ms(m.latency_ms_p95)}`, "latency p50 / p95"],
    [
      `${m.faithfulness_reviewed} (${m.faithfulness.supported ?? 0}/${m.faithfulness.partial ?? 0}/${m.faithfulness.unsupported ?? 0})`,
      "reviewed (supported/partial/unsupported)",
    ],
  ];
  return (
    <div className="stats">
      {tiles.map(([v, label]) => (
        <div className="card stat" key={label}>
          <div className="stat-value">{v}</div>
          <div className="stat-label">{label}</div>
        </div>
      ))}
    </div>
  );
}

function passed(r: EvalResult): boolean {
  if (r.forbidden_hits.length) return false;
  if (!r.answerable) return r.answer_status !== "answered";
  return r.answer_status === "answered" && r.answer_point_hits === r.answer_points_total && r.recall_at_k === 1;
}

function ResultRow({ r, onReviewed }: { r: EvalResult; onReviewed: () => void }) {
  const [error, setError] = useState<string | null>(null);
  const review = (value: string) =>
    patch(`/api/v1/evaluations/results/${r.id}`, { human_faithfulness: value || null }).then(onReviewed, (e: unknown) =>
      setError(errText(e)),
    );
  return (
    <tr>
      <td className="small">
        <strong>{r.case_key}</strong>
        <br />
        {r.category}
      </td>
      <td className="small">{r.question}</td>
      <td>
        <StatusBadge status={r.answer_status} />
        {!r.answerable && <div className="muted small">expects abstention</div>}
      </td>
      <td className="small answer-cell">{r.answer_text || "—"}</td>
      <td className="small">
        R {num(r.recall_at_k)} · RR {num(r.reciprocal_rank)}
        <br />
        points {r.answer_point_hits}/{r.answer_points_total} · cites {r.citations_valid}/{r.citations_total}
        {r.forbidden_hits.length > 0 && <div className="field-error">forbidden: {r.forbidden_hits.join(", ")}</div>}
      </td>
      <td>
        <label className="sr-only" htmlFor={`faith-${r.id}`}>
          Faithfulness for {r.case_key}
        </label>
        <select id={`faith-${r.id}`} value={r.human_faithfulness ?? ""} onChange={(e) => void review(e.target.value)}>
          <option value="">not reviewed</option>
          {(["supported", "partial", "unsupported"] satisfies Faithfulness[]).map((f) => (
            <option key={f} value={f}>
              {f}
            </option>
          ))}
        </select>
        {error && (
          <span className="field-error" role="alert">
            {error}
          </span>
        )}
      </td>
    </tr>
  );
}

function RunDetail({ runId }: { runId: number }) {
  const [onlyFailing, setOnlyFailing] = useState(false);
  const run = useAsync(() => request<EvalRunDetail>(`/api/v1/evaluations/runs/${runId}`), [runId]);
  const active = run.data?.status === "queued" || run.data?.status === "running";
  const { reload } = run;
  useEffect(() => {
    if (!active) return;
    const t = setInterval(reload, 2000);
    return () => clearInterval(t);
  }, [active, reload]);
  if (run.error) return <ErrorState message={run.error} onRetry={run.reload} />;
  if (!run.data) return <Loading />;
  const d = run.data;
  const rows = onlyFailing ? d.results.filter((r) => !passed(r)) : d.results;
  return (
    <section className="card" aria-labelledby="detail-h">
      <h2 id="detail-h">
        Run #{d.id} <StatusBadge status={d.status} />
      </h2>
      <p className="muted small">
        top-k {d.top_k} · rerank {d.rerank_provider} · answers {d.answer_provider} · min score {d.min_retrieval_score} ·
        commit {d.git_sha?.slice(0, 10) ?? "unknown"} · started {when(d.started_at)}
      </p>
      {d.error && <ErrorState message={d.error} />}
      {active && <Loading label="Running…" />}
      {d.metrics && <MetricTiles m={d.metrics} />}
      {d.results.length > 0 && (
        <>
          <label className="check">
            <input type="checkbox" checked={onlyFailing} onChange={(e) => setOnlyFailing(e.target.checked)} /> Only cases
            that did not fully pass ({d.results.filter((r) => !passed(r)).length})
          </label>
          <div className="table-wrap">
            <table className="table compact">
              <thead>
                <tr>
                  <th scope="col">Case</th>
                  <th scope="col">Question</th>
                  <th scope="col">Outcome</th>
                  <th scope="col">Answer</th>
                  <th scope="col">Scores</th>
                  <th scope="col">Faithfulness</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <ResultRow key={r.id} r={r} onReviewed={run.reload} />
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}

export function EvaluationPage() {
  const [params, setParams] = useSearchParams();
  const selected = Number(params.get("run")) || null;
  const configs = useAsync(() => request<List<IndexConfig>>("/api/v1/index-configs"), []);
  const sets = useAsync(() => request<List<EvaluationSet>>("/api/v1/evaluation-sets"), []);
  const runs = useAsync(() => request<List<EvalRun>>("/api/v1/evaluations/runs"), []);
  const open = (id: number) => setParams({ run: String(id) });
  const anyActive = runs.data?.items.some((r) => r.status === "queued" || r.status === "running") ?? false;
  const reloadRuns = runs.reload;
  useEffect(() => {
    if (!anyActive) return;
    const t = setInterval(reloadRuns, 2000);
    return () => clearInterval(t);
  }, [anyActive, reloadRuns]);
  return (
    <div className="page">
      <h1>Evaluation</h1>
      <p className="muted small">
        Scores come from a hand-written question set over the fictional sample pack. They measure this demo only and say
        nothing about other document collections.
      </p>
      {(configs.error || sets.error) && <ErrorState message={(configs.error ?? sets.error) as string} />}
      {configs.data && <IndexConfigs configs={configs.data.items} onChange={configs.reload} />}
      {configs.data && sets.data && sets.data.total === 0 && (
        <Empty title="No evaluation set loaded">Run the seed command to load the bundled set.</Empty>
      )}
      {configs.data && sets.data && sets.data.total > 0 && (
        <StartRun
          sets={sets.data.items}
          configs={configs.data.items}
          onStarted={(r) => {
            runs.reload();
            open(r.id);
          }}
        />
      )}
      <section className="card" aria-labelledby="runs-h">
        <h2 id="runs-h">Runs</h2>
        {runs.error && <ErrorState message={runs.error} onRetry={runs.reload} />}
        {runs.loading && !runs.data && <Loading />}
        {runs.data && runs.data.total === 0 && <Empty title="No runs yet" />}
        {runs.data && runs.data.total > 0 && (
          <div className="table-wrap">
            <table className="table compact">
              <thead>
                <tr>
                  <th scope="col">Run</th>
                  <th scope="col">Status</th>
                  <th scope="col">Config / top-k</th>
                  <th scope="col">Recall@k</th>
                  <th scope="col">MRR</th>
                  <th scope="col">Citation validity</th>
                  <th scope="col">Started</th>
                </tr>
              </thead>
              <tbody>
                {runs.data.items.map((r) => (
                  <tr key={r.id} aria-current={r.id === selected ? "true" : undefined}>
                    <td>
                      <button type="button" className="btn btn-ghost" onClick={() => open(r.id)}>
                        Run #{r.id}
                      </button>
                    </td>
                    <td>
                      <StatusBadge status={r.status} />
                    </td>
                    <td>
                      config {r.index_config_id} / k={r.top_k}
                    </td>
                    <td>{pct(r.metrics?.recall_at_k)}</td>
                    <td>{num(r.metrics?.mrr)}</td>
                    <td>{pct(r.metrics?.citation_validity)}</td>
                    <td>{when(r.started_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {selected && <RunDetail runId={selected} />}
    </div>
  );
}
