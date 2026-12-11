"""One bounded request using the normal ingestion pipeline and database lease."""

import logging
from threading import Event, Thread
from time import monotonic

from app.ai.bge_embedding import BgeEmbeddingService, fetch_pinned_artifact
from app.ai.embedding_profile import BGE
from app.ai.processing_orchestrator import LeaseLost, ProcessingOrchestrator
from app.ai.qdrant_service import QdrantService
from app.core.config import settings
from app.ingestion_worker import _record_failure, _retry_after, classify_failure
from app.repositories import job_repository


logger = logging.getLogger(__name__)
LEASE_SECONDS = 45
encoder = BgeEmbeddingService(fetch_pinned_artifact)


def _keep_lease(job: dict, stop: Event, lost: Event, heartbeat=None) -> None:
    renew = heartbeat or job_repository.heartbeat
    expires = monotonic() + LEASE_SECONDS
    interval = LEASE_SECONDS / 3
    while not stop.wait(interval):
        renewed_at = monotonic()
        if renewed_at >= expires:
            lost.set()
            return
        try:
            if not renew(job, lease_seconds=LEASE_SECONDS):
                lost.set()
                return
        except Exception as error:
            logger.warning("ingestion.serverless_heartbeat_unavailable error_type=%s", type(error).__name__)
            interval = 1
        else:
            expires = renewed_at + LEASE_SECONDS
            interval = LEASE_SECONDS / 3


def _cleanup_one() -> None:
    task = job_repository.claim_cleanup()
    if task:
        generation = None if task["whole_document"] else task["id"]
        for vectors in (QdrantService(BGE), QdrantService()):
            vectors.delete_by_document(task["document_id"], task["user_id"], generation=generation)
        job_repository.acknowledge_cleanup(task["id"])


def run_one() -> str:
    if (settings.ingestion_execution_mode != "dedicated_worker" or not settings.quota_enabled
            or settings.embedding_provider != "bge" or not settings.local_ocr_enabled):
        raise RuntimeError("The serverless worker requires guarded BGE ingestion and OCR")
    if not job_repository.advertise_serverless_worker():
        return "disabled"
    job = job_repository.claim_serverless()
    if not job or "attempt_id" not in job:
        _cleanup_one()
        return "idle"

    stop = Event()
    lost = Event()
    heartbeat = Thread(target=_keep_lease, args=(job, stop, lost), daemon=True)
    heartbeat.start()
    try:
        ProcessingOrchestrator(embedding_service=encoder).run(job, cancelled=lost.is_set)
    except LeaseLost:
        return "lease_lost"
    except Exception as error:
        code, retry = classify_failure(error)
        _record_failure(job, code, retry, _retry_after(error))
        return "failed"
    finally:
        stop.set()
        heartbeat.join(timeout=1)
        job_repository.release_serverless(job["attempt_id"])
    return "processed"
