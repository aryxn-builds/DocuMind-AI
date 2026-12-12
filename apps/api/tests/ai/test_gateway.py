import asyncio
from unittest.mock import Mock

import httpx
import pytest
from google.genai.errors import APIError

from app.ai.gateway import AIGateway, GenerationFailure, GenerationTruncated, _groq_rate_limit

MESSAGES = [{"role": "user", "content": "Synthetic fixture"}]


@pytest.fixture
def gateway():
    instance = AIGateway()
    instance.provider = "groq"
    instance.groq_api_key = "synthetic-groq-key"
    instance.groq_model = "primary"
    instance.groq_fallback_model = "secondary"
    instance.gemini_api_key = "synthetic-gemini-key"
    instance.gemini_model = "primary"
    instance.gemini_fallback_model = "secondary"
    return instance


@pytest.mark.parametrize("limit,expected", [
    ("tokens per minute (TPM)", "provider_rate_limit"),
    ("tokens per day (TPD)", "provider_daily_limit"),
])
def test_groq_limit_classification_logs_only_sanitized_fields(limit, expected, caplog):
    from groq import RateLimitError

    response = httpx.Response(429, request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
                             headers={"Retry-After": "1.25", "x-ratelimit-remaining-requests": "1000",
                                      "x-ratelimit-remaining-tokens": "8000"})
    error = RateLimitError("Synthetic private message", response=response,
                           body={"code": "rate_limit_exceeded", "message": f"Limit on {limit}. Synthetic private detail."})
    assert _groq_rate_limit(error) == (expected, 2)
    assert "rate_limit_exceeded" in caplog.text
    assert "Synthetic private" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["groq", "gemini"])
async def test_uses_same_provider_and_skips_route_in_cooldown(gateway, provider, monkeypatch):
    models = []

    async def stream(messages, *, model):
        models.append(model)
        if model == "primary":
            raise APIError(503, {"error": {"message": "Unavailable"}})
        yield {"content": "Fixture answer", "model": model, "provider": provider}

    gateway.provider = provider
    monkeypatch.setattr(gateway, f"_stream_{provider}", stream)
    other = Mock()
    monkeypatch.setattr(gateway, "_stream_gemini" if provider == "groq" else "_stream_groq", other)
    for _ in range(2):
        answer = [chunk async for chunk in gateway.stream_chat(MESSAGES)]
        assert answer == [{"content": "Fixture answer", "model": "secondary", "provider": provider}]
    assert models == ["primary", "secondary", "secondary"]
    other.assert_not_called()


@pytest.mark.asyncio
async def test_timeout_before_first_token_can_fail_over(gateway, monkeypatch):
    async def stream(messages, *, model):
        if model == "primary":
            await asyncio.sleep(60)
        yield {"content": "Fixture answer", "model": model, "provider": "groq"}

    monkeypatch.setattr("app.ai.gateway.settings.generation_route_timeout_seconds", 0.01)
    monkeypatch.setattr(gateway, "_stream_groq", stream)
    answer = [chunk async for chunk in gateway.stream_chat(MESSAGES)]
    assert answer[0]["model"] == "secondary"


@pytest.mark.asyncio
async def test_truncated_response_never_mixes_models(gateway, monkeypatch):
    calls = []

    async def stream(messages, *, model):
        calls.append(model)
        yield {"content": "Unfinished fixture", "model": model, "provider": "groq"}
        raise GenerationTruncated()

    monkeypatch.setattr(gateway, "_stream_groq", stream)
    with pytest.raises(GenerationFailure) as error:
        [chunk async for chunk in gateway.stream_chat(MESSAGES)]
    assert error.value.reason == "output_truncated"
    assert calls == ["primary"]


@pytest.mark.asyncio
async def test_empty_generation_reason_survives_cooldown(gateway, monkeypatch):
    async def empty_stream(messages, *, model):
        for chunk in []:
            yield chunk

    gateway.groq_fallback_model = ""
    stream = Mock(side_effect=empty_stream)
    monkeypatch.setattr(gateway, "_stream_groq", stream)
    for _ in range(2):
        with pytest.raises(GenerationFailure) as error:
            [chunk async for chunk in gateway.stream_chat(MESSAGES)]
        assert error.value.reason == "empty_generation"
    stream.assert_called_once()


@pytest.mark.asyncio
async def test_repair_uses_only_the_model_that_produced_the_draft(gateway, monkeypatch):
    async def stream(messages, *, model):
        yield {"content": "Fixture answer", "model": model, "provider": "groq"}

    monkeypatch.setattr(gateway, "_stream_groq", stream)
    answer = [chunk async for chunk in gateway.stream_chat(MESSAGES, model="secondary")]
    assert answer[0]["model"] == "secondary"
