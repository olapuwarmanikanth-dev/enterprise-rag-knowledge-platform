#!/bin/sh
# Usage: docker-entrypoint.sh api | worker
#   api     apply migrations, optionally seed (and index the knowledge pack), then serve HTTP
#           (EMBEDDED_WORKER=true also runs the ingestion worker in this container, for hosts
#           without background workers, such as a free web service)
#   worker  run the ingestion worker only (expects the API to have migrated the database)
set -eu

if [ "${1:-api}" = "worker" ]; then
  exec python -m app.cli worker
fi

alembic upgrade head

if [ "${SEED_ON_START:-false}" = "true" ]; then
  # Idempotent: workspaces, demo users, knowledge pack, evaluation set.
  python -m app.cli seed
fi

if [ "${EMBEDDED_WORKER:-false}" = "true" ]; then
  python -m app.cli worker &
fi

# --proxy-headers lets the rate limiter see the real client IP behind a reverse proxy.
exec uvicorn app.main:app \
  --host 0.0.0.0 \
  --port "${PORT:-8000}" \
  --proxy-headers \
  --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1}"
