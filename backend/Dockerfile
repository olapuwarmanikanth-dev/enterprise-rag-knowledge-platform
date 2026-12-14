# Production image for the API and the ingestion worker (same image, different command).
# Build context is the repository root so the seed can read sample_data/ and eval/:
#   docker build -f backend/Dockerfile .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Layout mirrors the repository: /srv/backend, /srv/sample_data, /srv/eval.
WORKDIR /srv/backend

COPY backend/pyproject.toml backend/requirements.lock ./
COPY backend/app ./app
RUN pip install -c requirements.lock ".[ai]"

COPY backend/alembic ./alembic
COPY backend/alembic.ini backend/docker-entrypoint.sh ./
COPY sample_data/knowledge_pack /srv/sample_data/knowledge_pack
COPY eval/sets /srv/eval/sets

ARG GIT_SHA=""
RUN chmod 0755 docker-entrypoint.sh \
    && useradd --create-home --uid 10001 appuser \
    && mkdir -p /srv/backend/data/files \
    && chown -R appuser /srv/backend/data

USER appuser
ENV APP_ENV=production \
    PORT=8000 \
    GIT_SHA=${GIT_SHA}
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT', '8000'))"

ENTRYPOINT ["./docker-entrypoint.sh"]
CMD ["api"]
