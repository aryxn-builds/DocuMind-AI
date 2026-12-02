"""Failure-only, allowlisted diagnostics for chat I/O and streaming."""

import logging
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from uuid import uuid4

from postgrest.exceptions import APIError

logger = logging.getLogger(__name__)
correlation_id: ContextVar[str] = ContextVar("chat_correlation_id", default="-")
_ERROR_CODE = re.compile(r"(?:[0-9A-Z]{5}|PGRST[0-9]{3})")


@contextmanager
def chat_stage(operation: str, *, optional: bool = False):
    """Record failures without serializing exception messages, arguments, or payloads."""
    started = time.perf_counter()
    try:
        yield
    except Exception as error:
        code = error.code if isinstance(error, APIError) else None
        status = getattr(error, "status_code", None)
        logger.warning(
            "chat.stage_failed operation=%s error_type=%s code=%s status=%s correlation_id=%s elapsed_ms=%.2f",
            operation,
            type(error).__name__,
            code if isinstance(code, str) and _ERROR_CODE.fullmatch(code) else "-",
            status if type(status) is int and 100 <= status <= 599 else "-",
            correlation_id.get(),
            (time.perf_counter() - started) * 1000,
        )
        if not optional:
            raise


def request_correlation(request) -> str:
    if not hasattr(request.state, "chat_correlation_id"):
        request.state.chat_correlation_id = uuid4().hex
    return request.state.chat_correlation_id
