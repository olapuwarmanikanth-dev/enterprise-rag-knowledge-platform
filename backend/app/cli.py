"""Command-line tools.

Usage (from backend/):
    python -m app.cli migrate
    python -m app.cli seed
    python -m app.cli reset-db --yes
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate", help="apply database migrations").set_defaults(fn=cmd_migrate)
    sub.add_parser("seed", help="create demo users and workspaces").set_defaults(fn=cmd_seed)
    reset = sub.add_parser("reset-db", help="drop all data, migrate, seed")
    reset.add_argument("--yes", action="store_true")
    reset.set_defaults(fn=cmd_reset_db)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    code: int = args.fn(args)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
