from threading import Event
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import ingestion_worker
from app.api.v1.endpoints import chat
from app.core.config import Settings, settings
from app.core.security import get_current_user
from app.main import app
from app.services import document_service


def test_inference_defaults_to_disabled(monkeypatch):
    monkeypatch.delenv("ALLOW_LEGACY_MODEL_PIPELINE", raising=False)
    assert Settings(_env_file=None).allow_legacy_model_pipeline is False


def test_authenticated_requests_cannot_reach_private_model_or_ingestion_pipeline(monkeypatch):
    user_id, document_id, conversation_id = (str(uuid4()) for _ in range(3))
    app.dependency_overrides[get_current_user] = lambda: user_id
    monkeypatch.setattr(settings, "allow_legacy_model_pipeline", False)
    monkeypatch.setattr(settings, "ingestion_execution_mode", "dedicated_worker")
    monkeypatch.setattr(settings, "quota_enabled", True)
    heartbeat, sign, register, search, lookup = (Mock() for _ in range(5))
    monkeypatch.setattr(document_service.job_repository, "worker_available", heartbeat)
    monkeypatch.setattr(document_service, "get_upload_url", sign)
    monkeypatch.setattr(document_service, "register_document", register)
    monkeypatch.setattr(chat.retrieval_service, "search", search)
    monkeypatch.setattr(chat.conversation_repository, "get_conversation_by_id", lookup)

    with TestClient(app) as client:
        assert client.post("/api/v1/documents/signed-url", json={
            "filename": "fixture.pdf", "file_type": "application/pdf", "file_size_bytes": 9,
        }).status_code == 503
        assert client.post("/api/v1/documents/register", json={
            "document_id": document_id, "file_path": f"{user_id}/{document_id}/fixture.pdf",
            "original_filename": "fixture.pdf", "file_type": "application/pdf", "file_size_bytes": 9,
        }).status_code == 503
        assert client.post(f"/api/v1/documents/{document_id}/retry").status_code == 503
        assert client.post("/api/v1/search", json={"query": "fixture"}).status_code == 503
        assert client.post(f"/api/v1/conversations/{conversation_id}/messages", json={
            "query": "fixture",
        }).status_code == 503

    for dependency in (heartbeat, sign, register, search, lookup):
        dependency.assert_not_called()


def test_disabled_worker_does_not_advertise_or_claim(monkeypatch):
    monkeypatch.setattr(settings, "allow_legacy_model_pipeline", False)
    presence, claim = Mock(), Mock()
    monkeypatch.setattr(ingestion_worker.job_repository, "advertise_worker", presence)
    monkeypatch.setattr(ingestion_worker.job_repository, "claim", claim)

    with pytest.raises(RuntimeError, match="legacy model pipeline is disabled"):
        ingestion_worker.run_worker(Event())

    presence.assert_not_called()
    claim.assert_not_called()
