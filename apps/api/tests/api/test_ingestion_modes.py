from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import ingestion_worker
from app.api.v1.endpoints import documents
from app.core.config import Settings, settings
from app.core.security import get_current_user
from app.main import app
from app.services import document_service


def test_no_unqualified_on_demand_mode(monkeypatch):
    monkeypatch.delenv("INGESTION_EXECUTION_MODE", raising=False)
    assert Settings(_env_file=None).ingestion_execution_mode == "dedicated_worker"
    with pytest.raises(ValidationError, match="ingestion_execution_mode"):
        Settings(_env_file=None, ingestion_execution_mode="on_demand")


def test_disabled_ingestion_rejects_intake_without_calling_dependencies(monkeypatch):
    monkeypatch.setattr(settings, "ingestion_execution_mode", "disabled")
    user_id, document_id = str(uuid4()), str(uuid4())
    admission = Mock()
    signing = Mock()
    registration = Mock()
    control = Mock()
    monkeypatch.setattr(documents, "admit_request", admission)
    monkeypatch.setattr(document_service, "get_upload_url", signing)
    monkeypatch.setattr(document_service, "register_document", registration)
    monkeypatch.setattr(document_service, "control_ingestion", control)
    upload = {"filename": "fixture.pdf", "file_type": "application/pdf", "file_size_bytes": 14}
    register = {
        "document_id": document_id,
        "file_path": f"{user_id}/{document_id}/fixture.pdf",
        "original_filename": "fixture.pdf",
        "file_type": upload["file_type"],
        "file_size_bytes": upload["file_size_bytes"],
    }
    with TestClient(app) as client:
        cases = [
            ("/signed-url", upload),
            ("/register", register),
            (f"/{document_id}/retry", None),
        ]
        for path, body in cases:
            assert client.post(f"/api/v1/documents{path}", json=body).status_code == 401
        app.dependency_overrides[get_current_user] = lambda: user_id
        for path, body in cases:
            response = client.post(f"/api/v1/documents{path}", json=body)
            assert response.status_code == 503
            assert response.json() == {"detail": "Document ingestion is temporarily unavailable."}

    admission.assert_not_called()
    signing.assert_not_called()
    registration.assert_not_called()
    control.assert_not_called()


def test_worker_does_not_claim_jobs_when_disabled(monkeypatch):
    monkeypatch.setattr(settings, "ingestion_execution_mode", "disabled")
    loop = Mock()
    monkeypatch.setattr(ingestion_worker, "run_worker", loop)
    with pytest.raises(SystemExit, match="Document ingestion is disabled"):
        ingestion_worker.main()
    loop.assert_not_called()
