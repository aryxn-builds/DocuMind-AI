import asyncio
import logging
import time
from collections.abc import AsyncGenerator
from contextlib import aclosing
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from random import uniform
from threading import BoundedSemaphore
from typing import Any

from app.core.backend_io import blocking_io
from app.services.quota_service import QuotaDenied, reserve_provider

try:
    from groq import APIStatusError as GroqAPIStatusError
except ImportError:
    GroqAPIStatusError = Exception  # fallback if groq not installed

from app.ai.tracer import observe
from app.core.config import settings

logger = logging.getLogger(__name__)

# Groq HTTP status codes that indicate the REQUEST itself is invalid.
# These must NOT trigger a Gemini fallback – the problem is on our side.
_GROQ_NO_RETRY_STATUS = {400, 401, 403, 422}


def provider_retry_delay(error: Exception, failures: int) -> float:
    headers = getattr(getattr(error, "response", None), "headers", {}) or {}
    retry = str(headers.get("Retry-After", ""))
    try:
        if retry.isdigit():
            return float(retry)
        if retry:
            return max(0, (parsedate_to_datetime(retry) - datetime.now(UTC)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        pass
    ceiling = min(120, 10 * 2 ** min(failures - 1, 4))
    return uniform(ceiling / 2, ceiling)


class AIGateway:
    """
    Provider-agnostic AI Gateway.
    Routes requests to Groq (primary) or Gemini (fallback) and streams responses.
    """

    _groq_permanently_failed = False

    def __init__(self):
        self.groq_api_key = settings.groq_api_key
        self.gemini_api_key = settings.gemini_api_key

        self.groq_client = None
        self._groq_client_loop = None

        self.gemini_client = None
        self._gemini_client_loop = None

        self.groq_model = settings.groq_model
        self.groq_fallback_model = getattr(settings, "groq_fallback_model", "openai/gpt-oss-120b")
        self.gemini_model = settings.gemini_chat_model
        self._slots = {
            provider: BoundedSemaphore(settings.provider_slots) for provider in ("groq", "gemini")
        }
        self._cooldowns = {}
        self._failures = {}

    async def close(self) -> None:
        if self.groq_client is not None:
            await self.groq_client.close()
            self.groq_client = None
        if self.gemini_client is not None:
            await self.gemini_client.aio.aclose()
            self.gemini_client.close()
            self.gemini_client = None

    @observe(name="ai_gateway.stream_chat", capture_input=False, capture_output=False)
    async def stream_chat(
        self, messages: list[dict[str, Any]]
    ) -> AsyncGenerator[dict[str, Any], None]:
        # Keep the instruction/prompt prefix and the most recent conversation turns.
        remaining = settings.generation_input_bytes
        selected = []
        if messages and messages[0]["role"] == "system":
            first = messages[0]["content"].encode()[: remaining // 2]
            selected.append({"role": "system", "content": first.decode(errors="ignore")})
            messages = messages[1:]
            remaining -= len(first)
        recent = []
        for message in reversed(messages):
            if remaining <= 0:
                break
            data = message["content"].encode()[:remaining]
            recent.append({"role": message["role"], "content": data.decode(errors="ignore")})
            remaining -= len(data)
        selected.extend(reversed(recent))
        candidates = []
        if self.groq_api_key and not self.__class__._groq_permanently_failed:
            candidates.extend(
                ("groq", model, self._stream_groq)
                for model in dict.fromkeys((self.groq_model, self.groq_fallback_model))
                if model
            )
        if self.gemini_api_key:
            candidates.extend(
                ("gemini", model, self._stream_gemini)
                for model in dict.fromkeys(
                    (self.gemini_model, getattr(settings, "gemini_fallback_model", None))
                )
                if model
            )
        async with asyncio.timeout(settings.chat_deadline_seconds):
            for provider, model, generate in candidates:
                key = provider, model
                slots = self._slots[provider]
                if self._cooldowns.get(provider, 0) > time.monotonic() or not slots.acquire(
                    blocking=False
                ):
                    continue
                emitted = False
                started = time.perf_counter()
                try:
                    await blocking_io(
                        reserve_provider,
                        provider,
                        model,
                        settings.generation_input_bytes
                        - remaining
                        + settings.generation_output_tokens,
                    )
                    async with aclosing(generate(selected, model=model)) as stream:
                        async for chunk in stream:
                            if not emitted:
                                logger.info(
                                    "chat.provider_ttft provider=%s elapsed_ms=%.2f",
                                    provider,
                                    (time.perf_counter() - started) * 1000,
                                )
                            emitted = True
                            yield chunk
                    if emitted:
                        self._failures.pop(key, None)
                        return
                except QuotaDenied:
                    continue
                except Exception as error:
                    code = getattr(error, "status_code", None) or getattr(error, "code", None)
                    if emitted or code in _GROQ_NO_RETRY_STATUS:
                        raise
                    failures = self._failures.get(key, 0) + 1
                    self._failures[key] = failures
                    if code == 429 or failures >= 3:
                        self._cooldowns[provider] = time.monotonic() + provider_retry_delay(
                            error, failures
                        )
                    logger.info(
                        "chat.provider_failed provider=%s error_type=%s",
                        provider,
                        type(error).__name__,
                    )
                finally:
                    slots.release()
        raise RuntimeError("No LLM providers available or all providers failed.")

    async def _stream_groq(
        self, messages: list[dict[str, Any]], model: str = None
    ) -> AsyncGenerator[dict[str, Any], None]:
        import groq

        current_loop = asyncio.get_running_loop()
        if not self.groq_client or self._groq_client_loop is not current_loop:
            self.groq_client = groq.AsyncGroq(api_key=self.groq_api_key, max_retries=0, timeout=20)
            self._groq_client_loop = current_loop

        use_model = model or self.groq_model
        stream = await self.groq_client.chat.completions.create(
            messages=messages,
            model=use_model,
            temperature=0.1,
            max_completion_tokens=settings.generation_output_tokens,
            stream=True,
        )
        async with stream:
            async for chunk in stream:
                usage = chunk.usage or getattr(getattr(chunk, "x_groq", None), "usage", None)
                if usage is not None:
                    logger.info(
                        "provider.usage provider=groq input_tokens=%s output_tokens=%s",
                        usage.prompt_tokens,
                        usage.completion_tokens,
                    )
                content = chunk.choices[0].delta.content if chunk.choices else None
                if content:
                    yield {"content": content, "model": use_model, "provider": "groq"}

    async def _stream_gemini(
        self, messages: list[dict[str, Any]], model: str = None
    ) -> AsyncGenerator[dict[str, Any], None]:
        from google import genai
        from google.genai import types

        current_loop = asyncio.get_running_loop()
        if not self.gemini_client or self._gemini_client_loop is not current_loop:
            self.gemini_client = genai.Client(
                api_key=self.gemini_api_key,
                http_options=types.HttpOptions(
                    timeout=20000, retry_options=types.HttpRetryOptions(attempts=1)
                ),
            )
            self._gemini_client_loop = current_loop

        use_model = model or self.gemini_model
        gemini_messages = []
        system_instruction = None
        for msg in messages:
            if msg["role"] == "system":
                system_instruction = msg["content"]
            elif msg["role"] == "user":
                gemini_messages.append({"role": "user", "parts": [{"text": msg["content"]}]})
            elif msg["role"] == "assistant":
                gemini_messages.append({"role": "model", "parts": [{"text": msg["content"]}]})

        response = await self.gemini_client.aio.models.generate_content_stream(
            model=use_model,
            contents=gemini_messages,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                max_output_tokens=settings.generation_output_tokens,
                automatic_function_calling={"disable": True},
            ),
        )
        async with aclosing(response):
            usage = None
            async for chunk in response:
                usage = chunk.usage_metadata or usage
                if chunk.text:
                    yield {"content": chunk.text, "model": use_model, "provider": "gemini"}
            if usage is not None:
                logger.info(
                    "provider.usage provider=gemini input_tokens=%s total_tokens=%s",
                    usage.prompt_token_count,
                    usage.total_token_count,
                )


gateway = AIGateway()
