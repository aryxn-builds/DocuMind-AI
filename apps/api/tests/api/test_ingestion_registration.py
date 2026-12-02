from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.security import get_current_user
from app.main import app
from app.services import document_service


@pytest.fixture
def registration(monkeypatch):
    user_id, document_id, job_id = (str(uuid4()) for _ in range(3))
    path = f"{user_id}/{document_id}/synthetic.pdf"
    data = {
        "document_id": document_id,
        "file_path": path,
        "file_type": "application/pdf",
        "original_filename": "synthetic.pdf",
        "file_size_bytes": 9,
    }
    doc = dict(data, id=document_id, status="pending")
    lookup = Mock(side_effect=lambda _, user: doc if user == user_id else None)
    monkeypatch.setattr(document_service.document_repository, "get_document_by_id", lookup)
    storage = Mock(
        return_value={"metadata": {"size": 9, "mimetype": "application/pdf", "eTag": "test"}}
    )
    monkeypatch.setattr(document_service.storage_service, "get_uploaded_object", storage)
    enqueue = Mock(return_value={"result": "ok", "job_id": job_id, "status": "queued"})
    monkeypatch.setattr(document_service.job_repository, "enqueue", enqueue)
    app.dependency_overrides[get_current_user] = lambda: user_id
    return TestClient(app), data, doc, storage, enqueue, job_id


def test_verified_upload_returns_durable_and_repeatable_job(registration):
    client, data, doc, storage, enqueue, job_id = registration
    path = "/api/v1/documents/register"
    first = client.post(path, json=data)
    doc["status"] = "queued"
    repeated = client.post(path, json=data)
    assert first.status_code == repeated.status_code == 201
    assert (
        first.json() == repeated.json() == {"id": doc["id"], "status": "queued", "job_id": job_id}
    )
    assert enqueue.call_count == 2
    storage.assert_called_once_with(doc["file_path"])


def test_wrong_owner_cannot_verify_or_queue(registration):
    client, data, _, storage, enqueue, _ = registration
    app.dependency_overrides[get_current_user] = lambda: str(uuid4())
    assert client.post("/api/v1/documents/register", json=data).status_code == 404
    storage.assert_not_called()
    enqueue.assert_not_called()


def test_wrong_object_metadata_cannot_queue(registration):
    client, data, _, storage, enqueue, _ = registration
    storage.return_value["metadata"]["size"] = 99
    assert client.post("/api/v1/documents/register", json=data).status_code == 400
    enqueue.assert_not_called()


def test_retry_and_cancel_require_a_token():
    client = TestClient(app)
    for action in ("retry", "cancel"):
        assert client.post(f"/api/v1/documents/{uuid4()}/{action}").status_code in (401, 403)
