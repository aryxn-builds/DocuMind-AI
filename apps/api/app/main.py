"""
DocuMind AI — FastAPI Application Entry Point.
"""

import logging
import time
from uuid import uuid4
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_v1_router
from app.core.config import settings
from app.core.backend_io import backend_client, blocking_io, close_backend_client

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("startup.ready")

    try:
        yield
    finally:
        await blocking_io(close_backend_client)


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="Multimodal document intelligence API.",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    lifespan=lifespan,
)

@app.middleware("http")
async def measure_request(request: Request, call_next):
    request_id = uuid4().hex
    started = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response
    finally:
        route = getattr(request.scope.get("route"), "path", "unmatched")
        logger.info(
            "http.response request_id=%s method=%s route=%s status=%d response_ms=%.1f",
            request_id, request.method, route, status, (time.perf_counter() - started) * 1000,
        )


# ---------------------------------------------------------------------------
# CORS
# ---------------------------------------------------------------------------
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.backend_cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
    expose_headers=["Retry-After"],
)

# ---------------------------------------------------------------------------
# Routers
# ---------------------------------------------------------------------------
app.include_router(api_v1_router, prefix="/api/v1")


# ---------------------------------------------------------------------------
# Health endpoints (root level — not versioned, for infrastructure probes)
# ---------------------------------------------------------------------------
@app.get("/health", tags=["health"], summary="Liveness probe")
async def health() -> dict[str, str]:
    """
    Liveness check.

    Returns 200 if the application process is running.
    Does NOT check external dependencies — use /ready for that.
    """
    return {"status": "ok", "version": settings.app_version}


def check_database() -> None:
    backend_client().table("profiles").select("id").limit(0).execute()


@app.get("/ready", tags=["health"], summary="Database readiness probe")
async def ready() -> dict[str, str]:
    try:
        await blocking_io(check_database)
    except Exception as error:
        logger.warning("readiness.database_unavailable error_type=%s", type(error).__name__)
        raise HTTPException(503, "Database is temporarily unavailable.") from None
    return {"status": "ready", "version": settings.app_version}
