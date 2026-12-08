"""
DocuMind AI — Document Service.

Handles business logic for document uploads, registration, listing, and deletion.
"""

from __future__ import annotations

import logging
import re
import uuid
from pathlib import PurePath

from fastapi import HTTPException, status

from app.core.config import settings
from app.repositories import document_repository, job_repository
from app.schemas.document import (
    ALLOWED_MIME_TYPES,
    DocumentListResponse,
    DocumentRegisterRequest,
    DocumentRegisterResponse,
    DocumentResponse,
    DocumentStatusResponse,
    SignedUrlRequest,
    SignedUrlResponse,
)
from app.services import storage_service

logger = logging.getLogger(__name__)

def sanitize_filename(filename: str) -> str:
    """
    Sanitizes the filename to prevent path traversal and remove unsafe characters.
    Allows alphanumeric, underscores, hyphens, and dots.
    """
    # Remove path components
    filename = filename.replace("\\", "/").split("/")[-1]

    # Replace spaces with underscores
    filename = re.sub(r"\s+", "_", filename)

    # Keep only safe characters
    filename = re.sub(r"[^a-zA-Z0-9_\-\.]", "", filename)

    if not filename:
        filename = "document"

    return filename


def ingestion_available(user_id: str | None = None, *, enroll: bool = False) -> bool:
    enabled = settings.allow_legacy_model_pipeline
    if settings.embedding_provider == "bge":
        enabled = settings.bge_allow_uploads and bool(user_id)
    if not enabled or settings.ingestion_execution_mode != "dedicated_worker" or not settings.quota_enabled:
        return False
    try:
        if settings.embedding_provider == "bge" and user_id:
            return job_repository.bge_admission_available(user_id, enroll=enroll)
        return job_repository.worker_available()
    except Exception:
        logger.warning("ingestion.worker_availability_unconfirmed")
        return False


def _reserve_bge_seat(user_id: str) -> None:
    if settings.embedding_provider == "bge" and not ingestion_available(user_id, enroll=True):
        raise HTTPException(503, "Document ingestion is temporarily unavailable.")


def get_upload_url(user_id: str, request: SignedUrlRequest) -> SignedUrlResponse:
    """
    Validates the file request, generates a signed upload URL,
    and inserts a 'pending' document record into the database.
    """
    if settings.embedding_provider == "bge" and request.file_type.startswith("image/"):
        raise HTTPException(400, "Image uploads require OCR, which is unavailable.")
    if request.file_size_bytes > settings.max_file_size_mb * 1024**2:
        raise HTTPException(413, "File exceeds the configured upload size limit.")

    # Validate extension and MIME type
    extension = "." + request.filename.split('.')[-1].lower() if '.' in request.filename else ""
    if extension not in ALLOWED_MIME_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file extension: {extension}",
        )

    if ALLOWED_MIME_TYPES[extension] != request.file_type:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"MIME type '{request.file_type}' does not match extension '{extension}'. Expected '{ALLOWED_MIME_TYPES[extension]}'."
        )

    _reserve_bge_seat(user_id)
    document_id = uuid.uuid4()
    sanitized_filename = sanitize_filename(request.filename)

    # Build the strict storage path
    file_path = storage_service.build_storage_path(
        user_id=user_id,
        document_id=str(document_id),
        sanitized_filename=sanitized_filename,
    )

    try:
        document_repository.insert_document(
            document_id=document_id,
            user_id=user_id,
            title=request.filename,
            original_filename=request.filename,
            file_path=file_path,
            file_type=request.file_type,
            file_size_bytes=request.file_size_bytes,
            status="pending",
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("storage.upload_registration_failed error_type=%s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to initialize document upload.",
        ) from exc

    try:
        signed_url, expires_at = storage_service.generate_signed_upload_url(
            file_path, user_id=user_id, document_id=document_id
        )
    except RuntimeError:
        raise HTTPException(503, "Could not generate upload URL.") from None

    return SignedUrlResponse(
        document_id=document_id,
        signed_url=signed_url,
        file_path=file_path,
        expires_at=expires_at,
    )

def get_download_url(user_id: str, document_id: uuid.UUID) -> str:
    """
    Retrieves a short-lived download URL for viewing a document.
    Ensures that the document belongs to the requesting user.
    """
    doc = document_repository.get_document_by_id(document_id, user_id)
    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )
    
    path = _owned_path(doc, user_id, document_id)
    if doc["status"] == "deleting":
        raise HTTPException(404, "Document not found.")
    if not storage_service.object_exists(path, user_id=user_id, document_id=document_id):
        raise HTTPException(404, "Document unavailable.")
    try:
        url = storage_service.generate_signed_download_url(
            path, expires_in_seconds=3600, user_id=user_id, document_id=document_id
        )
        return url
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to generate download URL."
        ) from exc

def get_document_status(user_id: str, document_id: uuid.UUID) -> DocumentStatusResponse:
    """Retrieves lightweight processing status and progress."""
    doc = document_repository.get_document_by_id(document_id, user_id)
    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )

    job = job_repository.get_job_by_document(document_id, user_id)
    return DocumentStatusResponse(
        status=doc["status"],
        job_id=job["id"] if job else None,
        stage=job.get("stage") if job else None,
        progress=job.get("progress") if job else None,
        attempts=job.get("attempts", 0) if job else 0,
        next_retry_at=job.get("available_at") if job and job["status"] == "retrying" else None,
        error_details=job.get("error_details") if job else None,
    )


def _owned_path(doc: dict, user_id: str, document_id: uuid.UUID) -> str:
    try:
        return storage_service.require_owned_document_path(doc, user_id=user_id, document_id=document_id)
    except storage_service.InvalidStoragePath:
        raise HTTPException(404, "Document unavailable.") from None


def _transition(result: dict, document_id: uuid.UUID) -> DocumentRegisterResponse:
    match result["result"]:
        case "missing":
            raise HTTPException(404, "Document not found.")
        case "invalid":
            raise HTTPException(400, "File path mismatch.")
        case "conflict":
            raise HTTPException(409, "This document cannot make that change in its current state.")
    return DocumentRegisterResponse(id=document_id, status=result["status"], job_id=result["job_id"])


def register_document(user_id: str, request: DocumentRegisterRequest) -> DocumentRegisterResponse:
    if settings.embedding_provider == "bge" and request.file_type.startswith("image/"):
        raise HTTPException(400, "Image uploads require OCR, which is unavailable.")
    doc = document_repository.get_document_by_id(request.document_id, user_id)
    if not doc:
        raise HTTPException(404, "Document not found.")
    path = _owned_path(doc, user_id, request.document_id)
    if path != request.file_path:
        raise HTTPException(400, "File path mismatch.")
    if (doc["original_filename"] != request.original_filename
            or doc["file_type"] != request.file_type
            or doc["file_size_bytes"] != request.file_size_bytes
            or ALLOWED_MIME_TYPES.get(PurePath(request.original_filename).suffix.lower()) != request.file_type):
        raise HTTPException(400, "Upload metadata does not match the reserved document.")

    version = None
    if doc["status"] == "pending":
        try:
            obj = storage_service.get_uploaded_object(path, user_id=user_id, document_id=request.document_id)
        except Exception as exc:
            raise HTTPException(503, "Document storage is temporarily unavailable.") from exc
        if obj is None:
            raise HTTPException(400, "File not found in storage. The upload may not have completed.")
        if obj.get("owner_id") not in (None, "", user_id):
            raise HTTPException(404, "Document unavailable.")
        metadata = obj.get("metadata") or {}
        if metadata.get("size") != request.file_size_bytes or metadata.get("mimetype") != request.file_type:
            raise HTTPException(400, "Stored file size or type does not match the reserved document.")
        if request.file_size_bytes > settings.max_file_size_mb * 1024**2:
            raise HTTPException(413, "File exceeds the configured upload size limit.")
        version = storage_service.object_version(obj)
        if version is None:
            raise HTTPException(503, "Could not verify the stored file version. Retry registration.")

    _reserve_bge_seat(user_id)
    try:
        result = job_repository.enqueue(request.document_id, user_id, path, request.title, version)
    except Exception as exc:
        raise HTTPException(503, "Ingestion queue is temporarily unavailable. Retry registration.") from exc
    return _transition(result, request.document_id)


def control_ingestion(user_id: str, document_id: uuid.UUID, action: str) -> DocumentRegisterResponse:
    if action == "retry" and settings.embedding_provider == "bge":
        if not document_repository.get_document_by_id(document_id, user_id):
            raise HTTPException(404, "Document not found.")
        _reserve_bge_seat(user_id)
    try:
        result = job_repository.control(document_id, user_id, action)
    except Exception as exc:
        raise HTTPException(503, "Ingestion queue is temporarily unavailable.") from exc
    return _transition(result, document_id)


def list_documents(
    user_id: str,
    status_filter: str | None = None,
    limit: int = 20,
    cursor: str | None = None,
) -> DocumentListResponse:
    """Lists documents with pagination."""
    docs_data = document_repository.list_documents(
        user_id=user_id,
        status_filter=status_filter,
        limit=limit,
        cursor=cursor,
    )

    next_cursor = None
    if len(docs_data) > limit:
        docs_data = docs_data[:limit]
        last_document = docs_data[-1]
        next_cursor = f"{last_document['created_at']}|{last_document['id']}"

    tracking = [doc["id"] for doc in docs_data if doc["status"] in {"processing", "retrying", "failed"}]
    latest = job_repository.latest_statuses(user_id, tracking) if tracking else {}
    documents = []
    for doc in docs_data:
        job = latest.get(doc["id"], {})
        documents.append(DocumentResponse.model_validate(dict(
            doc, processing_stage=job.get("stage"), processing_error=job.get("error_code"),
        )))

    # TODO: 'total' is required by response model but repository does not return it.
    # Return count of this page for now.
    available = ingestion_available(user_id)
    return DocumentListResponse(
        documents=documents,
        next_cursor=next_cursor,
        total=len(documents),
        ingestion_accepting=available,
        uploads_enabled=available,
    )


def get_document(user_id: str, document_id: uuid.UUID) -> DocumentResponse:
    """Retrieves a single document."""
    doc = document_repository.get_document_by_id(document_id, user_id)
    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )
    return DocumentResponse.model_validate(doc)


def delete_document(user_id: str, document_id: uuid.UUID) -> None:
    """
    Deletes a document from the database and storage.
    E. Delete document -> remove database record and associated Storage object safely.
    """
    doc = document_repository.get_document_by_id(document_id, user_id)
    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )

    path = _owned_path(doc, user_id, document_id)
    result = job_repository.control(document_id, user_id, "delete")
    if result["result"] == "missing":
        raise HTTPException(404, "Document not found.")
    if not storage_service.delete_object(path, user_id=user_id, document_id=document_id):
        raise HTTPException(503, "Storage is temporarily unavailable. Retry the deletion.")

    result = job_repository.control(document_id, user_id, "finish_delete")
    if result["result"] not in ("ok", "missing"):
        raise HTTPException(409, "Document deletion could not be completed.")
