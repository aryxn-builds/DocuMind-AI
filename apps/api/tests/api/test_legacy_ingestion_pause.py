from unittest.mock import Mock
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, settings
from app.core.security import get_current_user
from app.main import app
from app.schemas.document import DocumentListResponse
from app.services import document_service


USER_ID = "00000000-0000-4000-8000-000000000001"
DOCUMENT_ID = "00000000-0000-4000-8000-000000000002"
UPLOAD = {"filename": "fixture.pdf", "file_type": "application/pdf", "file_size_bytes": 10}
REGISTER = {
    "document_id": DOCUMENT_ID,
    "file_path": f"{USER_ID}/{DOCUMENT_ID}/fixture.pdf",
    "original_filename": UPLOAD["filename"],
    "file_type": UPLOAD["file_type"],
    "file_size_bytes": UPLOAD["file_size_bytes"],
}


@pytest.fixture
def owner(monkeypatch):
    monkeypatch.setattr(settings, "groq_api_key", "")
    app.dependency_overrides[get_current_user] = lambda: USER_ID
    try:
        yield
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_legacy_ingestion_defaults_to_paused(monkeypatch):
    monkeypatch.delenv("LEGACY_INGESTION_ENABLED", raising=False)
    assert Settings(_env_file=None).legacy_ingestion_enabled is False


def test_pause_blocks_writes_and_keeps_owned_document_reads(owner, monkeypatch):
    monkeypatch.setattr(settings, "legacy_ingestion_enabled", False)
    sign = Mock()
    register = Mock()
    list_documents = Mock(return_value=DocumentListResponse(documents=[], total=0))
    signed_download = Mock(return_value="https://fixture.invalid/existing.pdf")
    monkeypatch.setattr(document_service, "get_upload_url", sign)
    monkeypatch.setattr(document_service, "register_document", register)
    monkeypatch.setattr(document_service, "list_documents", list_documents)
    monkeypatch.setattr(document_service, "get_download_url", signed_download)

    with TestClient(app) as client:
        for path, body in (("signed-url", UPLOAD), ("register", REGISTER)):
            response = client.post(f"/api/v1/documents/{path}", json=body)
            assert response.status_code == 503
            assert response.json()["detail"] == "Document ingestion is temporarily unavailable."

        response = client.get("/api/v1/documents/")
        assert response.status_code == 200
        assert response.json()["uploads_enabled"] is False
        assert client.get("/api/v1/documents/" + DOCUMENT_ID + "/download-url").json() == {
            "url": "https://fixture.invalid/existing.pdf"
        }

    sign.assert_not_called()
    register.assert_not_called()
    assert list_documents.call_args.kwargs["user_id"] == USER_ID
    signed_download.assert_called_once_with(user_id=USER_ID, document_id=UUID(DOCUMENT_ID))


def test_legacy_flag_alone_cannot_enable_admission(owner, monkeypatch):
    monkeypatch.setattr(settings, "legacy_ingestion_enabled", True)
    monkeypatch.setattr(settings, "ingestion_execution_mode", "disabled")
    register = Mock()
    monkeypatch.setattr(document_service, "register_document", register)
    assert TestClient(app).post("/api/v1/documents/register", json=REGISTER).status_code == 503
    register.assert_not_called()


def test_dedicated_mode_requires_quota_and_fresh_worker(monkeypatch):
    from app.repositories import job_repository
    monkeypatch.setattr(settings, "embedding_provider", "bge")
    monkeypatch.setattr(settings, "bge_allow_uploads", True)
    monkeypatch.setattr(settings, "ingestion_execution_mode", "dedicated_worker")
    available = Mock(return_value=False)
    monkeypatch.setattr(job_repository, "bge_admission_available", available)
    monkeypatch.setattr(settings, "quota_enabled", False)
    assert not document_service.ingestion_available(USER_ID)
    available.assert_not_called()
    monkeypatch.setattr(settings, "quota_enabled", True)
    assert not document_service.ingestion_available()
    available.assert_not_called()
    assert not document_service.ingestion_available(USER_ID)
    available.assert_called_once_with(USER_ID, enroll=False)
    available.return_value = True
    assert document_service.ingestion_available(USER_ID)
