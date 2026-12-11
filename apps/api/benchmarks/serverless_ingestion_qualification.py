"""Run the one-request worker against the disposable Linux qualification stack."""

import asyncio
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
import pymupdf
from docx import Document
from qdrant_client import models

from app.ai.embedding_profile import BGE, GEMINI
from app.ai.qdrant_service import QdrantService
from app.core.backend_io import backend_client
from app.core.config import settings
from app.repositories import document_repository, job_repository
from app.schemas.chat import SearchRequest
from app.schemas.document import DocumentRegisterRequest
from app.serverless_ingestion import run_one
from app.services import document_service, storage_service
from app.services.rag_service import _revalidate_evidence
from app.services.retrieval_service import RetrievalService
from benchmarks.ocr_service_qualification import enqueue, fixture_pdf


def enqueue_native(client, user: str, *, docx: bool) -> UUID:
    identifier = uuid4()
    if docx:
        name = "native.docx"
        mime_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        document = Document()
        document.add_paragraph("The synthetic archive stores a blue folder. The records clerk keeps the folder on the first shelf.")
        output = BytesIO()
        document.save(output)
        content = output.getvalue()
    else:
        name, mime_type = "native.pdf", "application/pdf"
        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_text((60, 90), "The synthetic archive stores a blue folder.")
            content = document.tobytes()
    path = f"{user}/{identifier}/{name}"
    client.table("documents").insert({"id": str(identifier), "user_id": user, "title": "Synthetic native",
                                     "original_filename": name, "file_path": path, "file_type": mime_type,
                                     "file_size_bytes": len(content)}).execute()
    client.storage.from_("documents").upload(path, content, {"content-type": mime_type})
    document_service.register_document(user, DocumentRegisterRequest(
        document_id=identifier, original_filename=name, file_path=path, file_type=mime_type,
        file_size_bytes=len(content),
    ))
    return identifier


def administrative_sql(sql: str) -> None:
    subprocess.run(
        ["docker", "exec", "-i", "supabase_db_documind-ocr-final-isolated", "psql", "-X", "-U", "postgres", "-v", "ON_ERROR_STOP=1"],
        input=sql, text=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
    )


def qualify() -> dict:
    for url, expected_port in [(settings.supabase_url, 47521), (settings.qdrant_url, 6333)]:
        endpoint = urlsplit(url)
        if (endpoint.scheme, endpoint.hostname, endpoint.port) != ("http", "127.0.0.1", expected_port):
            raise RuntimeError("Disposable loopback stack required")
    database = backend_client()
    qdrant = QdrantService(BGE)
    qdrant._connect()
    vectors = qdrant.client
    if not vectors.collection_exists(BGE.collection):
        qdrant.provision_bge()
    if not vectors.collection_exists(GEMINI.collection):
        vectors.create_collection(GEMINI.collection, models.VectorParams(size=GEMINI.dimension, distance=models.Distance.COSINE))
    qdrant.verify_ingestion()

    users = [str(database.auth.admin.create_user({"email": f"serverless-{uuid4().hex}@example.test",
             "password": uuid4().hex, "email_confirm": True}).user.id) for _ in range(2)]
    owner, other = users
    administrative_sql("update public.ingestion_serverless_policy set enabled = true, daily_user_limit = 6;")
    assert job_repository.advertise_serverless_worker()

    payload = fixture_pdf()
    identifier, path = enqueue(database, owner, payload)
    second, _ = enqueue(database, other, payload)
    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = [result for result in pool.map(lambda _: job_repository.claim_serverless(), range(2)) if result]
    assert len(claims) == 1 and claims[0]["document_id"] == str(identifier)
    old = claims[0]
    assert job_repository.heartbeat(old, lease_seconds=45)
    past = (datetime.now(UTC) - timedelta(minutes=2)).isoformat()
    database.table("processing_jobs").update({"available_at": past, "lease_until": past}).eq("id", old["job_id"]).execute()
    assert not job_repository.claim_serverless()
    attempt = UUID(old["attempt_id"])
    administrative_sql(f"update public.ingestion_serverless_attempts set slot_until = now() - interval '1 second' where attempt_id = '{attempt}';")
    assert run_one() == "processed"
    row = document_repository.get_document_by_id(identifier, owner)
    assert row["status"] == "ready" and row["bge_generation"] != old["attempt_id"]
    assert not job_repository.heartbeat(old) and not job_repository.finish(old, chunks=[], pages=2, metadata={})
    assert storage_service.download_document(path, user_id=owner, document_id=identifier) == payload
    assert httpx.get(f"{settings.supabase_url}/storage/v1/object/documents/{path}").status_code >= 400

    search = RetrievalService()
    request = SearchRequest(query="What is the brass valve order reference?", document_id=identifier,
                            page_numbers=[2], top_k=3, similarity_threshold=0)
    found = next(item for item in search.search(owner, request).results if "WILLOW 4827" in item.content)
    assert asyncio.run(_revalidate_evidence({"S1": found}, owner))["S1"][1]["page_number"] == 2
    assert not search.search(other, request).results

    assert document_service.control_ingestion(other, second, "cancel").status == "cancelled"
    invalid, _ = enqueue(database, owner, fixture_pdf(readable=False))
    count = vectors.count(BGE.collection, exact=True).count
    assert run_one() == "failed"
    assert document_repository.get_document_by_id(invalid, owner)["status"] == "failed"
    assert vectors.count(BGE.collection, exact=True).count == count

    for is_docx in [False, True]:
        native = enqueue_native(database, other, docx=is_docx)
        assert run_one() == "processed"
        assert document_repository.get_document_by_id(native, other)["status"] == "ready"

    document_service.delete_document(owner, identifier)
    assert not storage_service.get_uploaded_object(path, user_id=owner, document_id=identifier)
    assert not search.search(owner, request).results
    database.table("ingestion_vector_cleanup").update({"available_at": past}).eq("document_id", str(identifier)).execute()
    for _ in range(4):
        assert run_one() == "idle"
    deleted_filter = models.Filter(must=[
        models.FieldCondition(key="user_id", match=models.MatchValue(value=owner)),
        models.FieldCondition(key="document_id", match=models.MatchValue(value=str(identifier))),
    ])
    assert vectors.count(BGE.collection, count_filter=deleted_filter, exact=True).count == 0
    return {"single_request_worker_in_codespace": True, "parallel_claims_one_slot": True,
            "expired_lease_and_stale_fence": True, "private_storage": True, "physical_page": 2,
            "tenant_isolation": True, "cancelled_queued_document": True, "unreadable_has_no_vectors": True,
            "native_pdf_and_docx_ready": True, "storage_and_vector_deleted": True}


if __name__ == "__main__":
    try:
        print(json.dumps(qualify()))
    except Exception as error:
        import traceback

        for frame in traceback.extract_tb(error.__traceback__):
            print(f"{Path(frame.filename).name}:{frame.lineno} in {frame.name}", file=sys.stderr)
        print(type(error).__name__, file=sys.stderr)
        raise SystemExit(1) from None
