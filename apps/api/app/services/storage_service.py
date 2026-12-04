"""
DocuMind AI — Storage Service.

Wraps all Supabase Storage operations using the service-role admin client.
The service-role key is NEVER exposed to the frontend or returned in any
API response.

Responsibilities:
- Generate signed upload URLs (PUT-only, two-hour TTL)
- Check whether a Storage object exists at an expected path
- Delete Storage objects (used for rollback and user-initiated delete)

Isolation guarantee: Storage path is always constructed by this service
using backend-supplied user_id and document_id — never from user input.
"""

from __future__ import annotations

import logging
import re
from uuid import UUID
from datetime import UTC, datetime, timedelta

from supabase import Client, create_client

from app.core.config import settings

logger = logging.getLogger(__name__)

# Supabase Storage fixes the signed upload lifetime at two hours.
SIGNED_URL_TTL_SECONDS: int = 7200

STORAGE_BUCKET: str = "documents"


class InvalidStoragePath(ValueError):
    """An object key could not be authorized for the given document."""


def require_document_path(file_path: object, *, user_id: str, document_id: str | UUID) -> str:
    """Accept only the exact canonical key in the private documents bucket."""
    try:
        owner = str(UUID(str(user_id)))
        document = str(UUID(str(document_id)))
    except ValueError:
        raise InvalidStoragePath("Document unavailable.") from None

    if isinstance(file_path, str):
        prefix = f"{owner}/{document}/"
        filename = file_path.removeprefix(prefix)
        if (file_path.startswith(prefix)
                and re.fullmatch(r"[A-Za-z0-9_.-]+", filename)
                and filename not in {".", ".."}):
            return file_path
    logger.warning("storage.document_path_rejected")
    raise InvalidStoragePath("Document unavailable.")


def require_owned_document_path(document: dict, *, user_id: str, document_id: str | UUID) -> str:
    if str(document.get("user_id")) != str(user_id) or str(document.get("id")) != str(document_id):
        logger.warning("storage.document_identity_rejected")
        raise InvalidStoragePath("Document unavailable.")
    return require_document_path(document.get("file_path"), user_id=user_id, document_id=document_id)


def _get_admin_client() -> Client:
    """
    Returns a Supabase client authenticated with the service role key.
    This client bypasses RLS and must only be used server-side.
    """
    return create_client(settings.supabase_url, settings.supabase_service_role_key)


def build_storage_path(user_id: str, document_id: str, sanitized_filename: str) -> str:
    """
    Constructs the canonical storage object path.

    Format: {user_id}/{document_id}/{sanitized_filename}

    The first segment is always user_id so Storage RLS can enforce
    per-user isolation with a simple prefix check.
    """
    return f"{user_id}/{document_id}/{sanitized_filename}"


def generate_signed_upload_url(file_path: str, *, user_id: str, document_id: str | UUID) -> tuple[str, datetime]:
    """
    Creates a signed upload URL for the given storage path.

    Returns:
        (signed_url, expires_at_utc)

    The signed URL is PUT-only and expires after SIGNED_URL_TTL_SECONDS.
    It cannot be used for GET (download).

    Raises:
        RuntimeError: if Supabase Storage fails to generate the URL.
    """
    file_path = require_document_path(file_path, user_id=user_id, document_id=document_id)
    client = _get_admin_client()

    try:
        response = client.storage.from_(STORAGE_BUCKET).create_signed_upload_url(file_path)

        # Supabase Python SDK returns a dict with 'signedURL' key.
        signed_url = response.get("signed_url") or response.get("signedURL") or response.get("signedUrl")
        if not signed_url:
            raise RuntimeError("Storage did not return a signed URL.")

        expires_at = datetime.now(UTC) + timedelta(seconds=SIGNED_URL_TTL_SECONDS)
        return signed_url, expires_at

    except Exception as exc:
        logger.error(
            "storage.signed_url_failed",
            extra={"error_type": type(exc).__name__},
        )
        raise RuntimeError("Failed to generate signed upload URL.") from None


def generate_signed_download_url(file_path: str, expires_in_seconds: int = 3600, *, user_id: str, document_id: str | UUID) -> str:
    """
    Creates a signed download URL for the given storage path.

    Returns:
        signed_url string

    The signed URL is GET-only and expires after expires_in_seconds.
    
    Raises:
        RuntimeError: if Supabase Storage fails to generate the URL.
    """
    file_path = require_document_path(file_path, user_id=user_id, document_id=document_id)
    client = _get_admin_client()

    try:
        response = client.storage.from_(STORAGE_BUCKET).create_signed_url(file_path, expires_in_seconds)

        signed_url = response.get("signed_url") or response.get("signedURL") or response.get("signedUrl")
        if not signed_url:
            raise RuntimeError("Storage did not return a signed URL.")

        return signed_url

    except Exception as exc:
        logger.error(
            "storage.signed_download_url_failed",
            extra={"error_type": type(exc).__name__},
        )
        raise RuntimeError("Failed to generate signed download URL.") from None


def object_exists(file_path: str, *, user_id: str, document_id: str | UUID) -> bool:
    """
    Checks whether a Storage object exists at the given path.

    Used after the frontend PUT to verify the upload actually completed
    before creating the processing_jobs record.

    Returns:
        True if the object exists, False otherwise.
    """
    file_path = require_document_path(file_path, user_id=user_id, document_id=document_id)
    client = _get_admin_client()

    try:
        # list() with a prefix search for the exact file path.
        # We use the parent folder (second path segment) as the prefix and
        # filter by the full filename.
        parts = file_path.split("/")
        if len(parts) < 3:
            return False

        folder_prefix = "/".join(parts[:-1])
        filename = parts[-1]

        result = client.storage.from_(STORAGE_BUCKET).list(
            folder_prefix,
            {"search": filename},
        )

        # result is a list of file metadata dicts.
        return any(obj.get("name") == filename for obj in (result or []))

    except Exception as exc:
        logger.error(
            "storage.object_exists_check_failed",
            extra={"error_type": type(exc).__name__},
        )
        return False


def delete_object(file_path: str, *, user_id: str, document_id: str | UUID) -> bool:
    """
    Deletes a Storage object at the given path.

    Used in two contexts:
    1. Active rollback: called by the backend when registration fails after
       a successful upload, to prevent orphaned Storage objects.
    2. User-initiated delete: called by DELETE /api/v1/documents/{id}.

    Returns:
        True if deletion succeeded or the object did not exist.
        False if deletion failed (caller should log and surface the error).
    """
    file_path = require_document_path(file_path, user_id=user_id, document_id=document_id)
    client = _get_admin_client()

    try:
        client.storage.from_(STORAGE_BUCKET).remove([file_path])
        logger.info(
            "storage.object_deleted",
        )
        return True

    except Exception as exc:
        logger.error(
            "storage.object_delete_failed",
            extra={"error_type": type(exc).__name__},
        )
        return False


def download_document(file_path: str, *, user_id: str, document_id: str | UUID) -> bytes:
    """
    Downloads a document from Supabase Storage.
    
    Returns:
        The raw bytes of the file.
        
    Raises:
        RuntimeError: if the download fails.
    """
    file_path = require_document_path(file_path, user_id=user_id, document_id=document_id)
    client = _get_admin_client()
    try:
        response = client.storage.from_(STORAGE_BUCKET).download(file_path)
        if not response:
            raise RuntimeError("Empty response from Supabase storage download.")
        return response
    except Exception as exc:
        logger.error(
            "storage.download_failed",
            extra={"error_type": type(exc).__name__},
        )
        raise RuntimeError("Failed to download document.") from None


def get_uploaded_object(file_path: str, *, user_id: str, document_id: str | UUID) -> dict | None:
    """Return exact object metadata. Storage errors propagate to the caller."""
    file_path = require_document_path(file_path, user_id=user_id, document_id=document_id)
    folder_prefix, filename = file_path.rsplit("/", 1)
    result = _get_admin_client().storage.from_(STORAGE_BUCKET).list(
        folder_prefix, {"search": filename},
    )
    return next((obj for obj in (result or []) if obj.get("name") == filename), None)


def object_version(obj: dict) -> str | None:
    """Use Storage's object timestamp and opaque ETag, including multipart tags."""
    metadata = obj.get("metadata") or {}
    tag = metadata.get("eTag") or metadata.get("etag")
    updated = obj.get("updated_at")
    if tag or updated:
        return f"{obj.get('id', '')}|{updated or ''}|{tag or ''}"
    return None
