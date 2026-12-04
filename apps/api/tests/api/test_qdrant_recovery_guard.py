from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from qdrant_client.http import models

from app.ai.qdrant_service import QdrantService, settings


@pytest.fixture
def service(monkeypatch):
    monkeypatch.setattr(settings, "legacy_ingestion_enabled", False)
    candidate = QdrantService()
    candidate.client = MagicMock()
    candidate.client.collection_exists.return_value = True
    return candidate


def mock_vectors(service, vectors):
    service.client.get_collection.return_value = SimpleNamespace(
        config=SimpleNamespace(params=SimpleNamespace(vectors=vectors))
    )


@pytest.mark.parametrize(
    "vectors",
    [
        models.VectorParams(size=384, distance=models.Distance.COSINE),
        models.VectorParams(size=768, distance=models.Distance.DOT),
        {"custom": models.VectorParams(size=768, distance=models.Distance.COSINE)},
    ],
)
def test_incompatible_existing_collection_is_preserved(service, vectors):
    mock_vectors(service, vectors)
    with pytest.raises(RuntimeError, match="Incompatible Qdrant"):
        service._ensure_collection()

    service.client.delete_collection.assert_not_called()
    service.client.create_collection.assert_not_called()
    service.client.create_payload_index.assert_not_called()


def test_paused_initialization_keeps_compatible_collection_read_only(service):
    mock_vectors(service, models.VectorParams(size=768, distance=models.Distance.COSINE))
    service._ensure_collection()

    service.client.get_collection.assert_called_once_with(service.COLLECTION_NAME)
    service.client.create_payload_index.assert_not_called()


def test_paused_initialization_refuses_to_create_collection(service):
    service.client.collection_exists.return_value = False
    with pytest.raises(RuntimeError, match="must already exist"):
        service._ensure_collection()

    service.client.create_collection.assert_not_called()

def test_strict_collection_must_have_ingestion_indexes(service, monkeypatch):
    from types import SimpleNamespace
    from app.ai.qdrant_service import VectorSchemaMismatch

    monkeypatch.setattr(service, "_initialize", lambda: None)
    info = SimpleNamespace(
        config=SimpleNamespace(strict_mode_config=SimpleNamespace(enabled=True)),
        payload_schema={"user_id": None, "document_id": None, "page_number": None},
    )
    service.client.get_collection.return_value = info
    with pytest.raises(VectorSchemaMismatch, match="required Qdrant ingestion payload index"):
        service.verify_ingestion()
    info.payload_schema["ingestion_generation"] = None
    service.verify_ingestion()
