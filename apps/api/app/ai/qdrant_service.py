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
import math
import threading
from collections.abc import Callable

try:
    from qdrant_client import QdrantClient
    from qdrant_client.http import models as qmodels
except ImportError:
    QdrantClient = None  # type: ignore[misc]
    qmodels = None  # type: ignore[assignment]

from app.ai.models import Chunk
from app.ai.embedding_profile import BGE, GEMINI, EmbeddingProfile, bge_point_id
from app.core.config import settings

logger = logging.getLogger(__name__)

# Thread lock so only one thread performs collection init.
_init_lock = threading.Lock()


class VectorSchemaMismatch(RuntimeError):
    """The configured collection needs an explicit index migration."""


class QdrantService:
    COLLECTION_NAME = GEMINI.collection
    VECTOR_SIZE = GEMINI.dimension

    def __init__(self, profile: EmbeddingProfile = GEMINI, *, client: QdrantClient | None = None,
                 collection: str | None = None):
        if collection is not None and client is None:
            raise ValueError("A collection override requires an explicit client.")
        self.profile = profile
        self.COLLECTION_NAME = collection or profile.collection
        self.VECTOR_SIZE = profile.dimension
        self.client = client
        self._owns_connection = client is None
        self._initialized = False

    def _connect(self) -> None:
        if self.client is None:
            self.client = QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key or None,
                                       timeout=15, pool_size=settings.backend_pool_size)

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

            try:
                self._connect()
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
                if self._owns_connection:
                    self.client = None
                raise

    # ------------------------------------------------------------------
    # Collection management
    # ------------------------------------------------------------------

    def _ensure_collection(self) -> None:
        """Check the existing deployment without creating or replacing a collection."""
        if not self.client or not self.client.collection_exists(self.COLLECTION_NAME):
            raise VectorSchemaMismatch("The configured Qdrant collection must already exist.")
        info = self.client.get_collection(self.COLLECTION_NAME)
        vectors = info.config.params.vectors
        if (not isinstance(vectors, qmodels.VectorParams)
                or vectors.size != self.VECTOR_SIZE
                or vectors.distance != qmodels.Distance.COSINE):
            raise VectorSchemaMismatch("Incompatible Qdrant collection schema.")

    def verify_ingestion(self) -> None:
        self._initialize()
        info = self.client.get_collection(self.COLLECTION_NAME)
        strict = info.config.strict_mode_config
        if self.profile == BGE or (strict and strict.enabled):
            required = {"user_id", "document_id", "page_number", "ingestion_generation"}
            if not required.issubset(info.payload_schema or {}):
                raise VectorSchemaMismatch("Missing a required Qdrant ingestion payload index.")

    def provision_bge(self) -> None:
        """Run explicitly on the approved cluster, with ingestion paused."""
        if self.profile != BGE:
            raise ValueError("Only the versioned BGE collection can be provisioned.")
        self._connect()
        if not self.client.collection_exists(self.COLLECTION_NAME):
            self.client.create_collection(self.COLLECTION_NAME, vectors_config=qmodels.VectorParams(
                size=self.VECTOR_SIZE, distance=qmodels.Distance.COSINE,
            ))
        self._ensure_collection()
        for field in ("user_id", "document_id", "ingestion_generation", "page_number"):
            schema = qmodels.PayloadSchemaType.INTEGER if field == "page_number" else qmodels.PayloadSchemaType.KEYWORD
            existing = (self.client.get_collection(self.COLLECTION_NAME).payload_schema or {}).get(field)
            if existing is not None and existing.data_type != schema:
                raise VectorSchemaMismatch(f"Incompatible BGE payload index for {field}.")
            if existing is None:
                self.client.create_payload_index(self.COLLECTION_NAME, field, field_schema=schema, wait=True)
        self.verify_ingestion()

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
            if len(vector) != self.VECTOR_SIZE or not all(map(math.isfinite, vector)):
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
            point_id = chunk.chunk_id
            if self.profile == BGE:
                if generation is None or not math.isclose(sum(v * v for v in vector), 1.0, abs_tol=1e-4):
                    raise ValueError("BGE requires a generation and a unit vector.")
                point_id = bge_point_id(generation, chunk.chunk_id)
                payload.pop("content_preview")

            # Unnamed vector: vector=list[float], NOT vector={"name": [...]}
            points.append(
                qmodels.PointStruct(
                    id=point_id,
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

    def verify_bge_generation(self, document_id: str, user_id: str, generation: str, chunk_ids: list[str]) -> None:
        if self.profile != BGE or not chunk_ids or len(set(chunk_ids)) != len(chunk_ids):
            raise ValueError("A BGE generation requires unique source chunks.")
        self._initialize()
        scope = qmodels.Filter(must=[
            qmodels.FieldCondition(key="user_id", match=qmodels.MatchValue(value=user_id)),
            qmodels.FieldCondition(key="document_id", match=qmodels.MatchValue(value=document_id)),
            qmodels.FieldCondition(key="ingestion_generation", match=qmodels.MatchValue(value=generation)),
        ])
        expected = {bge_point_id(generation, chunk_id): chunk_id for chunk_id in chunk_ids}
        offset = None
        while True:
            records, offset = self.client.scroll(self.COLLECTION_NAME, scroll_filter=scope, limit=100,
                                                  offset=offset, with_payload=True, with_vectors=True)
            for record in records:
                chunk_id = expected.pop(str(record.id), None)
                vector = record.vector
                if (chunk_id is None or (record.payload or {}).get("chunk_id") != chunk_id
                        or not isinstance(vector, list) or len(vector) != self.VECTOR_SIZE
                        or not math.isclose(sum(v * v for v in vector), 1.0, abs_tol=1e-4)):
                    raise VectorSchemaMismatch("Unexpected point in staged BGE generation.")
            if offset is None:
                break
        if expected:
            raise RuntimeError("BGE generation is incomplete.")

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
