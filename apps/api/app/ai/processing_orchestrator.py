"""The existing ingestion stages, executed under a durable attempt lease."""

import asyncio
import logging
import time
import uuid
from io import BytesIO

from PIL import Image

from app.ai.adapters.factory import get_adapter
from app.ai.chunker import Chunker
from app.ai.embedding_service import EmbeddingService
from app.ai.qdrant_service import QdrantService
from app.ai.summarization_service import SummarizationService
from app.ai.vision_service import VisionEnrichmentService
from app.core.config import settings
from app.repositories import chunk_repository, job_repository
from app.schemas.document import ALLOWED_MIME_TYPES
from app.services import storage_service

logger = logging.getLogger(__name__)


class LeaseLost(Exception):
    """An expired, cancelled or replaced attempt must stop."""


class InvalidDocument(Exception):
    """A new attempt would encounter the same invalid input."""


class ProcessingOrchestrator:
    def __init__(self) -> None:
        self.vision_service = VisionEnrichmentService()
        self.chunker = Chunker()
        self.summarization_service = SummarizationService()
        self.embedding_service = EmbeddingService()
        self.qdrant_service = QdrantService()

    def run(self, job: dict) -> None:
        document_id, user_id = job["document_id"], job["user_id"]
        generation = uuid.UUID(job["attempt_id"])
        file_type, path = job["file_type"], job["file_path"]
        job_started = time.monotonic()

        def stage(name: str) -> None:
            if not job_repository.progress(job, name):
                raise LeaseLost
            logger.info("ingestion.stage job=%s stage=%s", job["job_id"], name)

        stage("downloading")
        if file_type not in ALLOWED_MIME_TYPES.values():
            raise InvalidDocument
        try:
            storage_service.require_document_path(path, user_id=user_id, document_id=document_id)
        except storage_service.InvalidStoragePath:
            raise InvalidDocument from None
        expected_size = job["file_size_bytes"]
        max_size = settings.max_file_size_mb * 1024**2
        if not 0 < expected_size <= max_size:
            raise InvalidDocument
        obj = storage_service.get_uploaded_object(path, user_id=user_id, document_id=document_id)
        if obj is None:
            raise FileNotFoundError
        if obj.get("owner_id") not in (None, "", user_id):
            raise InvalidDocument
        metadata = obj.get("metadata") or {}
        if metadata.get("size") != expected_size or metadata.get("mimetype") != file_type:
            raise InvalidDocument
        version = job.get("object_version")
        if version is not None and storage_service.object_version(obj) != version:
            raise InvalidDocument
        data = storage_service.download_document(path, user_id=user_id, document_id=document_id)
        if len(data) != expected_size:
            raise InvalidDocument
        if version is not None:
            after_download = storage_service.get_uploaded_object(path, user_id=user_id, document_id=document_id)
            if after_download is None or storage_service.object_version(after_download) != version:
                raise InvalidDocument

        stage("parsing")
        parse_started = time.monotonic()
        try:
            if file_type.startswith("image/"):
                with Image.open(BytesIO(data)) as image:
                    if Image.MIME.get(image.format) != file_type:
                        raise InvalidDocument
                    image.verify()
            adapter = get_adapter(document_id, user_id, path, file_type, job["title"])
            document = adapter.parse(data)
        except RuntimeError as exc:
            if isinstance(exc.__cause__, ImportError):
                raise
            raise InvalidDocument from exc
        except (ValueError, OSError, Image.DecompressionBombError) as exc:
            raise InvalidDocument from exc
        del data
        if not 0 < document.page_count <= settings.max_pages:
            raise InvalidDocument
        logger.info(
            "ingestion.parsed job=%s pages=%s duration_ms=%.2f",
            job["job_id"],
            document.page_count,
            (time.monotonic() - parse_started) * 1000,
        )

        stage("enriching")
        try:
            document = self.vision_service.enrich(document)
        except Exception as exc:
            logger.warning("ingestion.vision_skipped error_type=%s", type(exc).__name__)

        stage("chunking")
        chunks = self.chunker.chunk(document)
        if not chunks:
            raise InvalidDocument

        stage("summarizing")
        try:
            chunks.extend(
                asyncio.run(self.summarization_service.summarize_document(document, chunks))
            )
        except Exception as exc:
            logger.warning("ingestion.summary_skipped error_type=%s", type(exc).__name__)
        for position, chunk in enumerate(chunks):
            chunk.chunk_id = str(uuid.uuid5(generation, str(position)))

        stage("embedding")
        started = time.monotonic()
        vectors = self.embedding_service.embed(chunks, attempts=1)
        if len(vectors) != len(chunks):
            raise RuntimeError("Incomplete embedding batch.")
        logger.info(
            "ingestion.embedded job=%s chunks=%s duration_ms=%.2f",
            job["job_id"],
            len(chunks),
            (time.monotonic() - started) * 1000,
        )

        stage("indexing")
        started = time.monotonic()
        self.qdrant_service.upsert(
            vectors, user_id, generation=str(generation), before_batch=lambda: stage("indexing")
        )
        logger.info(
            "ingestion.indexed job=%s duration_ms=%.2f",
            job["job_id"],
            (time.monotonic() - started) * 1000,
        )

        stage("persisting")
        if not job_repository.finish(
            job,
            chunks=chunk_repository.chunk_records(chunks),
            pages=document.page_count,
            metadata=document.processing_metadata,
        ):
            raise LeaseLost
        logger.info(
            "ingestion.completed job=%s duration_ms=%.2f",
            job["job_id"],
            (time.monotonic() - job_started) * 1000,
        )
