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
    model: str | None = None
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
    conversation_id: uuid.UUID, user_id: str, *, recent_limit: int | None = None,
) -> list[dict]:
    """Return chronological history, optionally restricted to the most recent turns."""
    query = (
        _client()
        .table(TABLE)
        .select("role,content" if recent_limit is not None else "*")
        .eq("conversation_id", str(conversation_id))
        .eq("user_id", user_id)
        .order("created_at", desc=recent_limit is not None)
    )
    if recent_limit is not None:
        return list(reversed(query.order("id", desc=True).limit(recent_limit).execute().data or []))
    return query.execute().data or []
