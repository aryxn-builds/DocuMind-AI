"""
DocuMind AI — Document Repository.

All database queries against the `documents` table are here.
Every query filters by user_id (from JWT sub) — RLS is a second layer,
not the primary ownership enforcement mechanism.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime

from supabase import Client
from fastapi import HTTPException

from app.core.backend_io import backend_client
from app.core.config import settings

logger = logging.getLogger(__name__)

TABLE = "documents"


def _client() -> Client:
    """Returns a Supabase client using the service-role key for DB access."""
    return backend_client()


def insert_document(
    *,
    document_id: uuid.UUID,
    user_id: str,
    title: str,
    original_filename: str,
    file_path: str,
    file_type: str,
    file_size_bytes: int,
    status: str = "pending",
) -> dict:
    """
    Inserts a new document record.
    Called by the signed-url endpoint before generating the upload URL.
    """
    record = {
        "id": str(document_id),
        "user_id": user_id,
        "title": title,
        "original_filename": original_filename,
        "file_path": file_path,
        "file_type": file_type,
        "file_size_bytes": file_size_bytes,
        "status": status,
    }

    if settings.quota_enabled and status == "pending":
        accepted = _client().rpc("create_budgeted_upload", {
            "p_document": record, "p_user_limit": settings.stored_documents_per_user,
            "p_bytes_limit": settings.declared_storage_global_bytes,
        }).execute().data
        if accepted is not True:
            raise HTTPException(429, "Document or reserved storage limit reached.")
        return record
    response = _client().table(TABLE).insert(record).execute()

    if not getattr(response, "data", None):
        raise RuntimeError(f"Failed to insert document record: {response}")

    logger.info(
        "document.inserted",
        extra={
            "user_id": user_id,
            "document_id": str(document_id),
            "file_type": file_type,
            "file_size_bytes": file_size_bytes,
        },
    )
    return getattr(response, "data", [None])[0]


def get_document_by_id(document_id: uuid.UUID, user_id: str) -> dict | None:
    """
    Fetches a document by ID, filtered strictly by user_id.
    Returns None if not found or not owned by this user (caller returns 404).
    """
    response = (
        _client()
        .table(TABLE)
        .select("*")
        .eq("id", str(document_id))
        .eq("user_id", user_id)
        .maybe_single()
        .execute()
    )
    return getattr(response, "data", [])


def update_document_status(
    document_id: uuid.UUID,
    user_id: str,
    status: str,
) -> dict | None:
    """Updates the status column of a document."""
    response = (
        _client()
        .table(TABLE)
        .update({"status": status})
        .eq("id", str(document_id))
        .eq("user_id", user_id)
        .execute()
    )
    return getattr(response, "data", [None])[0] if getattr(response, "data", []) else None


def update_document_metadata(
    document_id: uuid.UUID,
    user_id: str,
    metadata: dict,
) -> dict | None:
    """Updates the metadata columns of a document (e.g. page_count, processing_metadata)."""
    response = (
        _client()
        .table(TABLE)
        .update(metadata)
        .eq("id", str(document_id))
        .eq("user_id", user_id)
        .execute()
    )
    return getattr(response, "data", [None])[0] if getattr(response, "data", []) else None


def ready_vector_generations(user_id: str, document_id: uuid.UUID | None) -> list[dict]:
    """Published vector scopes for already-authorized documents."""
    client = _client()
    rows = []
    offset = 0
    while True:
        fields = "id,user_id,file_path,ingestion_generation"
        if settings.embedding_provider == "bge":
            fields += ",bge_generation"
        query = (client.table(TABLE).select(fields)
                 .eq("user_id", user_id).eq("status", "ready").order("id"))
        if document_id is not None:
            return query.eq("id", str(document_id)).limit(1).execute().data
        batch = query.range(offset, offset + 199).execute().data
        rows.extend(batch)
        if len(batch) < 200:
            return rows
        offset += len(batch)


def list_documents(
    user_id: str,
    status_filter: str | None = None,
    limit: int = 20,
    cursor: str | None = None,
) -> list[dict]:
    """List a user's documents in descending timestamp and ID order."""
    timestamp = None
    cursor_id = None
    if cursor is not None:
        raw_timestamp, separator, raw_id = cursor.partition("|")
        try:
            parsed = datetime.fromisoformat(raw_timestamp)
            if parsed.utcoffset() is None:
                raise ValueError("The cursor timestamp requires a timezone")
            timestamp = parsed.isoformat()
            if separator:
                cursor_id = uuid.UUID(raw_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid document cursor.") from exc

    query = (
        _client()
        .table(TABLE)
        .select("*")
        .eq("user_id", user_id)
        .order("created_at", desc=True)
        .order("id", desc=True)
        .limit(limit + 1)  # Fetch one extra to detect next page.
    )

    if status_filter:
        query = query.eq("status", status_filter)

    if cursor_id is not None:
        query = query.or_(
            f"created_at.lt.{timestamp},and(created_at.eq.{timestamp},id.lt.{cursor_id})"
        )
    elif timestamp is not None:
        query = query.lt("created_at", timestamp)

    response = query.execute()
    return getattr(response, "data", []) or []


def delete_document(document_id: uuid.UUID, user_id: str) -> bool:
    """
    Deletes the document record. Caller must have already deleted the
    Storage object before calling this.

    Returns True if a record was deleted, False otherwise.
    """
    response = (
        _client()
        .table(TABLE)
        .delete()
        .eq("id", str(document_id))
        .eq("user_id", user_id)
        .execute()
    )
    deleted = bool(getattr(response, "data", []))
    if deleted:
        logger.info(
            "document.deleted_from_db",
            extra={"user_id": user_id, "document_id": str(document_id)},
        )
    return deleted
