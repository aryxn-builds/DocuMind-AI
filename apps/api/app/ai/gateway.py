import asyncio
import logging
import math
import time
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, aclosing
from typing import Any

from app.ai.tracer import observe
from app.core.backend_io import blocking_io
from app.core.config import settings
from app.services.inference_authorization import permits_inference
from app.services.quota_service import (
    QUALIFIED_GROQ_MODEL, QuotaDenied, groq_budget_ready, groq_minute_token_budget,
    reserve_provider, settle_provider,
)

logger = logging.getLogger(__name__)


class GenerationFailure(RuntimeError):
    def __init__(self, reason: str, *, retry_after: int = 0):
        self.reason = reason
        self.retry_after = retry_after
        super().__init__("Generation is temporarily unavailable.")


class GenerationTruncated(GenerationFailure):
    """The provider stopped before completing its answer."""

    def __init__(self):
        super().__init__("output_truncated")


def generation_failure_reason(error: Exception) -> str:
    if isinstance(error, GenerationFailure):
        return error.reason
    if isinstance(error, TimeoutError) or type(error).__name__ in {
        "APITimeoutError", "ReadTimeout", "ConnectTimeout",
    }:
        return "provider_timeout"
    if isinstance(error, QuotaDenied):
        if error.daily:
            return "application_daily_limit"
        return "application_quota" if error.retry_after else "admission_unavailable"
    code = getattr(error, "code", None)
    if code in ("model_not_found", "model_decommissioned", "model_not_available"):
        return "model_unavailable"
    status = getattr(error, "status_code", None) or code
    return {
        400: "provider_request_rejected",
        401: "provider_authentication",
        403: "provider_permission",
        404: "model_unavailable",
        422: "provider_request_rejected",
        429: "provider_rate_limit",
    }.get(status, "provider_unavailable")


def groq_prompt_bound(messages: list[dict[str, Any]]) -> int:
    return sum(len(message["content"].encode("utf-8")) for message in messages) + 64 + 16 * len(messages)


async def _require_inference_consent(user_id: str | None) -> None:
    try:
        authorized = await blocking_io(permits_inference, user_id)
    except Exception:
        raise GenerationFailure("inference_authorization_unavailable") from None
    if not authorized:
        raise GenerationFailure("inference_authorization_required")


def _groq_rate_limit(error: Exception) -> tuple[str, int]:
    headers = getattr(getattr(error, "response", None), "headers", {})
    daily = headers.get("x-ratelimit-remaining-requests") == "0"
    body = getattr(error, "body", None)
    code = getattr(error, "code", None)
    if isinstance(body, dict):
        body = body.get("error", body)
        if isinstance(body, dict):
            code = body.get("code") or code
            message = body.get("message", "")
            if isinstance(message, str):
                daily |= any(label in message.lower() for label in ("tokens per day", "requests per day", "(tpd)", "(rpd)"))
    hint = headers.get("retry-after", headers.get("Retry-After", ""))
    try:
        delay = min(86_400, max(1, math.ceil(float(hint))))
    except (TypeError, ValueError, OverflowError):
        delay = 0 if daily else 15
    if code not in ("rate_limit_exceeded", "insufficient_quota"):
        code = "unclassified"
    counters = [
        int(value) if (value := headers.get(name, "")).isascii() and value.isdecimal() and len(value) <= 9 else None
        for name in ("x-ratelimit-remaining-requests", "x-ratelimit-remaining-tokens")
    ]
    logger.warning(
        "generation.rate_limited provider=groq code=%s daily=%s retry_after_s=%d remaining_requests=%s remaining_tokens=%s",
        code, daily, delay, *counters,
    )
    return ("provider_daily_limit" if daily else "provider_rate_limit"), delay


class AIGateway:
    """Run configured models on one approved provider with bounded failover."""

    def __init__(self):
        self.provider = settings.default_llm_provider
        self.groq_api_key = settings.groq_api_key
        self.gemini_api_key = settings.gemini_api_key
        self.groq_model = settings.groq_model
        self.groq_fallback_model = settings.groq_fallback_model
        self.gemini_model = settings.gemini_chat_model
        self.gemini_fallback_model = settings.gemini_fallback_model
        self.groq_client = None
        self._groq_client_loop = None
        self.gemini_client = None
        self._gemini_client_loop = None
        self._cooldowns: dict[tuple[str, str], tuple[float, str]] = {}

    @observe(name="ai_gateway.stream_chat", capture_input=False, capture_output=False)
    async def stream_chat(
        self, messages: list[dict[str, Any]], *, model: str | None = None, user_id: str | None = None,
        output_tokens: int | None = None,
    ) -> AsyncGenerator[dict[str, Any], None]:
        provider = self.provider
        if settings.embedding_provider == "bge" and (not groq_budget_ready() or provider != "groq"
                or self.groq_model != QUALIFIED_GROQ_MODEL or self.groq_fallback_model
                or settings.groq_document_scope == "disabled"):
            raise GenerationFailure("admission_unavailable")
        if provider == "groq" and self.groq_api_key:
            stream = self._stream_groq
            models = (self.groq_model, self.groq_fallback_model)
        elif provider == "gemini" and self.gemini_api_key:
            stream = self._stream_gemini
            models = (self.gemini_model, self.gemini_fallback_model)
        else:
            logger.warning("generation.route_skipped reason=provider_unavailable")
            raise GenerationFailure("provider_unavailable")

        reason = "provider_unavailable"
        retry_in = 0
        for route in dict.fromkeys(models):
            if not route or (model is not None and route != model):
                continue
            key = (provider, route)
            retry_after, last_reason = self._cooldowns.get(key, (0, "provider_unavailable"))
            remaining = retry_after - time.monotonic()
            if remaining > 0:
                reason = last_reason
                retry_in = math.ceil(remaining)
                logger.info("generation.route_skipped provider=%s model=%s reason=%s", provider, route, reason)
                continue

            started = time.perf_counter()
            first_token_ms = None
            attempt_reason = "cancelled"
            try:
                async with asyncio.timeout(settings.generation_route_timeout_seconds):
                    stream_args = {"model": route}
                    if settings.embedding_provider == "bge":
                        stream_args["user_id"] = user_id
                        if output_tokens is not None:
                            stream_args["output_tokens"] = output_tokens
                    async with aclosing(stream(messages, **stream_args)) as tokens:
                        async for token in tokens:
                            if first_token_ms is None:
                                first_token_ms = round((time.perf_counter() - started) * 1000)
                            yield token
                if first_token_ms is None:
                    raise GenerationFailure("empty_generation")
                attempt_reason = "ok"
                self._cooldowns.pop(key, None)
                return
            except Exception as error:
                reason = attempt_reason = generation_failure_reason(error)
                retry_in = error.retry_after if isinstance(error, QuotaDenied) else 0
                if reason in {"provider_unavailable", "provider_timeout", "provider_rate_limit",
                              "empty_generation", "model_unavailable"}:
                    delay = 300 if reason == "model_unavailable" else 15
                    if reason == "provider_rate_limit":
                        if provider == "groq":
                            reason, retry_in = _groq_rate_limit(error)
                            attempt_reason = reason
                            delay = retry_in or 15
                        else:
                            retry_in = delay
                    self._cooldowns[key] = (time.monotonic() + delay, reason)
                if reason in {"provider_authentication", "provider_permission"}:
                    for configured in filter(None, models):
                        self._cooldowns[(provider, configured)] = (time.monotonic() + 300, reason)
                if first_token_ms is not None or reason in {
                    "output_truncated", "provider_request_rejected", "provider_authentication",
                    "provider_permission", "provider_output_rejected", "generation_input_too_large",
                }:
                    raise GenerationFailure(reason, retry_after=retry_in) from None
            finally:
                logger.info(
                    "generation.attempt provider=%s model=%s reason=%s ttft_ms=%s elapsed_ms=%d",
                    provider, route, attempt_reason, first_token_ms,
                    round((time.perf_counter() - started) * 1000),
                )

        raise GenerationFailure(reason, retry_after=retry_in)

    async def _stream_groq(
        self, messages: list[dict[str, Any]], model: str | None = None, *, user_id: str | None = None,
        output_tokens: int | None = None,
    ) -> AsyncGenerator[dict[str, Any], None]:
        import groq
        current_loop = asyncio.get_running_loop()
        if not self.groq_client or self._groq_client_loop is not current_loop:
            self.groq_client = groq.AsyncGroq(api_key=self.groq_api_key, timeout=15, max_retries=0)
            self._groq_client_loop = current_loop
            
        use_model = model or self.groq_model
        private_bge = settings.embedding_provider == "bge"
        estimated = (groq_prompt_bound(messages) if private_bge else
                     sum(len(message["content"].encode("utf-8")) for message in messages))
        max_output = min(settings.generation_output_tokens, output_tokens or settings.generation_output_tokens)
        policy = settings.provider_free_budgets.get(f"groq/{use_model}", {})
        if (estimated > settings.generation_input_bytes or (private_bge and
                estimated + max_output > groq_minute_token_budget(use_model))):
            raise GenerationFailure("generation_input_too_large")
        if private_bge:
            await _require_inference_consent(user_id)
        reserved_tokens = estimated + max_output
        reservation = await blocking_io(reserve_provider, "groq", use_model, reserved_tokens, user_id=user_id)
        finished = truncated = False
        params = dict(messages=messages, model=use_model, temperature=0.1,
                      max_completion_tokens=max_output, stream=True)
        async with AsyncExitStack() as stack:
            completions = self.groq_client.chat.completions
            if private_bge:
                try:
                    await _require_inference_consent(user_id)
                except GenerationFailure:
                    await blocking_io(settle_provider, reservation, 0, dispatched=False)
                    raise
                try:
                    response = await stack.enter_async_context(completions.with_streaming_response.create(
                        **params, service_tier="on_demand", store=False, reasoning_effort="none",
                    ))
                except groq.RateLimitError:
                    # A rejected HTTP request never opened a generation stream.
                    await blocking_io(settle_provider, reservation, 0, rejected=True)
                    raise
                for header, budget, ceiling in (
                    ("x-ratelimit-limit-requests", "requests_per_day", 1000),
                    ("x-ratelimit-limit-tokens", "tokens_per_minute", 8000),
                ):
                    value = response.headers.get(header, "")
                    if not value.isdecimal() or not policy[budget] <= int(value) <= ceiling:
                        raise GenerationFailure("provider_permission")
                stream = await response.parse()
            else:
                stream = await completions.create(**params)
            await stack.enter_async_context(stream)
            async for chunk in stream:
                if private_bge and reservation:
                    usage = getattr(chunk, "usage", None) or getattr(getattr(chunk, "x_groq", None), "usage", None)
                    total = getattr(usage, "total_tokens", None)
                    if type(total) is int and total > 0:
                        if total > reserved_tokens:
                            logger.warning("generation.reservation_underestimate provider=groq reserved=%d actual=%d",
                                           reserved_tokens, total)
                        await blocking_io(settle_provider, reservation, total)
                        reservation = None
                if not chunk.choices:
                    continue
                reason = chunk.choices[0].finish_reason
                if reason == "length":
                    # Read the usage trailer before rejecting the incomplete draft.
                    truncated = True
                    continue
                if reason:
                    if reason != "stop":
                        raise GenerationFailure("provider_output_rejected")
                    finished = True
                content = chunk.choices[0].delta.content
                if content:
                    yield {
                        "content": content,
                        "model": use_model,
                        "provider": "groq"
                    }
        if truncated or not finished:
            raise GenerationTruncated()

    async def _stream_gemini(self, messages: list[dict[str, Any]], model: str = None) -> AsyncGenerator[dict[str, Any], None]:
        from google import genai
        from google.genai import types

        current_loop = asyncio.get_running_loop()
        if not self.gemini_client or self._gemini_client_loop is not current_loop:
            self.gemini_client = genai.Client(api_key=self.gemini_api_key)
            self._gemini_client_loop = current_loop

        use_model = model or self.gemini_model
        estimated = sum(len(message["content"].encode("utf-8")) for message in messages)
        if estimated > settings.generation_input_bytes:
            raise GenerationFailure("generation_input_too_large")
        gemini_messages = []
        system_instruction = None
        for msg in messages:
            if msg["role"] == "system":
                system_instruction = msg["content"]
            elif msg["role"] == "user":
                gemini_messages.append({"role": "user", "parts": [{"text": msg["content"]}]})
            elif msg["role"] == "assistant":
                gemini_messages.append({"role": "model", "parts": [{"text": msg["content"]}]})

        await blocking_io(reserve_provider, "gemini", use_model, estimated + settings.generation_output_tokens)
        response = await self.gemini_client.aio.models.generate_content_stream(
            model=use_model,
            contents=gemini_messages,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                max_output_tokens=settings.generation_output_tokens,
                temperature=0.1,
                automatic_function_calling={"disable": True},
            ),
        )
        finished = False
        async with aclosing(response):
            async for chunk in response:
                for candidate in chunk.candidates or []:
                    reason = candidate.finish_reason
                    if reason == "MAX_TOKENS":
                        raise GenerationTruncated()
                    if reason and reason != "FINISH_REASON_UNSPECIFIED":
                        if reason != "STOP":
                            raise GenerationFailure("provider_output_rejected")
                        finished = True
                if chunk.text:
                    yield {"content": chunk.text, "model": use_model, "provider": "gemini"}
        if not finished:
            raise GenerationTruncated()


gateway = AIGateway()
