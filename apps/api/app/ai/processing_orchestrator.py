"""The existing ingestion stages, executed under a durable attempt lease."""

import asyncio
import logging
import time
import uuid
from collections.abc import Callable
from io import BytesIO

from PIL import Image

from app.ai.adapters.factory import get_adapter
from app.ai.adapters.pdf_adapter import PdfAdapter
from app.ai.chunker import Chunker
from app.ai.embedding_profile import BGE
from app.ai.embedding_service import EmbeddingProvider, EmbeddingService, configured_embeddings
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
    def __init__(self, embedding_service: EmbeddingProvider | None = None, *, job_store=job_repository,
                 download: Callable[[dict], bytes] | None = None, vectors: QdrantService | None = None,
                 max_pages: int | None = None, max_chunks: int | None = None) -> None:
        self.local_embeddings = settings.embedding_provider == "bge"
        self.vision_service = None if self.local_embeddings else VisionEnrichmentService()
        self.chunker = Chunker()
        self.summarization_service = None if self.local_embeddings else SummarizationService()
        self.embedding_service = embedding_service or (
            configured_embeddings() if self.local_embeddings else EmbeddingService()
        )
        self.qdrant_service = vectors or (QdrantService(BGE) if self.local_embeddings else QdrantService())
        self.job_store = job_store
        self.download = download or self._download
        self.max_pages = min(settings.max_pages, max_pages or settings.max_pages)
        self.max_chunks = max_chunks

    @staticmethod
    def _download(job: dict) -> bytes:
        document_id, user_id = job["document_id"], job["user_id"]
        file_type, path = job["file_type"], job["file_path"]
        try:
            storage_service.require_document_path(path, user_id=user_id, document_id=document_id)
        except storage_service.InvalidStoragePath:
            raise InvalidDocument from None
        expected_size = job["file_size_bytes"]
        if not 0 < expected_size <= settings.max_file_size_mb * 1024**2:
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
        return data

    def run(self, job: dict, *, cancelled: Callable[[], bool] | None = None) -> None:
        document_id, user_id = job["document_id"], job["user_id"]
        generation = uuid.UUID(job["attempt_id"])
        file_type, path = job["file_type"], job["file_path"]
        job_started = time.monotonic()

        def checkpoint() -> None:
            if cancelled is not None and cancelled():
                raise LeaseLost

        def stage(name: str) -> None:
            checkpoint()
            if not self.job_store.progress(job, name):
                raise LeaseLost
            logger.info("ingestion.stage job=%s stage=%s", job["job_id"], name)

        stage("downloading")
        if file_type not in ALLOWED_MIME_TYPES.values() or (self.local_embeddings and file_type.startswith("image/")):
            raise InvalidDocument
        data = self.download(job)

        stage("parsing")
        parse_started = time.monotonic()
        try:
            if file_type.startswith("image/"):
                with Image.open(BytesIO(data)) as image:
                    if Image.MIME.get(image.format) != file_type:
                        raise InvalidDocument
                    image.verify()
            adapter = get_adapter(document_id, user_id, path, file_type, job["title"])
            if isinstance(adapter, PdfAdapter) and (cancelled is not None or self.max_pages < settings.max_pages):
                document = adapter.parse(data, checkpoint=checkpoint, max_pages=self.max_pages)
            else:
                document = adapter.parse(data)
        except RuntimeError as exc:
            if isinstance(exc.__cause__, LeaseLost):
                raise exc.__cause__ from None
            if isinstance(exc.__cause__, ImportError):
                raise
            raise InvalidDocument from exc
        except (ValueError, OSError, Image.DecompressionBombError) as exc:
            raise InvalidDocument from exc
        del data
        if not 0 < document.page_count <= self.max_pages:
            raise InvalidDocument
        logger.info(
            "ingestion.parsed job=%s pages=%s duration_ms=%.2f",
            job["job_id"],
            document.page_count,
            (time.monotonic() - parse_started) * 1000,
        )

        if self.local_embeddings and file_type == "application/pdf":
            pages_with_text = {block.page_number for block in document.blocks if block.content.strip()}
            if not set(range(1, document.page_count + 1)).issubset(pages_with_text):
                raise InvalidDocument("This PDF contains pages that require OCR.")
        stage("enriching")
        if self.vision_service:
            try:
                document = self.vision_service.enrich(document)
            except Exception as exc:
                logger.warning("ingestion.vision_skipped error_type=%s", type(exc).__name__)

        stage("chunking")
        chunks = self.chunker.chunk(document)
        if not chunks or (self.max_chunks is not None and len(chunks) > self.max_chunks):
            raise InvalidDocument

        stage("summarizing")
        if self.summarization_service:
            try:
                chunks.extend(asyncio.run(self.summarization_service.summarize_document(document, chunks)))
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
        if self.local_embeddings:
            stage("indexing")
            self.qdrant_service.verify_bge_generation(document_id, user_id, str(generation),
                                                      [chunk.chunk_id for chunk in chunks])
        logger.info(
            "ingestion.indexed job=%s duration_ms=%.2f",
            job["job_id"],
            (time.monotonic() - started) * 1000,
        )

        stage("persisting")
        if not self.job_store.finish(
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
