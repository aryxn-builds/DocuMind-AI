"""Run with python -m app.ingestion_worker from the API directory."""

import logging
import multiprocessing
import random
import signal
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from math import ceil

import httpx
from qdrant_client.http.exceptions import ResponseHandlingException

from app.ai.processing_orchestrator import InvalidDocument, LeaseLost, ProcessingOrchestrator
from app.ai.embedding_profile import BGE
from app.ai.qdrant_service import QdrantService, VectorSchemaMismatch
from app.core.config import MAX_BGE_BETA_USERS, settings
from app.repositories import job_repository
from app.embedding_migration import migrate_document
from app.services.quota_service import QuotaDenied

logger = logging.getLogger(__name__)


@dataclass
class ActiveAttempt:
    job: dict
    child: multiprocessing.Process
    deadline: float
    renew_at: float
    lease_until: float


def _retry_after(error: Exception) -> int:
    if isinstance(error, QuotaDenied):
        return error.retry_after
    response = getattr(error, "response", None)
    headers = getattr(response, "headers", None) or getattr(error, "headers", None) or {}
    value = headers.get("Retry-After") or headers.get("retry-after")
    if value is None:
        return 0
    try:
        if str(value).isdigit():
            return int(value)
        return max(0, ceil((parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()))
    except (TypeError, ValueError, OverflowError):
        return 0


def classify_failure(error: Exception) -> tuple[str, bool]:
    if isinstance(error, QuotaDenied):
        return ("provider_rate_limit", True) if error.retry_after else ("dependency_unavailable", True)
    if isinstance(error, InvalidDocument):
        return "invalid_file", False
    if isinstance(error, FileNotFoundError):
        return "missing_file", False
    if isinstance(error, (VectorSchemaMismatch, ImportError)) or isinstance(
        error.__cause__, ImportError
    ):
        return "invalid_config", False
    code = (
        getattr(error, "status_code", None)
        or getattr(error, "status", None)
        or getattr(getattr(error, "response", None), "status_code", None)
        or getattr(error, "code", None)
    )
    if str(code) == "429":
        return "provider_rate_limit", True
    if str(code) in {"404", "not_found", "NoSuchKey"}:
        return (
            "missing_file"
            if error.__class__.__module__.startswith("storage3")
            else "invalid_config"
        ), False
    if str(code) in {"400", "401", "403", "422", "42501"}:
        return "invalid_config", False
    if isinstance(
        error, (httpx.RequestError, TimeoutError, ConnectionError, ResponseHandlingException)
    ):
        return "dependency_unavailable", True
    if str(code).startswith(("5", "08", "PGRST00")) or str(code) in {
        "408",
        "40001",
        "40P01",
        "57P01",
    }:
        return "dependency_unavailable", True
    return "processing_failed", False


def retry_delay(attempt: int, retry_after: int = 0) -> int:
    cap = settings.ingestion_retry_max_seconds
    base = min(cap, settings.ingestion_retry_initial_seconds * 2 ** (attempt - 1))
    return min(2_147_483_647, max(retry_after, ceil(random.uniform(base / 2, base))))


def _record_failure(job: dict, code: str, retry: bool, retry_after: int = 0) -> None:
    delay = retry_delay(job["attempts"], retry_after) if retry else None
    if job_repository.finish(job, error=code, delay=delay):
        logger.warning(
            "ingestion.failure job=%s code=%s attempt=%s", job["job_id"], code, job["attempts"]
        )


def execute_job(job: dict) -> None:
    # The child may handle private content. SDK and enrichment logs sometimes
    # print full exceptions or provider URLs. Emit only our allowlisted fields.
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", force=True
    )
    for handler in logging.getLogger().handlers:
        handler.addFilter(
            lambda record: record.name in {__name__, "app.ai.processing_orchestrator"}
        )
    try:
        if settings.embedding_provider == "gemini" and not settings.gemini_api_key:
            _record_failure(job, "invalid_config", False)
            return
        if job.get("embedding_migration"):
            if settings.embedding_provider != "bge":
                _record_failure(job, "invalid_config", False)
                return
            migrate_document(job, QdrantService(BGE))
        else:
            ProcessingOrchestrator().run(job)
    except LeaseLost:
        logger.info("ingestion.lease_lost job=%s", job["job_id"])
    except Exception as error:
        code, retry = classify_failure(error)
        try:
            _record_failure(job, code, retry, _retry_after(error))
        except Exception:
            logger.warning("ingestion.outcome_unconfirmed job=%s", job["job_id"])
            raise SystemExit(1) from None


def _stop_child(process: multiprocessing.Process) -> None:
    if process.is_alive():
        process.terminate()
        process.join(timeout=2)
    if process.is_alive():
        process.kill()
        process.join()


def _verify_local_encoder() -> None:
    from app.ai.bge_embedding import bge_embeddings

    try:
        bge_embeddings.embed_query("DocuMind worker startup check")
    except Exception as error:
        logger.error("ingestion.encoder_start_failed error_type=%s", type(error).__name__)
        raise SystemExit(1) from None


def run_worker(stop: threading.Event) -> None:
    local_embeddings = settings.embedding_provider == "bge"
    if not local_embeddings and not settings.allow_legacy_model_pipeline:
        raise RuntimeError("The legacy model pipeline is disabled.")
    if local_embeddings and not 0 < len(settings.bge_canary_users) <= MAX_BGE_BETA_USERS:
        raise RuntimeError("The BGE worker requires an explicit beta allowlist of one to five accounts.")
    context = multiprocessing.get_context("spawn")
    active: dict[str, ActiveAttempt] = {}
    interval = settings.ingestion_poll_seconds
    next_claim = 0.0
    next_cleanup = 0.0
    shutdown_at = None
    vectors = QdrantService()

    if settings.ingestion_execution_mode != "dedicated_worker" or not settings.quota_enabled:
        raise RuntimeError("The dedicated worker requires ingestion mode and quota enforcement.")
    if not local_embeddings and (not settings.gemini_api_key
                                 or not settings.provider_free_budgets.get("gemini/gemini-embedding-2")):
        raise RuntimeError("The dedicated worker requires a configured embedding provider budget.")
    bge_vectors = QdrantService(BGE) if local_embeddings else None
    (bge_vectors or vectors).verify_ingestion()
    if local_embeddings:
        verifier = context.Process(target=_verify_local_encoder, daemon=True)
        verifier.start()
        try:
            verifier.join(timeout=60)
            if verifier.exitcode != 0:
                raise RuntimeError("The local BGE encoder could not be verified.")
        finally:
            _stop_child(verifier)
            verifier.close()
    next_advertisement = 0.0

    try:
        while not stop.is_set() or active:
            now = time.monotonic()
            if not stop.is_set() and now >= next_advertisement:
                try:
                    job_repository.advertise_worker()
                except Exception:
                    logger.warning("ingestion.worker_availability_unconfirmed")
                next_advertisement = now + 15
            if stop.is_set() and shutdown_at is None:
                shutdown_at = now + settings.ingestion_shutdown_seconds

            for key, attempt in list(active.items()):
                now = time.monotonic()
                job, child = attempt.job, attempt.child
                failure = None
                if not child.is_alive():
                    if child.exitcode:
                        failure = "worker_interrupted"
                elif now >= attempt.deadline or (shutdown_at is not None and now >= shutdown_at):
                    failure = "timed_out" if now >= attempt.deadline else "worker_interrupted"
                    _stop_child(child)
                elif now >= attempt.lease_until:
                    logger.warning("ingestion.heartbeat_expired job=%s", job["job_id"])
                    _stop_child(child)
                elif now >= attempt.renew_at:
                    try:
                        if not job_repository.heartbeat(job):
                            _stop_child(child)
                        else:
                            attempt.lease_until = now + settings.ingestion_lease_seconds
                            attempt.renew_at = now + settings.ingestion_lease_seconds / 3
                    except Exception:
                        logger.warning("ingestion.heartbeat_unavailable job=%s", job["job_id"])
                        attempt.renew_at = now + 1
                if child.is_alive():
                    continue
                child.join()
                child.close()
                del active[key]
                if failure is not None:
                    try:
                        _record_failure(job, failure, True)
                    except Exception:
                        logger.warning("ingestion.outcome_unconfirmed job=%s", job["job_id"])

            now = time.monotonic()
            if (
                not stop.is_set()
                and len(active) < settings.concurrent_processing_limit
                and now >= next_claim
            ):
                try:
                    job = job_repository.claim()
                    if job and "job_id" in job:
                        child = context.Process(target=execute_job, args=(job,), daemon=True)
                        child.start()
                        active[job["job_id"]] = ActiveAttempt(
                            job=job,
                            child=child,
                            deadline=now + settings.processing_timeout_seconds,
                            renew_at=now + settings.ingestion_lease_seconds / 3,
                            lease_until=now + settings.ingestion_lease_seconds,
                        )
                        logger.info(
                            "ingestion.claimed job=%s attempt=%s", job["job_id"], job["attempts"]
                        )
                    interval = (
                        settings.ingestion_poll_seconds
                        if job
                        else min(
                            interval * 2,
                            max(
                                settings.ingestion_poll_seconds,
                                settings.ingestion_idle_poll_seconds,
                            ),
                        )
                    )
                except Exception as exc:
                    logger.warning("ingestion.claim_unavailable error_type=%s", type(exc).__name__)
                    interval = min(
                        interval * 2,
                        max(settings.ingestion_poll_seconds, settings.ingestion_idle_poll_seconds),
                    )
                next_claim = time.monotonic() + interval

            if not stop.is_set() and not active and now >= next_cleanup:
                next_cleanup = now + settings.ingestion_idle_poll_seconds
                try:
                    task = job_repository.claim_cleanup()
                    if task:
                        generation = None if task["whole_document"] else task["id"]
                        if bge_vectors:
                            bge_vectors.delete_by_document(
                                task["document_id"], task["user_id"], generation=generation
                            )
                        vectors.delete_by_document(
                            task["document_id"], task["user_id"], generation=generation
                        )
                        job_repository.acknowledge_cleanup(task["id"])
                except Exception as exc:
                    logger.warning(
                        "ingestion.cleanup_unavailable error_type=%s", type(exc).__name__
                    )

            if stop.is_set():
                if active:
                    time.sleep(0.1)
            else:
                stop.wait(0.25)
    finally:
        for attempt in active.values():
            _stop_child(attempt.child)
            attempt.child.close()


def main() -> None:
    if settings.ingestion_execution_mode == "disabled":
        raise SystemExit("Document ingestion is disabled. Start the worker with dedicated_worker mode.")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    stop = threading.Event()
    for event in (signal.SIGTERM, signal.SIGINT):
        signal.signal(event, lambda *_: stop.set())
    run_worker(stop)


if __name__ == "__main__":
    main()
