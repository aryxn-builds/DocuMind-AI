import asyncio
import json
import logging
import uuid
import time
from contextlib import aclosing
from threading import BoundedSemaphore

import anyio

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from postgrest.exceptions import APIError

from app.core.backend_io import blocking_io
from app.core.chat_diagnostics import chat_stage, correlation_id, request_correlation
from app.core.security import get_current_user
from app.repositories import citation_repository, conversation_repository, document_repository, message_repository
from app.schemas.chat import (
    ConversationCreate,
    ConversationResponse,
    RagRequest,
    SearchRequest,
    SearchResponse,
)
from app.core.config import settings
from app.services.quota_service import acquire_stream, admit_request, QuotaDenied, release_stream
from app.services.rag_service import rag_service
from app.services.retrieval_service import retrieval_service

logger = logging.getLogger(__name__)

router = APIRouter()

_streams = BoundedSemaphore(settings.chat_stream_slots)


def require_owned_document(document_id: uuid.UUID, user_id: str) -> None:
    """Use one owner-scoped lookup and return a uniform error for unavailable documents."""
    document = document_repository.get_document_by_id(document_id, user_id)
    if not document or document.get("status") == "deleting":
        raise HTTPException(404, "Document not found")


async def stream_slot(user_id: str = Depends(get_current_user), *, request: Request = None):
    if not _streams.acquire(blocking=False):
        raise HTTPException(429, "Chat is busy. Try again shortly.", headers={"Retry-After": "2"})
    lease = None
    try:
        token = correlation_id.set(request_correlation(request) if request is not None else "-")
        try:
            with chat_stage("quota_reservation"):
                await blocking_io(admit_request, "chat", user_id)
                lease = await blocking_io(acquire_stream, user_id)
        finally:
            correlation_id.reset(token)
        yield
    finally:
        _streams.release()
        if lease is not None:
            with anyio.CancelScope(shield=True):
                await blocking_io(release_stream, lease)


@router.post("/conversations", response_model=ConversationResponse)
def create_conversation(
    request: ConversationCreate,
    user_id: str = Depends(get_current_user)
):
    title = request.title or "New Conversation"

    if request.document_id is not None:
        require_owned_document(request.document_id, user_id)
    try:
        convo_data = conversation_repository.create_conversation(
            user_id=user_id, title=title, document_id=request.document_id,
        )
    except APIError as exc:
        if request.document_id is not None and exc.code == "23503":
            raise HTTPException(404, "Document not found") from exc
        raise

    convo_data["messages"] = []
    return convo_data

@router.get("/conversations", response_model=list[ConversationResponse])
def list_conversations(
    document_id: uuid.UUID | None = None,
    user_id: str = Depends(get_current_user)
):
    return conversation_repository.list_conversations(
        user_id, document_id=str(document_id) if document_id is not None else None,
    )

@router.get("/conversations/{conversation_id}", response_model=ConversationResponse)
def get_conversation(
    conversation_id: uuid.UUID,
    user_id: str = Depends(get_current_user)
):
    convo = conversation_repository.get_conversation_by_id(conversation_id, user_id)
    if not convo:
        raise HTTPException(status_code=404, detail="Conversation not found")

    messages_data = message_repository.list_messages_for_conversation(conversation_id, user_id)

    assistant_msg_ids = [uuid.UUID(msg["id"]) for msg in messages_data if msg["role"] == "assistant"]
    all_citations = citation_repository.get_citations_for_messages(
        assistant_msg_ids, user_id, document_id=convo.get("document_id"),
    )
    
    citations_by_msg = {}
    for c in all_citations:
        # Remap DB column document_chunk_id → chunk_id to match CitationResponse schema.
        # The DB stores chunk_id as document_chunk_id; without this remap Pydantic would
        # raise a ResponseValidationError and citations would be silently dropped on refresh.
        if "document_chunk_id" in c and "chunk_id" not in c:
            c["chunk_id"] = c.pop("document_chunk_id")
        citations_by_msg.setdefault(c["message_id"], []).append(c)

    for msg in messages_data:
        msg["citations"] = citations_by_msg.get(msg["id"], [])

    convo["messages"] = messages_data
    return convo

@router.post("/search", response_model=SearchResponse)
def semantic_search(
    request: SearchRequest,
    user_id: str = Depends(get_current_user)
):
    admit_request("search", user_id)
    try:
        return retrieval_service.search(user_id, request)
    except QuotaDenied as e:
        if e.retry_after:
            raise HTTPException(429, "Embedding quota reached.", headers={"Retry-After": str(e.retry_after)}) from e
        raise HTTPException(503, "Embedding is temporarily unavailable.") from e
    except Exception as e:
        logger.warning("search.failed error_type=%s", type(e).__name__)
        raise HTTPException(status_code=503, detail="Search is temporarily unavailable.") from e

@router.post("/conversations/{conversation_id}/messages")
async def send_message_stream(
    conversation_id: uuid.UUID,
    request: RagRequest,
    http_request: Request,
    user_id: str = Depends(get_current_user),
    _slot: None = Depends(stream_slot)
):
    t_start = time.perf_counter()
    trace_id = request_correlation(http_request)
    token = correlation_id.set(trace_id)
    try:
        with chat_stage("document_scope"):
            convo = await blocking_io(conversation_repository.get_conversation_by_id, conversation_id, user_id)
            if not convo:
                raise HTTPException(status_code=404, detail="Conversation not found")
            if convo.get("document_id"):
                document_id = uuid.UUID(convo["document_id"])
                if request.document_id is not None and request.document_id != document_id:
                    raise HTTPException(404, "Document not found")
                request = request.model_copy(update={"document_id": document_id})
            elif request.document_id is not None:
                await blocking_io(require_owned_document, request.document_id, user_id)
    finally:
        correlation_id.reset(token)

    async def generate_sse():
        first_sse = True
        token = correlation_id.set(trace_id)
        try:
            async with asyncio.timeout(settings.chat_deadline_seconds + 35):
                async with aclosing(rag_service.stream_chat(user_id, conversation_id, request, convo)) as items:
                    async for data_item in items:
                        if first_sse:
                            logger.info(f"[PERF_CHAT] first_sse_sent_ms={int((time.perf_counter() - t_start) * 1000)}")
                            first_sse = False
                        data = json.dumps(data_item)
                        yield f"data: {data}\n\n"
                        if "error" in data_item:
                            return


            logger.info(f"[PERF_CHAT] stream_completed_ms={int((time.perf_counter() - t_start) * 1000)}")
            # Signal successful completion
            yield "data: [DONE]\n\n"
        except ValueError as e:
            # Authorization / validation failures — report but do not retry
            logger.warning("rag.request_rejected error_type=%s", type(e).__name__)
            error_data = json.dumps({"error": "Request could not be processed."})
            yield f"data: {error_data}\n\n"
        except GeneratorExit:
            # Client disconnected cleanly — nothing to yield, just log and exit.
            logger.info(f"[PERF_CHAT] client_disconnected_ms={int((time.perf_counter() - t_start) * 1000)}")
        except Exception as e:
            logger.warning("chat.stream_failed error_type=%s", type(e).__name__)
            error_data = json.dumps({"error": "Generation failed. Please try again."})
            yield f"data: {error_data}\n\n"
        finally:
            correlation_id.reset(token)

    return StreamingResponse(
        generate_sse(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
