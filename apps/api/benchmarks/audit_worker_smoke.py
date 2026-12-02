"""Run the real worker entry point against synthetic loopback HTTP fixtures."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import psutil
import pymupdf


def run():
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((48, 72), "Synthetic audit evidence. " * 5)
        document = pdf.tobytes()
    owner = str(uuid.uuid4())
    jobs = []
    for content in (document, b"corrupt synthetic PDF"):
        doc_id = str(uuid.uuid4())
        jobs.append({
            "job_id": str(uuid.uuid4()), "attempt_id": str(uuid.uuid4()), "attempts": 1,
            "user_id": owner, "document_id": doc_id, "file_type": "application/pdf",
            "title": "Synthetic audit", "file_size_bytes": len(content),
            "file_path": f"{owner}/{doc_id}/audit.pdf",
        })
    contents = {job["file_path"]: content for job, content in zip(
        jobs, (document, b"corrupt synthetic PDF"), strict=True
    )}
    active = {}
    stages = {}
    outcomes = {}
    points = set()
    embeddings = []
    unexpected = set()
    done = threading.Event()
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def send_data(self, data, status=200, content_type="application/json"):
            body = data if isinstance(data, bytes) else json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def dispatch(self):
            path = urlsplit(self.path).path
            size = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(size)) if size else {}
            name = path.rsplit("/", 1)[-1]
            if path == "/":
                return self.send_data({"title": "qdrant", "version": "1.18.0"})
            if name == "ingestion_claim":
                job = jobs.pop(0) if jobs else None
                if job:
                    active[job["job_id"]] = job
                elif len(outcomes) == 2:
                    done.set()
                return self.send_data(job)
            if name == "ingestion_claim_cleanup":
                return self.send_data(None)
            if name == "ingestion_heartbeat":
                return self.send_data(True)
            if name == "ingestion_progress":
                stages.setdefault(data["p_job"], []).append(data["p_stage"])
                return self.send_data(True)
            if name == "ingestion_finish":
                job = active[data["p_job"]]
                assert data["p_attempt"] == job["attempt_id"]
                chunk_ids = {chunk["id"] for chunk in (data["p_chunks"] or [])}
                outcomes[data["p_job"]] = {
                    "error": data["p_error"], "delay": data["p_delay_seconds"],
                    "pages": data["p_page_count"], "chunks": len(chunk_ids),
                    "all_chunks_indexed": bool(chunk_ids) and chunk_ids <= points,
                    "stages": stages[data["p_job"]],
                }
                return self.send_data(True)
            if path == "/storage/v1/object/list/documents":
                content = contents[f"{data['prefix'].strip('/')}/audit.pdf"]
                return self.send_data([{"name": "audit.pdf", "metadata": {"size": len(content)}}])
            if path.startswith("/storage/v1/object/"):
                file_path = path.split("/documents/", 1)[-1]
                return self.send_data(contents[file_path], content_type="application/pdf")
            if name.endswith(":batchEmbedContents"):
                size = len(data["requests"])
                embeddings.append(size)
                return self.send_data({"embeddings": [{"values": [0.1] * 768}] * size})
            if name.endswith(":embedContent"):
                embeddings.append(1)
                return self.send_data({"embedding": {"values": [0.1] * 768}})
            if name.endswith((":generateContent", ":streamGenerateContent")):
                return self.send_data({"error": {"code": 400, "message": "fixture"}}, 400)
            if path.startswith("/collections/document_chunks"):
                result = True
                if name == "exists":
                    result = {"exists": False}
                elif name in {"index", "points"}:
                    if name == "points":
                        for point in data["points"]:
                            assert len(point["vector"]) == 768
                            points.add(point["id"])
                    result = {"operation_id": 1, "status": "completed"}
                return self.send_data({"result": result, "status": "ok", "time": 0.001})
            unexpected.add(path.split("/")[1])
            self.send_data({}, 404)

        def do_POST(self):
            with lock:
                self.dispatch()

        do_GET = do_PUT = do_POST

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            env = {k: os.environ[k] for k in (
                "PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP",
            ) if k in os.environ}
            env.update(
                PYTHONPATH=str(Path(__file__).resolve().parents[1]), SUPABASE_URL=base,
                SUPABASE_SERVICE_ROLE_KEY="fixture-only", GEMINI_API_KEY="fixture-only",
                GOOGLE_GEMINI_BASE_URL=base, QDRANT_URL=base, NO_PROXY="*",
                INGESTION_POLL_SECONDS="0.25", INGESTION_IDLE_POLL_SECONDS="2",
                PROCESSING_TIMEOUT_SECONDS="20",
            )
            with tempfile.TemporaryDirectory(prefix="documind-worker-audit-") as cwd:
                started = time.monotonic()
                with subprocess.Popen(
                    [sys.executable, "-m", "app.ingestion_worker"],
                    cwd=cwd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                ) as worker:
                    try:
                        completed = done.wait(timeout=35)
                    finally:
                        children = psutil.Process(worker.pid).children(recursive=True)
                        worker.terminate()
                        worker.wait(timeout=5)
                        for child in children:
                            if child.is_running():
                                child.kill()
                        psutil.wait_procs(children, timeout=5)
        finally:
            server.shutdown()
            server_thread.join()
    results = list(outcomes.values())
    summary = {
        "fixture": "loopback HTTP with real worker, SDKs and spawned children",
        "duration_seconds": round(time.monotonic() - started, 3),
        "outcomes": results, "distinct_qdrant_point_ids": len(points),
        "embedding_batch_sizes": embeddings, "unexpected_path_groups": sorted(unexpected),
    }
    print(json.dumps(summary, indent=2))
    assert completed and not unexpected and len(results) == 2
    assert results[0]["error"] is None and results[0]["all_chunks_indexed"]
    assert results[1]["error"] == "invalid_file" and results[1]["delay"] is None


if __name__ == "__main__":
    run()
