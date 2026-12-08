"""Pinned, local-only encoder shared by ingestion, migration and retrieval."""

from hashlib import file_digest
from pathlib import Path
from threading import Lock

from app.ai.embedding_profile import BGE, BGE_ARTIFACTS
from app.ai.models import Chunk
from app.core.config import settings

class BgeEmbeddingService:
    model_name = BGE.version

    def __init__(self) -> None:
        self._lock = Lock()
        self._session = None

    def _load(self) -> None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        directory = Path(settings.bge_artifact_dir)
        for name, (_, expected) in BGE_ARTIFACTS.items():
            with (directory / name).open("rb") as artifact:
                if file_digest(artifact, "sha256").hexdigest() != expected:
                    raise ValueError(f"Pinned BGE artifact checksum failed for {name}.")
        tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        tokenizer.enable_truncation(max_length=512)
        tokenizer.enable_padding(pad_id=tokenizer.token_to_id("[PAD]"))
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.enable_cpu_mem_arena = False
        options.enable_mem_pattern = False
        self._tokenizer = tokenizer
        self._session = ort.InferenceSession(str(directory / "bge-small.onnx"), sess_options=options,
                                             providers=["CPUExecutionProvider"])

    def _encode(self, texts: list[str]) -> list[list[float]]:
        import numpy as np

        with self._lock:
            if self._session is None:
                self._load()
            encoded = self._tokenizer.encode_batch(texts)
            arrays = {
                "input_ids": np.asarray([entry.ids for entry in encoded], dtype=np.int64),
                "attention_mask": np.asarray([entry.attention_mask for entry in encoded], dtype=np.int64),
                "token_type_ids": np.asarray([entry.type_ids for entry in encoded], dtype=np.int64),
            }
            hidden = self._session.run(None, {item.name: arrays[item.name] for item in self._session.get_inputs()})[0]
        if hidden.ndim != 3 or hidden.shape[0] != len(texts) or hidden.shape[2] != BGE.dimension:
            raise ValueError("Unexpected BGE output dimensions.")
        vectors = hidden[:, 0, :]
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        if not np.isfinite(norms).all() or (norms <= 0).any():
            raise ValueError("Invalid BGE vector norm.")
        return (vectors / norms).tolist()

    def embed_query(self, query: str) -> list[float]:
        # The qualified benchmark used the same encoding for passages and queries.
        return self._encode([query.strip()])[0]

    def embed(self, chunks: list[Chunk], *, attempts: int = 1) -> list[tuple[Chunk, list[float]]]:
        vectors = []
        for start in range(0, len(chunks), 8):
            batch = chunks[start:start + 8]
            # Embed the exact bounded excerpt persisted as citation evidence.
            vectors.extend(zip(batch, self._encode([chunk.content[:1200].strip() for chunk in batch]), strict=True))
        return vectors


bge_embeddings = BgeEmbeddingService()
