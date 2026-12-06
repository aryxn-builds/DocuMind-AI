import time
import logging
from collections.abc import AsyncGenerator
from typing import Any
import asyncio

try:
    from groq import APIStatusError as GroqAPIStatusError
except ImportError:
    GroqAPIStatusError = Exception  # fallback if groq not installed

from app.ai.tracer import observe
from app.core.config import settings
from app.core.backend_io import blocking_io
from app.services.quota_service import reserve_provider

logger = logging.getLogger(__name__)

# Groq HTTP status codes that indicate the REQUEST itself is invalid.
# These must NOT trigger a Gemini fallback – the problem is on our side.
_GROQ_NO_RETRY_STATUS = {400, 401, 403, 422}


class GenerationTruncated(RuntimeError):
    """The provider stopped before completing its answer."""


class AIGateway:
    """
    Provider-agnostic AI Gateway.
    Routes requests to Groq (primary) or Gemini (fallback) and streams responses.
    """
    
    _groq_permanently_failed = False

    def __init__(self):
        self._retry_after = 0.0
        self.groq_api_key = settings.groq_api_key
        self.gemini_api_key = settings.gemini_api_key

        self.groq_client = None
        self._groq_client_loop = None

        self.gemini_client = None
        self._gemini_client_loop = None

        self.groq_model = settings.groq_model
        self.groq_fallback_model = getattr(settings, 'groq_fallback_model', 'openai/gpt-oss-120b')
        self.gemini_model = settings.gemini_chat_model

    @observe(name="ai_gateway.stream_chat", capture_input=False, capture_output=False)
    async def stream_chat(self, messages: list[dict[str, Any]]) -> AsyncGenerator[dict[str, Any], None]:
        if time.monotonic() < self._retry_after:
            raise RuntimeError("Generation is temporarily unavailable.")
        try:
            async for token in self._stream_available(messages):
                yield token
        except Exception as error:
            status = getattr(error, "status_code", None) or getattr(error, "code", None)
            if status in (401, 403, 404, 429, 500, 502, 503, 504) or type(error) is RuntimeError:
                self._retry_after = time.monotonic() + 15
            raise

    async def _stream_available(self, messages: list[dict[str, Any]]) -> AsyncGenerator[dict[str, Any], None]:
        start_time = time.perf_counter()
        ttft_ms = None
        
        async def _log_perf(provider: str, error: str = "none", fallback: bool = False):
            total_ms = int((time.perf_counter() - start_time) * 1000)
            t_ttft = ttft_ms if ttft_ms is not None else 0
            logger.info(f"[PERF_CHAT] provider={provider} ttft_ms={t_ttft} llm_total_ms={total_ms} fallback={fallback} error={error}")

        last_error = None
        if self.groq_api_key and not self.__class__._groq_permanently_failed:
            try:
                logger.info(f"Attempting primary LLM provider (Groq: {self.groq_model})")
                yielded_any = False
                async for chunk in self._stream_groq(messages, model=self.groq_model):
                    yielded_any = True
                    if ttft_ms is None:
                        ttft_ms = int((time.perf_counter() - start_time) * 1000)
                    yield chunk
                if yielded_any:
                    await _log_perf("groq")
                    return
                logger.warning(f"Groq primary model ({self.groq_model}) returned 0 tokens. Falling back.")
            except GroqAPIStatusError as e:
                last_error = e
                if yielded_any:
                    raise
                status_code = getattr(e, 'status_code', 500)
                if status_code in _GROQ_NO_RETRY_STATUS:
                    logger.error(f"Groq rejected request ({status_code})")
                    await _log_perf("groq", error=str(status_code))
                    raise
                else:
                    logger.warning(f"Groq primary model ({self.groq_model}) failed ({status_code})")
            except Exception as e:
                if yielded_any or isinstance(e, GenerationTruncated):
                    raise
                logger.warning("generation.groq_failed error_type=%s", type(e).__name__)

            if self.groq_fallback_model and self.groq_fallback_model != self.groq_model:
                try:
                    logger.info(f"Attempting secondary LLM provider (Groq fallback: {self.groq_fallback_model})")
                    yielded_any = False
                    async for chunk in self._stream_groq(messages, model=self.groq_fallback_model):
                        yielded_any = True
                        if ttft_ms is None:
                            ttft_ms = int((time.perf_counter() - start_time) * 1000)
                        yield chunk
                    if yielded_any:
                        await _log_perf("groq_secondary", fallback=True)
                        return
                    logger.warning(f"Groq secondary model ({self.groq_fallback_model}) returned 0 tokens. Falling back.")
                except GroqAPIStatusError as e:
                    last_error = e
                    if yielded_any:
                        raise
                    status_code = getattr(e, 'status_code', 500)
                    if status_code in _GROQ_NO_RETRY_STATUS:
                        logger.error(f"Groq fallback rejected request ({status_code})")
                        await _log_perf("groq_secondary", error=str(status_code))
                        raise
                    logger.warning(f"Groq secondary model failed ({status_code})")
                except Exception as e:
                    if yielded_any or isinstance(e, GenerationTruncated):
                        raise
                    logger.warning("generation.groq_fallback_failed error_type=%s", type(e).__name__)

        if self.gemini_api_key:
            logger.info(f"Attempting fallback LLM provider (Gemini: {self.gemini_model})")
            try:
                ttft_ms = None  # reset ttft for fallback
                yielded_any = False
                async for chunk in self._stream_gemini(messages, model=self.gemini_model):
                    yielded_any = True
                    if ttft_ms is None:
                        ttft_ms = int((time.perf_counter() - start_time) * 1000)
                    yield chunk
                if yielded_any:
                    await _log_perf("gemini", fallback=True)
                    return
                logger.warning(f"Primary Gemini model ({self.gemini_model}) returned 0 tokens. Falling back.")
            except Exception as e:
                last_error = e
                if yielded_any or isinstance(e, GenerationTruncated):
                    raise
                logger.warning("generation.gemini_failed error_type=%s", type(e).__name__)
                
                gemini_fallback = getattr(settings, 'gemini_fallback_model', None)
                if gemini_fallback and gemini_fallback != self.gemini_model:
                    logger.info(f"Attempting secondary LLM provider (Gemini fallback: {gemini_fallback})")
                    try:
                        ttft_ms = None
                        yielded_any = False
                        async for chunk in self._stream_gemini(messages, model=gemini_fallback):
                            yielded_any = True
                            if ttft_ms is None:
                                ttft_ms = int((time.perf_counter() - start_time) * 1000)
                            yield chunk
                        if yielded_any:
                            await _log_perf("gemini_secondary", fallback=True)
                            return
                    except Exception as secondary_err:
                        last_error = secondary_err
                        if yielded_any or isinstance(secondary_err, GenerationTruncated):
                            raise
                        logger.warning("generation.gemini_fallback_failed error_type=%s", type(secondary_err).__name__)
                        await _log_perf("gemini_secondary", error="fallback_failed", fallback=True)

        await _log_perf("none", error="all_failed")
        if last_error is not None and (getattr(last_error, "status_code", None) or getattr(last_error, "code", None)):
            raise last_error
        raise RuntimeError("No LLM providers available or all providers failed.")

    async def _stream_groq(self, messages: list[dict[str, Any]], model: str = None) -> AsyncGenerator[dict[str, Any], None]:
        import groq
        current_loop = asyncio.get_running_loop()
        if not self.groq_client or self._groq_client_loop is not current_loop:
            self.groq_client = groq.AsyncGroq(api_key=self.groq_api_key, timeout=15, max_retries=0)
            self._groq_client_loop = current_loop
            
        use_model = model or self.groq_model
        estimated = sum(len(message["content"].encode("utf-8")) for message in messages)
        if estimated > settings.generation_input_bytes:
            raise ValueError("Generation input is too large.")
        await blocking_io(reserve_provider, "groq", use_model, estimated + settings.generation_output_tokens)
        stream = await self.groq_client.chat.completions.create(
            messages=messages,
            model=use_model,
            temperature=0.1,
            max_completion_tokens=settings.generation_output_tokens,
            stream=True
        )
        async for chunk in stream:
            if not chunk.choices:
                continue
            if chunk.choices[0].finish_reason == "length":
                raise GenerationTruncated()
            content = chunk.choices[0].delta.content
            if content:
                yield {
                    "content": content,
                    "model": use_model,
                    "provider": "groq"
                }

    async def _stream_gemini(self, messages: list[dict[str, Any]], model: str = None) -> AsyncGenerator[dict[str, Any], None]:
        from google import genai
        from google.genai import types
        from google.genai.errors import APIError

        current_loop = asyncio.get_running_loop()
        if not self.gemini_client or self._gemini_client_loop is not current_loop:
            self.gemini_client = genai.Client(api_key=self.gemini_api_key)
            self._gemini_client_loop = current_loop

        use_model = model or self.gemini_model
        estimated = sum(len(message["content"].encode("utf-8")) for message in messages)
        if estimated > settings.generation_input_bytes:
            raise ValueError("Generation input is too large.")
        gemini_messages = []
        system_instruction = None
        for msg in messages:
            if msg["role"] == "system":
                system_instruction = msg["content"]
            elif msg["role"] == "user":
                gemini_messages.append({"role": "user", "parts": [{"text": msg["content"]}]})
            elif msg["role"] == "assistant":
                gemini_messages.append({"role": "model", "parts": [{"text": msg["content"]}]})

        max_attempts = 3
        base_delay = 2

        for attempt in range(max_attempts):
            await blocking_io(reserve_provider, "gemini", use_model, estimated + settings.generation_output_tokens)
            yielded = False
            try:
                response = await self.gemini_client.aio.models.generate_content_stream(
                    model=use_model,
                    contents=gemini_messages,
                    config=types.GenerateContentConfig(
                        system_instruction=system_instruction,
                        max_output_tokens=settings.generation_output_tokens,
                        automatic_function_calling={"disable": True}
                    )
                )

                iterator = response.__aiter__()
                first_chunk = await iterator.__anext__()
                if any(candidate.finish_reason == "MAX_TOKENS" for candidate in first_chunk.candidates or []):
                    raise GenerationTruncated()
                
                if first_chunk.text:
                    yielded = True
                    yield {
                        "content": first_chunk.text,
                        "model": use_model,
                        "provider": "gemini"
                    }

                async for chunk in iterator:
                    if any(candidate.finish_reason == "MAX_TOKENS" for candidate in chunk.candidates or []):
                        raise GenerationTruncated()
                    if chunk.text:
                        yielded = True
                        yield {
                            "content": chunk.text,
                            "model": use_model,
                            "provider": "gemini"
                        }
                return

            except APIError as e:
                if yielded:
                    raise
                if getattr(e, 'code', 500) in (429, 500, 503) and attempt < max_attempts - 1:
                    # Fast-fail if this is the primary model so we can route to secondary fallback instantly
                    if use_model == self.gemini_model:
                        logger.warning(f"Primary Gemini model ({use_model}) {getattr(e, 'code', 500)} busy. Fast-failing to secondary fallback.")
                        raise
                        
                    delay = base_delay * (2 ** attempt)
                    logger.warning(f"Gemini error {getattr(e, 'code', 500)} Retrying in {delay}s... (Attempt {attempt + 1}/{max_attempts})")
                    await asyncio.sleep(delay)
                else:
                    raise
            except RuntimeError as e:
                if "Event loop is closed" in str(e):
                    # For safety, if event loop error leaks out of httpx inside the client
                    logger.warning(f"Gemini client encountered closed event loop: {e}. Reinitializing.")
                    self.gemini_client = genai.Client(api_key=self.gemini_api_key)
                    self._gemini_client_loop = asyncio.get_running_loop()
                    if attempt == max_attempts - 1:
                        raise
                else:
                    raise


gateway = AIGateway()
