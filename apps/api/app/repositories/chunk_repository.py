import logging

from supabase import Client

from app.ai.models import Chunk
from app.core.backend_io import backend_client
from app.core.config import settings
from app.services.storage_service import InvalidStoragePath, require_owned_document_path

logger = logging.getLogger(__name__)

TABLE = "document_chunks"


def overview_chunk_ids(document_id: str, user_id: str, generation: str | None) -> list[str]:
    """Select section anchors and spaced chunks from the published generation."""
    def query():
        scoped = (_client().table(TABLE)
                  .select("id,chunk_index,section:position_metadata->section_path")
                  .eq("document_id", document_id).eq("user_id", user_id))
        return (scoped.is_("ingestion_generation", "null") if generation is None
                else scoped.eq("ingestion_generation", generation))

    rows = query().order("chunk_index").order("id").limit(512).execute().data
    if len(rows) == 512:
        tail = query().order("chunk_index", desc=True).order("id", desc=True).limit(512).execute().data
        seen = {row["id"] for row in rows}
        rows.extend(row for row in reversed(tail) if row["id"] not in seen)
    if not rows:
        return []
    chosen = []
    section_groups = (
        ("abstract", "executive summary"), ("introduction", "background"), ("objective", "aims"),
        ("method", "approach"), ("result", "finding"), ("limitation", "discussion"), ("conclusion",),
    )
    for group in section_groups:
        for row in rows:
            if any(section in str(row.get("section") or "").lower() for section in group):
                chosen.append(row["id"])
                break
    chosen.extend(rows[round(i * (len(rows) - 1) / 8)]["id"] for i in range(9))
    return list(dict.fromkeys(chosen))

def _client() -> Client:
    return backend_client()

def chunk_records(chunks: list[Chunk]) -> list[dict]:
    return [
        {
            "id": chunk.chunk_id,
            "chunk_index": chunk.chunk_index,
            "content_preview": chunk.content[:1200],
            "chunk_type": chunk.chunk_type,
            "page_number": chunk.page_number,
            "position_metadata": {
                "section_path": chunk.section_path,
                "bbox": chunk.bbox.__dict__ if chunk.bbox else None,
                "table_data": chunk.table_data,
            },
        }
        for chunk in chunks
    ]


def migration_chunks(document_id: str, user_id: str, source_generation: str | None):
    """Page through exactly the canonical evidence of the authorized source generation."""
    cursor = None
    while True:
        query = (_client().table(TABLE).select("id,chunk_index,chunk_type,content_preview,page_number")
                 .eq("document_id", document_id).eq("user_id", user_id).order("id").limit(100))
        query = (query.is_("ingestion_generation", "null") if source_generation is None
                 else query.eq("ingestion_generation", source_generation))
        rows = (query.gt("id", cursor) if cursor else query).execute().data
        if not rows:
            return
        for row in rows:
            yield Chunk(chunk_id=row["id"], document_id=document_id, user_id=user_id,
                        chunk_index=row["chunk_index"], chunk_type=row["chunk_type"],
                        content=row["content_preview"] or "", page_number=row["page_number"])
        cursor = rows[-1]["id"]


def insert_chunks(chunks: list[Chunk]):
    if not chunks:
        return

    records = []
    for chunk in chunks:
        records.append({
            "id": chunk.chunk_id,
            "document_id": chunk.document_id,
            "user_id": chunk.user_id,
            "chunk_index": chunk.chunk_index,
            "content_preview": chunk.content_preview,
            "chunk_type": chunk.chunk_type,
            "page_number": chunk.page_number,
            "qdrant_point_id": chunk.chunk_id,
            "position_metadata": {
                "section_path": chunk.section_path,
                "bbox": chunk.bbox.__dict__ if chunk.bbox else None,
                "table_data": chunk.table_data,
            }
        })

    try:
        # In production, we'd batch these for very large documents.
        # For Phase 8 MVP, we do it in one shot.
        _client().table(TABLE).insert(records).execute()
    except Exception as e:
        logger.error(f"Failed to insert chunks into {TABLE}: {e}")
        raise

def delete_by_document(document_id: str, user_id: str):
    """
    Deletes all chunk metadata for a document. 
    user_id is required to enforce isolation.
    """
    if not user_id:
        raise ValueError("user_id is required for chunk deletion.")

    try:
        _client().table(TABLE).delete().eq("document_id", document_id).eq("user_id", user_id).execute()
    except Exception as e:
        logger.error(f"Failed to delete chunks for document {document_id}: {e}")
        raise

def get_chunks_by_ids(chunk_ids: list[str], user_id: str) -> list[dict]:
    """Load current chunk evidence and its authoritative parent in one request."""
    if not chunk_ids:
        return []
    document_fields = "id,user_id,title,status,file_path,ingestion_generation"
    if settings.embedding_provider == "bge":
        document_fields += ",bge_generation"
    response = (
        _client()
        .table(TABLE)
        .select(
            "id,document_id,user_id,qdrant_point_id,chunk_type,page_number,content_preview,ingestion_generation,"
            f"document:documents!inner({document_fields})"
        )
        .in_("id", chunk_ids)
        .eq("user_id", user_id)
        .eq("document.user_id", user_id)
        .eq("document.status", "ready")
        .execute()
    )
    verified = []
    for row in response.data:
        parent = row.get("document")
        if row.get("user_id") != user_id or not isinstance(parent, dict) or parent.get("status") != "ready":
            continue
        if row.get("ingestion_generation") != parent.get("ingestion_generation"):
            continue
        if settings.embedding_provider == "bge" and not parent.get("bge_generation"):
            continue
        try:
            require_owned_document_path(parent, user_id=user_id, document_id=row.get("document_id"))
        except InvalidStoragePath:
            continue
        verified.append(row)
    return verified
