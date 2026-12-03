"""Run recovery and tenant checks against disposable runner services."""

import json
import os
import re
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import jwt
import psycopg
from psycopg.conninfo import conninfo_to_dict

from verify_runtime_recovery import (
    APP_DIR, DaemonVectors, Fixture, local_port, process, run_cases, system_env, until,
)

SUPABASE = "http://127.0.0.1:54321"
QDRANT = "http://127.0.0.1:6333"
ROOT = APP_DIR.parents[1]
BROWSER_REPLAY = sys.argv[1:] == ["browser"]


class LiveStorage:
    def __init__(self, transport, key):
        self.transport = transport
        self.key = key

    def __contains__(self, path):
        result = self.transport.get(
            f"{SUPABASE}/storage/v1/object/documents/{path}",
            headers={"apikey": self.key, "Authorization": f"Bearer {self.key}"},
        )
        assert result.status_code in (200, 400, 404), ("Storage existence", result.status_code)
        if result.status_code == 400:
            assert str(result.json().get("statusCode")) == "404", "Unexpected Storage error"
        return result.status_code == 200


class LiveFixture(Fixture):
    def __init__(self, transport, status):
        super().__init__(54322, DaemonVectors(QDRANT))
        self.transport = transport
        self.chat_fixture_calls = 0
        self.conversation_patch_status = None
        self.reject_conversation_update = False
        self.dsn = status["DB_URL"]
        db = conninfo_to_dict(self.dsn)
        assert db["host"] in ("localhost", "127.0.0.1") and db["port"] == "54322"
        self.files = LiveStorage(transport, status["SERVICE_ROLE_KEY"])

    def conn(self, role=False):
        return psycopg.connect(
            self.dsn, autocommit=True,
            options="-c role=service_role" if role else "",
        )

    def handler(self):
        base = super().handler()
        fixture = self

        class Handler(base):
            do_OPTIONS = base.run_request

            def dispatch(self, raw):
                path = urlsplit(self.path).path
                method = self.command
                if path.endswith(":batchEmbedContents") or path.endswith(":embedContent"):
                    fixture.embeddings += 1
                    fixture.pause("during_embedding")
                    vector = {"values": [0.1] * 768}
                    if path.endswith(":batchEmbedContents"):
                        return self.reply({"embeddings": [vector] * len(json.loads(raw)["requests"])})
                    return self.reply({"embedding": vector})
                if path.endswith(":streamGenerateContent"):
                    # Chat supplies systemInstruction; ingestion's optional summaries do not.
                    # Keep the recovery fixture at one indexed text chunk per physical page.
                    has_chat_instructions = bool(json.loads(raw).get("systemInstruction"))
                    if has_chat_instructions:
                        fixture.chat_fixture_calls += 1
                    answer = "Synthetic page evidence [Source: 1]." if has_chat_instructions else ""
                    chunk = {"candidates": [{"content": {"role": "model", "parts": [
                        {"text": answer},
                    ]}, "finishReason": "STOP"}]}
                    return self.reply(f"data: {json.dumps(chunk)}\n\n".encode(), mime="text/event-stream")
                if path.startswith(("/v1/", "/v1beta/")):
                    return super().dispatch(raw)

                if path.startswith(("/auth/v1/", "/rest/v1/", "/storage/v1/")):
                    origin = SUPABASE
                elif path == "/" or path.startswith("/collections/"):
                    origin = QDRANT
                else:
                    return self.reply({"message": "Unexpected test route"}, 404)

                if path == "/rest/v1/rpc/reserve_resources" and fixture.ledger_fails:
                    return self.reply({"message": "Injected ledger transport failure"}, 503)
                if path == "/storage/v1/object/documents" and method == "DELETE" and fixture.storage_fails:
                    return self.reply({"message": "Injected Storage failure"}, 503)
                if path.endswith("/points/delete") and fixture.vector_delete_fails:
                    return self.reply({"status": "Injected vector deletion failure"}, 503)
                if path == "/rest/v1/rpc/ingestion_progress" and json.loads(raw)["p_stage"] == "parsing":
                    if BROWSER_REPLAY:
                        time.sleep(5)  # Keep the real progress state visible for at least one browser poll.
                    if fixture.pause("before_parsing"):
                        return
                if path == "/rest/v1/rpc/ingestion_finish" and json.loads(raw)["p_error"] is None:
                    if fixture.pause("before_finish"):
                        return

                headers = {
                    key: value for key, value in self.headers.items()
                    if key.lower() not in {
                        "host", "content-length", "connection", "accept-encoding", "transfer-encoding",
                    }
                }
                conversation_update = method == "PATCH" and path == "/rest/v1/conversations"
                if conversation_update and fixture.reject_conversation_update:
                    return self.reply({"code": "57014", "message": "Synthetic update failure"}, 503)
                result = fixture.transport.request(method, origin + self.path, content=raw, headers=headers)
                if conversation_update:
                    fixture.conversation_patch_status = result.status_code
                if method == "PUT" and path.endswith("/points") and result.is_success:
                    # Hold the acknowledgment after a real Qdrant commit.
                    fixture.pause("during_indexing")
                self.send_response(result.status_code)
                for name in ("content-type", "content-range", "preference-applied",
                             "access-control-allow-origin", "access-control-allow-methods",
                             "access-control-allow-headers", "access-control-expose-headers", "vary"):
                    if name in result.headers:
                        self.send_header(name, result.headers[name])
                self.send_header("Content-Length", str(len(result.content)))
                self.end_headers()
                self.wfile.write(result.content)

        return Handler


def expect(response, code, step):
    assert response.status_code == code, (step, response.status_code, code)
    return response


def sign_in(transport, status, label):
    email = f"{label}-{uuid4().hex}@example.com"
    password = uuid4().hex
    admin = status["SERVICE_ROLE_KEY"]
    credentials = {"email": email, "password": password}
    expect(transport.post(
        f"{SUPABASE}/auth/v1/admin/users", json={**credentials, "email_confirm": True},
        headers={"apikey": admin, "Authorization": f"Bearer {admin}"},
    ), 200, "Auth create user")
    session = expect(transport.post(
        f"{SUPABASE}/auth/v1/token", params={"grant_type": "password"},
        headers={"apikey": status["ANON_KEY"]}, json=credentials,
    ), 200, "Auth sign-in").json()
    token = session["access_token"]
    assert jwt.get_unverified_header(token)["alg"] in {"ES256", "RS256"}, "Expected asymmetric Auth JWT"
    return session["user"]["id"], token


def verify_migration(fixture, owner, other):
    owner_migration = ROOT / "supabase/migrations/20261202043310_constrain_conversation_document_owner.sql"
    scope_test = ROOT / "supabase/tests/test_conversation_scope.sql"
    with fixture.conn() as conn:
        conn.execute(scope_test.read_text(encoding="utf-8"))
        conn.execute("BEGIN")
        try:
            # Recreate the schema immediately before the migration inside a rollback-only transaction.
            conn.execute("ALTER TABLE conversations DROP CONSTRAINT conversations_document_owner_fkey")
            conn.execute("DROP INDEX documents_id_user_id_key")
            document, conversation = uuid4(), uuid4()
            conn.execute(
                "INSERT INTO documents (id,user_id,title,original_filename,file_path,file_type,file_size_bytes) "
                "VALUES (%s,%s,'fixture','fixture.pdf',%s,'application/pdf',10)",
                (document, owner, f"{owner}/{document}/fixture.pdf"),
            )
            conn.execute(
                "INSERT INTO conversations (id,user_id,document_id) VALUES (%s,%s,%s)",
                (conversation, other, document),
            )
            conn.execute(owner_migration.read_text(encoding="utf-8"))
            validate = "ALTER TABLE conversations VALIDATE CONSTRAINT conversations_document_owner_fkey"
            try:
                with conn.transaction():
                    conn.execute(validate)
            except psycopg.errors.ForeignKeyViolation:
                pass
            else:
                raise AssertionError("Historical mismatch must block validation")
            conn.execute("UPDATE conversations SET document_id = NULL WHERE id = %s", (conversation,))
            conn.execute(validate)
            assert conn.execute(
                "SELECT user_id::text, document_id FROM conversations WHERE id = %s", (conversation,),
            ).fetchone() == (other, None)
        finally:
            conn.execute("ROLLBACK")


def inspect_disabled_ingestion(directory, env, alice, bob, document):
    port = local_port()
    base = f"http://127.0.0.1:{port}"
    command = [sys.executable, "-m", "uvicorn", "app.main:app",
               "--host", "127.0.0.1", "--port", str(port), "--no-access-log"]
    documents = "/api/v1/documents"
    upload = {"filename": "fixture.pdf", "file_type": "application/pdf", "file_size_bytes": 14}
    register = {
        "document_id": document, "file_path": f"fixture/{document}/fixture.pdf",
        "original_filename": upload["filename"], "file_type": upload["file_type"],
        "file_size_bytes": upload["file_size_bytes"],
    }
    with process(command, directory, env | {"INGESTION_EXECUTION_MODE": "disabled"}):
        def ready():
            try:
                return alice.get(base + "/ready").status_code == 200
            except httpx.TransportError:
                return False

        until(ready)
        result = expect(alice.get(base + documents + "/"), 200, "disabled intake document list").json()
        assert result["ingestion_accepting"] is False
        assert any(doc["id"] == document and doc["status"] == "ready" for doc in result["documents"])
        expect(bob.get(f"{base}{documents}/{document}"), 404, "disabled intake foreign document")
        for path, payload in (("signed-url", upload), ("register", register), (f"{document}/retry", None)):
            result = expect(alice.post(f"{base}{documents}/{path}", json=payload), 503, "disabled intake")
            assert result.json() == {"detail": "Document ingestion is temporarily unavailable."}
    print(json.dumps({"passed": ["disabled ingestion preserves scoped access and rejects new intake"]}), flush=True)


def inspect_tenants(fixture, status, alice, bob, bob_token, document, submit):
    collection = expect(
        fixture.transport.get(QDRANT + "/collections/document_chunks"), 200, "Qdrant collection",
    ).json()["result"]
    vectors = collection["config"]["params"]["vectors"]
    assert vectors["size"] == 768 and vectors["distance"] == "Cosine", "Qdrant vector schema"
    assert {"user_id", "document_id", "ingestion_generation", "page_number"} <= collection["payload_schema"].keys()
    bob_document, _, _ = submit(uploader=bob)
    until(lambda: fixture.job(bob_document)[0] == "ready")
    route = f"/api/v1/documents/{document}"
    download = expect(alice.get(route + "/download-url"), 200, "owner signed download").json()["url"]
    assert urlsplit(download).hostname in ("127.0.0.1", "localhost")
    assert expect(fixture.transport.get(download), 200, "Storage signed GET").content.startswith(b"%PDF")
    expect(bob.get(route + "/download-url"), 404, "foreign signed download")
    expect(bob.get(route), 404, "foreign document")

    db_headers = {"apikey": status["ANON_KEY"], "Authorization": f"Bearer {bob_token}"}
    for target, count in ((bob_document, 1), (document, 0)):
        result = expect(fixture.transport.get(
            f"{SUPABASE}/rest/v1/documents",
            params={"id": f"eq.{target}", "select": "id"}, headers=db_headers,
        ), 200, "direct Data API RLS")
        assert len(result.json()) == count, "Database RLS scope"

    route = "/api/v1/conversations"
    expect(bob.post(route, json={"document_id": document}), 404, "foreign conversation binding")
    thread = expect(alice.post(route, json={"document_id": document}), 200, "owner conversation").json()["id"]
    messages = f"{route}/{thread}/messages"
    expect(bob.get(f"{route}/{thread}"), 404, "foreign conversation detail")
    expect(bob.post(messages, json={"query": "Synthetic evidence"}), 404, "foreign conversation stream")
    assert thread not in {item["id"] for item in expect(bob.get(route), 200, "foreign sidebar").json()}
    assert any(item["id"] == thread and item["document_filename"] == "audit.pdf"
               for item in expect(alice.get(route), 200, "owner sidebar").json())
    question = "Synthetic evidence on page 2"
    before_calls = fixture.chat_fixture_calls
    with alice.stream("POST", messages, json={"query": question}) as response:
        expect(response, 200, "owner stream")
        assert response.headers["content-type"].startswith("text/event-stream")
        events = [line[6:] for line in response.iter_lines() if line.startswith("data: ")]
    assert events and events[-1] == "[DONE]", (
        "SSE completion", len(events),
        sum("error" in json.loads(event) for event in events if event != "[DONE]"),
        fixture.chat_fixture_calls,
    )
    payloads = [json.loads(event) for event in events[:-1]]
    assert not any("error" in event for event in payloads), "Successful SSE emitted an error"
    assert fixture.chat_fixture_calls > before_calls, "Chat provider was called"
    assert fixture.conversation_patch_status == 200, "Conversation PATCH forwarded to PostgREST"
    answer = "".join(event["content"] for event in payloads if event.get("type") == "chunk")
    assert "Synthetic page evidence" in answer, "SSE answer text"
    citations = [item for event in payloads for item in event.get("citations", [])]
    assert len(citations) == 1
    assert citations[0]["document_id"] == document and citations[0]["page_number"] == 2
    refreshed = expect(alice.get(f"{route}/{thread}"), 200, "owner history refresh").json()
    assert refreshed["title"] == question, "Persisted conversation title"
    user_message, assistant_message = refreshed["messages"]
    assert (user_message["role"], user_message["content"]) == ("user", question)
    assert (assistant_message["role"], assistant_message["content"]) == ("assistant", answer)
    persisted, = assistant_message["citations"]
    assert persisted["chunk_id"] == citations[0]["chunk_id"] and persisted["page_number"] == 2
    citation = fixture.statement(
        "SELECT c.id FROM citations c JOIN document_chunks dc ON dc.id=c.document_chunk_id "
        "WHERE c.message_id=%s AND c.page_number=2 AND dc.page_number=2 AND dc.document_id=%s "
        "AND c.user_id=dc.user_id",
        assistant_message["id"], document,
    )
    assert citation, "Persisted page-2 citation linked to owned chunk"
    assert expect(fixture.transport.get(
        f"{SUPABASE}/rest/v1/citations", params={"id": f"eq.{citation[0]}", "select": "id"},
        headers=db_headers,
    ), 200, "direct citation RLS").json() == []

    before_calls = fixture.chat_fixture_calls
    fixture.reject_conversation_update = True
    try:
        with alice.stream("POST", messages, json={"query": "Synthetic failing update"}) as response:
            expect(response, 200, "failure stream HTTP handshake")
            events = [line[6:] for line in response.iter_lines() if line.startswith("data: ")]
    finally:
        fixture.reject_conversation_update = False
    assert len(events) == 1 and events[0] != "[DONE]", "Failure stream terminates without DONE"
    assert json.loads(events[0]) == {"error": "Generation failed. Please try again."}
    assert fixture.chat_fixture_calls == before_calls, "Failed update made no chat provider call"
    print(json.dumps({"passed": ["PostgREST conversation PATCH 200", "SSE answer and DONE",
                                 "user and assistant persisted", "page-2 citation and history",
                                 "foreign citation blocked", "failure SSE without DONE"]}), flush=True)

    # Each HTTP request still passes admission. Reset only the disposable search window.
    def search(client, target):
        with fixture.conn() as conn:
            conn.execute("UPDATE resource_windows SET window_start = 0 WHERE resource_key LIKE 'http:search:%'")
        return expect(client.post("/api/v1/search", json={
            "query": "Synthetic cache boundary", "document_id": target, "page_numbers": [2],
        }), 200, "scoped page search").json()["results"]

    before = fixture.embeddings
    assert [(item["document_id"], item["page_number"]) for item in search(alice, document)] == [(document, 2)]
    assert search(alice, document) and fixture.embeddings == before + 1
    assert search(bob, document) == []
    assert [(item["document_id"], item["page_number"]) for item in search(bob, bob_document)] == [(bob_document, 2)]
    assert search(bob, bob_document) and fixture.embeddings == before + 2
    with fixture.conn() as conn:
        conn.execute("UPDATE resource_windows SET window_start = 0 WHERE resource_key LIKE 'http:search:%'")
    # A ready owned document and a fresh query would require an embedding if admission were bypassed.
    admitted = {"query": "Synthetic quota warm-up", "document_id": document, "page_numbers": [2]}
    denied = {"query": "Synthetic uncached rejection", "document_id": document, "page_numbers": [2]}
    expect(alice.post("/api/v1/search", json=admitted), 200, "search quota warm-up")
    before = fixture.embeddings, fixture.chat_fixture_calls
    limited = expect(alice.post("/api/v1/search", json=denied), 429, "search quota rejection")
    assert int(limited.headers["Retry-After"]) > 0
    assert (fixture.embeddings, fixture.chat_fixture_calls) == before
    fixture.ledger_fails = True
    try:
        expect(alice.post("/api/v1/search", json=denied), 503, "owned search ledger failure")
        expect(alice.post(messages, json={"query": denied["query"]}), 503, "owned chat ledger failure")
        assert (fixture.embeddings, fixture.chat_fixture_calls) == before
    finally:
        fixture.ledger_fails = False
    print(json.dumps({"passed": ["owned search HTTP 429", "owned search/chat HTTP 503",
                                 "zero embedding/chat calls after admission rejection"]}), flush=True)
    print(json.dumps({"passed": ["issued JWT", "signed GET", "Data API RLS", "conversation ownership",
                                "SSE and citations", "tenant cache and page filters",
                                "Qdrant schema and indexes"]}), flush=True)


def main():
    assert os.environ.get("GITHUB_ACTIONS") == "true" and sys.platform == "linux"
    status = json.loads(Path(os.environ["DOCUMIND_SUPABASE_STATUS"]).read_text(encoding="utf-8"))
    api = urlsplit(status["API_URL"])
    assert api.hostname in ("127.0.0.1", "localhost") and api.port == 54321
    with httpx.Client(timeout=55, trust_env=False) as transport, TemporaryDirectory() as directory:
        fixture = LiveFixture(transport, status)
        expect(transport.get(QDRANT + "/readyz"), 200, "Qdrant readiness")
        phase = transport.get(SUPABASE + "/auth/v1/.well-known/jwks.json")
        assert expect(phase, 200, "Auth JWKS").json()["keys"], "Auth JWKS keys"
        alice_id, alice_token = sign_in(transport, status, "owner")
        bob_id, bob_token = sign_in(transport, status, "other")
        verify_migration(fixture, alice_id, bob_id)
        print(json.dumps({"passed": ["owner constraint and historical validation"]}), flush=True)
        issuer = jwt.decode(alice_token, options={"verify_signature": False})["iss"]
        assert re.fullmatch(r"http://(?:127\.0\.0\.1|localhost):54321/auth/v1", issuer)

        with ThreadingHTTPServer(("127.0.0.1", 0), fixture.handler()) as server:
            base = f"http://127.0.0.1:{server.server_port}"
            port = 18001 if BROWSER_REPLAY else local_port()
            budget = dict(requests_per_minute=100, requests_per_day=1000,
                          tokens_per_minute=1_000_000, tokens_per_day=10_000_000)
            env = system_env() | {
                "PYTHONPATH": "/app", "SUPABASE_URL": base, "SUPABASE_JWT_ISSUER": issuer,
                "SUPABASE_SERVICE_ROLE_KEY": status["SERVICE_ROLE_KEY"], "QDRANT_URL": base,
                "GEMINI_API_KEY": "synthetic-only", "GOOGLE_GEMINI_BASE_URL": base,
                "DEFAULT_LLM_PROVIDER": "gemini", "INGESTION_LEASE_SECONDS": "15",
                "INGESTION_POLL_SECONDS": "0.25", "INGESTION_IDLE_POLL_SECONDS": "2",
                "PROCESSING_TIMEOUT_SECONDS": "45", "QUOTA_ENABLED": "true",
                "PROVIDER_FREE_BUDGETS": json.dumps(dict.fromkeys((
                    "gemini/gemini-embedding-2", "gemini/gemini-3.8-flash",
                    "gemini/gemini-3.6-flash", "gemini/*",
                ), budget)),
                "BACKEND_CORS_ORIGINS": '["http://127.0.0.1:3000"]' if BROWSER_REPLAY else '["http://localhost:3000"]',
                "REQUEST_LIMITS": json.dumps({
                    "search": [1, 2], "upload": [30, 60], "register": [60, 120],
                    "chat": [12, 24], "retry": [12, 24],
                }),
            }
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                command = [sys.executable, "-m", "uvicorn", "app.main:app",
                           "--host", "127.0.0.1", "--port", str(port), "--no-access-log"]
                url = f"http://127.0.0.1:{port}"
                with (Path(directory) / "api-diagnostics.log").open("w+") as api_log, process(
                    command, directory, env, stderr=api_log,
                ), httpx.Client(
                    base_url=url, headers={"Authorization": f"Bearer {alice_token}"},
                    timeout=55, trust_env=False,
                ) as alice, httpx.Client(
                    base_url=url, headers={"Authorization": f"Bearer {bob_token}"},
                    timeout=55, trust_env=False,
                ) as bob:
                    def ready():
                        try:
                            return transport.get(url + "/ready").status_code == 200
                        except httpx.TransportError:
                            return False

                    until(ready)
                    expect(transport.get(url + "/health"), 200, "candidate API health")
                    identity = "/api/v1/me"
                    assert expect(alice.get(identity), 200, "verified JWT").json()["id"] == alice_id
                    expect(alice.get(identity, headers={"Authorization": "Bearer invalid"}), 401, "invalid JWT")
                    if BROWSER_REPLAY:
                        import pymupdf
                        with pymupdf.open() as pdf:
                            for page in range(1, 3):
                                sheet = pdf.new_page()
                                marker = (1, 0, 0) if page == 1 else (0, 0, 1)
                                sheet.draw_rect(sheet.rect, color=None, fill=marker)
                                sheet.insert_textbox(
                                    pymupdf.Rect(48, 48, 550, 180),
                                    f"Synthetic browser audit page {page}. This text is long enough "
                                    "for the worker to retain and index the physical page as a source.",
                                )
                            pdf.save("/browser/document.pdf")
                        worker = [sys.executable, "-m", "app.ingestion_worker"]
                        with process(worker, directory, env):
                            Path("/browser/ready").touch()
                            until(lambda: Path("/browser/finished").exists(), deadline=360)
                        return
                    def inspect_ready(doc, submit):
                        inspect_disabled_ingestion(directory, env, alice, bob, doc)
                        inspect_tenants(fixture, status, alice, bob, bob_token, doc, submit)

                    try:
                        run_cases(
                            fixture, base, directory, client=alice, worker_env=env,
                            inspect_ready=inspect_ready if sys.argv[1:] == ["chat"] else None,
                        )
                    finally:
                        api_log.seek(0)
                        # Match only the permitted structured fields. Provider bodies and DB details stay local.
                        markers = re.findall(
                            r"\bchat\.stage_failed operation=[a-z_]+ error_type=[A-Za-z][A-Za-z0-9_]*"
                            r" code=(?:[A-Z0-9]{5}|PGRST[0-9]{3}|-) status=(?:[1-5][0-9]{2}|-)"
                            r" correlation_id=(?:[0-9a-f]{32}|-) elapsed_ms=[0-9]+\.[0-9]{2}\b",
                            api_log.read(),
                        )
                        print(json.dumps({"chat_stage_failures": markers[-12:]}), flush=True)
            finally:
                fixture.resume.set()
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    try:
        main()
    except AssertionError as error:
        # Only assertion labels, source lines and numeric HTTP statuses belong in CI logs.
        import traceback
        last = traceback.extract_tb(error.__traceback__)[-1]
        print(json.dumps({"failed_at": f"{Path(last.filename).name}:{last.lineno}",
                          "type": type(error).__name__, "assertion": str(error)}), flush=True)
        sys.exit(1)
    except Exception as error:
        import traceback
        last = traceback.extract_tb(error.__traceback__)[-1]
        print(json.dumps({"failed_at": f"{Path(last.filename).name}:{last.lineno}",
                          "type": type(error).__name__}), flush=True)
        sys.exit(1)
