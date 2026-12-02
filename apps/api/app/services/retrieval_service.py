"""
DocuMind AI — Retrieval Service.
"""

from __future__ import annotations

import logging
import time
import uuid

from qdrant_client.http import models as qmodels

from app.ai.embedding_service import EmbeddingService
from app.ai.qdrant_service import QdrantService
from app.repositories import document_repository
from app.schemas.chat import SearchRequest, SearchResponse, SearchResult
from app.services.query_cache import query_cache

logger = logging.getLogger(__name__)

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

        published = document_repository.ready_vector_generations(user_id, request.document_id)
        if not published:
            return SearchResponse(results=[], query_time_ms=(time.time() - start_time) * 1000)

        # 1. Embed the query
        embedded_at = time.perf_counter()
        query_vector = query_cache.get_or_embed(
            user_id, self.embedding_service.model_name, request.query, self.embedding_service.embed_query,
        )
        logger.info("retrieval.embedding elapsed_ms=%.2f", (time.perf_counter() - embedded_at) * 1000)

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

        new_generations = [row["ingestion_generation"] for row in published if row["ingestion_generation"]]
        legacy_documents = [row["id"] for row in published if not row["ingestion_generation"]]
        published_filters = []
        if new_generations:
            published_filters.append(qmodels.FieldCondition(
                key="ingestion_generation", match=qmodels.MatchAny(any=new_generations),
            ))
        if legacy_documents:
            published_filters.append(qmodels.Filter(must=[
                qmodels.FieldCondition(key="document_id", match=qmodels.MatchAny(any=legacy_documents)),
                qmodels.IsEmptyCondition(is_empty=qmodels.PayloadField(key="ingestion_generation")),
            ]))
        search_filter = qmodels.Filter(must=must_conditions, should=published_filters)

        # 3. Search Qdrant
        self.qdrant_service._initialize()
        if not self.qdrant_service.client:
            raise RuntimeError("Qdrant client is not available")

        vector_started = time.perf_counter()
        search_response = self.qdrant_service.client.query_points(
            collection_name=self.qdrant_service.COLLECTION_NAME,
            query=query_vector,
            query_filter=search_filter,
            limit=request.top_k,
            score_threshold=request.similarity_threshold,
            with_payload=["chunk_id", "document_id", "chunk_type", "page_number", "content_preview"],
        )
        logger.info("retrieval.vector elapsed_ms=%.2f", (time.perf_counter() - vector_started) * 1000)

        # 4. Normalize results
        results = []
        for scored_point in search_response.points:
            payload = scored_point.payload or {}
            result = SearchResult(
                chunk_id=uuid.UUID(payload.get("chunk_id", str(scored_point.id))),
                document_id=uuid.UUID(payload.get("document_id")),
                chunk_type=payload.get("chunk_type", "text"),
                page_number=payload.get("page_number"),
                content=payload.get("content_preview", ""),
                relevance_score=scored_point.score
            )
            results.append(result)

        query_time_ms = (time.time() - start_time) * 1000

        return SearchResponse(
            results=results,
            query_time_ms=query_time_ms
        )

# Singleton instance
retrieval_service = RetrievalService()
