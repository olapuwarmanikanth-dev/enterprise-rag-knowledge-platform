"""FastAPI application entry point."""

import logging
import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api import auth, chat, documents, evaluations, workspaces
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import get_db
from app.services import storage

logger = logging.getLogger("app")

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
}
DOCS_PATHS = ("/docs", "/redoc", "/openapi.json")


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    app = FastAPI(
        title="Enterprise RAG Knowledge Platform",
        version="0.1.0",
        description=(
            "Portfolio project. Answers come only from workspace documents, with citations. "
            "The bundled knowledge pack is fictional."
        ),
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.middleware("http")
    async def request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = uuid.uuid4().hex[:12]
        start = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            logger.exception(
                "unhandled error", extra={"request_id": request_id, "path": request.url.path}
            )
            response = JSONResponse(
                status_code=500,
                content={"detail": "Internal server error", "request_id": request_id},
            )
        if not request.url.path.startswith(DOCS_PATHS):
            for k, v in SECURITY_HEADERS.items():
                response.headers.setdefault(k, v)
        response.headers["X-Request-ID"] = request_id
        logger.info(
            "request",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "ms": round((time.perf_counter() - start) * 1000, 1),
            },
        )
        return response

    @app.get("/health", tags=["ops"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready", tags=["ops"], response_model=None)
    def ready(db: Session = Depends(get_db)) -> dict[str, str] | JSONResponse:  # noqa: B008
        checks = {"database": "ok", "pgvector": "ok", "storage": "ok"}
        try:
            db.execute(text("SELECT 1"))
            if db.scalar(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")) is None:
                checks["pgvector"] = "missing"
        except Exception:
            logger.exception("readiness check failed")
            checks["database"] = checks["pgvector"] = "unavailable"
        if not storage.is_writable():
            checks["storage"] = "not writable"
        if any(v != "ok" for v in checks.values()):
            return JSONResponse(status_code=503, content={"status": "unavailable", **checks})
        return {"status": "ready", **checks}

    for router in (
        auth.router,
        workspaces.router,
        documents.router,
        chat.router,
        evaluations.router,
    ):
        app.include_router(router)
    return app


app = create_app()
