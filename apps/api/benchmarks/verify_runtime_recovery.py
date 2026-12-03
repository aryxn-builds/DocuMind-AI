"""Exercise actual workers, native PostgreSQL and a local Qdrant daemon."""

import json
import os
import socket
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import httpx
import jwt
import psutil
import psycopg
import pymupdf
from cryptography.hazmat.primitives.asymmetric import ec
from psycopg import sql
from psycopg.types.json import Jsonb
from qdrant_client import QdrantClient, models

APP_DIR = Path(__file__).resolve().parents[1]
FIXTURE_PASSWORD = "synthetic-local-only"
RPC_NAMES = {
    "ingestion_claim",
    "ingestion_claim_cleanup",
    "ingestion_control",
    "ingestion_enqueue",
    "ingestion_finish",
    "ingestion_heartbeat",
    "ingestion_latest",
    "ingestion_progress",
    "reserve_resources",
    "create_budgeted_upload",
}


def local_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def until(check, deadline=35):
    limit = time.monotonic() + deadline
    while time.monotonic() < limit:
        if value := check():
            return value
        time.sleep(0.25)
    raise AssertionError("Timed out waiting for the expected fixture state")


@contextmanager
def process(command, cwd, env, *, stderr=subprocess.DEVNULL):
    with subprocess.Popen(
        command, cwd=cwd, env=env, stdout=subprocess.DEVNULL, stderr=stderr
    ) as child:
        try:
            yield child
        finally:
            descendants = []
            if child.poll() is None:
                parent = psutil.Process(child.pid)
                descendants = parent.children(recursive=True)
                for item in [parent, *descendants]:
                    try:
                        item.kill()
                    except psutil.NoSuchProcess:
                        pass
            psutil.wait_procs(descendants, timeout=5)
            child.wait(timeout=5)


def system_env():
    return {
        key: os.environ[key]
        for key in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP")
        if key in os.environ
    }


class Fixture:
    def __init__(self, db_port, vectors):
        self.db_port = db_port
        self.vectors = vectors
        self.files = {}
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.crash_at = None
        self.hit = threading.Event()
        self.resume = threading.Event()
        self.storage_fails = False
        self.vector_delete_fails = False
        self.ledger_fails = False
        self.embeddings = 0
        self.errors = set()

    def conn(self, role=False):
        return psycopg.connect(
            host="127.0.0.1",
            port=self.db_port,
            user="postgres",
            password=FIXTURE_PASSWORD,
            dbname="postgres",
            autocommit=True,
            options="-c role=service_role" if role else "",
        )

    def statement(self, statement, *args):
        with self.conn() as conn:
            return conn.execute(statement, args).fetchone()

    def rpc(self, name, values):
        params = sql.SQL(", ").join(
            sql.SQL("{} := {}").format(sql.Identifier(key), sql.Placeholder()) for key in values
        )
        with self.conn(role=True) as conn:
            row = conn.execute(
                sql.SQL("SELECT public.{}({})").format(sql.Identifier(name), params),
                [
                    Jsonb(value) if isinstance(value, (list, dict)) else value
                    for value in values.values()
                ],
            ).fetchone()
        return row[0]

    def pause(self, point):
        if self.crash_at == point:
            self.hit.set()
            self.resume.wait(30)
            return True
        return False

    def handler(self):
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def reply(self, value, status=200, mime="application/json"):
                result = (
                    value if isinstance(value, bytes) else json.dumps(value, default=str).encode()
                )
                self.send_response(status)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(result)))
                self.end_headers()
                self.wfile.write(result)

            def dispatch(self, raw):
                url = urlsplit(self.path)
                path = url.path
                name = path.rsplit("/", 1)[-1]
                method = self.command
                if path == "/auth/v1/.well-known/jwks.json":
                    key = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(fixture.key.public_key()))
                    return self.reply({"keys": [dict(key, kid="fixture", alg="ES256")]})
                if path.startswith("/rest/v1/rpc/") and name in RPC_NAMES:
                    body = json.loads(raw or b"{}")
                    if fixture.ledger_fails and name == "reserve_resources":
                        return self.reply({"message": "Fixture ledger unavailable"}, 503)
                    if (
                        name == "ingestion_progress"
                        and body["p_stage"] == "parsing"
                        and fixture.pause("before_parsing")
                    ):
                        return
                    if (
                        name == "ingestion_finish"
                        and body["p_error"] is None
                        and fixture.pause("before_finish")
                    ):
                        return
                    return self.reply(fixture.rpc(name, body))
                if path == "/rest/v1/documents":
                    query = {
                        key: values[0][3:]
                        for key, values in parse_qs(url.query).items()
                        if values[0].startswith("eq.")
                    }
                    with fixture.conn(role=True) as conn:
                        rows = conn.execute(
                            """SELECT to_jsonb(d) FROM public.documents d
                               WHERE id = %s AND user_id = %s AND (%s::text IS NULL OR status = %s)""",
                            (
                                UUID(query["id"]),
                                UUID(query["user_id"]),
                                query.get("status"),
                                query.get("status"),
                            ),
                        ).fetchall()
                    return self.reply([row[0] for row in rows])
                if path == "/rest/v1/ingestion_vector_cleanup" and method == "DELETE":
                    task = UUID(parse_qs(url.query)["id"][0][3:])
                    with fixture.conn(role=True) as conn:
                        conn.execute(
                            "DELETE FROM public.ingestion_vector_cleanup WHERE id = %s", (task,)
                        )
                    return self.reply([], 200)
                if path.startswith("/storage/v1/object/upload/sign/documents/"):
                    if method == "POST":
                        return self.reply(
                            {"url": path.removeprefix("/storage/v1") + "?token=fixture"}
                        )
                    fixture.files[path.split("/documents/", 1)[1]] = raw
                    return self.reply({"Key": "fixture"})
                if path == "/storage/v1/object/list/documents":
                    prefix = json.loads(raw)["prefix"].strip("/")
                    return self.reply(
                        [
                            {
                                "name": key.rsplit("/", 1)[1],
                                "id": "fixture",
                                "updated_at": "2026-12-02T00:00:00Z",
                                "metadata": {"size": len(content), "mimetype": "application/pdf"},
                            }
                            for key, content in fixture.files.items()
                            if key.rsplit("/", 1)[0] == prefix
                        ]
                    )
                if path == "/storage/v1/object/documents" and method == "DELETE":
                    if fixture.storage_fails:
                        return self.reply({"message": "Fixture object unavailable"}, 503)
                    for key in json.loads(raw)["prefixes"]:
                        fixture.files.pop(key, None)
                    return self.reply([])
                if path.startswith("/storage/v1/object/") and method == "GET":
                    return self.reply(
                        fixture.files[path.split("/documents/", 1)[1]], mime="application/pdf"
                    )
                if name.endswith(":batchEmbedContents"):
                    fixture.embeddings += 1
                    fixture.pause("during_embedding")
                    count = len(json.loads(raw)["requests"])
                    return self.reply({"embeddings": [{"values": [0.1] * 768}] * count})
                if path.startswith(("/v1/", "/v1beta/")):
                    return self.reply(
                        {
                            "error": {
                                "code": 400,
                                "message": "Synthetic optional generation disabled",
                            }
                        },
                        400,
                    )
                if path == "/" or path.startswith("/collections/"):
                    if path.endswith("/points/delete") and fixture.vector_delete_fails:
                        return self.reply({"status": "Fixture vector delete unavailable"}, 503)
                    result, status = fixture.vectors.request(method, self.path, raw)
                    if method == "PUT" and path.endswith("/points") and status == 200:
                        fixture.pause("during_indexing")
                    return self.reply(result, status)
                return self.reply({"message": "Unexpected fixture request"}, 404)

            def run_request(self):
                try:
                    raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                    self.dispatch(raw)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                except Exception as error:
                    fixture.errors.add(
                        (self.command, urlsplit(self.path).path.split("/")[1], type(error).__name__)
                    )
                    self.reply(
                        {"message": type(error).__name__, "code": getattr(error, "sqlstate", None)},
                        500,
                    )

            do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = run_request

        return Handler

    def job(self, doc):
        return self.statement(
            """SELECT d.status, j.status, j.attempts, j.attempt_id, d.ingestion_generation,
                      (SELECT count(*) FROM public.document_chunks c WHERE c.document_id = d.id)
                 FROM public.documents d
                 JOIN public.processing_jobs j ON j.document_id = d.id WHERE d.id = %s""",
            UUID(doc),
        )

    def point_count(self, doc, generation=None):
        must = [{"key": "document_id", "match": {"value": doc}}]
        if generation:
            must.append({"key": "ingestion_generation", "match": {"value": str(generation)}})
        result, status = self.vectors.request(
            "POST",
            "/collections/document_chunks/points/count",
            json.dumps({"exact": True, "filter": {"must": must}}).encode(),
        )
        if status == 404:
            return 0
        assert status == 200
        return (
            json.loads(result)["result"]["count"]
            if isinstance(result, bytes)
            else result["result"]["count"]
        )


class DaemonVectors:
    def __init__(self, url):
        self.url = url

    def request(self, method, path, raw):
        response = httpx.request(
            method,
            self.url + path,
            content=raw,
            headers={"Content-Type": "application/json"},
            timeout=4,
            trust_env=False,
        )
        return response.content, response.status_code


class LocalVectors:
    """Expose only the fixture's required wire operations over Qdrant Local."""

    def __init__(self, directory):
        self.client = QdrantClient(path=directory, force_disable_check_same_thread=True)
        self.lock = threading.Lock()

    def request(self, method, url, raw):
        path = urlsplit(url).path
        if path == "/":
            return {"title": "qdrant", "version": "1.19.0"}, 200
        data = json.loads(raw or b"{}")
        name = "document_chunks"
        with self.lock:
            if path.endswith("/exists"):
                result = {"exists": self.client.collection_exists(name)}
            elif path.endswith("/count"):
                if not self.client.collection_exists(name):
                    return {}, 404
                result = self.client.count(
                    name, count_filter=models.Filter.model_validate(data["filter"])
                ).model_dump()
            elif path.endswith("/points/delete"):
                result = self.client.delete(
                    name, models.FilterSelector.model_validate(data)
                ).model_dump(mode="json")
            elif path.endswith("/points/query"):
                query = models.QueryRequest.model_validate(data)
                result = self.client.query_points(
                    name,
                    query=query.query,
                    query_filter=query.filter,
                    limit=query.limit,
                    score_threshold=query.score_threshold,
                    with_payload=query.with_payload,
                ).model_dump(mode="json")
            elif path.endswith("/points"):
                points = [models.PointStruct.model_validate(row) for row in data["points"]]
                result = self.client.upsert(name, points).model_dump(mode="json")
            elif path.endswith("/index"):
                # Qdrant Local does not use payload indexes. Return their wire acknowledgement.
                result = {"status": "completed", "operation_id": 0}
            elif method == "PUT":
                result = self.client.create_collection(
                    name, models.VectorParams.model_validate(data["vectors"])
                )
            elif method == "GET" and self.client.collection_exists(name):
                result = self.client.get_collection(name).model_dump(mode="json")
            else:
                return {}, 404
        return {"result": result, "status": "ok", "time": 0.001}, 200


def fixture_client(fixture, base):
    from fastapi.testclient import TestClient

    from app.main import app

    owner = uuid4()
    fixture.statement(
        "INSERT INTO auth.users (id, email, raw_user_meta_data) VALUES (%s,%s,'{}') RETURNING id",
        owner,
        "runtime-owner@example.test",
    )
    token = jwt.encode(
        {
            "sub": str(owner),
            "aud": "authenticated",
            "iss": f"{base}/auth/v1",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=15),
        },
        fixture.key,
        algorithm="ES256",
        headers={"kid": "fixture"},
    )
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


def run_cases(fixture, base, cwd, selected=None, *, client=None, worker_env=None, inspect_ready=None):
    if client is None:
        client = fixture_client(fixture, base)

    def submit(pages=2, uploader=client):
        with pymupdf.open() as pdf:
            for page in range(pages):
                pdf.new_page().insert_textbox(
                    pymupdf.Rect(48, 48, 550, 180),
                    f"Synthetic audit page {page + 1}. This paragraph contains enough text to form a real indexed chunk. "
                    "It verifies document processing across a deliberately interrupted worker attempt.",
                )
            data = pdf.tobytes()
        metadata = {"file_type": "application/pdf", "file_size_bytes": len(data)}
        signed = uploader.post(
            "/api/v1/documents/signed-url", json={"filename": "audit.pdf", **metadata}
        )
        assert signed.status_code == 200, ("sign", signed.status_code)
        upload = signed.json()
        assert urlsplit(upload["signed_url"]).hostname == "127.0.0.1"
        uploaded = httpx.put(
            upload["signed_url"], content=data, headers={"Content-Type": "application/pdf"},
            timeout=5, trust_env=False,
        )
        assert uploaded.is_success, ("signed upload", uploaded.status_code)
        register = {
            "document_id": upload["document_id"],
            "file_path": upload["file_path"],
            "original_filename": "audit.pdf",
            **metadata,
        }
        first = uploader.post("/api/v1/documents/register", json=register)
        repeated = uploader.post("/api/v1/documents/register", json=register)
        assert first.status_code == repeated.status_code == 201, (
            first.status_code,
            repeated.status_code,
        )
        assert first.json()["job_id"] == repeated.json()["job_id"]
        doc = upload["document_id"]
        assert fixture.job(doc)[:3] == ("queued", "queued", 0)
        return doc, upload["file_path"], first.json()["job_id"]

    command = [sys.executable, "-m", "app.ingestion_worker"]
    env = worker_env if worker_env is not None else (
        system_env() | {key: os.environ[key] for key in os.environ if key in WORKER_SETTINGS}
    )
    if env.get("DOCUMIND_PHASE3_PROBE") == "isolated-linux":
        command = [sys.executable, "/ci/apps/api/benchmarks/phase3_ci_worker.py"]
    if inspect_ready is not None:
        doc, _, _ = submit()
        with process(command, cwd, env):
            until(lambda: fixture.job(doc)[0] == "ready")
            assert fixture.job(doc)[5] == 2
            inspect_ready(doc, submit)
        return

    for boundary in ("before_parsing", "during_embedding", "during_indexing", "before_finish"):
        if selected is not None and boundary != selected:
            continue
        expected_pages = 101 if boundary == "during_indexing" else 2
        doc, _, job_id = submit(expected_pages)
        fixture.crash_at = boundary
        fixture.hit.clear()
        fixture.resume.clear()
        with process(command, cwd, env):
            assert fixture.hit.wait(22), boundary
            assert fixture.job(doc)[:3] == ("processing", "processing", 1)
            abandoned = fixture.job(doc)[3]
            pre_crash = fixture.point_count(doc)
        crash = time.monotonic()
        fixture.crash_at = None
        fixture.resume.set()
        with process(command, cwd, env), process(command, cwd, env):
            try:
                final = until(
                    lambda: state if (state := fixture.job(doc))[0] == "ready" else None, 40
                )
            except AssertionError:
                stages = fixture.statement(
                    "SELECT stage, error_details->>'code' FROM public.processing_jobs WHERE id = %s",
                    UUID(job_id),
                )
                print(
                    json.dumps(
                        {
                            "boundary": boundary,
                            "final_states": fixture.job(doc)[:3],
                            "stage_and_error": stages,
                            "fixture_errors": sorted(fixture.errors),
                        }
                    ),
                    flush=True,
                )
                raise
            recovery = round(time.monotonic() - crash, 3)
            assert final[:3] == ("ready", "completed", 2) and final[3] != abandoned
            assert final[5] == expected_pages, (boundary, final[5], expected_pages)
            if boundary == "during_indexing":
                assert pre_crash == 100 < final[5]
                search = client.post(
                    "/api/v1/search",
                    json={
                        "query": "Synthetic evidence",
                        "document_id": doc,
                        "page_numbers": [expected_pages],
                    },
                )
                assert search.status_code == 200
                assert [row["page_number"] for row in search.json()["results"]] == [expected_pages]
            assert final[4] == final[3] and final[5] > 0
            assert fixture.point_count(doc, final[4]) == final[5]
            assert not fixture.rpc(
                "ingestion_finish",
                {
                    "p_job": job_id,
                    "p_attempt": abandoned,
                    "p_chunks": [],
                    "p_page_count": 1,
                    "p_metadata": {},
                    "p_error": None,
                    "p_delay_seconds": None,
                },
            )
            with fixture.conn() as conn:
                conn.execute(
                    "UPDATE public.ingestion_vector_cleanup SET available_at = now() WHERE document_id = %s",
                    (UUID(doc),),
                )
            before_cleanup = fixture.point_count(doc)
            until(lambda: fixture.point_count(doc) == final[5])
            with fixture.conn() as conn:
                pending = lambda: conn.execute(
                    "SELECT count(*) FROM public.ingestion_vector_cleanup WHERE document_id = %s",
                    (UUID(doc),),
                ).fetchone()[0]
                until(lambda: pending() == 0)
        print(
            json.dumps(
                {
                    "crash_boundary": boundary,
                    "recovery_seconds": recovery,
                    "attempts": final[2],
                    "document": final[0],
                    "job": final[1],
                    "stale_finish_rejected": True,
                    "points_at_crash": pre_crash,
                    "points_before_cleanup": before_cleanup,
                    "physical_after_cleanup": fixture.point_count(doc),
                    "logical_chunks": final[5],
                }
            ),
            flush=True,
        )

    doc, file_path, _ = submit()
    fixture.storage_fails = True
    route = f"/api/v1/documents/{doc}"
    assert client.delete(route).status_code == 503
    assert client.get(route + "/download-url").status_code == 404
    assert fixture.job(doc)[:2] == ("deleting", "cancelled")
    fixture.storage_fails = False
    assert client.delete(route).status_code == 204
    assert file_path not in fixture.files
    assert client.delete(route).status_code == 404
    assert client.post(route + "/retry").status_code == 404

    ready_doc, _, _ = submit()
    ready_route = f"/api/v1/documents/{ready_doc}"
    with process(command, cwd, env):
        until(lambda: fixture.job(ready_doc)[0] == "ready")
        assert fixture.point_count(ready_doc) > 0
        fixture.vector_delete_fails = True
        assert client.delete(ready_route).status_code == 204

        def expedite_cleanup():
            with fixture.conn() as conn:
                conn.execute(
                    "UPDATE public.ingestion_vector_cleanup SET available_at = now() WHERE document_id = %s",
                    (UUID(ready_doc),),
                )

        expedite_cleanup()
        until(
            lambda: fixture.statement(
                "SELECT max(attempts) FROM public.ingestion_vector_cleanup WHERE document_id = %s",
                UUID(ready_doc),
            )[0]
        )
        assert fixture.point_count(ready_doc) > 0
        assert client.get(ready_route + "/download-url").status_code == 404
        fixture.vector_delete_fails = False
        expedite_cleanup()
        until(lambda: fixture.point_count(ready_doc) == 0)

    active_doc, _, _ = submit()
    fixture.crash_at = "during_indexing"
    fixture.hit.clear()
    fixture.resume.clear()
    with process(command, cwd, env):
        assert fixture.hit.wait(22)
        assert fixture.point_count(active_doc) > 0
        assert client.delete(f"/api/v1/documents/{active_doc}").status_code == 204
        fixture.crash_at = None
        fixture.resume.set()
        with fixture.conn() as conn:
            conn.execute(
                "UPDATE public.ingestion_vector_cleanup SET available_at = now() WHERE document_id = %s",
                (UUID(active_doc),),
            )
        until(lambda: fixture.point_count(active_doc) == 0)
        assert fixture.job(active_doc) is None

    request = {"query": "Synthetic budget check", "document_id": str(uuid4())}
    if worker_env is None:
        from app.core.config import settings
        settings.request_limits["search"] = (1, 2)
    with fixture.conn() as conn:
        conn.execute(
            "UPDATE public.resource_windows SET window_start = 0 WHERE resource_key LIKE 'http:search:%'"
        )
    assert client.post("/api/v1/search", json=request).status_code == 200
    exhausted = client.post("/api/v1/search", json=request)
    assert exhausted.status_code == 429 and int(exhausted.headers["Retry-After"]) > 0
    with fixture.conn() as conn:
        conn.execute(
            "UPDATE public.resource_windows SET window_start = 0 WHERE resource_key LIKE 'http:search:%'"
        )
    assert client.post("/api/v1/search", json=request).status_code == 200

    fixture.ledger_fails = True
    before = fixture.embeddings
    res = client.post("/api/v1/search", json=request)
    assert res.status_code == 503 and fixture.embeddings == before
    print(
        json.dumps(
            {
                "queued_delete_storage_failure": 503,
                "deleting_preview": 404,
                "retry_delete": 204,
                "repeat_delete": 404,
                "retry_deleted_job": 404,
                "ledger_outage": 503,
                "delete_ready_vector_retry": True,
                "delete_during_indexing": True,
                "local_search_exhaustion": 429,
                "cleared_window": 200,
                "provider_calls_during_ledger_outage": fixture.embeddings - before,
            }
        ),
        flush=True,
    )


WORKER_SETTINGS = {
    "PYTHONPATH",
    "SUPABASE_URL",
    "SUPABASE_SERVICE_ROLE_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_GEMINI_BASE_URL",
    "QDRANT_URL",
    "NO_PROXY",
    "INGESTION_LEASE_SECONDS",
    "INGESTION_POLL_SECONDS",
    "INGESTION_IDLE_POLL_SECONDS",
    "PROCESSING_TIMEOUT_SECONDS",
    "QUOTA_ENABLED",
    "PROVIDER_FREE_BUDGETS",
    "REQUEST_LIMITS",
}


@contextmanager
def vector_backend(cwd):
    if os.environ.get("DOCUMIND_AUDIT_VECTOR_MODE") == "local-engine":
        vectors = LocalVectors(str(Path(cwd) / "vectors"))
        try:
            yield vectors
        finally:
            vectors.client.close()
        return
    binary = str(Path(os.environ["DOCUMIND_AUDIT_QDRANT"]).resolve(strict=True))
    port, grpc_port = local_port(), local_port()
    qdrant_url = f"http://127.0.0.1:{port}"
    qdrant_env = system_env() | {
        "QDRANT__SERVICE__HOST": "127.0.0.1",
        "QDRANT__SERVICE__HTTP_PORT": str(port),
        "QDRANT__SERVICE__GRPC_PORT": str(grpc_port),
        "QDRANT__TELEMETRY_DISABLED": "true",
    }
    with process([binary], cwd, qdrant_env):

        def qdrant_ready():
            try:
                return httpx.get(f"{qdrant_url}/collections", timeout=1, trust_env=False).is_success
            except httpx.TransportError:
                return False

        until(qdrant_ready, 12)
        yield DaemonVectors(qdrant_url)


def main():
    selected = os.environ.get("DOCUMIND_RUNTIME_BOUNDARY")
    with TemporaryDirectory(prefix="documind-recovery-") as cwd:
        with vector_backend(cwd) as vectors:
            fixture = Fixture(int(sys.argv[1]), vectors)
            with ThreadingHTTPServer(("127.0.0.1", 0), fixture.handler()) as server:
                base = f"http://127.0.0.1:{server.server_port}"
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                clean_env = system_env()
                budget = {
                    "requests_per_minute": 100,
                    "requests_per_day": 100,
                    "tokens_per_minute": 1000000,
                    "tokens_per_day": 1000000,
                }
                clean_env.update(
                    PYTHONPATH=str(APP_DIR),
                    SUPABASE_URL=base,
                    SUPABASE_SERVICE_ROLE_KEY="fixture-only",
                    GEMINI_API_KEY="fixture-only",
                    GOOGLE_GEMINI_BASE_URL=base,
                    QDRANT_URL=base,
                    NO_PROXY="*",
                    INGESTION_LEASE_SECONDS="15",
                    INGESTION_POLL_SECONDS="0.25",
                    INGESTION_IDLE_POLL_SECONDS="2",
                    PROCESSING_TIMEOUT_SECONDS="35",
                    QUOTA_ENABLED="true",
                    PROVIDER_FREE_BUDGETS=json.dumps(
                        {"gemini/gemini-embedding-2": budget, "gemini/*": budget}
                    ),
                    REQUEST_LIMITS=json.dumps(
                        dict.fromkeys(("chat", "search", "upload", "register", "retry"), [100, 100])
                    ),
                )
                os.environ.clear()
                os.environ.update(clean_env)
                sys.path.insert(0, str(APP_DIR))
                previous_dir = Path.cwd()
                os.chdir(cwd)
                try:
                    run_cases(fixture, base, cwd, selected)
                finally:
                    os.chdir(previous_dir)
                    fixture.resume.set()
                    server.shutdown()
                    thread.join()


if __name__ == "__main__":
    main()
