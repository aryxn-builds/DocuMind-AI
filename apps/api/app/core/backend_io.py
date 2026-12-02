"""Shared server-side transport and bounded offload for synchronous I/O."""

import logging
import time
from functools import partial
from threading import Lock

import anyio
import httpx
from supabase import Client, create_client
from supabase.lib.client_options import SyncClientOptions

from app.core.config import settings

_lock = Lock()
_client: Client | None = None
_transport: httpx.Client | None = None
_io_slots = anyio.CapacityLimiter(settings.request_io_slots)
logger = logging.getLogger(__name__)


def backend_client() -> Client:
    global _client, _transport
    with _lock:
        if _client is None:
            transport = httpx.Client(
                timeout=httpx.Timeout(15, connect=4, pool=2),
                limits=httpx.Limits(
                    max_connections=settings.backend_pool_size, max_keepalive_connections=8
                ),
                follow_redirects=True,
            )
            try:
                _client = create_client(
                    settings.supabase_url,
                    settings.supabase_service_role_key,
                    options=SyncClientOptions(
                        httpx_client=transport, persist_session=False, auto_refresh_token=False
                    ),
                )
            except Exception:
                transport.close()
                raise
            _transport = transport
        return _client


def close_backend_client() -> None:
    global _client, _transport
    with _lock:
        if _transport is not None:
            _transport.close()
        _client = _transport = None


async def blocking_io(func, *args, **kwargs):
    started = time.perf_counter()
    try:
        return await anyio.to_thread.run_sync(partial(func, *args, **kwargs), limiter=_io_slots)
    finally:
        logger.debug(
            "backend.io operation=%s elapsed_ms=%.2f",
            getattr(func, "__name__", "call"),
            (time.perf_counter() - started) * 1000,
        )
