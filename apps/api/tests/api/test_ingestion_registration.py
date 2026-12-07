from unittest.mock import Mock
from uuid import UUID, uuid4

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
    doc = dict(data, id=document_id, user_id=user_id, status="pending")
    lookup = Mock(side_effect=lambda _, user: doc if user == user_id else None)
    monkeypatch.setattr(document_service.document_repository, "get_document_by_id", lookup)
    storage = Mock(
        return_value={"metadata": {"size": 9, "mimetype": "application/pdf", "eTag": "test"}}
    )
    monkeypatch.setattr(document_service.storage_service, "get_uploaded_object", storage)
    enqueue = Mock(return_value={"result": "ok", "job_id": job_id, "status": "queued"})
    monkeypatch.setattr(document_service.job_repository, "enqueue", enqueue)
    monkeypatch.setattr(document_service, "ingestion_available", lambda _user_id: True)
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
    storage.assert_called_once_with(doc["file_path"], user_id=doc["user_id"], document_id=UUID(doc["id"]))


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

def test_worker_gate_stops_before_signing_or_registration(monkeypatch, registration):
    client, data, _, _, enqueue, _ = registration
    monkeypatch.setattr(document_service, "ingestion_available", lambda _user_id: False)
    sign = Mock()
    monkeypatch.setattr(document_service.storage_service, "generate_signed_upload_url", sign)
    result = client.post("/api/v1/documents/signed-url", json={
        "filename": "synthetic.pdf", "file_type": "application/pdf", "file_size_bytes": 9,
    })
    assert result.status_code == 503
    assert client.post("/api/v1/documents/register", json=data).status_code == 503
    sign.assert_not_called()
    enqueue.assert_not_called()


@pytest.mark.parametrize(("filename", "media_type"), [
    ("synthetic.pdf", "application/pdf"),
    ("synthetic.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
])
def test_secure_reservation_precedes_signing(monkeypatch, registration, filename, media_type):
    client, _, doc, _, _, _ = registration
    insert = Mock()
    sign = Mock(return_value=("https://example.test/fixture", "2040-01-01T00:00:00Z"))
    monkeypatch.setattr(document_service.document_repository, "insert_document", insert)
    monkeypatch.setattr(document_service.storage_service, "generate_signed_upload_url", sign)
    result = client.post("/api/v1/documents/signed-url", json={
        "filename": filename, "file_type": media_type, "file_size_bytes": 20,
    })
    assert result.status_code == 200
    reservation = insert.call_args.kwargs
    assert reservation["user_id"] == doc["user_id"]
    assert result.json()["file_path"].startswith(doc["user_id"] + "/")
    sign.assert_called_once_with(reservation["file_path"], user_id=doc["user_id"], document_id=reservation["document_id"])


def test_invalid_or_oversized_file_never_signs(monkeypatch, registration):
    client, _, _, _, _, _ = registration
    sign = Mock()
    monkeypatch.setattr(document_service.storage_service, "generate_signed_upload_url", sign)
    bad_type = client.post("/api/v1/documents/signed-url", json={
        "filename": "synthetic.exe", "file_type": "application/pdf", "file_size_bytes": 20,
    })
    oversized = client.post("/api/v1/documents/signed-url", json={
        "filename": "synthetic.pdf", "file_type": "application/pdf", "file_size_bytes": 10**9,
    })
    assert bad_type.status_code in (400, 422)
    assert oversized.status_code in (413, 422)
    sign.assert_not_called()
