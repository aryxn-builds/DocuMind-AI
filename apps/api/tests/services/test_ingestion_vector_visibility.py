from contextlib import closing
from uuid import uuid4

import pymupdf
import pytest
from qdrant_client import QdrantClient, models

from app.ai.adapters.pdf_adapter import PdfAdapter
from app.ai.chunker import Chunker
from app.ai.models import Chunk
from app.ai.qdrant_service import QdrantService, VectorSchemaMismatch
from app.schemas.chat import SearchRequest
from app.services import retrieval_service as retrieval


def test_pdf_page_filter_round_trips_page_provenance(monkeypatch):
    owner, document, generation = (str(uuid4()) for _ in range(3))
    first_text = "Synthetic marker on the first page."
    third_text = "Synthetic marker on the third page."
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((50, 50), first_text)
        pdf.new_page()
        pdf.new_page().insert_text((50, 50), third_text)
        source = pdf.tobytes()

    adapter = PdfAdapter(document, owner, "fixture.pdf", "application/pdf", "Fixture")
    chunks = Chunker().chunk(adapter.parse(source))
    assert [(chunk.page_number, chunk.content) for chunk in chunks] == [
        (1, first_text), (3, third_text),
    ]

    store = QdrantService()
    vector = [0.1] * 768
    service = retrieval.RetrievalService()
    service.qdrant_service = store
    monkeypatch.setattr(service.embedding_service, "embed_query", lambda _: vector)
    monkeypatch.setattr(retrieval.document_repository, "ready_vector_generations", lambda *_: [
        {"id": document, "ingestion_generation": generation},
    ])
    with closing(QdrantClient(":memory:")) as client:
        store.client = client
        client.create_collection(
            store.COLLECTION_NAME,
            vectors_config=models.VectorParams(size=768, distance=models.Distance.COSINE),
        )
        store._initialized = True
        store.upsert([(chunk, vector) for chunk in chunks], owner, generation=generation)
        result = service.search(owner, SearchRequest(query="marker", document_id=document, page_numbers=[3]))
        assert [(hit.page_number, hit.content) for hit in result.results] == [(3, third_text)]
        blank = service.search(owner, SearchRequest(query="marker", document_id=document, page_numbers=[2]))
        assert blank.results == []


def test_only_published_vector_generation_is_searchable(monkeypatch):
    user, doc, legacy, current, abandoned = (str(uuid4()) for _ in range(5))
    store = QdrantService()
    store.client = QdrantClient(":memory:")
    store.client.create_collection(
        store.COLLECTION_NAME,
        vectors_config=models.VectorParams(size=768, distance=models.Distance.COSINE),
    )
    store._initialized = True
    vector = [0.1] * 768

    def put(owner, document, generation):
        chunk = Chunk(str(uuid4()), document, owner, 0, "text", "Synthetic text", page_number=1)
        store.upsert([(chunk, vector)], owner, generation=generation)
        return chunk.chunk_id

    old_point = put(user, legacy, None)
    current_point = put(user, doc, current)
    put(user, doc, abandoned)
    put(str(uuid4()), doc, current)
    put(user, str(uuid4()), None)
    service = retrieval.RetrievalService()
    service.qdrant_service = store
    monkeypatch.setattr(service.embedding_service, "embed_query", lambda _: vector)
    monkeypatch.setattr(
        retrieval.document_repository,
        "ready_vector_generations",
        lambda *_: [
            {"id": doc, "ingestion_generation": current},
            {"id": legacy, "ingestion_generation": None},
        ],
    )
    assert {
        str(hit.chunk_id) for hit in service.search(user, SearchRequest(query="test")).results
    } == {
        current_point,
        old_point,
    }
    monkeypatch.setattr(retrieval.document_repository, "ready_vector_generations", lambda *_: [])
    assert service.search(user, SearchRequest(query="test")).results == []
    store.delete_by_document(doc, user, generation=abandoned)
    assert store.client.count(store.COLLECTION_NAME, exact=True).count == 4


def test_mismatched_collection_preserves_existing_points():
    store = QdrantService()
    store.client = QdrantClient(":memory:")
    store.client.create_collection(
        store.COLLECTION_NAME,
        vectors_config=models.VectorParams(size=2, distance=models.Distance.COSINE),
    )
    store.client.upsert(store.COLLECTION_NAME, [models.PointStruct(id=1, vector=[0.1, 0.1])])
    with pytest.raises(VectorSchemaMismatch):
        store._ensure_collection()
    assert store.client.count(store.COLLECTION_NAME, exact=True).count == 1
