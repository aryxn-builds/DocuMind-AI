"""
DocuMind AI — Retrieval Service.
"""

from __future__ import annotations

import logging
import math
import time
import uuid
from collections import OrderedDict
from hashlib import sha256
from threading import Lock

from qdrant_client.http import models as qmodels

from app.ai.embedding_profile import BGE, bge_point_id
from app.ai.embedding_service import EmbeddingService, configured_embeddings
from app.ai.qdrant_service import QdrantService
from app.core.config import settings
from app.repositories import chunk_repository, document_repository
from app.schemas.chat import SearchRequest, SearchResponse, SearchResult
from app.services.redis_cache import LocalRedisCache, valid_vector, validated_candidates
from app.services.storage_service import InvalidStoragePath, require_owned_document_path

logger = logging.getLogger(__name__)

class EvidenceUnavailable(RuntimeError):
    """Authoritative document evidence could not be checked."""


class RetrievalService:
    def __init__(self):
        self.local_embeddings = settings.embedding_provider == "bge"
        self.qdrant_service = QdrantService(BGE) if self.local_embeddings else QdrantService()
        self.embedding_service = configured_embeddings() if self.local_embeddings else EmbeddingService()
        self._embeddings: OrderedDict[tuple[str, str, bytes], tuple[float, tuple[float, ...]]] = OrderedDict()
        self._embedding_lock = Lock()
        self._redis = (LocalRedisCache.connect(settings.redis_cache_url,
                       settings.redis_cache_signing_secret, settings.redis_cache_ttl_seconds)
                       if self.local_embeddings else None)

    def _query_vector(self, user_id: str, query: str) -> list[float]:
        limit = settings.query_cache_entries
        if not limit and not self._redis:
            return self.embedding_service.embed_query(query)
        key = (user_id, self.embedding_service.model_name, sha256(query.encode()).digest())
        now = time.monotonic()
        with self._embedding_lock:
            cached = self._embeddings.pop(key, None)
            if cached is not None and cached[0] > now:
                self._embeddings[key] = cached
                return list(cached[1])

        redis_key = (self._redis.key('embedding', [user_id, BGE.version, self.embedding_service.model_name, query])
                     if self._redis else None)
        vector = self._redis.get(redis_key) if redis_key else None
        if not valid_vector(vector, BGE.dimension):
            vector = self.embedding_service.embed_query(query)
            if redis_key and valid_vector(vector, BGE.dimension):
                self._redis.put(redis_key, vector)
        if limit:
            with self._embedding_lock:
                self._embeddings[key] = (time.monotonic() + settings.query_cache_ttl_seconds, tuple(vector))
                self._embeddings.move_to_end(key)
                while len(self._embeddings) > limit:
                    self._embeddings.popitem(last=False)
        return vector


    def search(self, user_id: str, request: SearchRequest, *, overview: bool = False) -> SearchResponse:
        """
        Executes a semantic search against Qdrant.
        Mandatory user_id filter ensures strict multi-tenant isolation.
        """
        start_time = time.perf_counter()

        try:
            ready_documents = document_repository.ready_vector_generations(user_id, request.document_id)
        except Exception as exc:
            logger.warning("retrieval.scope_validation_failed error_type=%s", type(exc).__name__)
            raise EvidenceUnavailable("Document evidence is temporarily unavailable.") from None

        authorized_generations = {}
        vector_generations = {}
        requested_id = str(request.document_id) if request.document_id is not None else None
        for document in ready_documents:
            document_id = str(document.get("id"))
            if requested_id is not None and document_id != requested_id:
                continue
            try:
                require_owned_document_path(document, user_id=user_id, document_id=document_id)
            except InvalidStoragePath:
                continue
            source_generation = document.get("ingestion_generation")
            vector_generation = document.get("bge_generation") if self.local_embeddings else source_generation
            if not self.local_embeddings or vector_generation:
                authorized_generations[document_id] = source_generation
                vector_generations[document_id] = vector_generation

        if not authorized_generations:
            return SearchResponse(results=[], query_time_ms=(time.perf_counter() - start_time) * 1000)

        if overview and requested_id and not request.page_numbers:
            generation = authorized_generations[requested_id]
            try:
                ids = chunk_repository.overview_chunk_ids(requested_id, user_id, generation)
                rows = chunk_repository.get_chunks_by_ids(ids, user_id)
            except Exception:
                raise EvidenceUnavailable("Document sections could not be verified.") from None
            by_id = {row["id"]: row for row in rows}
            results = [
                SearchResult(chunk_id=chunk_id, document_id=requested_id,
                             chunk_type=row["chunk_type"], page_number=row.get("page_number"),
                             content=row["content_preview"], document_title=row["document"].get("title") or "Document",
                             relevance_score=0.0)
                for chunk_id in ids if (row := by_id.get(chunk_id))
                and row["document_id"] == requested_id and (self.local_embeddings or row.get("qdrant_point_id") == chunk_id)
                and row.get("ingestion_generation") == generation and (row.get("content_preview") or "").strip()
                and (not self.local_embeddings or row["document"].get("bge_generation") == vector_generations[requested_id])
            ]
            return SearchResponse(results=results, query_time_ms=(time.perf_counter() - start_time) * 1000)

        scope_done = time.perf_counter()
        # Only cache single-document BGE retrieval. Scope is authoritative and
        # includes both source and index generations, query, filters and model.
        redis_key = None
        candidates = None
        if self._redis and requested_id:
            redis_key = self._redis.key("candidates", [
                user_id, BGE.version, self.embedding_service.model_name,
                self.qdrant_service.COLLECTION_NAME, requested_id,
                authorized_generations[requested_id], vector_generations[requested_id],
                request.query, request.page_numbers, request.top_k,
                request.similarity_threshold,
            ])
            candidates = validated_candidates(self._redis.get(redis_key),
                                              authorized_generations,
                                              min(3 * request.top_k, 100),
                                              request.similarity_threshold)
        cache_hit = False
        validation_ms = 0.0
        if candidates is not None:
            validation_start = time.perf_counter()
            results, cache_hit = self._verified_results(
                user_id, request, candidates, vector_generations, verify_all=True
            )
            validation_ms = (time.perf_counter() - validation_start) * 1000

        embedding_start = time.perf_counter()
        if not cache_hit:
            # Stale evidence can hide viable candidates below the old cutoff.
            # Refresh once with the same authorized search as an ordinary miss.
            query_vector = self._query_vector(user_id, request.query)
            embedding_done = time.perf_counter()

            # 2. Build filters
            # MUST include user_id to enforce isolation
            must_conditions = [
                qmodels.FieldCondition(
                    key="user_id",
                    match=qmodels.MatchValue(value=user_id)
                ),
                qmodels.FieldCondition(
                    key="document_id",
                    match=qmodels.MatchAny(any=list(authorized_generations)),
                ),
            ]

            if request.page_numbers:
                must_conditions.append(
                    qmodels.FieldCondition(
                        key="page_number",
                        match=qmodels.MatchAny(any=request.page_numbers)
                    )
                )

            if self.local_embeddings:
                # Bind each selected document to its own published generation before ranking.
                must_conditions.append(qmodels.Filter(should=[
                    qmodels.Filter(must=[
                        qmodels.FieldCondition(key="document_id", match=qmodels.MatchValue(value=doc)),
                        qmodels.FieldCondition(key="ingestion_generation", match=qmodels.MatchValue(value=generation)),
                    ]) for doc, generation in vector_generations.items()
                ]))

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

            vectors_done = time.perf_counter()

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
                vector_generation = vector_generations.get(document_id)
                expected_id = (bge_point_id(vector_generation, chunk_id) if self.local_embeddings and vector_generation
                               else chunk_id)
                if (
                    point_id == expected_id
                    and payload.get("user_id") == user_id
                    and document_id in authorized_generations
                    and payload.get("ingestion_generation") == vector_generation
                    and math.isfinite(point.score)
                ):
                    candidates.append((chunk_id, document_id, authorized_generations[document_id], point.score))

            results, complete = self._verified_results(
                user_id, request, candidates, vector_generations, verify_all=bool(redis_key)
            )
            validation_ms += (time.perf_counter() - vectors_done) * 1000
            if redis_key and complete and candidates and len(candidates) == len(search_response.points):
                self._redis.put(redis_key, candidates)
        else:
            embedding_done = vectors_done = embedding_start
        if redis_key:
            logger.info("retrieval.redis_candidates hit=%s", cache_hit)

        finished = time.perf_counter()
        logger.info(
            "retrieval.timing scope_ms=%.1f embedding_ms=%.1f vectors_ms=%.1f validation_ms=%.1f results=%d",
            (scope_done - start_time) * 1000, (embedding_done - embedding_start) * 1000,
            (vectors_done - embedding_done) * 1000, validation_ms, len(results),
        )
        return SearchResponse(results=results, query_time_ms=(finished - start_time) * 1000)

    def _verified_results(self, user_id, request, candidates, vector_generations, *, verify_all):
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
                or (not self.local_embeddings and chunk.get("qdrant_point_id") != chunk_id)
                or chunk.get("document_id") != document_id
                or chunk.get("ingestion_generation") != generation
                or (self.local_embeddings and chunk["document"].get("bge_generation") != vector_generations[document_id])
                or (request.page_numbers and chunk.get("page_number") not in request.page_numbers)
                or not (chunk.get("content_preview") or "").strip()
            ):
                continue
            seen.add(chunk_id)
            if len(results) < request.top_k:
                results.append(SearchResult(
                    chunk_id=chunk_id,
                    document_id=document_id,
                    chunk_type=chunk["chunk_type"],
                    page_number=chunk.get("page_number"),
                    content=chunk["content_preview"],
                    relevance_score=score,
                    document_title=chunk["document"].get("title") or "Document",
                ))
            if not verify_all and len(results) == request.top_k:
                break
        return results, len(seen) == len(candidates)


# Singleton instance
retrieval_service = RetrievalService()
