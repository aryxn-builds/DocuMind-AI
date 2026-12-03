"""
DocuMind AI — Citation Repository.
"""

from __future__ import annotations

import logging
import uuid

from supabase import Client, create_client

from app.core.config import settings

logger = logging.getLogger(__name__)

TABLE = "citations"

def _client() -> Client:
    """Returns a Supabase client using the service-role key for DB access."""
    return create_client(settings.supabase_url, settings.supabase_service_role_key)

def create_citations(
    user_id: str,
    citations_data: list[dict]
) -> list[dict]:
    """
    Bulk inserts citations. 
    citations_data should include: message_id, document_id, chunk_id, page_number, excerpt, relevance_score.
    """
    if not citations_data:
        return []

    records = []
    for data in citations_data:
        record = {
            "id": str(uuid.uuid4()),
            "user_id": user_id,
            "message_id": str(data["message_id"]),
            "document_id": str(data["document_id"]),
            "document_chunk_id": str(data["chunk_id"]),
            "page_number": data.get("page_number"),
            "excerpt": data.get("excerpt", ""),
            "relevance_score": data.get("relevance_score", 0.0)
        }
        records.append(record)

    response = _client().table(TABLE).insert(records).execute()
    return getattr(response, "data", []) or []

def get_citations_for_message(message_id: uuid.UUID, user_id: str) -> list[dict]:
    """Read one message through the same document and chunk authorization."""
    return get_citations_for_messages([message_id], user_id)

def get_citations_for_messages(
    message_ids: list[uuid.UUID], user_id: str, *, document_id: str | None = None,
) -> list[dict]:
    """Read citations only when their document and chunk remain visible to this owner."""
    if not message_ids:
        return []
        
    query = (
        _client()
        .table(TABLE)
        .select("*, document:documents!inner(id), chunk:document_chunks!inner(document_id)")
        .in_("message_id", [str(mid) for mid in message_ids])
        .eq("user_id", user_id)
        .eq("document.user_id", user_id)
        .neq("document.status", "deleting")
        .eq("chunk.user_id", user_id)
    )
    if document_id is not None:
        query = query.eq("document_id", document_id)
    return [
        row for row in query.execute().data
        if row["document_id"] == row["chunk"]["document_id"]
    ]
