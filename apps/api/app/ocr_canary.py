"""Synthetic tenant data plane for the protected OCR qualification preview."""

import json
import logging
import os
from dataclasses import dataclass
from functools import cache
from hashlib import sha256
from io import BytesIO
from threading import Event, Thread
from time import monotonic, sleep, time
from typing import Any
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile

import httpx
import jwt
from qdrant_client import QdrantClient, models

from app.ai.bge_embedding import BgeEmbeddingService, fetch_pinned_artifact
from app.ai.embedding_profile import BGE
from app.ai.gateway import AIGateway
from app.ai.processing_orchestrator import InvalidDocument, LeaseLost, ProcessingOrchestrator
from app.ai.qdrant_service import QdrantService
from app.core.config import settings
from app.ingestion_worker import classify_failure
from app.serverless_ingestion import _keep_lease
from app.services.storage_service import require_document_path


logger = logging.getLogger(__name__)
BUCKET = "documind-ocr-canary"
COLLECTION = "documind_ocr_canary_bge_384"
MAX_BYTES = 2 * 1024**2
MAX_PAGES = 10
MAX_CHUNKS = 256
MAX_QUESTION_BYTES = 384
MIME_TYPES = ("application/pdf", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
encoder = BgeEmbeddingService(fetch_pinned_artifact)


class CanaryDenied(Exception):
    """The configured identity or current window does not allow this operation."""


class CanaryUnavailable(Exception):
    """Dependency failure without provider or credential details."""


def _origin(value: str, suffix: str, *, allow_qdrant_port: bool = False) -> str:
    url = urlsplit(value)
    authorities = {url.hostname, f"{url.hostname}:6333"} if allow_qdrant_port else {url.hostname}
    if (url.scheme != "https" or not url.hostname or not url.hostname.endswith(suffix)
            or url.netloc not in authorities or url.path not in ("", "/") or url.query or url.fragment):
        raise CanaryUnavailable
    return f"https://{url.netloc}"


def _check_scopes(worker_jwt: str, vector_key: str) -> None:
    # The providers validate signatures. These checks reject accidentally broad credentials.
    now = time()
    try:
        worker = jwt.decode(worker_jwt, options={"verify_signature": False})
        vectors = jwt.decode(vector_key, options={"verify_signature": False})
        if (worker.get("role") != "authenticated" or not now < worker["exp"] <= now + 3600
                or not now < vectors["exp"] <= now + 172800
                or vectors.get("access") != [{"collection": COLLECTION, "access": "rw"}]):
            raise CanaryUnavailable
    except (jwt.PyJWTError, KeyError, TypeError):
        raise CanaryUnavailable from None


@dataclass(frozen=True)
class Config:
    supabase: str
    public_key: str
    worker_jwt: str
    qdrant: str
    qdrant_key: str
    frontend: str


@cache
def config() -> Config:
    if (os.getenv("OCR_CANARY_ENABLED") != "1" or os.getenv("VERCEL_ENV") != "preview"
            or not os.getenv("VERCEL_URL", "").startswith("documind-ocr-fluid-qualification-")):
        raise CanaryDenied
    key = os.getenv("OCR_CANARY_SUPABASE_PUBLISHABLE_KEY", "")
    if not key.startswith("sb_publishable_") or settings.supabase_service_role_key:
        raise CanaryUnavailable
    worker_jwt = os.getenv("OCR_CANARY_WORKER_JWT", "")
    vector_key = os.getenv("OCR_CANARY_QDRANT_KEY", "")
    _check_scopes(worker_jwt, vector_key)
    return Config(
        _origin(os.getenv("OCR_CANARY_SUPABASE_URL", ""), ".supabase.co"), key, worker_jwt,
        _origin(os.getenv("OCR_CANARY_QDRANT_URL", ""), ".cloud.qdrant.io", allow_qdrant_port=True), vector_key,
        _origin(f"https://{os.environ['VERCEL_URL']}", ".vercel.app"),
    )


class ScopedSupabase:
    def __init__(self, config: Config, token: str) -> None:
        self.http = httpx.Client(base_url=config.supabase, timeout=12, follow_redirects=False,
                                 headers={"apikey": config.public_key, "Authorization": f"Bearer {token}"})

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.http.close()

    @staticmethod
    def check(response: httpx.Response) -> None:
        if response.status_code in (401, 403):
            raise CanaryDenied
        if not response.is_success:
            raise CanaryUnavailable

    def rpc(self, name: str, **arguments: Any) -> Any:
        response = self.http.post(f"/rest/v1/rpc/ocr_canary_{name}", json=arguments)
        self.check(response)
        return response.json()

    def browser(self, action: str, document: str | None = None, **data: Any) -> Any:
        return self.rpc("browser", p_action=action, p_document=document, p_data=data)

    def worker(self, action: str, document: str | None = None, attempt: str | None = None, **data: Any) -> Any:
        return self.rpc("worker", p_action=action, p_document=document, p_attempt=attempt, p_data=data)

    def upload(self, path: str, content: bytes, mime: str) -> None:
        response = self.http.post(f"/storage/v1/object/{BUCKET}/{path}", content=content,
                                  headers={"Content-Type": mime, "x-upsert": "false"})
        self.check(response)

    def download(self, path: str) -> bytes:
        with self.http.stream("GET", f"/storage/v1/object/authenticated/{BUCKET}/{path}") as response:
            self.check(response)
            data = bytearray()
            for chunk in response.iter_bytes():
                if len(data) + len(chunk) > MAX_BYTES:
                    raise InvalidDocument
                data.extend(chunk)
            return bytes(data)

    def remove(self, path: str) -> None:
        self.check(self.http.request("DELETE", f"/storage/v1/object/{BUCKET}", json={"prefixes": [path]}))


class CanaryJobStore:
    def __init__(self, service: ScopedSupabase) -> None:
        self.service = service

    def action(self, job: dict, action: str, **data: Any) -> Any:
        return self.service.worker(action, job["document_id"], job["attempt_id"], **data)

    def heartbeat(self, job: dict, *, lease_seconds: int) -> bool:
        return bool(self.action(job, "heartbeat"))

    def progress(self, job: dict, stage: str) -> bool:
        return bool(self.action(job, "progress", stage=stage))

    def finish(self, job: dict, *, chunks: list[dict], pages: int, metadata: dict) -> bool:
        evidence = [{key: chunk[key] for key in ("id", "page_number", "content_preview")} for chunk in chunks]
        return bool(self.action(job, "finish", chunks=evidence, pages=pages))

    def download(self, job: dict) -> bytes:
        path = require_document_path(job["file_path"], user_id=job["user_id"], document_id=job["document_id"])
        content = self.service.download(path)
        if len(content) != job["file_size_bytes"] or sha256(content).hexdigest() != job["sha256"]:
            raise InvalidDocument
        if job["file_type"] == MIME_TYPES[1]:
            try:
                with ZipFile(BytesIO(content)) as archive:
                    entries = archive.infolist()
                    if len(entries) > 256 or sum(item.file_size for item in entries) > 16 * 1024**2:
                        raise InvalidDocument
            except BadZipFile:
                raise InvalidDocument from None
        return content


def _vectors(client: QdrantClient) -> QdrantService:
    return QdrantService(BGE, client=client, collection=COLLECTION)


def _qdrant(cfg: Config) -> QdrantClient:
    return QdrantClient(url=cfg.qdrant, api_key=cfg.qdrant_key, timeout=12, check_compatibility=False)


def run_one(cfg: Config) -> str:
    if (settings.embedding_provider != "bge" or not settings.local_ocr_enabled
            or settings.local_ocr_max_pages > MAX_PAGES or settings.local_ocr_dpi > 200
            or settings.local_ocr_max_pixels > 8_000_000 or settings.local_ocr_budget_seconds > 90):
        raise CanaryUnavailable
    with ScopedSupabase(cfg, cfg.worker_jwt) as client:
        jobs = CanaryJobStore(client)
        job = client.worker("claim")
        if not job:
            return "idle"
        stop, lost = Event(), Event()
        deadline = monotonic() + 120
        renew = Thread(target=_keep_lease, args=(job, stop, lost, jobs.heartbeat), daemon=True)
        vector_client = None
        try:
            if job["timeout"] and os.getenv("OCR_CANARY_TIMEOUT_DRILL") == "1":
                logger.info("canary.timeout_drill_started")
                sleep(152)
                return "drill_survived"
            vector_client = _qdrant(cfg)
            vectors = _vectors(vector_client)
            if job["cleanup"]:
                path = require_document_path(job["file_path"], user_id=job["user_id"], document_id=job["document_id"])
                vectors.delete_by_document(job["document_id"], job["user_id"])
                client.remove(path)
                if not jobs.action(job, "removed"):
                    raise CanaryUnavailable
                return "deleted"
            renew.start()
            ProcessingOrchestrator(encoder, job_store=jobs, download=jobs.download, vectors=vectors,
                                   max_pages=MAX_PAGES, max_chunks=MAX_CHUNKS).run(
                job, cancelled=lambda: lost.is_set() or monotonic() >= deadline,
            )
            return "processed"
        except LeaseLost:
            return "lease_lost"
        except Exception as error:
            logger.warning("canary.processing_failed error_type=%s", type(error).__name__)
            if job["cleanup"]:
                raise CanaryUnavailable from None
            _, retry = classify_failure(error)
            jobs.action(job, "failure", retry=retry or isinstance(error, CanaryUnavailable))
            return "failed"
        finally:
            stop.set()
            if renew.ident is not None:
                renew.join(timeout=1)
            try:
                if vector_client is not None:
                    vector_client.close()
            finally:
                jobs.action(job, "release")


def ask(cfg: Config, viewer: ScopedSupabase, document: str, question: str) -> dict:
    reservation = viewer.browser("chat", document)
    if not reservation:
        raise CanaryDenied
    attempt = reservation["id"]
    with ScopedSupabase(cfg, cfg.worker_jwt) as worker:
        data = worker.worker("chat_read", document, attempt)
        if not data:
            raise CanaryDenied
        vector_client = _qdrant(cfg)
        try:
            _vectors(vector_client).verify_ingestion()
            conditions = [models.FieldCondition(key=key, match=models.MatchValue(value=value)) for key, value in (
                ("user_id", data["user_id"]), ("document_id", document), ("ingestion_generation", data["generation"]),
            )]
            hits = vector_client.query_points(COLLECTION, query=encoder.embed_query(question),
                                              query_filter=models.Filter(must=conditions), limit=4,
                                              with_payload=["chunk_id"]).points
        finally:
            vector_client.close()
        canonical = {chunk["id"]: chunk for chunk in data["chunks"]}
        evidence = [canonical[hit.payload["chunk_id"]] for hit in hits if hit.payload and hit.payload.get("chunk_id") in canonical]
        if not evidence:
            raise CanaryUnavailable
        excerpts = [" ".join(chunk["content_preview"].split())[:420] for chunk in evidence]
        output = AIGateway.generate_ocr_canary(question, excerpts, os.getenv("OCR_CANARY_GROQ_KEY", ""))
        answer = validate_answer(output, evidence, excerpts)
        if not worker.worker("chat_save", document, attempt, **answer):
            raise CanaryDenied
        return answer


def validate_answer(output: str, evidence: list[dict], excerpts: list[str]) -> dict:
    try:
        result = json.loads(output)
        answer, source, quote = result["answer"], result["source"], result["quote"]
    except (TypeError, ValueError, KeyError):
        raise CanaryUnavailable from None
    if (not isinstance(answer, str) or not 1 <= len(answer.strip()) <= 1000
            or type(source) is not int or not 1 <= source <= len(evidence)
            or not isinstance(quote, str) or len(quote.strip()) < 12):
        raise CanaryUnavailable
    quote = " ".join(quote.split())
    if quote not in excerpts[source - 1]:
        raise CanaryUnavailable
    return {"answer": answer, "quote": quote, "page": evidence[source - 1]["page_number"]}
