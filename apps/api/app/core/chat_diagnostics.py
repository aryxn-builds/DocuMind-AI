"""Failure-only, allowlisted diagnostics for chat I/O and streaming."""

import logging
import re
import time
from contextlib import contextmanager

from postgrest.exceptions import APIError

from app.core.request_timing import request_id_context

logger = logging.getLogger(__name__)
_ERROR_CODE = re.compile(r"(?:[0-9A-Z]{5}|PGRST[0-9]{3})")


@contextmanager
def chat_stage(operation: str, *, optional: bool = False):
    """Record failures without serializing exception messages, arguments, or payloads."""
    started = time.perf_counter()
    try:
        yield
    except Exception as error:
        code = str(error.code or "") if isinstance(error, APIError) else ""
        status = getattr(error, "status_code", None)
        if status is None and re.fullmatch(r"[1-5][0-9]{2}", code):
            # The SDK uses the HTTP status as its fallback code for non-JSON errors.
            status = int(code)
        logger.warning(
            "chat.stage_failed operation=%s error_type=%s code=%s status=%s correlation_id=%s elapsed_ms=%.2f",
            operation,
            type(error).__name__,
            code if _ERROR_CODE.fullmatch(code) else "-",
            status if type(status) is int and 100 <= status <= 599 else "-",
            request_id_context.get(),
            (time.perf_counter() - started) * 1000,
        )
        if not optional:
            raise
