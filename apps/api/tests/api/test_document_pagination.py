import json

import httpx
import pytest
from fastapi import HTTPException
from postgrest import SyncPostgrestClient

from app.core.config import settings
from app.repositories import document_repository
from app.services.document_service import list_documents


@pytest.fixture
def documents_fixture(monkeypatch):
    user = "00000000-0000-0000-0000-000000000001"
    same_time = "2026-12-02T06:00:00+00:00"
    rows = [
        {
            "id": f"00000000-0000-0000-0000-{number:012d}",
            "user_id": user,
            "title": "Synthetic document",
            "original_filename": "synthetic.pdf",
            "file_type": "application/pdf",
            "file_size_bytes": 42,
            "status": "ready",
            "created_at": same_time,
            "updated_at": same_time,
        }
        for number in (4, 3, 2)
    ]
    requests = []

    def respond(request):
        requests.append(request.url.params)
        return httpx.Response(200, content=json.dumps(rows[:2] if len(requests) == 1 else rows[1:]))

    with httpx.Client(transport=httpx.MockTransport(respond)) as session:
        db = SyncPostgrestClient("http://fixture/rest/v1", http_client=session)
        monkeypatch.setattr(document_repository, "_client", lambda: db)
        yield user, same_time, rows, requests


def test_next_cursor_uses_last_emitted_row_and_keeps_timestamp_ties(documents_fixture):
    user, timestamp, rows, requests = documents_fixture
    first = list_documents(user, limit=1)
    assert first.next_cursor == f"{timestamp}|{rows[0]['id']}"

    second = list_documents(user, limit=1, cursor=first.next_cursor)
    assert str(second.documents[0].id) == rows[1]["id"]
    assert requests[1]["order"] == "created_at.desc,id.desc"
    assert requests[1]["user_id"] == f"eq.{user}"
    assert requests[1]["or"] == (
        f"(created_at.lt.{timestamp},and(created_at.eq.{timestamp},id.lt.{rows[0]['id']}))"
    )


def test_legacy_timestamp_cursor_remains_accepted(documents_fixture):
    user, timestamp, _, requests = documents_fixture
    list_documents(user, cursor=timestamp)
    assert requests[0]["created_at"] == f"lt.{timestamp}"


def test_invalid_cursor_is_rejected_before_postgrest(documents_fixture):
    user, timestamp, _, requests = documents_fixture
    with pytest.raises(HTTPException) as error:
        list_documents(user, cursor=f"{timestamp}|invalid")
    assert error.value.status_code == 400
    assert requests == []


def test_disabled_ingestion_still_lists_owned_ready_documents(documents_fixture, monkeypatch):
    user, _, rows, requests = documents_fixture
    monkeypatch.setattr(settings, "ingestion_execution_mode", "disabled")
    result = list_documents(user, limit=1)
    assert result.ingestion_accepting is False
    assert result.documents[0].status == "ready"
    assert str(result.documents[0].id) == rows[0]["id"]
    assert requests[0]["user_id"] == f"eq.{user}"
