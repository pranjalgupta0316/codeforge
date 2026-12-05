"""FastAPI application factory."""

import logging
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import text

from app.analytics.router import router as analytics_router
from app.authentication.router import org_router
from app.authentication.router import router as auth_router
from app.code_review.router import router as review_router
from app.code_review.webhooks import router as webhooks_router
from app.common.config import get_settings
from app.common.db import SessionLocal
from app.debugging.router import router as debugging_router
from app.repositories.deployments import router as deployments_router
from app.repositories.router import router as repositories_router
from app.repositories.tokens import router as tokens_router
from app.task_management.router import router as tasks_router
from app.testing_engine.router import router as testing_router
from app.workers import registry  # noqa: F401 - registers background jobs

VERSION = "0.1.0"
# Policy for the single-page app when the API also serves the frontend (matches frontend/vercel.json).
SPA_CSP = (
    "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: https://avatars.githubusercontent.com; connect-src 'self'; "
    "frame-ancestors 'none'; base-uri 'self'; form-action 'self' https://github.com"
)
logger = logging.getLogger("codeforge")


def create_app() -> FastAPI:
    settings = get_settings()
    settings.validate_production()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    app = FastAPI(
        title="CodeForge API",
        version=VERSION,
        description="Repository intelligence, code review, regression analysis and debugging. "
        "Cookie-authenticated state-changing requests must send the header `X-CodeForge-CSRF: 1`.",
        docs_url="/api/docs",
        redoc_url="/api/redoc",
        # FastAPI's built-in OpenTelemetry hooks are unused here; on hosts that preconfigure a
        # provider they activate and crash on mismatched opentelemetry versions.
        telemetry={"tracing": False, "metrics": False, "logs": False},
        openapi_url="/api/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
        allow_headers=["Content-Type", "Authorization", "X-CodeForge-CSRF"],
        expose_headers=["X-Total-Count"],
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next):  # type: ignore[no-untyped-def]
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        start = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            logger.exception("unhandled error request_id=%s path=%s", request_id, request.url.path)
            response = JSONResponse({"detail": "Internal server error", "request_id": request_id}, status_code=500)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        path = request.url.path
        if not path.startswith("/api/"):
            response.headers["Content-Security-Policy"] = SPA_CSP
        elif not path.startswith("/api/docs") and not path.startswith("/api/redoc"):
            response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        if settings.cookie_secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        logger.info(
            "%s %s %s %.1fms rid=%s",
            request.method,
            request.url.path,
            response.status_code,
            (time.perf_counter() - start) * 1000,
            request_id,
        )
        return response

    for router in (
        auth_router,
        org_router,
        repositories_router,
        tokens_router,
        webhooks_router,
        deployments_router,
        tasks_router,
        review_router,
        testing_router,
        debugging_router,
        analytics_router,
    ):
        app.include_router(router)

    @app.get("/api/health", tags=["health"])
    def health() -> JSONResponse:
        """Liveness + dependency check. Returns 503 if the database is unreachable."""
        checks: dict[str, str] = {}
        try:
            with SessionLocal() as db:
                db.execute(text("SELECT 1"))
            checks["database"] = "ok"
        except Exception:  # noqa: BLE001
            checks["database"] = "error"
        if settings.redis_url:
            try:
                import redis

                redis.Redis.from_url(settings.redis_url, socket_timeout=2).ping()
                checks["redis"] = "ok"
            except Exception:  # noqa: BLE001
                checks["redis"] = "error"
        checks["jobs"] = "celery" if settings.redis_url else "in-process"
        healthy = all(v != "error" for v in checks.values())
        return JSONResponse(
            {
                "status": "ok" if healthy else "degraded",
                "version": VERSION,
                "environment": settings.environment,
                "ephemeral_storage": settings.ephemeral_storage,
                "checks": checks,
            },
            status_code=200 if healthy else 503,
        )

    if settings.static_dir:
        _serve_spa(app, Path(settings.static_dir))
    return app


def _serve_spa(app: FastAPI, root: Path) -> None:
    """Serve the built frontend for every non-API path, falling back to index.html for client routes."""
    root = root.resolve()
    index = root / "index.html"
    if not index.is_file():
        raise RuntimeError(f"CODEFORGE_STATIC_DIR has no index.html: {root}")

    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = (root / path).resolve()
        if path and candidate.is_relative_to(root) and candidate.is_file():
            headers = {"Cache-Control": "public, max-age=31536000, immutable"} if path.startswith("assets/") else {}
            return FileResponse(candidate, headers=headers)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})


app = create_app()
