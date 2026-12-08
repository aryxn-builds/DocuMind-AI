import json
import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from postgrest.exceptions import APIError
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.security import get_current_user
from app.repositories import citation_repository, conversation_repository, document_repository, job_repository, message_repository
from app.schemas.chat import (
    ConversationCreate,
    ConversationResponse,
    RagRequest,
    SearchRequest,
    SearchResponse,
)
from app.services.quota_service import acquire_stream, admit_request, groq_budget_ready, release_stream
from app.services.rag_service import rag_service
from app.services.retrieval_service import EvidenceUnavailable, retrieval_service
from app.services.inference_authorization import permits_inference

logger = logging.getLogger(__name__)

router = APIRouter()


def require_model_pipeline(user_id: str, *, generation: bool = False) -> None:
    allowed = settings.allow_legacy_model_pipeline
    if settings.embedding_provider == "bge":
        allowed = settings.bge_allow_chat and settings.quota_enabled
        if generation:
            allowed = allowed and groq_budget_ready() and settings.groq_document_scope == "authorized_documents"
        if allowed:
            try:
                allowed = job_repository.bge_member(user_id)
            except Exception:
                raise HTTPException(503, "Document access is temporarily unavailable.") from None
    if not allowed:
        raise HTTPException(503, "Document search and chat are temporarily unavailable.")
    if generation and settings.embedding_provider == "bge":
        try:
            authorized = permits_inference(user_id)
        except Exception:
            raise HTTPException(503, "Inference authorization is temporarily unavailable.") from None
        if not authorized:
            raise HTTPException(403, "Review and allow Groq inference in External inference settings to start chat.")


def require_owned_document(document_id: uuid.UUID, user_id: str) -> None:
    document = document_repository.get_document_by_id(document_id, user_id)
    if not document or document.get("status") != "ready":
        raise HTTPException(404, "Document not found")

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
        citations = citations_by_msg.get(msg["id"], [])
        metadata = msg.get("metadata") or {}
        order = {cid: index for index, cid in enumerate(metadata.get("verified_source_ids") or [])}
        if order:
            citations.sort(key=lambda citation: order.get(str(citation["chunk_id"]), len(order)))
        msg["citations"] = citations
        for key in ("provider", "model", "tokens_used"):
            msg[key] = metadata.get(key)

    convo["messages"] = messages_data
    return convo

@router.post("/search", response_model=SearchResponse)
def semantic_search(
    request: SearchRequest,
    user_id: str = Depends(get_current_user)
):
    require_model_pipeline(user_id)
    admit_request("search", user_id)
    try:
        return retrieval_service.search(user_id, request)
    except EvidenceUnavailable:
        raise HTTPException(status_code=503, detail="Document evidence is temporarily unavailable.") from None
    except Exception as exc:
        logger.error("search.failed error_type=%s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Search is temporarily unavailable.") from None

@router.post("/conversations/{conversation_id}/messages")
async def send_message_stream(
    conversation_id: uuid.UUID,
    request: RagRequest,
    user_id: str = Depends(get_current_user)
):
    await run_in_threadpool(require_model_pipeline, user_id, generation=True)
    convo = await run_in_threadpool(conversation_repository.get_conversation_by_id, conversation_id, user_id)
    if not convo:
        raise HTTPException(status_code=404, detail="Conversation not found")

    if convo.get("document_id"):
        document_id = uuid.UUID(convo["document_id"])
        if request.document_id is not None and request.document_id != document_id:
            raise HTTPException(404, "Document not found")
        await run_in_threadpool(require_owned_document, document_id, user_id)
        request = request.model_copy(update={"document_id": document_id})
    elif request.document_id is not None:
        await run_in_threadpool(require_owned_document, request.document_id, user_id)

    await run_in_threadpool(admit_request, "chat", user_id)
    lease = await run_in_threadpool(acquire_stream, user_id)

    async def generate_sse():
        import time
        t_start = time.perf_counter()
        first_sse = True
        try:
            async for data_item in rag_service.stream_chat(user_id, conversation_id, request, convo):
                if first_sse and data_item.get("type") == "chunk":
                    logger.info(f"[PERF_CHAT] first_validated_content_ms={int((time.perf_counter() - t_start) * 1000)}")
                    first_sse = False
                data = json.dumps(data_item)
                yield f"data: {data}\n\n"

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
            logger.error("rag.stream_failed error_type=%s", type(e).__name__)
            error_data = json.dumps({"error": "Generation failed. Please try again."})
            yield f"data: {error_data}\n\n"
        finally:
            if lease:
                await run_in_threadpool(release_stream, lease)

    return StreamingResponse(
        generate_sse(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
