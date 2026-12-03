"""
DocuMind AI — Conversation Repository.
"""

from __future__ import annotations

import logging
import uuid

from supabase import Client, create_client

from app.core.config import settings

logger = logging.getLogger(__name__)

TABLE = "conversations"


def _visible_conversations(user_id: str):
    """Scope the base row and embedded metadata in one PostgREST operation."""
    return (
        _client().table(TABLE)
        .select("*, document:documents!conversations_document_id_fkey(id,original_filename)")
        .eq("user_id", user_id)
        .eq("document.user_id", user_id)
        .neq("document.status", "deleting")
    )


def _with_document_filename(row: dict) -> dict:
    document = row.pop("document", None)
    row["document_filename"] = document["original_filename"] if document else None
    return row


def _client() -> Client:
    """Returns a Supabase client using the service-role key for DB access."""
    return create_client(settings.supabase_url, settings.supabase_service_role_key)

def create_conversation(
    *,
    user_id: str,
    title: str = "New Conversation",
    document_id: uuid.UUID | None = None
) -> dict:
    """Creates a new conversation for the user."""
    
    conversation_id = str(uuid.uuid4())
    record = {
        "id": conversation_id,
        "user_id": user_id,
        "title": title,
        "document_id": str(document_id) if document_id else None
    }

    response = _client().table(TABLE).insert(record).execute()
    if not getattr(response, "data", None):
        raise RuntimeError("Failed to insert conversation record")

    return getattr(response, "data", [None])[0]

def get_conversation_by_id(conversation_id: uuid.UUID, user_id: str) -> dict | None:
    """Fetches a conversation by ID, strictly filtered by user_id."""
    response = (
        _visible_conversations(user_id)
        .eq("id", str(conversation_id))
        .maybe_single()
        .execute()
    )
    # maybe_single() returns response.data as a single dict or None, never a list.
    row = getattr(response, "data", None)
    if row is None or (row["document_id"] is not None and row["document"] is None):
        return None
    return _with_document_filename(row)

def list_conversations(user_id: str, document_id: str | None = None, limit: int = 50) -> list[dict]:
    """Lists recent conversations for a user."""
    query = _visible_conversations(user_id)
    
    if document_id:
        query = query.eq("document_id", document_id)
        
    response = (
        query
        .order("updated_at", desc=True)
        .limit(limit)
        .execute()
    )
    return [
        _with_document_filename(row) for row in response.data
        if row["document_id"] is None or row["document"] is not None
    ]

def update_conversation_timestamp_and_title(conversation_id: uuid.UUID, user_id: str, title: str | None = None) -> None:
    """Updates the updated_at timestamp, and optionally the title."""
    from datetime import datetime, timezone
    
    updates = {"updated_at": datetime.now(timezone.utc).isoformat()}
    if title:
        updates["title"] = title
        
    _client().table(TABLE).update(updates).eq("id", str(conversation_id)).eq("user_id", user_id).execute()
