"""
DocuMind AI — Pydantic schemas for Document and Upload endpoints.

Multi-model pattern:
  - *Base: shared fields
  - *Create / *Request: inbound payloads
  - *Response: outbound payloads
  - *Status: lightweight polling response
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.core.config import settings

# ---------------------------------------------------------------------------
# Constants (mirrors DATABASE_SCHEMA.md §3.2 and §3.9 status enums)
# ---------------------------------------------------------------------------
ALLOWED_MIME_TYPES: dict[str, str] = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}

DOCUMENT_STATUS_VALUES = frozenset({"pending", "queued", "processing", "retrying", "ready", "failed", "cancelled", "deleting"})


# ===========================================================================
# Upload — Step 1: Request a signed upload URL
# ===========================================================================
class SignedUrlRequest(BaseModel):
    """
    Payload sent by the frontend to obtain a signed upload URL.
    user_id is NOT present here — it is always extracted from the JWT.
    """

    filename: str = Field(
        ...,
        min_length=1,
        max_length=500,
        description="Original filename provided by the user.",
    )
    file_type: str = Field(
        ...,
        max_length=127,
        description="MIME type of the file (e.g., 'application/pdf').",
    )
    file_size_bytes: int = Field(
        ...,
        gt=0,
        description="Positive file size in bytes, within the configured upload limit.",
    )

    @field_validator("file_size_bytes")
    @classmethod
    def validate_size(cls, v: int) -> int:
        if v > settings.max_file_size_mb * 1024**2:
            raise ValueError("File size exceeds the configured upload limit.")
        return v


class SignedUrlResponse(BaseModel):
    """Returned to the frontend after validation passes."""

    document_id: uuid.UUID
    signed_url: str = Field(description="PUT-only signed URL for Supabase Storage upload.")
    file_path: str = Field(description="The exact Storage object path the frontend must PUT to.")
    expires_at: datetime = Field(description="When the signed URL expires (UTC).")


# ===========================================================================
# Upload — Step 2: Register a completed upload
# ===========================================================================
class DocumentRegisterRequest(BaseModel):
    """
    Sent by the frontend after the PUT to Supabase Storage completes.
    user_id is NOT included — always extracted from JWT sub.
    """

    document_id: uuid.UUID = Field(description="UUID issued by the signed-url endpoint.")
    file_path: str = Field(
        ...,
        min_length=1,
        max_length=700,
        description="The Storage object path returned by signed-url endpoint.",
    )
    original_filename: str = Field(..., min_length=1, max_length=500)
    file_type: str = Field(..., max_length=127)
    file_size_bytes: int = Field(..., gt=0)
    title: str | None = Field(
        default=None,
        max_length=500,
        description="Optional display title. Defaults to original_filename.",
    )


class DocumentRegisterResponse(BaseModel):
    """Returned after successful registration and job creation."""

    id: uuid.UUID
    status: str
    job_id: uuid.UUID


# ===========================================================================
# Document — Response models
# ===========================================================================
class DocumentResponse(BaseModel):
    """Full document object returned to the frontend."""

    id: uuid.UUID
    user_id: uuid.UUID
    title: str
    original_filename: str
    file_type: str
    file_size_bytes: int
    status: str
    page_count: int | None = None
    processing_stage: str | None = None
    processing_error: str | None = None
    processing_metadata: dict | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class DocumentStatusResponse(BaseModel):
    """Lightweight polling response for status checks."""

    status: str
    job_id: uuid.UUID | None = None
    stage: str | None = None
    attempts: int = 0
    next_retry_at: datetime | None = None
    progress: float | None = Field(default=None, ge=0.0, le=1.0)
    error_details: dict | None = None


class DocumentListResponse(BaseModel):
    """Paginated list of documents."""

    documents: list[DocumentResponse]
    next_cursor: str | None = None
    total: int
    ingestion_accepting: bool = False
    uploads_enabled: bool = False


# ===========================================================================
# Processing Job — Response model
# ===========================================================================
class ProcessingJobResponse(BaseModel):
    """Processing job details."""

    id: uuid.UUID
    document_id: uuid.UUID
    user_id: uuid.UUID
    job_type: str
    status: str
    progress: float | None = None
    error_details: dict | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime

    model_config = {"from_attributes": True}
