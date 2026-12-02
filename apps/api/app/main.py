"""
DocuMind AI — FastAPI Application Entry Point.
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_v1_router
from app.core.config import settings
from app.core.request_timing import RequestTiming

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    from app.ai.gateway import gateway
    from app.core.backend_io import blocking_io, close_backend_client
    from app.services.retrieval_service import retrieval_service
    from app.services.query_cache import query_cache

    try:
        yield
    finally:
        try:
            await gateway.close()
        finally:
            await blocking_io(close_backend_client)
            await blocking_io(query_cache.close)
            vectors = retrieval_service.qdrant_service
            if vectors.client:
                await blocking_io(vectors.client.close)
                vectors.client = None
                vectors._initialized = False


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="Multimodal document intelligence API.",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    lifespan=lifespan,
)
app.add_middleware(RequestTiming)

# ---------------------------------------------------------------------------
# CORS
# ---------------------------------------------------------------------------
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.backend_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID", "Retry-After"],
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


@app.get("/ready", tags=["health"], summary="Readiness probe")
async def ready() -> dict[str, str]:
    """
    Readiness check.

    Returns 200 when the application is ready to serve requests.
    Detailed infrastructure checks (database, Qdrant) will be added
    during the infrastructure implementation phase.
    """
    return {"status": "ready", "version": settings.app_version}
