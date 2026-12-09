import json
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from postgrest import SyncPostgrestClient
from postgrest.exceptions import APIError

from app.api.v1.endpoints import chat
from app.repositories import citation_repository as citations, conversation_repository as conversations


@pytest.fixture
def surface(monkeypatch):
    owner, foreign, doc, other_doc, deleted, bound, unbound, historical, message, chunk = (str(uuid4()) for _ in range(10))
    date = "2026-12-04T00:00:00Z"
    base = {"user_id": owner, "title": "Synthetic", "created_at": date, "updated_at": date}
    threads = [
        base | {"id": bound, "document_id": doc},
        base | {"id": unbound, "document_id": None},
        base | {"id": historical, "document_id": other_doc},
    ]
    docs = {
        doc: {"id": doc, "user_id": owner, "status": "ready", "original_filename": "fixture.pdf"},
        other_doc: {"id": other_doc, "user_id": foreign, "status": "ready"},
        deleted: {"id": deleted, "user_id": owner, "status": "deleting"},
    }
    rows = []
    for candidate_doc, chunk_doc, chunk_owner in ((doc, doc, owner), (other_doc, other_doc, foreign),
                                                   (doc, other_doc, owner), (doc, doc, foreign)):
        rows.append({
            "id": str(uuid4()), "user_id": owner, "message_id": message, "document_id": candidate_doc,
            "document_chunk_id": chunk, "page_number": 2, "created_at": date, "excerpt": "fixture", "relevance_score": 0.9,
            "document": {"id": candidate_doc}, "chunk": {"document_id": chunk_doc}, "_owner": chunk_owner,
        })
    writes = []
    emitted = []

    def endpoint(request):
        query = request.url.params
        if request.method == "POST":
            value = json.loads(request.content)
            writes.append(value)
            return httpx.Response(201, json=[value | {"created_at": date, "updated_at": date}])
        if request.url.path.endswith("/conversations"):
            assert query["select"] == "*,document:documents!conversations_document_id_fkey(id,original_filename)"
            tenant = query["user_id"].removeprefix("eq.")
            assert query["document.user_id"] == "eq." + tenant
            assert query["document.status"] == "neq.deleting"
            found = []
            for thread in threads:
                if thread["user_id"] != tenant or ("id" in query and query["id"] != "eq." + thread["id"]):
                    continue
                if "document_id" in query and query["document_id"] != "eq." + str(thread["document_id"]):
                    continue
                document = docs.get(thread["document_id"])
                document = document if document and document["user_id"] == tenant else None
                found.append(thread | {"document": document})
            if "application/vnd.pgrst.object" in request.headers.get("accept", ""):
                if not found:
                    return httpx.Response(406, json={"code": "PGRST116", "details": "The result contains 0 rows", "message": "Object requested"})
                return httpx.Response(200, json=found[0])
            return httpx.Response(200, json=found)
        assert request.url.path.endswith("/citations")
        assert query["document.user_id"] == query["chunk.user_id"] == query["user_id"] == "eq." + owner
        assert query["document.status"] == "neq.deleting"
        assert query["document_id"] == "eq." + doc
        return httpx.Response(200, json=[{k: v for k, v in row.items() if k != "_owner"}
                                        for row in rows if row["document_id"] == doc and row["_owner"] == owner])

    def lookup(doc_id, tenant):
        document = docs.get(str(doc_id))
        return document if document and document["user_id"] == tenant else None

    async def stream(user, convo, request, scope):
        emitted.append((user, str(request.document_id), scope["id"]))
        yield {"content": "synthetic"}

    with SyncPostgrestClient("http://fixture.invalid") as client:
        client.session._transport = httpx.MockTransport(endpoint)
        monkeypatch.setattr(conversations, "_client", lambda: client)
        monkeypatch.setattr(citations, "_client", lambda: client)
        monkeypatch.setattr(chat.document_repository, "get_document_by_id", lookup)
        monkeypatch.setattr(chat.message_repository, "list_messages_for_conversation", lambda *_: [{
            "id": message, "conversation_id": bound, "user_id": owner, "role": "assistant",
            "content": "synthetic", "created_at": date,
        }])
        monkeypatch.setattr(chat.rag_service, "stream_chat", stream)
        app = FastAPI()
        app.include_router(chat.router, prefix="/api/v1")
        identity = [owner]
        app.dependency_overrides[chat.get_current_user] = lambda: identity[0]
        with TestClient(app) as api:
            yield api, dict(owner=owner, foreign=foreign, doc=doc, other=other_doc, deleted=deleted, bound=bound,
                            unbound=unbound, historical=historical, identity=identity, writes=writes, emitted=emitted)


def test_owner_create_and_unbound_contract(surface):
    api, v = surface
    r = api.post("/api/v1/conversations", json={"document_id": v["doc"]})
    assert r.status_code == 200
    assert r.json()["document_id"] == v["doc"]
    assert api.post("/api/v1/conversations", json={}).json()["document_id"] is None


def test_missing_foreign_deleted_document_are_indistinguishable(surface):
    api, v = surface
    for target in (v["other"], str(uuid4()), v["deleted"]):
        r = api.post("/api/v1/conversations", json={"document_id": target})
        assert (r.status_code, r.json()) == (404, {"detail": "Document not found"})
    assert not v["writes"]
    assert api.post("/api/v1/conversations", json={"document_id": "bad-id"}).status_code == 422


def test_sidebar_and_history_hide_invalid_legacy_link_and_foreign_citations(surface):
    api, v = surface
    r = api.get("/api/v1/conversations")
    assert r.status_code == 200 and [x["id"] for x in r.json()] == [v["bound"], v["unbound"]]
    assert r.json()[0]["document_filename"] == "fixture.pdf"
    assert api.get("/api/v1/conversations/" + v["historical"]).status_code == 404
    r = api.get("/api/v1/conversations/" + v["bound"])
    assert r.status_code == 200
    assert [x["page_number"] for x in r.json()["messages"][0]["citations"]] == [2]
    v["identity"][0] = v["foreign"]
    assert api.get("/api/v1/conversations/" + v["bound"]).status_code == 404


def test_stream_is_bound_before_generation(surface, admitted_bge_chat):
    api, v = surface
    base = "/api/v1/conversations/"
    for convo, doc in ((v["historical"], None), (v["bound"], v["other"]), (v["unbound"], v["other"])):
        r = api.post(base + convo + "/messages", json={"query": "Fixture", "document_id": doc})
        assert r.status_code == 404
    assert not v["emitted"]
    r = api.post(base + v["bound"] + "/messages", json={"query": "Fixture"})
    assert r.status_code == 200 and "[DONE]" in r.text
    assert v["emitted"] == [(v["owner"], v["doc"], v["bound"])]


def test_reference_deleted_during_write_has_generic_error(surface, monkeypatch):
    api, v = surface
    def gone(**_kwargs):
        raise APIError({"code": "23503", "message": "synthetic FK failure"})
    monkeypatch.setattr(conversations, "create_conversation", gone)
    r = api.post("/api/v1/conversations", json={"document_id": v["doc"]})
    assert (r.status_code, r.json()) == (404, {"detail": "Document not found"})
