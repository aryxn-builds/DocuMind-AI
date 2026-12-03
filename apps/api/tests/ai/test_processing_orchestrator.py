from contextlib import closing
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from qdrant_client import QdrantClient, models

from app.ai import processing_orchestrator as module
from app.ai.experimental_chunking import chunk_document
from app.ai.models import BlockType, Chunk, DocumentBlock, NormalizedDocument
from app.ai.qdrant_service import QdrantService


@pytest.fixture
def pipeline(monkeypatch):
    job = {key: str(uuid4()) for key in ("job_id", "document_id", "user_id", "attempt_id")}
    job.update(
        file_type="application/pdf",
        title="sample.pdf",
        file_size_bytes=4,
        file_path=f"{job['user_id']}/{job['document_id']}/sample.pdf",
    )
    repo = MagicMock()
    monkeypatch.setattr(module, "job_repository", repo)
    monkeypatch.setattr(
        module.storage_service, "get_uploaded_object", lambda _: {"metadata": {"size": 4}}
    )
    monkeypatch.setattr(module.storage_service, "download_document", lambda _: b"test")
    document = SimpleNamespace(page_count=1, processing_metadata={})
    adapter = MagicMock()
    adapter.parse.return_value = document
    monkeypatch.setattr(module, "get_adapter", lambda *_: adapter)
    worker = module.ProcessingOrchestrator()
    chunk = Chunk(str(uuid4()), job["document_id"], job["user_id"], 0, "text", "Synthetic text")
    worker.chunker.chunk = MagicMock(return_value=[chunk])
    worker.summarization_service.summarize_document = AsyncMock(return_value=[])
    worker.vision_service.enrich = MagicMock(return_value=document)
    worker.embedding_service = MagicMock()
    worker.embedding_service.embed.return_value = [(chunk, [0.1] * 768)]
    worker.qdrant_service = MagicMock()
    return worker, job, repo, adapter


def test_job_stages_and_stable_chunk_ids(pipeline):
    worker, job, repo, _ = pipeline
    worker.run(job)
    worker.run(job)
    stages = [call.args[1] for call in repo.progress.call_args_list[:8]]
    assert stages == [
        "downloading",
        "parsing",
        "enriching",
        "chunking",
        "summarizing",
        "embedding",
        "indexing",
        "persisting",
    ]
    records = [call.kwargs["chunks"] for call in repo.finish.call_args_list]
    assert records[0] == records[1]
    assert worker.qdrant_service.upsert.call_args.kwargs["generation"] == job["attempt_id"]


def test_expired_lease_stops_before_accessing_the_file(pipeline):
    worker, job, repo, adapter = pipeline
    repo.progress.return_value = False
    with pytest.raises(module.LeaseLost):
        worker.run(job)
    adapter.parse.assert_not_called()
    repo.finish.assert_not_called()


def test_cancelled_attempt_cannot_start_another_vector_batch(pipeline):
    worker, job, repo, _ = pipeline

    def upsert(*_, before_batch, **__):
        repo.progress.return_value = False
        before_batch()

    worker.qdrant_service.upsert.side_effect = upsert
    with pytest.raises(module.LeaseLost):
        worker.run(job)
    repo.finish.assert_not_called()


def test_partial_vector_failure_never_publishes(pipeline):
    worker, job, repo, _ = pipeline
    worker.qdrant_service.upsert.side_effect = ConnectionError
    with pytest.raises(ConnectionError):
        worker.run(job)
    repo.finish.assert_not_called()


def test_invalid_input_never_attempts_embedding(pipeline, monkeypatch):
    worker, job, repo, _ = pipeline
    monkeypatch.setattr(module.storage_service, "download_document", lambda _: b"")
    with pytest.raises(module.InvalidDocument):
        worker.run(job)
    worker.embedding_service.embed.assert_not_called()
    repo.finish.assert_not_called()


def test_missing_file_is_a_distinct_failure(pipeline, monkeypatch):
    worker, job, repo, _ = pipeline
    monkeypatch.setattr(module.storage_service, "get_uploaded_object", lambda _: None)
    with pytest.raises(FileNotFoundError):
        worker.run(job)
    repo.finish.assert_not_called()


def test_replaced_object_during_download_is_rejected(pipeline, monkeypatch):
    worker, job, repo, adapter = pipeline
    job["object_version"] = "||first"
    objects = iter(
        [{"metadata": {"size": 4, "eTag": "first"}}, {"metadata": {"size": 4, "eTag": "second"}}]
    )
    monkeypatch.setattr(module.storage_service, "get_uploaded_object", lambda _: next(objects))
    with pytest.raises(module.InvalidDocument):
        worker.run(job)
    adapter.parse.assert_not_called()
    repo.finish.assert_not_called()


def test_worker_can_publish_advanced_chunks_and_clean_previous_attempt(pipeline, monkeypatch):
    from app.schemas.chat import SearchRequest
    from app.services import retrieval_service as retrieval

    worker, job, repo, adapter = pipeline
    owner, doc_id, stale_attempt = job["user_id"], job["document_id"], job["attempt_id"]
    active_attempt = str(uuid4())
    adapter.parse.return_value = NormalizedDocument(
        doc_id, owner, "", "application/pdf", 3, "Synthetic",
        [DocumentBlock("page-three", BlockType.TEXT, "Synthetic evidence", 3)], {},
    )
    worker.vision_service.enrich.side_effect = lambda document: document
    worker.chunker.chunk = lambda document: chunk_document(document).chunks
    worker.embedding_service.embed.side_effect = lambda chunks, **_: [
        (chunk, [0.1] * 768) for chunk in chunks
    ]
    store = QdrantService()
    worker.qdrant_service = store
    with closing(QdrantClient(":memory:")) as client:
        client.create_collection(store.COLLECTION_NAME, vectors_config=models.VectorParams(
            size=768, distance=models.Distance.COSINE,
        ))
        store.client = client
        store._initialized = True

        worker.run(job)
        second = dict(job, attempt_id=active_attempt)
        worker.run(second)
        worker.run(second)
        assert client.count(store.COLLECTION_NAME, exact=True).count == 2
        assert repo.finish.call_args_list[-1].kwargs["chunks"] == repo.finish.call_args_list[-2].kwargs["chunks"]

        rejected = str(uuid4())
        repo.finish.return_value = False
        with pytest.raises(module.LeaseLost):
            worker.run(dict(job, attempt_id=rejected))
        assert client.count(store.COLLECTION_NAME, exact=True).count == 3
        monkeypatch.setattr(retrieval.document_repository, "ready_vector_generations", lambda *_: [
            {"id": doc_id, "ingestion_generation": active_attempt},
        ])
        monkeypatch.setattr(retrieval.query_cache, "get_or_embed", lambda *_: [0.1] * 768)
        service = retrieval.RetrievalService()
        service.qdrant_service = store
        response = service.search(owner, SearchRequest(query="Synthetic evidence", document_id=doc_id, page_numbers=[3]))
        assert len(response.results) == 1
        assert str(response.results[0].chunk_id) == repo.finish.call_args_list[-2].kwargs["chunks"][0]["id"]
        store.delete_by_document(doc_id, owner, generation=rejected)
        store.delete_by_document(doc_id, owner, generation=stale_attempt)
        points, _ = client.scroll(store.COLLECTION_NAME, with_payload=True)
        assert [(p.payload["ingestion_generation"], p.payload["page_number"]) for p in points] == [
            (active_attempt, 3),
        ]
        store.delete_by_document(doc_id, owner)
        assert client.count(store.COLLECTION_NAME, exact=True).count == 0
