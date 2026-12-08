from dataclasses import dataclass
from uuid import UUID, uuid5


@dataclass(frozen=True)
class EmbeddingProfile:
    version: str
    collection: str
    dimension: int


GEMINI = EmbeddingProfile("gemini-embedding-2-768", "document_chunks", 768)
BGE = EmbeddingProfile("bge-small-en-v1.5-onnx-v1", "document_chunks_bge_small_en_v1_384", 384)
BGE_REVISION = "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"
BGE_ARTIFACTS = {
    "bge-small.onnx": ("onnx/model.onnx", "828e1496d7fabb79cfa4dcd84fa38625c0d3d21da474a00f08db0f559940cf35"),
    "tokenizer.json": ("tokenizer.json", "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66"),
}


def bge_point_id(generation: str, chunk_id: str) -> str:
    return str(uuid5(UUID(generation), chunk_id))
