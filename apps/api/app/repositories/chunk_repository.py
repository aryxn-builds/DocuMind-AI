import logging

from supabase import Client

from app.ai.models import Chunk
from app.core.backend_io import backend_client

logger = logging.getLogger(__name__)

TABLE = "document_chunks"

def _client() -> Client:
    return backend_client()

def chunk_records(chunks: list[Chunk]) -> list[dict]:
    return [
        {
            "id": chunk.chunk_id,
            "chunk_index": chunk.chunk_index,
            "content_preview": chunk.content_preview,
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


def insert_chunks(chunks: list[Chunk]) -> None:
    """Legacy benchmark entry point for direct insertion of synthetic chunks."""
    if chunks:
        records = chunk_records(chunks)
        for chunk, record in zip(chunks, records, strict=True):
            record.update(document_id=chunk.document_id, user_id=chunk.user_id,
                          qdrant_point_id=chunk.chunk_id)
        _client().table(TABLE).insert(records).execute()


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
    """
    Fetch raw chunk metadata by IDs, asserting ownership via user_id.
    """
    if not chunk_ids:
        return []
    
    try:
        res = _client().table(TABLE).select("*").in_("id", chunk_ids).eq("user_id", user_id).execute()
        return res.data
    except Exception as e:
        logger.error(f"Failed to fetch chunks: {e}")
        return []

def get_document_summary(document_id: str, user_id: str) -> dict | None:
    """
    Fetches the hierarchical document summary chunk if it exists.
    """
    try:
        client = _client()
        doc = (client.table("documents").select("ingestion_generation").eq("id", document_id)
               .eq("user_id", user_id).eq("status", "ready").limit(1).execute().data)
        if not doc:
            return None
        query = (client.table(TABLE).select("*").eq("document_id", document_id)
                 .eq("user_id", user_id).eq("chunk_type", "document_summary"))
        generation = doc[0]["ingestion_generation"]
        query = query.eq("ingestion_generation", generation) if generation else query.is_("ingestion_generation", "null")
        res = query.limit(1).execute()
        return res.data[0] if res.data else None
    except Exception as e:
        logger.error(f"Failed to fetch document summary: {e}")
        return None
