"""Server-only PostgreSQL ingestion transitions via Supabase's Data API."""

from typing import Any
from uuid import UUID

from supabase import Client

from app.core.backend_io import backend_client
from app.core.config import settings


def _client() -> Client:
    return backend_client()


def _rpc(name: str, **params: Any) -> Any:
    return _client().rpc(f"ingestion_{name}", params).execute().data


def bge_admission_available(user_id: str, *, enroll: bool) -> bool:
    return _rpc("bge_admission", p_user=user_id, p_enroll=enroll) is True


def bge_member(user_id: str) -> bool:
    return _rpc("bge_member", p_user=user_id) is True


def enqueue(
    document_id: UUID, user_id: str, path: str, title: str | None, object_version: str | None
) -> dict:
    return _rpc(
        "enqueue",
        p_document=str(document_id),
        p_user=user_id,
        p_path=path,
        p_title=title,
        p_max_attempts=settings.ingestion_max_retries + 1,
        p_object_version=object_version,
    )


def control(document_id: UUID, user_id: str, action: str) -> dict:
    return _rpc(
        "control",
        p_document=str(document_id),
        p_user=user_id,
        p_action=action,
        p_max_attempts=settings.ingestion_max_retries + 1,
    )


def claim() -> dict | None:
    params = dict(p_lease_seconds=settings.ingestion_lease_seconds, p_user_limit=settings.ingestion_user_concurrency)
    return _rpc("claim_admitted_bge" if settings.embedding_provider == "bge" else "claim", **params)


def heartbeat(job: dict, *, lease_seconds: int | None = None) -> bool:
    return (
        _rpc(
            "heartbeat_bge_migration" if job.get("embedding_migration") else "heartbeat",
            p_job=job["job_id"],
            p_attempt=job["attempt_id"],
            p_lease_seconds=lease_seconds if lease_seconds is not None else settings.ingestion_lease_seconds,
        )
        is True
    )


def progress(job: dict, stage: str) -> bool:
    return _rpc("progress", p_job=job["job_id"], p_attempt=job["attempt_id"], p_stage=stage) is True


def finish(
    job: dict,
    *,
    chunks: list[dict] | None = None,
    pages: int | None = None,
    metadata: dict | None = None,
    error: str | None = None,
    delay: int | None = None,
) -> bool:
    if job.get("embedding_migration"):
        return finish_migration(job, delay=delay)
    if settings.embedding_provider == "bge" and error is None:
        return _rpc("finish_bge", p_job=job["job_id"], p_attempt=job["attempt_id"],
                    p_chunks=chunks, p_page_count=pages, p_metadata=metadata) is True
    return (
        _rpc(
            "finish",
            p_job=job["job_id"],
            p_attempt=job["attempt_id"],
            p_chunks=chunks,
            p_page_count=pages,
            p_metadata=metadata,
            p_error=error,
            p_delay_seconds=delay,
        )
        is True
    )


def claim_cleanup() -> dict | None:
    return _rpc("claim_cleanup")


def acknowledge_cleanup(task_id: str) -> None:
    _client().table("ingestion_vector_cleanup").delete().eq("id", task_id).execute()


def advertise_serverless_worker() -> bool:
    return _rpc("serverless_advertise") is True


def claim_serverless() -> dict | None:
    return _rpc("serverless_claim")


def release_serverless(attempt_id: str) -> None:
    _rpc("serverless_release", p_attempt=attempt_id)


def latest_statuses(user_id: str, document_ids: list[str]) -> dict[str, dict]:
    return {
        row["document_id"]: row for row in _rpc("latest", p_user=user_id, p_documents=document_ids)
    }


def get_job_by_document(document_id: UUID, user_id: str) -> dict | None:
    result = (
        _client()
        .table("processing_jobs")
        .select(
            "id,status,stage,progress,error_details,attempts,available_at,created_at,started_at,completed_at"
        )
        .eq("document_id", str(document_id))
        .eq("user_id", user_id)
        .eq("job_type", "ingestion")
        .order("created_at", desc=True)
        .order("id", desc=True)
        .limit(1)
        .execute()
    )
    return result.data[0] if result.data else None


def advertise_worker() -> None:
    if settings.embedding_provider == "bge":
        _rpc("advertise_admitted_bge_worker")
    else:
        _rpc("advertise_worker")


def worker_available() -> bool:
    return _rpc("worker_available") is True


def finish_migration(job: dict, *, chunk_ids: list[str] | None = None, delay: int | None = None) -> bool:
    return _rpc("finish_bge_migration", p_job=job["job_id"], p_attempt=job["attempt_id"],
                p_chunk_ids=chunk_ids, p_delay_seconds=delay) is True


def enqueue_migration(document_id: UUID, user_id: UUID) -> bool:
    return _rpc("enqueue_bge_migration", p_document=str(document_id), p_user=str(user_id)) is True


def unpublish_migration(document_id: UUID, user_id: UUID, generation: UUID) -> bool:
    return _rpc("unpublish_bge_migration", p_document=str(document_id), p_user=str(user_id),
                p_generation=str(generation)) is True
