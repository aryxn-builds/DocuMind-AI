"""
DocuMind AI — RAG Service Security Tests.

Verifies the security and behavioral properties required by Phase 9:
  1. Citation injection: LLM cannot persist citations for chunk IDs it
     invents — only chunk_ids that appear in chunk_map (i.e. retrieved from
     Qdrant with the authenticated user_id filter) are persisted.
  2. Conversation ownership: stream_chat raises ValueError for a conversation
     that does not belong to the authenticated user.
  3. Groq 4xx errors are NOT retried / forwarded to Gemini.
  4. Grounded answering: empty or unavailable evidence never reaches the LLM.
  5. Partial-failure: a streaming exception does NOT persist an assistant
     message with the error text in it.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.schemas.chat import RagRequest
from app.services.rag_service import RagService
from app.services.retrieval_service import EvidenceUnavailable


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture()
def svc() -> RagService:
    return RagService()


def _make_search_result(chunk_id: uuid.UUID, document_id: uuid.UUID) -> MagicMock:
    res = MagicMock()
    res.chunk_id = chunk_id
    res.document_id = document_id
    res.page_number = 1
    res.content = "Sample chunk content."
    res.document_title = "Synthetic source"
    res.relevance_score = 0.9
    return res


def _make_search_response(results: list) -> MagicMock:
    sr = MagicMock()
    sr.results = results
    return sr


async def _stream_one_chunk(content: str) -> AsyncGenerator[dict, None]:
    yield {"content": content, "model": "test-model", "provider": "test"}


# ---------------------------------------------------------------------------
# 1. Citation injection — LLM cannot cite an arbitrary chunk_id
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
@patch("app.services.rag_service.chunk_repository")
@patch("app.services.rag_service.message_repository")
@patch("app.services.rag_service.retrieval_service")
@patch("app.services.rag_service.gateway")
async def test_citation_injection_rejected(
    mock_gateway,
    mock_retrieval,
    mock_message_repo,
    mock_chunk_repo,
    svc: RagService,
):
    """
    The LLM response references a chunk_id that was NOT returned by Qdrant
    retrieval. That citation must NOT be persisted.
    """
    user_id = str(uuid.uuid4())
    conversation_id = uuid.uuid4()
    document_id = uuid.uuid4()
    real_chunk_id = uuid.uuid4()
    fake_chunk_id = uuid.uuid4()  # attacker / hallucinated chunk

    mock_message_repo.list_messages_for_conversation.return_value = []
    mock_retrieval.search.return_value = _make_search_response(
        [_make_search_result(real_chunk_id, document_id)]
    )
    mock_chunk_repo.get_chunks_by_ids.return_value = [{"id": str(real_chunk_id), "document_id": str(document_id), "page_number": 1, "content_preview": "Sample chunk content."}]

    # LLM response cites the REAL chunk (1) AND an invented chunk (2)
    llm_response = (
        "Real ref [Source: 1] "
        "and fake ref [Source: 2]."
    )

    async def _mock_stream(_messages, **kwargs):
        yield {"content": llm_response, "model": "m", "provider": "p"}

    mock_gateway.stream_chat = _mock_stream

    request = RagRequest(query="test", document_id=document_id)
    chunks = [c async for c in svc.stream_chat(user_id, conversation_id, request, {"id": str(conversation_id), "user_id": user_id})]

    # Check chunks and citations
    text_chunks = [c["content"] for c in chunks if c.get("type") == "chunk"]
    assert "could not verify" in "".join(text_chunks)
    assert "Evidence only" in "".join(text_chunks)
    assert "fake ref" not in "".join(text_chunks)

    # Only the real citation should have been passed to the repo
    mock_message_repo.persist_verified_answer.assert_called_once()
    persisted = mock_message_repo.persist_verified_answer.call_args.kwargs["citations"]
    persisted_chunk_ids = {str(c["chunk_id"]) for c in persisted}
    assert str(real_chunk_id) in persisted_chunk_ids, "real citation must be persisted"
    assert str(fake_chunk_id) not in persisted_chunk_ids, (
        "hallucinated citation must NOT be persisted"
    )


# ---------------------------------------------------------------------------
# 2. Conversation ownership — another user's conversation is rejected
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
@patch("app.services.rag_service.message_repository")
@patch("app.services.rag_service.retrieval_service")
@patch("app.services.rag_service.gateway")
async def test_unauthorized_conversation_raises(
    mock_gateway,
    mock_retrieval,
    mock_message_repo,
    svc: RagService,
):
    """
    When the conversation does not belong to the authenticated user,
    stream_chat must raise ValueError before any LLM call or DB write.
    """
    user_id = str(uuid.uuid4())
    conversation_id = uuid.uuid4()

    # Simulate repository returning None (conversation exists but owned by
    # a different user — the repo filters by user_id).

    request = RagRequest(query="hack", document_id=uuid.uuid4())

    with pytest.raises(ValueError, match="not found or unauthorized"):
        async for _ in svc.stream_chat(user_id, conversation_id, request, None):
            pass

    # Ensure no LLM call and no DB write happened
    mock_gateway.stream_chat.assert_not_called()
    mock_message_repo.create_message.assert_not_called()
    mock_message_repo.persist_verified_answer.assert_not_called()


# ---------------------------------------------------------------------------
# 3. Groq 4xx does NOT fall back to Gemini
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_groq_4xx_no_gemini_fallback():
    """
    Gateway reports sanitized Groq 4xx reasons without calling Gemini.
    Covers: 400 Bad Request, 401 Unauthorized, 403 Forbidden, 422 Unprocessable.
    """
    try:
        from groq import APIStatusError as GroqAPIStatusError
    except ImportError:
        pytest.skip("groq package not installed")

    import httpx

    from app.ai.gateway import AIGateway, GenerationFailure

    for status_code, expected in {
        400: "provider_request_rejected", 401: "provider_authentication",
        403: "provider_permission", 422: "provider_request_rejected",
    }.items():
        gw = AIGateway()
        gw.provider = "groq"
        gw.gemini_api_key = "fake-gemini-key"
        gw.groq_api_key = "fake-groq-key"
        gw.groq_client = MagicMock()  # groq client exists so primary path is attempted

        # GroqAPIStatusError requires a Request to be bound to the Response.
        request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
        response = httpx.Response(status_code, request=request)
        groq_error = GroqAPIStatusError(
            message=f"Test {status_code}",
            response=response,
            body={},
        )

        # _stream_groq is an async generator; make it raise on first next() call.
        async def _raising_stream(*args, **kwargs):
            raise groq_error
            yield  # pragma: no cover — ensures it is typed as an async generator

        with patch.object(gw, "_stream_groq", new=_raising_stream):
            with patch.object(gw, "_stream_gemini") as mock_gemini:
                with pytest.raises(GenerationFailure) as error:
                    async for _ in gw.stream_chat([{"role": "user", "content": "hi"}]):
                        pass
                assert error.value.reason == expected
                mock_gemini.assert_not_called()


# ---------------------------------------------------------------------------
# 4. Grounded answering — empty retrieval results -> no-information prompt
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
@pytest.mark.parametrize("retry_after", ["1", "30"])
async def test_bge_groq_rate_limit_releases_tokens_without_retry(monkeypatch, retry_after):
    import asyncio
    import httpx
    from app.ai import gateway as gateway_module

    groq = pytest.importorskip("groq")
    model = gateway_module.QUALIFIED_GROQ_MODEL
    monkeypatch.setattr(gateway_module.settings, "embedding_provider", "bge")
    monkeypatch.setattr(gateway_module.settings, "provider_free_budgets", {
        f"groq/{model}": {"tokens_per_minute": 6400},
    })
    reserve = MagicMock(return_value="receipt")
    settle = MagicMock()
    monkeypatch.setattr(gateway_module, "reserve_provider", reserve)
    monkeypatch.setattr(gateway_module, "settle_provider", settle)
    monkeypatch.setattr(gateway_module, "permits_inference", MagicMock(return_value=True))
    gw = gateway_module.AIGateway()
    gw.groq_client = MagicMock()
    gw._groq_client_loop = asyncio.get_running_loop()
    response = httpx.Response(429, headers={"Retry-After": retry_after}, request=httpx.Request(
        "POST", "https://api.groq.com/openai/v1/chat/completions",
    ))
    create = gw.groq_client.chat.completions.with_streaming_response.create
    create.return_value.__aenter__.side_effect = groq.RateLimitError(
        "Private provider error detail", response=response, body={"code": "rate_limit_exceeded"},
    )

    with pytest.raises(groq.RateLimitError):
        [item async for item in gw._stream_groq(
            [{"role": "user", "content": "Synthetic fixture"}], model=model, user_id="test-owner", output_tokens=896,
        )]
    create.assert_called_once()
    assert create.call_args.kwargs["max_completion_tokens"] == 896
    reserve.assert_called_once_with("groq", model, 993, user_id="test-owner")
    settle.assert_called_once_with("receipt", 0, rejected=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("revoked_during_reservation", [False, True])
async def test_consent_denial_never_charges_a_dispatch(monkeypatch, revoked_during_reservation):
    import asyncio
    from app.ai import gateway as gateway_module

    model = gateway_module.QUALIFIED_GROQ_MODEL
    monkeypatch.setattr(gateway_module.settings, "embedding_provider", "bge")
    monkeypatch.setattr(gateway_module.settings, "provider_free_budgets", {f"groq/{model}": {"tokens_per_minute": 6400}})
    reserve = MagicMock(return_value="receipt")
    settle = MagicMock()
    monkeypatch.setattr(gateway_module, "reserve_provider", reserve)
    monkeypatch.setattr(gateway_module, "settle_provider", settle)
    monkeypatch.setattr(gateway_module, "permits_inference",
                        MagicMock(side_effect=[True, False] if revoked_during_reservation else [False]))
    gw = gateway_module.AIGateway()
    gw.groq_client = MagicMock()
    gw._groq_client_loop = asyncio.get_running_loop()
    with pytest.raises(gateway_module.GenerationFailure) as failure:
        [item async for item in gw._stream_groq(
            [{"role": "user", "content": "Synthetic fixture"}], model=model, user_id="test-owner",
        )]
    assert failure.value.reason == "inference_authorization_required"
    if revoked_during_reservation:
        reserve.assert_called_once()
        settle.assert_called_once_with("receipt", 0, dispatched=False)
    else:
        reserve.assert_not_called()
        settle.assert_not_called()
    gw.groq_client.chat.completions.with_streaming_response.create.assert_not_called()


@pytest.mark.parametrize("dependency_failure", [False, True])
@pytest.mark.asyncio
@patch("app.services.rag_service.message_repository")
@patch("app.services.rag_service.retrieval_service")
@patch("app.services.rag_service.gateway")
async def test_no_verified_evidence_does_not_call_gateway(
    mock_gateway,
    mock_retrieval,
    mock_message_repo,
    svc: RagService,
    dependency_failure,
):
    user_id = str(uuid.uuid4())
    conversation_id = uuid.uuid4()
    mock_retrieval.search.return_value = _make_search_response([])
    if dependency_failure:
        mock_retrieval.search.side_effect = EvidenceUnavailable("private dependency detail")

    request = RagRequest(query="What can you verify?")
    events = [event async for event in svc.stream_chat(
        user_id, conversation_id, request, {"id": str(conversation_id), "user_id": user_id}
    )]

    expected = (
        "Verified document evidence is temporarily unavailable." if dependency_failure
        else "I couldn't find verified evidence in the provided documents."
    )
    assert events[0] == {"type": "progress", "stage": "searching"}
    if dependency_failure:
        assert events[1] == {"type": "error", "code": "evidence_unavailable", "error": expected}
        mock_message_repo.persist_verified_answer.assert_not_called()
    else:
        assert events[1] == {"type": "chunk", "content": expected}
        mock_message_repo.persist_verified_answer.assert_called_once()
    mock_gateway.stream_chat.assert_not_called()


@pytest.mark.asyncio
@patch("app.services.rag_service.chunk_repository")
@patch("app.services.rag_service.message_repository")
@patch("app.services.rag_service.retrieval_service")
@patch("app.services.rag_service.gateway")
@pytest.mark.parametrize("reason,message", [
    ("provider_rate_limit", "Groq is rate limiting chat."),
    ("application_quota", "The application's chat capacity for this minute was reached."),
    ("application_daily_limit", "The application's daily chat budget was reached."),
    ("provider_daily_limit", "Groq's daily chat limit was reached."),
])
async def test_rate_limit_event_is_actionable_and_not_saved_as_answer(
    mock_gateway, mock_retrieval, mock_messages, mock_chunks, svc, reason, message,
):
    from app.ai.gateway import GenerationFailure

    user_id, conversation_id, document_id, chunk_id = (uuid.uuid4() for _ in range(4))
    mock_messages.list_messages_for_conversation.return_value = []
    mock_retrieval.search.return_value = _make_search_response([_make_search_result(chunk_id, document_id)])
    mock_chunks.get_chunks_by_ids.return_value = [{
        "id": str(chunk_id), "document_id": str(document_id), "page_number": 1,
        "content_preview": "Sample chunk content.",
    }]

    async def throttled(_messages, **kwargs):
        raise GenerationFailure(reason, retry_after=25)
        yield

    mock_gateway.stream_chat = throttled
    request = RagRequest(query="What does the document say?", document_id=document_id)
    events = [event async for event in svc.stream_chat(
        str(user_id), conversation_id, request, {"id": str(conversation_id), "user_id": str(user_id)},
    )]

    assert events[-1] == {
        "type": "error", "error": message, "code": reason, "retry_after": 25,
    }
    assert not any(event["type"] in {"chunk", "citations"} for event in events)
    mock_messages.persist_verified_answer.assert_not_called()
    mock_messages.create_message.assert_not_called()


@pytest.mark.asyncio
@patch("app.services.rag_service.message_repository")
@patch("app.services.rag_service.retrieval_service")
@patch("app.services.rag_service.gateway")
async def test_streaming_failure_no_assistant_message(
    mock_gateway,
    mock_retrieval,
    mock_message_repo,
    svc: RagService,
):
    """
    If the LLM streaming raises an exception partway through, the service
    must NOT persist a completed assistant message with error text in it.
    """
    user_id = str(uuid.uuid4())
    conversation_id = uuid.uuid4()
    mock_message_repo.list_messages_for_conversation.return_value = []
    mock_retrieval.search.return_value = _make_search_response([_make_search_result(uuid.uuid4(), uuid.uuid4())])

    async def _failing_stream(messages, **kwargs):
        yield {"content": "partial...", "model": "m", "provider": "p"}
        raise RuntimeError("LLM network failure")

    mock_gateway.stream_chat = _failing_stream

    request = RagRequest(query="anything", document_id=None)
    with patch(
        "app.services.rag_service.chunk_repository.get_chunks_by_ids", return_value=[]
    ):
        chunks = [c async for c in svc.stream_chat(
            user_id, conversation_id, request, {"id": str(conversation_id), "user_id": user_id}
        )]

    assert chunks[-1]["code"] == "provider_unavailable"
    assert not any(chunk["type"] in {"chunk", "citations"} for chunk in chunks)
    mock_message_repo.create_message.assert_not_called()
    mock_message_repo.persist_verified_answer.assert_not_called()
