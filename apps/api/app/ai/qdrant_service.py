"""
DocuMind AI — Qdrant Vector Store Service.

Collection: document_chunks
Vector: single unnamed dense vector, 768 dimensions, COSINE distance
Model: gemini-embedding-2

Initialization validates the collection schema. An incompatible collection
is preserved and requires a reviewed migration.

Payload indexes are created for user_id and document_id because these
fields are used in every filter (multi-tenant isolation + per-document
cleanup/search).
"""

import logging
import threading
from collections.abc import Callable

try:
    from qdrant_client import QdrantClient
    from qdrant_client.http import models as qmodels
    from qdrant_client.http.exceptions import UnexpectedResponse
except ImportError:
    QdrantClient = None  # type: ignore[misc]
    qmodels = None  # type: ignore[assignment]

from app.ai.models import Chunk
from app.core.config import settings

logger = logging.getLogger(__name__)

# Thread lock so only one thread performs collection init.
_init_lock = threading.Lock()


class VectorSchemaMismatch(RuntimeError):
    """The configured collection needs an explicit index migration."""


class QdrantService:
    COLLECTION_NAME = "document_chunks"
    VECTOR_SIZE = 768  # gemini-embedding-2

    def __init__(self):
        self.client: QdrantClient | None = None
        self._initialized = False

    # ------------------------------------------------------------------
    # Initialization
    # ------------------------------------------------------------------

    def _initialize(self):
        """Thread-safe lazy initialization of Qdrant client + collection."""
        if self._initialized:
            return

        with _init_lock:
            # Double-check after acquiring lock.
            if self._initialized:
                return

            url = settings.qdrant_url
            api_key = settings.qdrant_api_key

            kwargs: dict = {"url": url, "timeout": 15, "pool_size": settings.backend_pool_size}
            if api_key:
                kwargs["api_key"] = api_key

            try:
                self.client = QdrantClient(**kwargs)
                self._ensure_collection()
                self._initialized = True
                logger.info(
                    f"[QDRANT] initialization=ready "
                    f"collection={self.COLLECTION_NAME} "
                    f"vector_dimension={self.VECTOR_SIZE} "
                    f"vector_mode=unnamed distance=Cosine"
                )
            except Exception as e:
                logger.error(
                    f"[QDRANT] initialization_failed error_type={type(e).__name__}",
                )
                self.client = None
                raise

    # ------------------------------------------------------------------
    # Collection management
    # ------------------------------------------------------------------

    def _ensure_collection(self):
        """Ensure collection exists with correct unnamed-vector schema.

        Detects and handles:
        - Collection does not exist → create it.
        - Collection exists with wrong dimension → delete + recreate.
        - Collection exists with named vectors → delete + recreate.
        - Collection exists and is correct → validate indexes.
        """
        if not self.client:
            return

        if not self.client.collection_exists(self.COLLECTION_NAME):
            logger.info(
                f"[QDRANT] collection_not_found "
                f"collection={self.COLLECTION_NAME}"
            )
            try:
                self._create_collection()
                return
            except UnexpectedResponse as exc:
                if exc.status_code != 409 or not self.client.collection_exists(self.COLLECTION_NAME):
                    raise

        # Collection exists — inspect its schema.
        info = self.client.get_collection(self.COLLECTION_NAME)
        vectors_config = info.config.params.vectors

        logger.info(
            f"[QDRANT] checking collection={self.COLLECTION_NAME} "
            f"existing_schema_type={type(vectors_config).__name__}"
        )

        if (not isinstance(vectors_config, qmodels.VectorParams)
                or vectors_config.size != self.VECTOR_SIZE
                or vectors_config.distance != qmodels.Distance.COSINE):
            raise VectorSchemaMismatch("Incompatible Qdrant collection schema.")
        self._ensure_payload_indexes(set(info.payload_schema or {}))

    def _create_collection(self):
        """Create document_chunks with a single unnamed 768-dim vector."""
        logger.info(
            f"[QDRANT] creating collection={self.COLLECTION_NAME} "
            f"dimension={self.VECTOR_SIZE} distance=COSINE "
            f"vector_mode=unnamed"
        )
        self.client.create_collection(
            collection_name=self.COLLECTION_NAME,
            vectors_config=qmodels.VectorParams(
                size=self.VECTOR_SIZE,
                distance=qmodels.Distance.COSINE,
            ),
        )
        self._ensure_payload_indexes()
        logger.info(
            f"[QDRANT] collection_created "
            f"collection={self.COLLECTION_NAME} "
            f"dimension={self.VECTOR_SIZE}"
        )

    def _ensure_payload_indexes(self, existing: set[str] | None = None) -> None:
        for name, schema in {
            "user_id": qmodels.PayloadSchemaType.KEYWORD,
            "document_id": qmodels.PayloadSchemaType.KEYWORD,
            "ingestion_generation": qmodels.PayloadSchemaType.KEYWORD,
            "page_number": qmodels.PayloadSchemaType.INTEGER,
        }.items():
            if name not in (existing or set()):
                self.client.create_payload_index(
                    collection_name=self.COLLECTION_NAME,
                    field_name=name,
                    field_schema=schema,
                    wait=True,
                )

    # ------------------------------------------------------------------
    # Upsert
    # ------------------------------------------------------------------

    def upsert(
        self,
        chunks_with_vectors: list[tuple[Chunk, list[float]]],
        user_id: str,
        *,
        generation: str | None = None,
        before_batch: Callable[[], None] | None = None,
    ):
        """Upsert chunk vectors into Qdrant.

        Each PointStruct uses an unnamed vector (plain list[float]).
        """
        self._initialize()
        if not user_id:
            raise ValueError(
                "user_id is mandatory for Qdrant upsert."
            )
        if not chunks_with_vectors or not self.client:
            return

        # Pre-validate every vector dimension.
        for chunk, vector in chunks_with_vectors:
            if len(vector) != self.VECTOR_SIZE:
                raise ValueError(
                    f"Expected embedding dimension "
                    f"{self.VECTOR_SIZE}, got {len(vector)} "
                    f"for chunk {chunk.chunk_id}"
                )

        points = []
        for chunk, vector in chunks_with_vectors:
            if chunk.user_id != user_id:
                raise ValueError(
                    "Mismatch between chunk user_id and "
                    "provided user_id"
                )

            payload = {
                "user_id": user_id,
                "document_id": chunk.document_id,
                "chunk_id": chunk.chunk_id,
                "chunk_type": chunk.chunk_type,
                "chunk_index": chunk.chunk_index,
                "page_number": chunk.page_number,
                "section_path": chunk.section_path,
                "content_preview": chunk.content_preview,
            }
            if generation is not None:
                payload["ingestion_generation"] = generation

            # Unnamed vector: vector=list[float], NOT vector={"name": [...]}
            points.append(
                qmodels.PointStruct(
                    id=chunk.chunk_id,
                    vector=vector,
                    payload=payload,
                )
            )

        # Batch upsert to prevent timeouts on large documents
        batch_size = 100
        for i in range(0, len(points), batch_size):
            if before_batch is not None:
                before_batch()
            batch = points[i: i + batch_size]
            self.client.upsert(
                collection_name=self.COLLECTION_NAME,
                points=batch,
                wait=True,
            )

        logger.info(
            f"[QDRANT] upsert_completed "
            f"points={len(points)} user_id={user_id}"
        )

    # ------------------------------------------------------------------
    # Delete
    # ------------------------------------------------------------------

    def delete_by_document(
        self, document_id: str, user_id: str, *, generation: str | None = None
    ) -> None:
        """Remove vectors within an owned document or one abandoned attempt."""
        if not user_id:
            raise ValueError("user_id is mandatory for Qdrant delete.")
        self._initialize()
        filters = [
            qmodels.FieldCondition(key="user_id", match=qmodels.MatchValue(value=user_id)),
            qmodels.FieldCondition(key="document_id", match=qmodels.MatchValue(value=document_id)),
        ]
        if generation is not None:
            filters.append(qmodels.FieldCondition(
                key="ingestion_generation", match=qmodels.MatchValue(value=generation),
            ))
        self.client.delete(
            collection_name=self.COLLECTION_NAME,
            points_selector=qmodels.Filter(must=filters),
            wait=True,
        )
