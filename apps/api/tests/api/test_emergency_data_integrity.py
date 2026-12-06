"""Emergency release regressions using synthetic identities and content."""

from contextlib import closing
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from uuid import uuid4

from fastapi import HTTPException
import pytest
from qdrant_client import QdrantClient, models

from app.repositories import chunk_repository, document_repository
from app.schemas.chat import SearchRequest
from app.services import document_service, storage_service
from app.services.retrieval_service import EvidenceUnavailable, RetrievalService


@pytest.mark.parametrize("kind", ["foreign", "other-document", "nested", "encoded", "traversal", "backslash"])
def test_storage_operations_stop_before_privileged_access(monkeypatch, kind):
    owner, other_owner, document = str(uuid4()), str(uuid4()), uuid4()
    prefix = f"{owner}/{document}/"
    paths = {
        "foreign": f"{other_owner}/{document}/fixture.pdf",
        "other-document": f"{owner}/{uuid4()}/fixture.pdf",
        "nested": prefix + "nested/fixture.pdf",
        "encoded": prefix + "fixture%252F.pdf",
        "traversal": prefix + "..",
        "backslash": prefix + r"nested\\fixture.pdf",
    }
    privileged = Mock()
    monkeypatch.setattr(storage_service, "_get_admin_client", privileged)
    for operation in (
        storage_service.generate_signed_upload_url, storage_service.generate_signed_download_url,
        storage_service.object_exists, storage_service.download_document, storage_service.delete_object,
    ):
        with pytest.raises(storage_service.InvalidStoragePath):
            operation(paths[kind], user_id=owner, document_id=document)
    privileged.assert_not_called()


def test_legacy_document_does_not_sign_delete_or_leak_path(monkeypatch):
    owner, document = str(uuid4()), uuid4()
    record = {"id": str(document), "user_id": owner, "file_path": f"{uuid4()}/{document}/fixture.pdf"}
    monkeypatch.setattr(document_service.document_repository, "get_document_by_id", Mock(return_value=record))
    remove = Mock()
    privileged = Mock()
    monkeypatch.setattr(document_service.document_repository, "delete_document", remove)
    monkeypatch.setattr(storage_service, "_get_admin_client", privileged)
    for operation in (document_service.get_download_url, document_service.delete_document):
        with pytest.raises(HTTPException) as error:
            operation(owner, document)
        assert error.value.status_code == 404
        assert error.value.detail == "Document unavailable."
    remove.assert_not_called()
    privileged.assert_not_called()


def test_owned_canonical_document_can_be_opened(monkeypatch):
    owner, document = str(uuid4()), uuid4()
    path = f"{owner}/{document}/fixture.pdf"
    monkeypatch.setattr(
        document_service.document_repository, "get_document_by_id",
        Mock(return_value={"id": str(document), "user_id": owner, "file_path": path, "status": "ready"}),
    )
    client = MagicMock()
    bucket = client.storage.from_.return_value
    bucket.list.return_value = [{"name": "fixture.pdf"}]
    bucket.create_signed_url.return_value = {"signed_url": "https://example.test/synthetic"}
    monkeypatch.setattr(storage_service, "_get_admin_client", Mock(return_value=client))
    assert document_service.get_download_url(owner, document) == "https://example.test/synthetic"
    client.storage.from_.assert_called_with("documents")
    bucket.create_signed_url.assert_called_once_with(path, 3600)


def point(owner, document, chunk, *, point_id=None):
    return SimpleNamespace(
        id=point_id or chunk, score=0.95,
        payload={"user_id": owner, "document_id": document, "chunk_id": chunk, "content_preview": "untrusted"},
    )


def row(owner, document, chunk, *, parent=True):
    return {
        "id": chunk, "document_id": document, "user_id": owner, "qdrant_point_id": chunk, "chunk_type": "text",
        "page_number": 2, "content_preview": "authoritative evidence",
        "document": {"id": document, "user_id": owner, "status": "ready", "file_path": f"{owner}/{document}/fixture.pdf"}
        if parent else None,
    }


def test_mixed_vectors_use_only_database_verified_content(monkeypatch):
    owner, foreign, document, other_doc = (str(uuid4()) for _ in range(4))
    valid, deleted, missing_parent, wrong_owner, wrong_document, foreign_payload = (str(uuid4()) for _ in range(6))
    service = RetrievalService()
    scope = Mock(return_value=[row(owner, document, valid)["document"]])
    monkeypatch.setattr(document_repository, "ready_vector_generations", scope)
    service.embedding_service = Mock(model_name="fixture", **{"embed_query.return_value": [0.1, 0.2]})
    service.qdrant_service = Mock()
    service.qdrant_service.client.query_points.return_value.points = [
        point(owner, document, deleted), point(owner, document, missing_parent),
        point(owner, document, wrong_owner), point(owner, document, wrong_document),
        point(foreign, document, foreign_payload), point(owner, document, valid, point_id=str(uuid4())),
        point(owner, document, valid),
    ]

    query = MagicMock()
    query.select.return_value = query
    query.in_.return_value = query
    query.eq.return_value = query
    query.neq.return_value = query
    query.execute.return_value.data = [
        row(owner, document, valid), row(owner, document, missing_parent, parent=False),
        row(foreign, document, wrong_owner), row(owner, other_doc, wrong_document),
    ]
    client = Mock()
    client.table.return_value = query
    monkeypatch.setattr(chunk_repository, "_client", Mock(return_value=client))

    results = service.search(owner, SearchRequest(query="fixture", document_id=document, top_k=3)).results
    assert [(str(result.chunk_id), result.content, result.page_number) for result in results] == [
        (valid, "authoritative evidence", 2),
    ]
    filters = service.qdrant_service.client.query_points.call_args.kwargs["query_filter"].must
    assert [(item.key, item.match.model_dump()) for item in filters] == [
        ("user_id", {"value": owner}),
        ("document_id", {"any": [document]}),
    ]
    query.in_.assert_called_once_with("id", [deleted, missing_parent, wrong_owner, wrong_document, valid])
    query.execute.return_value.data = []
    assert not service.search(owner, SearchRequest(query="fixture", document_id=document)).results
    query.execute.side_effect = RuntimeError("private dependency detail")
    with pytest.raises(EvidenceUnavailable, match="temporarily unavailable"):
        service.search(owner, SearchRequest(query="fixture", document_id=document))


def test_search_without_owned_ready_scope_skips_providers(monkeypatch):
    owner, other, document, chunk = (str(uuid4()) for _ in range(4))
    service = RetrievalService()
    service.embedding_service = Mock()
    service.qdrant_service = Mock()
    foreign_row = row(other, document, chunk)["document"]
    legacy_row = {**row(owner, document, chunk)["document"], "file_path": "legacy.pdf"}
    scope = Mock(return_value=[foreign_row, legacy_row])
    monkeypatch.setattr(document_repository, "ready_vector_generations", scope)

    request = SearchRequest(query="synthetic fixture", document_id=document)
    assert not service.search(owner, request).results
    scope.assert_called_once_with(owner, request.document_id)
    service.embedding_service.embed_query.assert_not_called()
    service.qdrant_service._initialize.assert_not_called()

    scope.side_effect = RuntimeError("database unavailable")
    with pytest.raises(EvidenceUnavailable, match="temporarily unavailable"):
        service.search(owner, request)
    service.embedding_service.embed_query.assert_not_called()
    service.qdrant_service._initialize.assert_not_called()


def test_scoped_retrieval_uses_only_own_evidence_with_real_vector_search(monkeypatch):
    identities = {
        str(uuid4()): (str(uuid4()), str(uuid4()), str(uuid4())) for _ in range(2)
    }
    chunks = {}
    points = []
    for owner, (document, chunk, marker) in identities.items():
        chunks[owner] = {**row(owner, document, chunk), "content_preview": marker}
        # Equal scores across tenants exercise scope filters independently of ranking.
        points.append(models.PointStruct(
            id=chunk,
            vector=[1.0, 0.0],
            payload={"user_id": owner, "document_id": document, "chunk_id": chunk},
        ))

    def owned_scope(owner, document):
        own = chunks[owner]
        if document is None or str(document) == own["document_id"]:
            return [own["document"]]
        return []

    def owned_chunks(chunk_ids, owner):
        own = chunks[owner]
        return [own] if own["id"] in chunk_ids else []

    monkeypatch.setattr(document_repository, "ready_vector_generations", owned_scope)
    monkeypatch.setattr(chunk_repository, "get_chunks_by_ids", owned_chunks)
    service = RetrievalService()
    service.embedding_service = Mock(model_name="fixture", **{"embed_query.return_value": [1.0, 0.0]})
    with closing(QdrantClient(":memory:")) as vector_client:
        vector_client.create_collection(
            "evidence", vectors_config=models.VectorParams(size=2, distance=models.Distance.COSINE)
        )
        vector_client.upsert("evidence", points)
        service.qdrant_service = Mock(client=vector_client, COLLECTION_NAME="evidence")
        for owner, (_, _, marker) in identities.items():
            other_document = next(doc for identity, (doc, _, _) in identities.items() if identity != owner)
            result = service.search(owner, SearchRequest(query="same synthetic query"))
            assert [item.content for item in result.results] == [marker]
            assert not service.search(
                owner, SearchRequest(query="same synthetic query", document_id=other_document)
            ).results


def test_query_embedding_cache_is_owner_and_model_scoped(monkeypatch):
    from app.core.config import settings
    from app.services.retrieval_service import RetrievalService

    monkeypatch.setattr(settings, "query_cache_entries", 2)
    service = RetrievalService()
    embed = Mock(return_value=[0.1, 0.2])
    service.embedding_service = Mock(model_name="fixture", embed_query=embed)
    assert service._query_vector("owner-a", "question") == [0.1, 0.2]
    assert service._query_vector("owner-a", "question") == [0.1, 0.2]
    assert embed.call_count == 1
    service._query_vector("owner-b", "question")
    service.embedding_service.model_name = "new-model"
    service._query_vector("owner-a", "question")
    assert embed.call_count == 3
    assert len(service._embeddings) == 2


def test_overview_checks_scope_and_uses_authoritative_page_evidence(monkeypatch):
    owner, document, chunk = (str(uuid4()) for _ in range(3))
    record = row(owner, document, chunk)
    scope = Mock(return_value=[])
    anchors = Mock(return_value=[chunk])
    monkeypatch.setattr(document_repository, "ready_vector_generations", scope)
    monkeypatch.setattr(chunk_repository, "overview_chunk_ids", anchors)
    monkeypatch.setattr(chunk_repository, "get_chunks_by_ids", Mock(return_value=[record]))
    service = RetrievalService()
    service.embedding_service = Mock()
    request = SearchRequest(query="tell me about the the document", document_id=document)
    assert not service.search(owner, request, overview=True).results
    anchors.assert_not_called()
    scope.return_value = [record["document"]]
    answer = service.search(owner, request, overview=True).results
    assert [(item.content, item.page_number) for item in answer] == [(record["content_preview"], record["page_number"])]
    record["ingestion_generation"] = str(uuid4())
    assert not service.search(owner, request, overview=True).results
    service.embedding_service.embed_query.assert_not_called()
