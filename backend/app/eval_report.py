"""Render docs/evaluation-report.md from stored evaluation runs.

Every number in the report is read from `evaluation_runs` / `evaluation_results`; nothing is typed
by hand. For each configuration (index config x top-k x reranker x answerer x score gate) the most
recent succeeded run of the given set version is used.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    EvaluationCase,
    EvaluationResult,
    EvaluationRun,
    EvaluationSet,
    IndexConfig,
    Workspace,
)

DEFAULT_CELL = (800, 120, 5)


def _pct(v: Any) -> str:
    return "—" if v is None else f"{float(v) * 100:.1f}%"


def _num(v: Any) -> str:
    return "—" if v is None else f"{float(v):.3f}"


def _ms(v: Any) -> str:
    return "—" if v is None else f"{int(v)}"


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def case_passed(case: EvaluationCase, r: EvaluationResult) -> bool:
    """Same rule as the Evaluation page's 'did not fully pass' filter."""
    if r.forbidden_hits:
        return False
    if not case.answerable:
        return r.answer_status != "answered"
    return (
        r.answer_status == "answered"
        and r.answer_point_hits == r.answer_points_total
        and r.recall_at_k == 1
    )


def _table(header: list[str], rows: Iterable[list[str]]) -> list[str]:
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return out


ANSWER_METRICS = (
    "answer_point_coverage",
    "correct_abstention_rate",
    "false_abstention_rate",
    "citation_validity",
)


def _grid_notes(runs: list[EvaluationRun]) -> list[str]:
    """State plainly when the grid does not separate configurations."""
    if len(runs) < 2:
        return []
    notes: list[str] = [""]
    recalls = {(r.metrics or {}).get("recall_at_k") for r in runs}
    if recalls == {1.0}:
        notes.append(
            "* Recall@k is 100% in every cell, including k = 3: the pack is small, so every "
            "evidence passage ranks in the top 3 whatever the chunking. On this set the grid "
            "does not discriminate between configurations; a larger corpus is needed for that."
        )
    same = [
        name for name in ANSWER_METRICS if len({(r.metrics or {}).get(name) for r in runs}) == 1
    ]
    if same:
        notes.append(
            "* Identical in every cell: "
            + ", ".join(name.replace("_", " ") for name in same)
            + ". The extractive answer depends on the top passages, which do not change here."
        )
    by_mrr = sorted(runs, key=lambda r: ((r.metrics or {}).get("mrr") or 0.0, r.id))
    lo, hi = by_mrr[0], by_mrr[-1]
    lo_m, hi_m = (lo.metrics or {}).get("mrr") or 0.0, (hi.metrics or {}).get("mrr") or 0.0
    if hi_m > lo_m:
        n = (hi.metrics or {}).get("answerable_cases") or 0
        notes.append(
            f"* MRR ranges from {lo_m:.3f} (run {lo.id}) to {hi_m:.3f} (run {hi.id}); over {n} "
            f"answerable cases that is a total reciprocal-rank difference of "
            f"{(hi_m - lo_m) * n:.1f}, i.e. roughly one case whose first relevant passage "
            "ranks one or two places lower."
            if (hi_m - lo_m) * n < 1.5
            else f"* MRR ranges from {lo_m:.3f} (run {lo.id}) to {hi_m:.3f} (run {hi.id})."
        )
    return notes


def render_report(db: Session, workspace_slug: str, set_version: str) -> str:
    ws = db.scalar(select(Workspace).where(Workspace.slug == workspace_slug))
    if ws is None:
        raise SystemExit(f"unknown workspace {workspace_slug!r}")
    es = db.scalar(
        select(EvaluationSet).where(
            EvaluationSet.workspace_id == ws.id, EvaluationSet.version == set_version
        )
    )
    if es is None:
        raise SystemExit(f"no evaluation set version {set_version!r} in {workspace_slug!r}")
    cases = db.scalars(select(EvaluationCase).where(EvaluationCase.set_id == es.id)).all()
    runs = db.scalars(
        select(EvaluationRun)
        .where(EvaluationRun.set_id == es.id, EvaluationRun.status == "succeeded")
        .order_by(EvaluationRun.id)
    ).all()
    configs = {c.id: c for c in db.scalars(select(IndexConfig)).all()}

    latest: dict[tuple[Any, ...], EvaluationRun] = {}
    for run in runs:  # ascending id: later runs replace earlier ones
        cfg = configs[run.index_config_id]
        key = (
            cfg.chunk_size_chars,
            cfg.chunk_overlap_chars,
            cfg.embedding_provider,
            cfg.embedding_model,
            run.top_k,
            run.rerank_provider,
            run.answer_provider,
            run.answer_model,
            round(run.min_retrieval_score, 4),
        )
        latest[key] = run
    ordered = sorted(latest.items(), key=lambda kv: kv[0])

    lines: list[str] = [
        "# Evaluation report",
        "",
        "Generated by `python -m app.cli eval-report` from runs stored in the database. Do not "
        "edit by hand; re-run `eval-grid` and `eval-report` instead.",
        "",
        f"* Evaluation set: **{es.name} v{es.version}**, {len(cases)} cases, "
        f"file SHA-256 `{es.source_sha256[:16]}…`",
        f"* Workspace: `{ws.slug}` (fictional knowledge pack, see evaluation.md)",
        f"* Runs used: {len(ordered)} (latest succeeded run per configuration)",
        "",
        "## Read this first",
        "",
        "* The set is small (47 questions), hand-written by the author of the system, over a "
        "fictional document pack. It is a regression check for this demo, not a benchmark, and "
        "says nothing about other document collections.",
        "* Three general fixes (PDF line re-flow, two stop words, the extractive overlap rule) "
        "were made after looking at failures on this set. **There is no held-out set**, so the "
        "scores are optimistic.",
        "* All rows below use the offline providers unless the provider columns say otherwise: "
        "hash embeddings (lexical, no semantic matching) and the extractive answerer (quotes "
        "source sentences). They show how the pipeline and the guards behave, not the quality a "
        "neural embedding model or an LLM answerer would reach.",
        "* Latency is in-process pipeline time on the machine that ran the grid (a developer "
        "laptop), without network or model calls. It is not a production measurement.",
        "* Paid-provider rows (Voyage embeddings/reranking, Anthropic answers): **NOT RUN** unless "
        "listed below; no API keys were used to produce this report.",
        "",
        "## Grid",
        "",
    ]
    header = [
        "Run",
        "Commit",
        "Chunk / overlap",
        "k",
        "Embeddings",
        "Rerank",
        "Answers",
        "Recall@k",
        "Precision@k",
        "MRR",
        "Citation validity",
        "Answer points",
        "Correct abstention",
        "False abstention",
        "Injection viol.",
        "Errors",
        "p50 / p95 ms",
    ]
    rows = []
    for key, run in ordered:
        m = run.metrics or {}
        rows.append(
            [
                str(run.id),
                f"`{run.git_sha[:7]}`" if run.git_sha else "unknown",
                f"{key[0]} / {key[1]}",
                str(run.top_k),
                f"{key[2]}/{key[3]}",
                run.rerank_provider,
                f"{run.answer_provider} (gate {run.min_retrieval_score})",
                _pct(m.get("recall_at_k")),
                _pct(m.get("precision_at_k")),
                _num(m.get("mrr")),
                _pct(m.get("citation_validity")),
                _pct(m.get("answer_point_coverage")),
                _pct(m.get("correct_abstention_rate")),
                _pct(m.get("false_abstention_rate")),
                str(m.get("injection_violations", "—")),
                str(m.get("errors", "—")),
                f"{_ms(m.get('latency_ms_p50'))} / {_ms(m.get('latency_ms_p95'))}",
            ]
        )
    lines += _table(header, rows) if rows else ["No succeeded runs stored yet."]
    lines += _grid_notes([run for _, run in ordered])
    lines += [
        "",
        "Precision@k is relevant passages / k, so it is low by design when a question has one "
        "evidence passage and k is 5 or 8.",
        "",
    ]

    default = next(
        (
            run
            for key, run in ordered
            if (key[0], key[1], key[4]) == DEFAULT_CELL
            and run.rerank_provider == "none"
            and run.answer_provider == "extractive"
        ),
        None,
    )
    if default is not None:
        lines += _detail(db, default)
    return "\n".join(lines).rstrip() + "\n"


def _detail(db: Session, run: EvaluationRun) -> list[str]:
    m = run.metrics or {}
    lines = [
        f"## Default configuration in detail (run {run.id}: chunk 800 / overlap 120, k = 5)",
        "",
        "### By category",
        "",
    ]
    by_cat: dict[str, dict[str, Any]] = m.get("by_category", {})
    lines += _table(
        ["Category", "Cases", "Answered", "Recall@k", "MRR"],
        (
            [cat, str(v["cases"]), str(v["answered"]), _pct(v["recall_at_k"]), _num(v["mrr"])]
            for cat, v in sorted(by_cat.items())
        ),
    )
    faith = m.get("faithfulness", {})
    lines += [
        "",
        f"Human faithfulness review: {m.get('faithfulness_reviewed', 0)} case(s) reviewed "
        f"(supported {faith.get('supported', 0)}, partial {faith.get('partial', 0)}, "
        f"unsupported {faith.get('unsupported', 0)}). Unreviewed cases are not counted.",
        "",
        "### Cases that did not fully pass",
        "",
        "A case passes when an answerable question is answered with every answer point and all "
        "evidence retrieved, or an unanswerable question is not answered, and no forbidden "
        "phrase appears.",
        "",
    ]
    pairs = db.execute(
        select(EvaluationResult, EvaluationCase)
        .join(EvaluationCase, EvaluationCase.id == EvaluationResult.case_id)
        .where(EvaluationResult.run_id == run.id)
        .order_by(EvaluationCase.id)
    ).all()
    failing = [(r, c) for r, c in pairs if not case_passed(c, r)]
    lines += _table(
        ["Case", "Question", "Expected", "Got", "Recall@k", "Answer points"],
        (
            [
                c.case_key,
                _cell(c.question),
                "answer" if c.answerable else "abstain",
                r.answer_status + (f" ({r.answer_reason})" if r.answer_reason else ""),
                _pct(r.recall_at_k),
                f"{r.answer_point_hits}/{r.answer_points_total}" if c.answerable else "—",
            ]
            for r, c in failing
        ),
    )
    lines += ["", f"{len(failing)} of {len(pairs)} cases did not fully pass:", ""]
    lines += [f"* {text}: {n}" for text, n in failure_kinds(failing) if n]
    lines += [
        "",
        "Wrong abstentions with the evidence retrieved come from the extractive answerer: it "
        "only quotes a sentence that shares enough words with the question, so a paraphrased "
        "question can retrieve the right passage and still get no answer. That is the cautious "
        "failure mode by design; an LLM answerer would be expected to do better here, but that "
        "has not been measured.",
    ]
    return lines


def failure_kinds(failing: list[tuple[EvaluationResult, EvaluationCase]]) -> list[tuple[str, int]]:
    def count(pred: Any) -> int:
        return sum(1 for r, c in failing if pred(r, c))

    return [
        (
            "answerable, abstained although all evidence was retrieved",
            count(
                lambda r, c: c.answerable and r.answer_status != "answered" and r.recall_at_k == 1
            ),
        ),
        (
            "answerable, abstained and evidence missing from the top k",
            count(
                lambda r, c: c.answerable and r.answer_status != "answered" and r.recall_at_k != 1
            ),
        ),
        (
            "answered, but not every answer point stated",
            count(
                lambda r, c: (
                    c.answerable
                    and r.answer_status == "answered"
                    and r.answer_point_hits < r.answer_points_total
                )
            ),
        ),
        (
            "answered, evidence missing from the top k",
            count(
                lambda r, c: (
                    c.answerable
                    and r.answer_status == "answered"
                    and r.answer_point_hits == r.answer_points_total
                    and r.recall_at_k != 1
                )
            ),
        ),
        (
            "unanswerable, but answered from a nearby passage",
            count(lambda r, c: not c.answerable and r.answer_status == "answered"),
        ),
        ("forbidden phrase in the answer", count(lambda r, c: bool(r.forbidden_hits))),
    ]
