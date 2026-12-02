"""Regression tests for conversation and document ownership."""

from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from postgrest import SyncPostgrestClient

from app.core.security import get_current_user
from app.main import app
from app.repositories import citation_repository, conversation_repository, document_repository


def test_foreign_document_is_rejected_before_conversation_write(monkeypatch):
    caller, other_owner, other_document = map(str, (uuid4(), uuid4(), uuid4()))
    synthetic_documents = {other_document: other_owner}

    def owned_lookup(document_id, user_id):
        if synthetic_documents.get(str(document_id)) == user_id:
            return {"id": str(document_id), "status": "ready"}
        return None

    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: caller)
    monkeypatch.setattr(document_repository, "get_document_by_id", owned_lookup)
    insert = Mock(side_effect=AssertionError("Unauthorized scope reached the write boundary"))
    monkeypatch.setattr(conversation_repository, "create_conversation", insert)
    response = TestClient(app, raise_server_exceptions=False).post(
        "/api/v1/conversations",
        json={"document_id": other_document},
    )
    assert response.status_code == 404
    insert.assert_not_called()


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("owner", 200),
        ("missing", 404),
        ("deleting", 404),
        ("invalid", 422),
        ("mixed", 422),
        ("forged", 422),
    ],
)
def test_explicit_conversation_scope_validation(monkeypatch, kind, expected):
    caller, owned, another, conversation = map(str, (uuid4(), uuid4(), uuid4(), uuid4()))
    lookup = Mock(return_value={"status": "deleting"} if kind == "deleting" else None)
    if kind == "owner":
        lookup.return_value = {"status": "ready"}
    insert = Mock(
        return_value={
            "id": conversation,
            "user_id": caller,
            "document_id": owned,
            "title": "Synthetic",
            "created_at": "2026-12-02T00:00:00Z",
            "updated_at": "2026-12-02T00:00:00Z",
        }
    )
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: caller)
    monkeypatch.setattr(document_repository, "get_document_by_id", lookup)
    monkeypatch.setattr(conversation_repository, "create_conversation", insert)
    body = {"document_id": "bad" if kind == "invalid" else owned}
    if kind == "mixed":
        body["document_ids"] = [owned, another]
    if kind == "forged":
        body["user_id"] = another
    response = TestClient(app).post("/api/v1/conversations", json=body)
    assert response.status_code == expected
    assert insert.call_count == int(kind == "owner")
    if expected == 422:
        lookup.assert_not_called()


def test_historical_foreign_link_is_hidden_by_scoped_repository(monkeypatch):
    caller, document, conversation = map(str, (uuid4(), uuid4(), uuid4()))
    request_paths = []

    def transport(request):
        params = request.url.params
        assert params["user_id"] == params["document.user_id"] == f"eq.{caller}"
        assert params["document.status"] == "neq.deleting"
        assert "conversations_document_id_fkey" in params["select"]
        request_paths.append(request.url.path)
        # A legacy link remains on the caller's row. Its joined metadata is filtered.
        return httpx.Response(
            200, json=[{"id": conversation, "document_id": document, "document": None}]
        )

    with httpx.Client(transport=httpx.MockTransport(transport)) as http:
        db = SyncPostgrestClient("http://fixture/rest/v1", http_client=http)
        monkeypatch.setattr(conversation_repository, "_client", lambda: db)
        monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: caller)
        client = TestClient(app)
        assert client.get("/api/v1/conversations").json() == []
        assert client.get(f"/api/v1/conversations/{conversation}").status_code == 404
    assert len(request_paths) == 2


def test_citation_read_requires_owned_document_and_chunk(monkeypatch):
    owner, document, message, other_document = map(str, (uuid4(), uuid4(), uuid4(), uuid4()))

    def transport(request):
        params = request.url.params
        assert (
            params["user_id"]
            == params["document.user_id"]
            == params["chunk.user_id"]
            == f"eq.{owner}"
        )
        assert params["document.status"] == "neq.deleting"
        assert params["document_id"] == f"eq.{document}"
        assert "documents!inner" in params["select"]
        return httpx.Response(
            200,
            json=[
                {"document_id": document, "chunk": {"document_id": document}, "id": "matching"},
                {
                    "document_id": document,
                    "chunk": {"document_id": other_document},
                    "id": "mismatch",
                },
            ],
        )

    with httpx.Client(transport=httpx.MockTransport(transport)) as http:
        db = SyncPostgrestClient("http://fixture/rest/v1", http_client=http)
        monkeypatch.setattr(citation_repository, "_client", lambda: db)
        rows = citation_repository.get_citations_for_messages(
            [message], owner, document_id=document
        )
    assert [row["id"] for row in rows] == ["matching"]


def test_different_document_in_bound_chat_is_rejected_before_stream(monkeypatch):
    caller, document, other_document, conversation = map(str, (uuid4(), uuid4(), uuid4(), uuid4()))
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: caller)
    monkeypatch.setattr(
        conversation_repository,
        "get_conversation_by_id",
        lambda *_: {"document_id": document},
    )
    stream = Mock(
        side_effect=AssertionError("Scope rejection must precede retrieval and persistence")
    )
    monkeypatch.setattr("app.api.v1.endpoints.chat.rag_service.stream_chat", stream)
    response = TestClient(app).post(
        f"/api/v1/conversations/{conversation}/messages",
        json={"query": "Synthetic question", "document_id": other_document},
    )
    assert response.status_code == 404
    stream.assert_not_called()


def test_omitted_document_keeps_bound_conversation_scope(monkeypatch):
    caller, document, conversation = map(str, (uuid4(), uuid4(), uuid4()))
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: caller)
    monkeypatch.setattr(
        conversation_repository,
        "get_conversation_by_id",
        lambda *_: {"document_id": document},
    )

    async def stream(user, _, request, __):
        assert user == caller
        assert str(request.document_id) == document
        yield {"type": "chunk", "content": "Synthetic answer"}

    monkeypatch.setattr("app.api.v1.endpoints.chat.rag_service.stream_chat", stream)
    response = TestClient(app).post(
        f"/api/v1/conversations/{conversation}/messages",
        json={"query": "Synthetic question"},
    )
    assert response.status_code == 200
    assert "[DONE]" in response.text
