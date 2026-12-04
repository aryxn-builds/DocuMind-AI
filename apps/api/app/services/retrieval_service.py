"""
DocuMind AI — Retrieval Service.
"""

from __future__ import annotations

import logging
import math
import time
import uuid

from qdrant_client.http import models as qmodels

from app.ai.embedding_service import EmbeddingService
from app.ai.qdrant_service import QdrantService
from app.repositories import chunk_repository
from app.schemas.chat import SearchRequest, SearchResponse, SearchResult

logger = logging.getLogger(__name__)

class EvidenceUnavailable(RuntimeError):
    """Authoritative document evidence could not be checked."""


class RetrievalService:
    def __init__(self):
        self.qdrant_service = QdrantService()
        self.embedding_service = EmbeddingService()

    def search(self, user_id: str, request: SearchRequest) -> SearchResponse:
        """
        Executes a semantic search against Qdrant.
        Mandatory user_id filter ensures strict multi-tenant isolation.
        """
        start_time = time.time()

        # 1. Embed the query
        query_vector = self.embedding_service.embed_query(request.query)

        # 2. Build filters
        # MUST include user_id to enforce isolation
        must_conditions = [
            qmodels.FieldCondition(
                key="user_id",
                match=qmodels.MatchValue(value=user_id)
            )
        ]

        if request.document_id:
            must_conditions.append(
                qmodels.FieldCondition(
                    key="document_id",
                    match=qmodels.MatchValue(value=str(request.document_id))
                )
            )

        if request.page_numbers:
            must_conditions.append(
                qmodels.FieldCondition(
                    key="page_number",
                    match=qmodels.MatchAny(any=request.page_numbers)
                )
            )

        search_filter = qmodels.Filter(must=must_conditions)

        # 3. Search Qdrant
        self.qdrant_service._initialize()
        if not self.qdrant_service.client:
            raise RuntimeError("Qdrant client is not available")

        search_response = self.qdrant_service.client.query_points(
            collection_name=self.qdrant_service.COLLECTION_NAME,
            query=query_vector,
            query_filter=search_filter,
            limit=min(3 * request.top_k, 100),
            score_threshold=request.similarity_threshold,
            with_payload=True
        )

        # The index proposes identities and scores. All returned metadata and
        # content come from the authoritative database.
        candidates = []
        for point in search_response.points:
            payload = point.payload or {}
            try:
                point_id = str(uuid.UUID(str(point.id)))
                chunk_id = str(uuid.UUID(str(payload.get("chunk_id"))))
                document_id = str(uuid.UUID(str(payload.get("document_id"))))
            except ValueError:
                continue
            if (
                point_id == chunk_id
                and payload.get("user_id") == user_id
                and (request.document_id is None or document_id == str(request.document_id))
                and math.isfinite(point.score)
            ):
                candidates.append((chunk_id, document_id, payload.get("ingestion_generation"), point.score))

        try:
            rows = chunk_repository.get_chunks_by_ids(
                list(dict.fromkeys(chunk_id for chunk_id, _, _, _ in candidates)), user_id
            )
        except Exception as exc:
            logger.warning("retrieval.evidence_validation_failed error_type=%s", type(exc).__name__)
            raise EvidenceUnavailable("Document evidence is temporarily unavailable.") from None

        chunks = {row["id"]: row for row in rows}
        results = []
        seen = set()
        for chunk_id, document_id, generation, score in candidates:
            chunk = chunks.get(chunk_id)
            if (
                not chunk
                or chunk_id in seen
                or chunk.get("qdrant_point_id") != chunk_id
                or chunk.get("document_id") != document_id
                or chunk.get("ingestion_generation") != generation
                or (request.page_numbers and chunk.get("page_number") not in request.page_numbers)
                or not (chunk.get("content_preview") or "").strip()
            ):
                continue
            results.append(SearchResult(
                chunk_id=chunk_id,
                document_id=document_id,
                chunk_type=chunk["chunk_type"],
                page_number=chunk.get("page_number"),
                content=chunk["content_preview"],
                relevance_score=score,
            ))
            seen.add(chunk_id)
            if len(results) == request.top_k:
                break

        query_time_ms = (time.time() - start_time) * 1000

        return SearchResponse(
            results=results,
            query_time_ms=query_time_ms
        )

# Singleton instance
retrieval_service = RetrievalService()
