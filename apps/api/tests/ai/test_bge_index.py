from uuid import UUID, uuid4

import pytest
from qdrant_client import QdrantClient, models

from app.ai.bge_embedding import BgeEmbeddingService
from app.ai.embedding_profile import BGE, GEMINI, bge_point_id
from app.ai.models import Chunk
from app.ai.qdrant_service import QdrantService
from app.core.config import settings
from app.schemas.chat import SearchRequest
from app.services import retrieval_service


def test_bge_rejects_modified_in_memory_artifact_before_inference():
    encoder = BgeEmbeddingService(fetch_artifact=lambda _: b"unverified model fixture")

    with pytest.raises(ValueError, match="Pinned BGE artifact checksum failed"):
        encoder.embed_query("Synthetic question")


def test_bge_queries_only_published_owned_vectors_and_versions_cache(monkeypatch):
    client = QdrantClient(":memory:")
    for profile in (BGE, GEMINI):
        client.create_collection(profile.collection, vectors_config=models.VectorParams(
            size=profile.dimension, distance=models.Distance.COSINE,
        ))
    owner, other, doc, foreign, chunk, foreign_chunk, source, live, stale = (str(uuid4()) for _ in range(9))
    repository = QdrantService(BGE, client=client)
    vector = [1.0, *([0.0] * (BGE.dimension - 1))]
    primary = Chunk(chunk, doc, owner, 0, "text", "Synthetic evidence", page_number=10)
    alien = Chunk(foreign_chunk, foreign, other, 0, "text", "Unrelated evidence", page_number=10)
    repository.upsert([(primary, vector)], owner, generation=stale)
    repository.upsert([(primary, vector)], owner, generation=live)
    repository.upsert([(alien, vector)], other, generation=live)
    repository.verify_bge_generation(doc, owner, live, [chunk])
    with pytest.raises(RuntimeError, match="incomplete"):
        repository.verify_bge_generation(doc, owner, live, [chunk, foreign_chunk])
    with pytest.raises(ValueError):
        repository.upsert([(primary, [0.0] * GEMINI.dimension)], owner, generation=live)

    monkeypatch.setattr(settings, "embedding_provider", "bge")
    scopes = {owner: [{"id": doc, "user_id": owner, "file_path": f"{owner}/{doc}/x.pdf",
                      "ingestion_generation": source, "bge_generation": live}], other: []}
    monkeypatch.setattr(retrieval_service.document_repository, "ready_vector_generations", lambda user, _: scopes[user])
    monkeypatch.setattr(retrieval_service.chunk_repository, "get_chunks_by_ids", lambda ids, user: [
        {"id": chunk, "qdrant_point_id": "legacy-vector-id", "document_id": doc, "chunk_type": "text", "page_number": 10,
         "content_preview": "Synthetic evidence", "ingestion_generation": source,
         "document": {"title": "Synthetic", "bge_generation": live}},
    ] if ids == [chunk] and user == owner else [])
    service = retrieval_service.RetrievalService()
    service.qdrant_service = repository
    calls = []

    class Encoder:
        model_name = BGE.version

        def embed_query(self, query):
            calls.append(query)
            return vector

    service.embedding_service = Encoder()
    request = SearchRequest(query="synthetic question", page_numbers=[10])
    assert service.search(owner, request).results[0].chunk_id == UUID(chunk)
    assert service.search(owner, request).results[0].page_number == 10
    assert not service.search(other, request).results
    assert not service.search(owner, request.model_copy(update={"document_id": UUID(foreign)})).results
    assert calls == [request.query]
    service._query_vector(other, request.query)
    assert len(calls) == 2
    repository.delete_by_document(doc, owner, generation=stale)
    assert client.retrieve(BGE.collection, [bge_point_id(live, chunk)])
