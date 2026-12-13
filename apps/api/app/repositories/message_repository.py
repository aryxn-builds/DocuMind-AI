"""
DocuMind AI — Message Repository.
"""

from __future__ import annotations

import logging
import uuid

from supabase import Client

from app.core.backend_io import backend_client

logger = logging.getLogger(__name__)

TABLE = "messages"

def _client() -> Client:
    """Returns a Supabase client using the service-role key for DB access."""
    return backend_client()

def create_message(
    *,
    user_id: str,
    conversation_id: uuid.UUID,
    role: str,
    content: str,
    tokens_used: int | None = None,
    provider: str | None = None,
    model: str | None = None,
) -> dict:
    """Creates a new message in a conversation. Enforces user_id ownership."""
    message_id = str(uuid.uuid4())
    metadata = {}
    if tokens_used is not None:
        metadata["tokens_used"] = tokens_used
    if provider is not None:
        metadata["provider"] = provider
    if model is not None:
        metadata["model"] = model

    record = {
        "id": message_id,
        "conversation_id": str(conversation_id),
        "user_id": user_id,
        "role": role,
        "content": content,
        "metadata": metadata if metadata else None
    }

    response = _client().table(TABLE).insert(record).execute()
    if not getattr(response, "data", None):
        raise RuntimeError("Failed to insert message record")

    return getattr(response, "data", [None])[0]

def list_messages_for_conversation(
    conversation_id: uuid.UUID, user_id: str, *, latest: int | None = None,
) -> list[dict]:
    """Return owner-scoped messages in chronological order, optionally limited to recent turns."""
    query = (
        _client()
        .table(TABLE)
        .select("*" if latest is None else "id,role,content")
        .eq("conversation_id", str(conversation_id))
        .eq("user_id", user_id)
        .order("created_at", desc=latest is not None)
    )
    if latest is not None:
        query = query.limit(latest)
    rows = query.execute().data or []
    return rows if latest is None else rows[::-1]


def persist_verified_answer(
    *, user_id: str, conversation_id: uuid.UUID, content: str,
    provider: str, model: str, citations: list[dict], turn_id: uuid.UUID, question: str,
) -> None:
    _client().rpc("persist_verified_chat_turn", {
        "p_user": user_id,
        "p_conversation": str(conversation_id),
        "p_turn": str(turn_id),
        "p_question": question,
        "p_content": content,
        "p_metadata": {
            "provider": provider,
            "model": model,
            "verified_source_ids": [citation["chunk_id"] for citation in citations],
        },
        "p_citations": [
            {key: value for key, value in citation.items() if key != "filename"}
            for citation in citations
        ],
    }).execute()
