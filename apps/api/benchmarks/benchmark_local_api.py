"""Bounded in-process HTTP liveness measurements and a native DOCX component smoke."""

import asyncio
import io
import json
import time
from pathlib import Path
from uuid import uuid4

import httpx
from docx import Document
from qdrant_client import QdrantClient, models

from app.ai.adapters.factory import get_adapter
from app.ai.bge_embedding import BgeEmbeddingService
from app.ai.chunker import Chunker
from app.ai.embedding_profile import BGE
from app.ai.qdrant_service import QdrantService
from app.main import app
from benchmarks.run_all import distribution, timed


async def measure_health():
    samples = []
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://fixture"
    ) as client:
        for concurrency in (1, 4):

            async def once():
                start = time.perf_counter()
                response = await client.get("/health")
                return {"status": response.status_code, "ms": (time.perf_counter() - start) * 1000}

            start = time.perf_counter()
            rows = []
            for _ in range(40 // concurrency):
                rows.extend(await asyncio.gather(*(once() for _ in range(concurrency))))
            elapsed = time.perf_counter() - start
            samples.append(
                {
                    "concurrency": concurrency,
                    "requests_per_s": len(rows) / elapsed,
                    "samples": rows,
                    "latency_ms": distribution([row["ms"] for row in rows]),
                }
            )
    return samples


def docx_smoke():
    document = Document()
    document.add_paragraph(
        "The synthetic Harbor Garden register assigns twelve seed trays to the east greenhouse."
    )
    data = io.BytesIO()
    document.save(data)
    doc_id, owner, generation = (str(uuid4()) for _ in range(3))
    adapter = get_adapter(
        doc_id,
        owner,
        "synthetic.docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "Garden",
    )
    parsed, parse_ms = timed(adapter.parse, data.getvalue())
    chunks, chunk_ms = timed(Chunker().chunk, parsed)
    encoded, embed_ms = timed(BgeEmbeddingService().embed, chunks)
    client = QdrantClient(":memory:")
    client.create_collection(
        BGE.collection,
        vectors_config=models.VectorParams(size=BGE.dimension, distance=models.Distance.COSINE),
    )
    store = QdrantService(BGE, client=client)
    _, index_ms = timed(store.upsert, encoded, owner, generation=generation)
    store.verify_bge_generation(doc_id, owner, generation, [c.chunk_id for c in chunks])
    store.delete_by_document(doc_id, owner, generation=generation)
    assert len(chunks) > 0 and client.count(BGE.collection).count == 0
    return {
        "chunks": len(chunks),
        "parse_ms": parse_ms,
        "chunk_ms": chunk_ms,
        "embed_ms": embed_ms,
        "index_ms": index_ms,
        "verified": True,
        "points_after_delete": 0,
    }


if __name__ == "__main__":
    output = {"health": asyncio.run(measure_health()), "docx": docx_smoke()}
    (Path(__file__).parent / "results" / "final_components.json").write_text(
        json.dumps(output, indent=2), encoding="utf-8"
    )
