"""Measure ASGI sends without buffering SSE or logging request bodies."""

import logging
import time
from contextvars import ContextVar
from uuid import uuid4

logger = logging.getLogger(__name__)
request_id_context: ContextVar[str] = ContextVar("request_id", default="-")


class RequestTiming:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        request_id = uuid4().hex
        status = 500
        first_content_ms = None

        async def measured_send(message):
            nonlocal status, first_content_ms
            if message["type"] == "http.response.start":
                status = message["status"]
                message = {
                    **message,
                    "headers": [
                        *message.get("headers", []),
                        (b"x-request-id", request_id.encode()),
                    ],
                }
            elif first_content_ms is None and message["type"] == "http.response.body":
                if message.get("body", b"").startswith(b'data: {"type": "chunk"'):
                    first_content_ms = round((time.perf_counter() - started) * 1000, 2)
            await send(message)

        token = request_id_context.set(request_id)
        try:
            await self.app(scope, receive, measured_send)
        finally:
            request_id_context.reset(token)
            route = getattr(scope.get("route"), "path", "unmatched")
            logger.info(
                "http.request request_id=%s route=%s status=%s elapsed_ms=%.2f ttft_ms=%s",
                request_id,
                route,
                status,
                (time.perf_counter() - started) * 1000,
                first_content_ms,
            )
