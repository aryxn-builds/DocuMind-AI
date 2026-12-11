"""Exercise the actual worker against a disposable local Supabase and Qdrant."""

import asyncio
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryFile
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import pymupdf
from qdrant_client import models

from app.ai.embedding_profile import BGE, GEMINI
from app.ai.qdrant_service import QdrantService
from app.core.backend_io import backend_client
from app.core.config import settings
from app.ingestion_worker import execute_job
from app.repositories import document_repository, job_repository
from app.schemas.chat import SearchRequest
from app.schemas.document import DocumentRegisterRequest
from app.services import document_service, storage_service
from app.services.rag_service import _revalidate_evidence
from app.services.retrieval_service import RetrievalService

PDF = "application/pdf"


def fixture_pdf(readable=True):
    with pymupdf.open() as source, pymupdf.open() as scanned:
        cover = scanned.new_page(width=360, height=480)
        cover.insert_text((30, 70), "Native cover sheet", fontsize=17)
        page = source.new_page(width=360, height=480)
        lines = (
            (
                "Supply register and service record",
                "The field office ordered a brass valve.",
                "Order reference: WILLOW 4827.",
            )
            if readable
            else ("XYKRQ QZVVH LTRPK BZTQK NJXZW 51942",)
        )
        for n, line in enumerate(lines):
            page.insert_text((32, 65 + 30 * n), line, fontsize=15)
        raster = page.get_pixmap(dpi=200)
        scan = scanned.new_page(width=480, height=360)
        scan.insert_image(scan.rect, pixmap=raster, rotate=90)
        return scanned.tobytes(deflate=True)


def enqueue(client, user, data):
    document = uuid4()
    name = "synthetic-ocr.pdf"
    path = f"{user}/{document}/{name}"
    client.table("documents").insert(
        {
            "id": str(document),
            "user_id": user,
            "title": "Synthetic OCR",
            "original_filename": name,
            "file_path": path,
            "file_type": PDF,
            "file_size_bytes": len(data),
        }
    ).execute()
    client.storage.from_("documents").upload(path, data, {"content-type": PDF})
    registration = document_service.register_document(
        user,
        DocumentRegisterRequest(
            document_id=document,
            original_filename=name,
            file_path=path,
            file_type=PDF,
            file_size_bytes=len(data),
        ),
    )
    assert registration.status in {"queued", "processing"}
    return document, path


def run_until(worker_log, predicate, seconds=90):
    env = dict(
        os.environ,
        INGESTION_POLL_SECONDS="0.15",
        INGESTION_IDLE_POLL_SECONDS="2",
        INGESTION_SHUTDOWN_SECONDS="2",
    )
    worker = subprocess.Popen(
        [sys.executable, "-m", "app.ingestion_worker"],
        stdout=worker_log,
        stderr=worker_log,
        env=env,
    )
    try:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if worker.poll() is not None:
                raise RuntimeError("Disposable worker exited before the expected state.")
            if result := predicate():
                return result
            time.sleep(0.3)
        raise TimeoutError("Disposable worker did not reach the expected state.")
    finally:
        if worker.poll() is None:
            worker.terminate()
            try:
                worker.wait(timeout=10)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait(timeout=5)


def qualify():
    for address in (settings.supabase_url, settings.qdrant_url):
        url = urlsplit(address)
        if url.scheme != "http" or url.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise RuntimeError("This fixture requires local Supabase and Qdrant services.")
    if (
        settings.embedding_provider != "bge"
        or not settings.local_ocr_enabled
        or not settings.quota_enabled
        or not settings.bge_allow_uploads
        or settings.ingestion_execution_mode != "dedicated_worker"
    ):
        raise RuntimeError("Set the isolated BGE worker configuration before testing.")
    qdrant = QdrantService(BGE)
    qdrant._connect()
    vectors = qdrant.client
    if vectors.collection_exists(BGE.collection) or vectors.collection_exists(GEMINI.collection):
        raise RuntimeError("Use a fresh disposable Qdrant without existing collections.")
    qdrant.provision_bge()
    vectors.create_collection(
        GEMINI.collection,
        models.VectorParams(size=GEMINI.dimension, distance=models.Distance.COSINE),
    )
    client = backend_client()
    people = [
        str(
            client.auth.admin.create_user(
                {
                    "email": f"ocr-{uuid4().hex}@example.test",
                    "password": uuid4().hex,
                    "email_confirm": True,
                }
            ).user.id
        )
        for _ in range(2)
    ]
    owner, stranger = people
    job_repository.advertise_worker()
    data = fixture_pdf()

    cancelled, _ = enqueue(client, owner, data)
    lost = job_repository.claim()
    assert lost["document_id"] == str(cancelled)
    assert document_service.control_ingestion(owner, cancelled, "cancel").status == "cancelled"
    execute_job(lost)
    assert not job_repository.heartbeat(lost)
    assert vectors.count(BGE.collection, exact=True).count == 0

    document, path = enqueue(client, owner, data)
    expired = job_repository.claim()
    assert expired["document_id"] == str(document)
    past = (datetime.now(UTC) - timedelta(minutes=2)).isoformat()
    client.table("processing_jobs").update(
        {
            "available_at": past,
            "lease_until": past,
        }
    ).eq("id", expired["job_id"]).eq("document_id", str(document)).execute()
    assert not job_repository.heartbeat(expired)
    assert not job_repository.finish(expired, chunks=[], pages=2, metadata={})

    def document_state(identifier, state):
        row = document_repository.get_document_by_id(identifier, owner)
        return row if row and row["status"] == state else None

    with TemporaryFile() as log:
        ready = run_until(log, lambda: document_state(document, "ready"))
        assert ready["bge_generation"] != expired["attempt_id"]
        assert storage_service.download_document(path, user_id=owner, document_id=document) == data
        request = SearchRequest(
            query="What is the brass valve order reference?",
            document_id=document,
            page_numbers=[2],
            top_k=3,
            similarity_threshold=0,
        )
        service = RetrievalService()
        results = service.search(owner, request).results
        assert results and all(hit.page_number == 2 for hit in results)
        evidence = next(hit for hit in results if "WILLOW 4827" in hit.content)
        assert (
            asyncio.run(_revalidate_evidence({"S1": evidence}, owner))["S1"][1]["page_number"] == 2
        )
        assert not service.search(stranger, request).results
        count = vectors.count(BGE.collection, exact=True).count

        bad, _ = enqueue(client, owner, fixture_pdf(readable=False))
        # Start a fresh supervisor after the first was stopped. Existing
        # records and the index persist across this worker restart.
        run_until(log, lambda: document_state(bad, "failed"))
        assert vectors.count(BGE.collection, exact=True).count == count
        assert service.search(owner, request).results

        document_service.delete_document(owner, UUID(str(document)))
        assert not storage_service.get_uploaded_object(path, user_id=owner, document_id=document)
        assert not service.search(owner, request).results
        cleanup = (
            client.table("ingestion_vector_cleanup")
            .select("id,available_at")
            .eq("document_id", str(document))
            .eq("user_id", owner)
            .eq("whole_document", True)
            .single()
            .execute()
            .data
        )
        assert datetime.fromisoformat(cleanup["available_at"]) > datetime.now(UTC)
        # Snapshot the grace period, then advance only this synthetic task's
        # due time so the real worker can exercise cleanup without a long sleep.
        client.table("ingestion_vector_cleanup").update({"available_at": past}).eq(
            "id", cleanup["id"]
        ).eq("user_id", owner).execute()
        run_until(log, lambda: vectors.count(BGE.collection, exact=True).count == 0)
    return {
        "tested_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "driver": sys.platform,
        "publication_retrieval_and_page_2_citation": True,
        "cancellation_and_expired_lease_fencing": True,
        "fresh_attempt_after_expiry": True,
        "restart_recovery": True,
        "invalid_scan_no_partial_vectors": True,
        "tenant_isolation": True,
        "deletion_removes_storage_and_defers_vector_cleanup": True,
        "worker_removes_vectors_after_cleanup_due": True,
    }


if __name__ == "__main__":
    # Never include exception strings from provider SDKs in qualification logs.
    try:
        result = qualify()
    except Exception as exc:
        import traceback

        for frame in traceback.extract_tb(exc.__traceback__):
            print(f"{Path(frame.filename).name}:{frame.lineno} in {frame.name}", file=sys.stderr)
        print(type(exc).__name__, file=sys.stderr)
        raise SystemExit(1) from None
    print(json.dumps(result, indent=2))
