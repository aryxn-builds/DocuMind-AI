"""Synthetic PDF pipeline microbenchmark with stub embeddings and in-memory Qdrant."""

import json
import threading
import time
import uuid
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import psutil
from qdrant_client import QdrantClient, models

from app.ai.adapters.pdf_adapter import PdfAdapter
from app.ai.chunker import Chunker
from app.ai.qdrant_service import QdrantService


def batch(paths):
    pid = psutil.Process()
    cpu_start = pid.cpu_times()
    mem_samples = [pid.memory_info().rss]
    stop = threading.Event()

    def track_rss():
        while not stop.wait(0.01):
            mem_samples.append(pid.memory_info().rss)

    sampler = threading.Thread(target=track_rss, daemon=True)
    sampler.start()
    vector_store = QdrantService()
    vector_store.client = QdrantClient(":memory:")
    vector_store.client.create_collection(
        vector_store.COLLECTION_NAME,
        vectors_config=models.VectorParams(size=768, distance=models.Distance.COSINE),
    )
    vector_store._initialized = True
    owner = str(uuid.uuid4())
    rows = []
    chunker = Chunker()
    try:
        for name in paths:
            source = Path(name)
            docid, attempt = str(uuid.uuid4()), uuid.uuid4()
            payload = source.read_bytes()
            start = time.perf_counter_ns()
            doc = PdfAdapter(docid, owner, source.name, "application/pdf", source.name).parse(
                payload
            )
            parsed = time.perf_counter_ns()
            chunks = chunker.chunk(doc)
            for idx, chunk in enumerate(chunks):
                chunk.chunk_id = str(uuid.uuid5(attempt, str(idx)))
            embed_start = time.perf_counter_ns()
            vectors = [(chunk, [0.1] * 768) for chunk in chunks]
            embedded = time.perf_counter_ns()
            vector_store.upsert(vectors, owner, generation=str(attempt))
            indexed = time.perf_counter_ns()
            rows.append(
                (
                    doc.page_count,
                    len(chunks),
                    (parsed - start) / 1e6,
                    (embedded - embed_start) / 1e6,
                    (indexed - embedded) / 1e6,
                    (indexed - start) / 1e6,
                )
            )
        cpu_end = pid.cpu_times()
        point_count = vector_store.client.count(vector_store.COLLECTION_NAME, exact=True).count
        assert point_count == sum(row[1] for row in rows)
        return (
            rows,
            (cpu_end.user + cpu_end.system) - (cpu_start.user + cpu_start.system),
            max(mem_samples),
            point_count,
        )
    finally:
        stop.set()
        sampler.join()
        vector_store.client.close()


if __name__ == "__main__":
    corpus = sorted(str(path) for path in Path(__file__).with_name("dataset").glob("doc*.pdf"))
    for workers in (1, 2, 4):
        begin = time.perf_counter()
        with ProcessPoolExecutor(max_workers=workers) as executor:
            data = list(executor.map(batch, [corpus[i::workers] for i in range(workers)]))
        seconds = time.perf_counter() - begin
        rows = [row for batch_rows, *_ in data for row in batch_rows]
        pages = sum(row[0] for row in rows)
        chunks = sum(row[1] for row in rows)
        print(
            json.dumps(
                {
                    "workers": workers,
                    "documents": len(rows),
                    "pages": pages,
                    "chunks": chunks,
                    "seconds": round(seconds, 3),
                    "docs_per_min": round(len(rows) * 60 / seconds, 2),
                    "pages_per_sec": round(pages / seconds, 2),
                    "parse_p50_ms": round(float(np.percentile([r[2] for r in rows], 50)), 3),
                    "stub_embed_p50_ms": round(float(np.percentile([r[3] for r in rows], 50)), 3),
                    "qdrant_index_p50_ms": round(float(np.percentile([r[4] for r in rows], 50)), 3),
                    "stage_total_p95_ms": round(float(np.percentile([r[5] for r in rows], 95)), 3),
                    "largest_worker_rss_mib": round(max(v[2] for v in data) / 1024**2, 2),
                    "aggregate_active_child_cpu_seconds": round(sum(v[1] for v in data), 3),
                    "peak_rss_sample_period_ms": 10,
                    "unexpected_points": sum(v[3] for v in data) - chunks,
                }
            ),
            flush=True,
        )
