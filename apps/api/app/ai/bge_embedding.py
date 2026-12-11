"""Pinned, local-only encoder shared by ingestion, migration and retrieval."""

from collections.abc import Callable
from hashlib import file_digest, sha256
from pathlib import Path
from threading import Lock
from urllib.error import URLError
from urllib.request import urlopen

from app.ai.embedding_profile import BGE, BGE_ARTIFACTS, BGE_REVISION
from app.ai.models import Chunk
from app.core.config import settings

class BgeEmbeddingService:
    model_name = BGE.version

    def __init__(self, fetch_artifact: Callable[[str], bytes] | None = None) -> None:
        self._lock = Lock()
        self._session = None
        self._fetch_artifact = fetch_artifact

    def _artifact(self, name: str) -> str | bytes:
        _, expected = BGE_ARTIFACTS[name]
        if self._fetch_artifact is None:
            path = Path(settings.bge_artifact_dir) / name
            with path.open("rb") as artifact:
                digest = file_digest(artifact, "sha256").hexdigest()
            contents = str(path)
        else:
            contents = self._fetch_artifact(name)
            digest = sha256(contents).hexdigest()
        if digest != expected:
            raise ValueError(f"Pinned BGE artifact checksum failed for {name}.")
        return contents

    def _load(self) -> None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        tokenizer_artifact = self._artifact("tokenizer.json")
        model_artifact = self._artifact("bge-small.onnx")
        tokenizer = (Tokenizer.from_file(tokenizer_artifact) if isinstance(tokenizer_artifact, str)
                     else Tokenizer.from_str(tokenizer_artifact.decode("utf-8")))
        tokenizer.enable_truncation(max_length=512)
        tokenizer.enable_padding(pad_id=tokenizer.token_to_id("[PAD]"))
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.enable_cpu_mem_arena = False
        options.enable_mem_pattern = False
        self._tokenizer = tokenizer
        self._session = ort.InferenceSession(model_artifact, sess_options=options,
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


def fetch_pinned_artifact(name: str) -> bytes:
    sizes = {"bge-small.onnx": 133_093_490, "tokenizer.json": 711_396}
    source, _ = BGE_ARTIFACTS[name]
    expected = sizes[name]
    url = f"https://huggingface.co/BAAI/bge-small-en-v1.5/resolve/{BGE_REVISION}/{source}"
    try:
        with urlopen(url, timeout=30) as response:
            artifact = response.read(expected + 1)
    except URLError:
        raise ConnectionError("Pinned BGE artifact host unavailable") from None
    if len(artifact) != expected:
        raise ValueError("Pinned BGE artifact size does not match")
    return artifact


bge_embeddings = BgeEmbeddingService()
