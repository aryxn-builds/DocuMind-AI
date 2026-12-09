"""Run from apps/api with python -m benchmarks.run_all. Synthetic inputs only."""

import hashlib
import json
import math
import platform
import subprocess
import sys
import time
from importlib.metadata import version
from pathlib import Path
from statistics import mean
from uuid import NAMESPACE_URL, uuid5

if __name__ == "__main__" and not __package__:
    # Preserve direct invocation of the original benchmark entry point.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
import psutil
import pymupdf
from qdrant_client import QdrantClient, models

from app.ai.adapters.factory import get_adapter
from app.ai.bge_embedding import BgeEmbeddingService
from app.ai.chunker import Chunker
from app.ai.embedding_profile import BGE
from app.ai.qdrant_service import QdrantService

BASE = Path(__file__).resolve().parent
KS = (1, 3, 5, 10)


def timed(call, *args, **kwargs):
    start = time.perf_counter()
    result = call(*args, **kwargs)
    return result, round((time.perf_counter() - start) * 1000, 3)


def normalized(text):
    return " ".join(text.casefold().split())


def distribution(values):
    result = {
        "n": len(values),
        "mean": mean(values),
        "median": np.median(values),
        "min": min(values),
        "max": max(values),
    }
    for p in (95, 99):
        if len(values) >= 100 / (100 - p):
            result[f"p{p}"] = np.percentile(values, p)
    return {key: round(float(value), 4) if key != "n" else value for key, value in result.items()}


def scores(ranked_pages, relevant):
    scores = {}
    for k in KS:
        flags = [page in relevant for page in ranked_pages[:k]]
        hits = sum(flags)
        scores[f"recall@{k}"] = hits / len(relevant)
        scores[f"precision@{k}"] = hits / k
        scores[f"hit@{k}"] = int(hits > 0)
    scores["rr@10"] = next((1 / r for r, p in enumerate(ranked_pages[:10], 1) if p in relevant), 0)
    gain = sum(1 / math.log2(r + 1) for r, p in enumerate(ranked_pages[:10], 1) if p in relevant)
    scores["ndcg@10"] = gain / sum(1 / math.log2(i + 2) for i in range(min(10, len(relevant))))
    return scores


def main():
    fixture = json.loads((BASE / "ground_truth_50.json").read_text(encoding="utf-8-sig"))
    held = json.loads((BASE / "held_out.json").read_text(encoding="utf-8-sig"))
    owner = str(uuid5(NAMESPACE_URL, "documind-evaluation"))
    generation = str(uuid5(NAMESPACE_URL, "documind-evaluation-generation"))
    client = QdrantClient(":memory:")
    client.create_collection(
        BGE.collection,
        vectors_config=models.VectorParams(size=BGE.dimension, distance=models.Distance.COSINE),
    )
    store = QdrantService(BGE, client=client)
    encoder = BgeEmbeddingService()
    documents, queries, page_text, passages = [], [], {}, {}
    start_cpu = time.process_time()
    for doc in fixture["documents"]:
        key = doc["id"]
        data = (BASE / "dataset" / doc["filename"]).read_bytes()
        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            page_text[key] = [normalized(page.get_text()) for page in pdf]
        doc_id = str(uuid5(NAMESPACE_URL, key))
        adapter = get_adapter(doc_id, owner, doc["filename"], "application/pdf", key)
        parsed, parse_ms = timed(adapter.parse, data)
        chunks, chunk_ms = timed(Chunker().chunk, parsed)
        vectors, embed_ms = timed(encoder.embed, chunks)
        _, index_ms = timed(store.upsert, vectors, owner, generation=generation)
        store.verify_bge_generation(doc_id, owner, generation, [chunk.chunk_id for chunk in chunks])
        passages.update({c.chunk_id: c.content[:1200] for c in chunks})
        documents.append(
            {
                "id": key,
                "sha256": hashlib.sha256(data).hexdigest(),
                "pages": len(page_text[key]),
                "chunks": len(chunks),
                "parse_ms": parse_ms,
                "chunk_ms": chunk_ms,
                "embed_ms": embed_ms,
                "index_ms": index_ms,
            }
        )
    for i, q in enumerate(fixture["queries"] + held):
        key = q["doc_id"] or "doc01"
        doc_id = str(uuid5(NAMESPACE_URL, key))
        terms = [normalized(s) for s in q["key_snippets"]]
        relevant = q.get(
            "pages",
            [
                p
                for p, text in enumerate(page_text[key], 1)
                if q["doc_id"] and all(term in text for term in terms)
            ],
        )
        if q["doc_id"] and not relevant:
            raise ValueError(f"Review reference pages for {q['id']}")
        query_filter = models.Filter(
            must=[
                models.FieldCondition(key=k, match=models.MatchValue(value=v))
                for k, v in {
                    "user_id": owner,
                    "document_id": doc_id,
                    "ingestion_generation": generation,
                }.items()
            ]
        )
        vector, embed_ms = timed(encoder.embed_query, q["query"])
        response, search_ms = timed(
            client.query_points,
            BGE.collection,
            query=vector,
            query_filter=query_filter,
            limit=30,
            score_threshold=0.3,
            with_payload=True,
        )
        hits = []
        for point in response.points:
            payload = point.payload
            passage = normalized(passages[payload["chunk_id"]])
            hits.append(
                {
                    "page": payload["page_number"],
                    "chunk_index": payload["chunk_index"],
                    "cosine": point.score,
                    "matched_terms": [t for t in terms if t in passage],
                }
            )
        pages = list(dict.fromkeys(h["page"] for h in hits))
        metrics = scores(pages, relevant) if relevant else None
        if metrics:
            covered = {term for h in hits[:10] for term in h["matched_terms"]}
            metrics["term_coverage@10_chunks"] = len(covered) / len(set(terms))
        queries.append(
            {
                "id": q["id"],
                "query": q["query"],
                "expected": q["ground_truth_answer"],
                "scope": key,
                "split": "existing" if i < len(fixture["queries"]) else "held-out",
                "category": q["category"],
                "difficulty": q["difficulty"],
                "reference_pages": relevant,
                "expected_terms": terms,
                "hits": hits,
                "scores": metrics,
                "embed_ms": embed_ms,
                "search_ms": search_ms,
                "answer": None,
                "citations": None,
                "generation_status": "unmeasured",
                "failure_category": (
                    "no_reference_page"
                    if not relevant
                    else "page_miss_at_1"
                    if not metrics["hit@1"]
                    else None
                ),
            }
        )
    aggregates = {}
    for field in ("all", "category", "difficulty", "split"):
        groups = {"all"} if field == "all" else sorted({q[field] for q in queries})
        for group in groups:
            rows = [
                q["scores"]
                for q in queries
                if q["scores"] and (field == "all" or q[field] == group)
            ]
            if rows:
                aggregates[f"{field}/{group}"] = dict(
                    n=len(rows), **{k: mean(row[k] for row in rows) for k in rows[0]}
                )
    report = {
        "source": subprocess.check_output(
            ["git", "rev-parse", "HEAD:apps/api/app"], text=True
        ).strip(),
        "baseline": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "backend": "6216c25cbc3d8ace6dbd9ba0486efaf24a8abb17",
        "os": platform.platform(),
        "python": platform.python_version(),
        "encoder": BGE.version,
        "vector_store": "Qdrant in-memory",
        "qualified_generation": "Groq qwen/qwen3.8-27b",
        "generation_calls": 0,
        "versions": {
            p: version(p)
            for p in ("onnxruntime", "tokenizers", "qdrant-client", "pymupdf", "numpy")
        },
        "process_cpu_s": time.process_time() - start_cpu,
        "rss_end_bytes": psutil.Process().memory_info().rss,
        "documents": documents,
        "queries": queries,
        "aggregates": aggregates,
        "timing_ms": {},
    }
    for label, rows, keys in (
        ("document", documents, ("parse_ms", "chunk_ms", "embed_ms", "index_ms")),
        ("query", queries, ("embed_ms", "search_ms")),
    ):
        for key in keys:
            report["timing_ms"][f"{label}_{key}"] = distribution([row[key] for row in rows])
    output = BASE / "results" / "final_local.json"
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Indexed {len(documents)} documents and evaluated {len(queries)} queries.")


if __name__ == "__main__":
    main()
