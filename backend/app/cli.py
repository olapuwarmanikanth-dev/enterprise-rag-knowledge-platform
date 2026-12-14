"""Command-line tools.

Usage (from backend/):
    python -m app.cli migrate
    python -m app.cli seed
    python -m app.cli reset-db --yes
    python -m app.cli worker            # run the ingestion worker until Ctrl+C
    python -m app.cli worker --drain    # process queued jobs, then exit
    python -m app.cli purge             # delete conversations past their retention period
    python -m app.cli eval-run [--chunk-size 800 --overlap 120 --top-k 5 ...]
    python -m app.cli eval-grid         # 3 chunk sizes x 2 overlaps x 3 top-k, offline providers
    python -m app.cli eval-report       # docs/evaluation-report.md from the stored runs
"""

from __future__ import annotations

import argparse
import sys


def cmd_migrate(_: argparse.Namespace) -> int:
    from alembic import command
    from app.seed import alembic_config

    command.upgrade(alembic_config(), "head")
    return 0


def cmd_seed(_: argparse.Namespace) -> int:
    from app.seed import seed_all

    seed_all()
    return 0


def cmd_reset_db(args: argparse.Namespace) -> int:
    if not args.yes:
        print("refusing to reset without --yes (this drops all data)", file=sys.stderr)
        return 2
    from app.seed import reset_database

    reset_database()
    return 0


def cmd_worker(args: argparse.Namespace) -> int:
    import contextlib

    from app.core.config import get_settings
    from app.core.logging import configure_logging
    from app.db.session import get_sessionmaker
    from app.ingest.worker import drain, run_worker

    configure_logging(get_settings().log_level)
    maker = get_sessionmaker()
    if args.drain:
        print(f"processed {drain(maker)} ingestion job(s)")
        return 0
    with contextlib.suppress(KeyboardInterrupt):
        run_worker(maker)
    return 0


def cmd_purge(_: argparse.Namespace) -> int:
    from app.db.session import get_sessionmaker
    from app.services.retention import purge_conversations

    with get_sessionmaker()() as db:
        deleted = purge_conversations(db)
        db.commit()
    print(f"purged {sum(deleted.values())} conversation(s) in {len(deleted)} workspace(s)")
    return 0


def _eval_once(
    args: argparse.Namespace, chunk_size: int, overlap: int, top_k: int
) -> dict[str, object]:
    """Build (if needed) the index configuration, run the set once, return a summary."""
    from pathlib import Path

    from sqlalchemy import select

    from app.core.config import get_settings
    from app.db.models import EvaluationRun, User, Workspace
    from app.db.session import get_sessionmaker
    from app.evaluation import (
        SETS_DIR,
        RunConfig,
        build_index,
        create_run,
        ensure_index_config,
        execute_run,
        load_set,
    )

    s = get_settings()
    maker = get_sessionmaker()
    with maker() as db:
        ws = db.scalar(select(Workspace).where(Workspace.slug == args.workspace))
        user = db.scalar(select(User).where(User.email == args.as_user))
        if ws is None or user is None:
            raise SystemExit("unknown workspace or user")
        es = load_set(db, ws.id, Path(args.set) if args.set else SETS_DIR / "quillmoor-v1.json")
        cfg, created = ensure_index_config(db, ws, chunk_size=chunk_size, overlap=overlap)
        db.commit()
        ws_id, cfg_id, user_id, set_id = ws.id, cfg.id, user.id, es.id
    queued = build_index(maker, ws_id, cfg_id, user_id)
    with maker() as db:
        ws = db.get(Workspace, ws_id)
        assert ws is not None
        run = create_run(
            db,
            ws,
            user_id,
            RunConfig(
                set_id=set_id,
                index_config_id=cfg_id,
                top_k=top_k,
                rerank_provider=args.rerank,
                answer_provider=args.answer,
                min_retrieval_score=(
                    args.min_score if args.min_score is not None else s.min_retrieval_score
                ),
            ),
        )
        db.commit()
        run_id = run.id
    execute_run(maker, run_id)
    with maker() as db:
        done = db.get(EvaluationRun, run_id)
        assert done is not None
        return {
            "run_id": done.id,
            "status": done.status,
            "error": done.error,
            "chunk_size": chunk_size,
            "overlap": overlap,
            "top_k": top_k,
            "index_config_id": cfg_id,
            "index_config_created": created,
            "documents_indexed": queued,
            "metrics": {k: v for k, v in (done.metrics or {}).items() if k != "by_category"},
        }


def cmd_eval_run(args: argparse.Namespace) -> int:
    import json

    summary = _eval_once(args, args.chunk_size, args.overlap, args.top_k)
    print(json.dumps(summary, indent=2))
    return 0 if summary["status"] == "succeeded" else 1


GRID_CHUNK_SIZES = (400, 800, 1200)
GRID_OVERLAP_SHARES = (0.0, 0.15)
GRID_TOP_K = (3, 5, 8)


def cmd_eval_grid(args: argparse.Namespace) -> int:
    """Chunk size x overlap x top-k on the offline providers; one stored run per cell."""
    failed = 0
    for size in GRID_CHUNK_SIZES:
        for share in GRID_OVERLAP_SHARES:
            for k in GRID_TOP_K:
                r = _eval_once(args, size, int(size * share), k)
                m = r["metrics"]
                assert isinstance(m, dict)
                print(
                    f"run {r['run_id']:>4}  chunk {size:>4}/{int(size * share):<3}  k={k}  "
                    f"{r['status']}  recall={m.get('recall_at_k')}  mrr={m.get('mrr')}"
                )
                failed += r["status"] != "succeeded"
    return 1 if failed else 0


def cmd_eval_report(args: argparse.Namespace) -> int:
    from pathlib import Path

    from app.db.session import get_sessionmaker
    from app.eval_report import render_report

    with get_sessionmaker()() as db:
        text = render_report(db, workspace_slug=args.workspace, set_version=args.set_version)
    out = Path(args.out)
    out.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate", help="apply database migrations").set_defaults(fn=cmd_migrate)
    sub.add_parser("seed", help="create demo users and workspaces").set_defaults(fn=cmd_seed)
    reset = sub.add_parser("reset-db", help="drop all data, migrate, seed")
    reset.add_argument("--yes", action="store_true")
    reset.set_defaults(fn=cmd_reset_db)
    worker = sub.add_parser("worker", help="run the ingestion worker")
    worker.add_argument("--drain", action="store_true", help="process queued jobs, then exit")
    worker.set_defaults(fn=cmd_worker)
    sub.add_parser("purge", help="apply conversation retention").set_defaults(fn=cmd_purge)
    for name, fn, text in (
        ("eval-run", cmd_eval_run, "run an evaluation set with one configuration"),
        ("eval-grid", cmd_eval_grid, "run chunk size x overlap x top-k on offline providers"),
    ):
        ev = sub.add_parser(name, help=text)
        ev.add_argument("--workspace", default="quillmoor")
        ev.add_argument("--as-user", default="admin@demo.local", help="runs use this user's role")
        ev.add_argument("--set", help="set file (default eval/sets/quillmoor-v1.json)")
        if name == "eval-run":
            ev.add_argument("--chunk-size", type=int, default=800)
            ev.add_argument("--overlap", type=int, default=120)
            ev.add_argument("--top-k", type=int, default=5)
        ev.add_argument("--rerank", choices=["none", "voyage"], default="none")
        ev.add_argument("--answer", choices=["extractive", "anthropic"], default="extractive")
        ev.add_argument("--min-score", type=float, default=None)
        ev.set_defaults(fn=fn)
    rep = sub.add_parser("eval-report", help="write docs/evaluation-report.md from stored runs")
    rep.add_argument("--workspace", default="quillmoor")
    rep.add_argument("--set-version", default="1")
    rep.add_argument("--out", default="../docs/evaluation-report.md")
    rep.set_defaults(fn=cmd_eval_report)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    code: int = args.fn(args)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
