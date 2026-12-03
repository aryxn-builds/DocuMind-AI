"""Offline, synthetic-only comparison of retrieval and chunking profiles."""

import argparse
import hashlib
import json
import math
import os
import platform
import re
import statistics
import time
from collections import Counter
from pathlib import Path
from importlib.metadata import version
from types import SimpleNamespace
from unittest.mock import patch
from uuid import NAMESPACE_URL, uuid5

import numpy as np
import psutil
from qdrant_client import QdrantClient, models

from app.ai.chunker import Chunker
from app.ai.models import BlockType, DocumentBlock, NormalizedDocument

DATASET = Path(__file__).parent / "dataset" / "phase3_v2.json"
PINNED_BGE_REVISION = "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"
PINNED_BGE_ONNX_SHA256 = "828e1496d7fabb79cfa4dcd84fa38625c0d3d21da474a00f08db0f559940cf35"
PINNED_BGE_ENCODING_FILE_SHA256 = "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66"


class BgeOnnxEncoder:
    """Run the pinned upstream model on CPU without a provider or a serving dependency."""

    def __init__(self, model_path: Path, tokenizer_path: Path):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        with model_path.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != PINNED_BGE_ONNX_SHA256:
                raise ValueError("BGE ONNX artifact digest does not match the pinned upstream model")
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(model_path), sess_options=options,
                                            providers=["CPUExecutionProvider"])
        self.tokenizer_sha256 = hashlib.sha256(tokenizer_path.read_bytes()).hexdigest()
        if self.tokenizer_sha256 != PINNED_BGE_ENCODING_FILE_SHA256:
            raise ValueError("Tokenizer bytes do not match the pinned BGE snapshot")
        self.tokenizer = Tokenizer.from_file(str(tokenizer_path))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("[PAD]"))
        self.input_tokens = 0
        self.truncated_inputs = 0

    def encode(self, texts):
        batches = []
        for start in range(0, len(texts), 8):
            inputs = self.tokenizer.encode_batch(texts[start:start + 8])
            self.input_tokens += sum(sum(entry.attention_mask) for entry in inputs)
            self.truncated_inputs += sum(bool(entry.overflowing) for entry in inputs)
            arrays = {
                "input_ids": np.asarray([entry.ids for entry in inputs], dtype=np.int64),
                "attention_mask": np.asarray([entry.attention_mask for entry in inputs], dtype=np.int64),
                "token_type_ids": np.asarray([entry.type_ids for entry in inputs], dtype=np.int64),
            }
            embedded = self.session.run(None, {arg.name: arrays[arg.name] for arg in self.session.get_inputs()})[0]
            cls = embedded[:, 0, :]
            norm = np.linalg.norm(cls, axis=1, keepdims=True)
            if np.any(norm == 0) or not np.all(np.isfinite(norm)):
                raise ValueError("BGE produced an invalid embedding")
            batches.append(cls / norm)
        return np.concatenate(batches)


class OfflineEmbeddings:
    def __init__(self, method, *, onnx_path=None, tokenizer_path=None):
        self.method = method
        self.cache = {}
        self.model = None
        if method == "bge-onnx":
            self.model = BgeOnnxEncoder(onnx_path, tokenizer_path)
        if method == "bge":
            os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
            import torch
            from sentence_transformers import SentenceTransformer

            torch.set_num_threads(2)
            self.model = SentenceTransformer(
                "BAAI/bge-small-en-v1.5", revision=PINNED_BGE_REVISION,
                local_files_only=True, device="cpu",
            )

    def encode(self, texts):
        unseen = list(dict.fromkeys(text for text in texts if text not in self.cache))
        if unseen:
            if self.model is not None:
                vectors = (
                    self.model.encode(unseen) if self.method == "bge-onnx"
                    else self.model.encode(unseen, normalize_embeddings=True, show_progress_bar=False)
                )
                # Zero padding keeps cosine scores and the existing wire shape.
                vectors = np.pad(vectors, ((0, 0), (0, 768 - vectors.shape[1])))
            else:
                vectors = []
                for text in unseen:
                    vector = np.zeros(768)
                    for term, count in Counter(re.findall(r"[\w-]+", text.casefold())).items():
                        slot = int.from_bytes(hashlib.sha256(term.encode()).digest()[:4], "big") % 768
                        vector[slot] += math.log1p(count)
                    vectors.append(vector)
            self.cache.update((text, vector.tolist()) for text, vector in zip(unseen, vectors, strict=True))
        return [self.cache[text] for text in texts]

    def __call__(self, text):
        # Include query encoding for every benchmark request, excluding any model warm-up.
        self.cache.pop(text, None)
        return self.encode([text])[0]


def documents(dataset, split):
    items = []
    names = {}
    for row in dataset["documents"]:
        if "split" in row and row["split"] != split:
            continue
        label = row["id"]
        document_id = str(uuid5(NAMESPACE_URL, f'{dataset["version"]}/{label}'))
        names[document_id] = label
        blocks = []
        for page, raw in enumerate(row["pages"], 1):
            content = raw if isinstance(raw, str) else "service " * raw["prefix_units"] + raw["text"]
            block_type = BlockType.TABLE if " | " in content else BlockType.TEXT
            blocks.append(DocumentBlock(f"{label}:{page}", block_type, content, page))
        items.append(NormalizedDocument(
            document_id, row.get("tenant", "tenant-a"), "", "application/pdf",
            len(blocks), label, blocks, {},
        ))
    return items, names


def scores(rankings, queries, names, k):
    records = []
    for ranking, query in zip(rankings, queries, strict=True):
        evidence = query["evidence"]
        hits = set()
        relevant_ranks = []
        for rank, chunk in enumerate(ranking[:k], 1):
            matching = {
                index for index, (doc, page, span) in enumerate(evidence)
                if names[chunk.document_id] == doc and chunk.page_number == page
                and span.casefold() in chunk.content.casefold()
            }
            if matching - hits:
                relevant_ranks.append(rank)
                hits.update(matching)
        records.append({"id": query["id"], "relevant_spans": len(evidence), "matched_spans": len(hits),
                        "relevant_ranks": relevant_ranks, "returned": len(ranking[:k])})
    answerable = [row for row in records if row["relevant_spans"]]
    if not answerable:
        raise ValueError("Evaluation split has no answerable cases")
    reciprocal = lambda row: 1 / row["relevant_ranks"][0] if row["relevant_ranks"] else 0
    discount = lambda rank: 1 / math.log2(rank + 1)
    return {
        "cases": len(records), "answerable": len(answerable),
        "recall_at_k": statistics.mean(row["matched_spans"] / row["relevant_spans"] for row in answerable),
        "precision_at_k": statistics.mean(len(row["relevant_ranks"]) / k for row in answerable),
        "hit_rate_at_k": statistics.mean(bool(row["relevant_ranks"]) for row in answerable),
        "mrr_at_k": statistics.mean(reciprocal(row) for row in answerable),
        "ndcg_at_k": statistics.mean(
            sum(discount(rank) for rank in row["relevant_ranks"]) /
            sum(discount(rank) for rank in range(1, min(row["relevant_spans"], k) + 1))
            for row in answerable
        ),
        "negative_cases_returning_candidates": sum(
            bool(row["returned"]) for row in records if row["relevant_spans"] == 0
        ),
        "per_case": records,
    }


def evaluate(dataset, mode, embed, split, k, repeats, child, parent, overlap, candidates, rrf_k, *,
             generator=None, context_observer=None):
    from app.schemas.chat import SearchRequest
    from app.services.retrieval_service import RetrievalService

    docs, names = documents(dataset, split)
    process = psutil.Process()
    cpu_start = process.cpu_times()
    wall_start = time.perf_counter()
    reverse = {name: document for document, name in names.items()}
    suite = [q for q in dataset["queries"] if q["split"] == split]
    if not suite or any(q.get("document") and q["document"] not in reverse
                        or any(label not in reverse for label, _, _ in q["evidence"]) for q in suite):
        raise ValueError("Evaluation labels and requested documents must belong to their selected corpus")
    start = time.perf_counter()
    parents = {}
    if mode == "baseline":
        chunks = [chunk for doc in docs for chunk in Chunker().chunk(doc)]
        for chunk in chunks:
            chunk.chunk_id = str(uuid5(NAMESPACE_URL, f"{chunk.document_id}/{chunk.chunk_index}"))
    else:
        from app.ai.experimental_chunking import chunk_document

        indexed = [chunk_document(
            doc, child_tokens=child, parent_tokens=parent, overlap=overlap,
        ) for doc in docs]
        chunks = [chunk for index in indexed for chunk in index.chunks]
        parents = {key: value for index in indexed for key, value in index.parents.items()}
    chunk_ms = 1000 * (time.perf_counter() - start)
    chunk_by_id = {chunk.chunk_id: chunk for chunk in chunks}
    generations = {chunk.document_id: getattr(chunk, "index_generation", None) for chunk in chunks}
    client = QdrantClient(":memory:")
    collection = "phase3_eval_v1"
    service = RetrievalService()
    service.qdrant_service = SimpleNamespace(client=client, _initialize=lambda: None, COLLECTION_NAME=collection)
    service.embedding_service = SimpleNamespace(model_name="offline-evaluation", embed_query=embed)
    try:
        client.create_collection(collection, vectors_config=models.VectorParams(size=768, distance=models.Distance.COSINE))
        if mode != "sparse":
            vectors = embed.encode([chunk.content for chunk in chunks])
            client.upsert(collection, [
                models.PointStruct(id=chunk.chunk_id, vector=vector, payload={
                    "chunk_id": chunk.chunk_id, "document_id": chunk.document_id, "user_id": chunk.user_id,
                    "chunk_type": chunk.chunk_type, "page_number": chunk.page_number,
                    "ingestion_generation": generations[chunk.document_id],
                    "content_preview": chunk.content[:4000],
                })
                for chunk, vector in zip(chunks, vectors, strict=True)
            ])

        def published(user, document):
            return [{"id": doc.document_id, "ingestion_generation": generations.get(doc.document_id)} for doc in docs
                    if doc.user_id == user and (document is None or doc.document_id == str(document))]

        routed = mode == "routed"
        if mode in {"sparse", "hybrid", "context", "adaptive", "routed"}:
            from app.ai.experimental_ranking import BM25Index, reciprocal_rank_fusion

            lexical = BM25Index(chunks)
            versions = {chunk.document_id: chunk.document_version for chunk in chunks}
        latencies, rankings, context_timings, answer_timings, outcomes = [], [], [], [], []
        generated = []
        with patch("app.services.retrieval_service.document_repository.ready_vector_generations", published), \
             patch("app.services.retrieval_service.query_cache.get_or_embed",
                   side_effect=lambda _user, _model, question, loader: loader(question)):
            for repeat in range(repeats):
                for query in suite:
                    detail = reverse.get(query.get("document"))
                    pages = query.get("pages")
                    is_context = mode in {"context", "adaptive"}
                    if is_context or routed:
                        from app.ai.experimental_answer import answer_from_context
                        from app.ai.experimental_context import Route, build_context, route_query

                        intent = route_query(query["question"], document_count=1 if detail else len(docs) - 1)
                        asked_pages = list(intent.pages)
                        if asked_pages and pages:
                            pages = sorted(set(asked_pages).intersection(pages))
                        else:
                            pages = asked_pages or pages
                    request = SearchRequest(
                        query=query["question"], document_id=detail, page_numbers=pages,
                        top_k=(candidates if mode in {"hybrid", "context", "adaptive"} else k),
                        similarity_threshold=0.0 if pages else 0.3,
                    )
                    started = time.perf_counter()
                    clarify = (is_context or routed) and (intent.route is Route.CLARIFY or pages == [])
                    lexical_only = mode == "sparse" or (
                        (mode == "adaptive" or routed) and intent.route is Route.IDENTIFIER
                    )
                    dense = [] if clarify or lexical_only else [
                        str(hit.chunk_id) for hit in service.search("tenant-a", request).results
                    ]
                    scope = {}
                    sparse = []
                    if (mode in {"sparse", "hybrid", "context", "adaptive"} or routed and lexical_only) and not clarify:
                        active = {row["id"]: row["ingestion_generation"]
                                  for row in published("tenant-a", request.document_id) if row["id"] in versions}
                        scope = {document_id: versions[document_id] for document_id in active}
                        sparse = lexical.search(query["question"], "tenant-a", active, pages=pages,
                                                limit=k if mode == "sparse" or routed else candidates)
                        if routed:
                            from app.ai.experimental_context import IDENTIFIER

                            identifiers = {match.group().casefold() for match in IDENTIFIER.finditer(query["question"])}
                            sparse = [chunk_id for chunk_id in sparse if identifiers.intersection(
                                match.group().casefold() for match in IDENTIFIER.finditer(chunk_by_id[chunk_id].content)
                            )]
                            if not sparse:
                                dense = [str(hit.chunk_id) for hit in service.search("tenant-a", request).results]
                    ranking = (
                        reciprocal_rank_fusion([dense, sparse], constant=rrf_k, limit=k)
                        if mode in {"hybrid", "context", "adaptive"} else dense or sparse
                    )
                    latencies.append(1000 * (time.perf_counter() - started))
                    hits = [chunk_by_id[chunk] for chunk in ranking]
                    assert all(hit.user_id == "tenant-a" and (detail is None or hit.document_id == detail)
                               and (not pages or hit.page_number in pages) for hit in hits)
                    if generator is not None and hasattr(generator, "score_context"):
                        generated.append(generator.score_context(query, hits, names, started, parents, generations, pages))
                    elif generator is not None:
                        generated.append(generator.score(query, hits, names, started))
                    if context_observer is not None:
                        context_observer(query, hits, names, parents, generations, pages)
                    if is_context:
                        started = time.perf_counter()
                        context = build_context(hits, parents, user="tenant-a", published=scope,
                                                pages=tuple(pages or ()), token_budget=1000, top_n=k, expand=True)
                        context_timings.append(1000 * (time.perf_counter() - started))
                        if mode == "adaptive":
                            started = time.perf_counter()
                            answer = answer_from_context(query["question"], intent, context)
                            answer_timings.append(1000 * (time.perf_counter() - started))
                            if repeat == 0:
                                outcomes.append(answer_score(answer, query, names, chunk_by_id, context.tokens))
                        hits = [entry.chunk for entry in context.evidence]
                    if repeat == 0:
                        rankings.append(hits)
        result = scores(rankings, suite, names, k)
        result["at_k"] = {
            cutoff: {key: value for key, value in scores(rankings, suite, names, cutoff).items()
                     if key != "per_case"}
            for cutoff in (1, 3, 5, 10) if cutoff <= k
        }
        if any("category" in query for query in suite):
            result["categories"] = {}
            for category in sorted({query["category"] for query in suite}):
                indices = [index for index, query in enumerate(suite) if query["category"] == category]
                group = [suite[index] for index in indices]
                if any(query["evidence"] for query in group):
                    result["categories"][category] = scores([rankings[index] for index in indices], group, names, min(5, k))
                else:
                    result["categories"][category] = {"cases": len(group), "candidates_returned": sum(bool(rankings[index]) for index in indices)}
        labeled = [
            (doc, page, span) for query in suite for doc, page, span in query["evidence"]
        ]
        result["indexed_evidence_coverage"] = sum(
            any(names[chunk.document_id] == doc and chunk.page_number == page
                and span.casefold() in chunk.content.casefold() for chunk in chunks)
            for doc, page, span in labeled
        ) / len(labeled)
        cpu_end = process.cpu_times()
        cpu_seconds = cpu_end.user + cpu_end.system - cpu_start.user - cpu_start.system
        memory = process.memory_info()
        peak_bytes = getattr(memory, "peak_wset", None)
        if peak_bytes is None and os.name == "posix":
            import resource
            import sys

            peak_bytes = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            if sys.platform != "darwin":
                peak_bytes *= 1024
        result.update({
            "chunks": len(chunks), "chunking_ms": chunk_ms, "samples": len(latencies),
            "retrieval_ms_p50": statistics.median(latencies),
            "retrieval_ms_p95": float(np.percentile(latencies, 95)),
            "rss_mib_after_replay": memory.rss / 1024**2,
            "process_peak_rss_mib": None if peak_bytes is None else peak_bytes / 1024**2,
            "benchmark_cpu_seconds": cpu_seconds,
            "benchmark_wall_seconds": time.perf_counter() - wall_start,
            "external_api_calls": 0, "generation": "unmeasured",
        })
        if context_timings:
            result["context_ms_p50"] = statistics.median(context_timings)
        if answer_timings:
            result["extractive_answer_ms_p50"] = statistics.median(answer_timings)
            result["extractive_proxy"] = {
                "exact_span_answer_accuracy": statistics.mean(row["correct"] for row in outcomes),
                "answerable_exact_span_accuracy": statistics.mean(row["correct"] for row in outcomes if row["answerable"]),
                "abstention_accuracy": statistics.mean(row["correct"] for row in outcomes if not row["answerable"]),
                "context_tokens_mean": statistics.mean(row["context_tokens"] for row in outcomes),
                "literal_source_validity": all(row["valid_refs"] == row["claims"] for row in outcomes),
                "claims": sum(row["claims"] for row in outcomes),
                "claims_matching_labeled_evidence": sum(row["supported"] for row in outcomes),
                "unsupported_claim_rate": (
                    sum(row["claims"] - row["supported"] for row in outcomes)
                    / max(1, sum(row["claims"] for row in outcomes))
                ),
                "per_case": outcomes,
            }
        if generator is not None:
            from benchmarks.phase3_generation import summarize

            result["generation"] = "local_ollama_structured_quotes"
            result["local_generation"] = summarize(generator, generated)
        return result
    finally:
        client.close()


def answer_score(answer, query, names, chunk_by_id, context_tokens):
    covered = set()
    supported = valid = 0
    for claim in answer.claims:
        chunk = chunk_by_id[claim.chunk_id]
        valid += claim.quote in chunk.content and claim.page == chunk.page_number
        matches = {
            index for index, (doc, page, span) in enumerate(query["evidence"])
            if names[chunk.document_id] == doc and claim.page == page and span.casefold() in claim.quote.casefold()
        }
        supported += bool(matches)
        covered.update(matches)
    answerable = bool(query["evidence"])
    return {
        "id": query["id"], "answerable": answerable, "context_tokens": context_tokens,
        "claims": len(answer.claims), "supported": supported, "valid_refs": valid,
        "correct": (
            len(covered) == len(query["evidence"]) and supported == len(answer.claims)
            if answerable else not answer.claims
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("baseline", "dense", "sparse", "hybrid", "context", "adaptive"), default="baseline")
    parser.add_argument("--embedding", choices=("bge", "bge-onnx", "hash"), default="bge")
    parser.add_argument("--split", choices=("tune", "held-out"), default="held-out")
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--onnx-path", type=Path)
    parser.add_argument("--tokenizer-path", type=Path)
    parser.add_argument("--generate", action="store_true", help="Measure the local synthetic Ollama comparison")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--child", type=int, default=256)
    parser.add_argument("--parent", type=int, default=1024)
    parser.add_argument("--overlap", type=int, default=32)
    parser.add_argument("--candidates", type=int, default=10)
    parser.add_argument("--rrf-k", type=int, default=60)
    args = parser.parse_args()
    if not (1 <= args.k <= args.candidates <= 50 and 1 <= args.repeats <= 20):
        parser.error("Expected 1 <= k <= candidates <= 50 and 1 <= repeats <= 20")
    os.environ.update(
        DEBUG="false", SUPABASE_URL="http://127.0.0.1:54321", SUPABASE_SERVICE_ROLE_KEY="fixture-only",
        QDRANT_URL="http://127.0.0.1:6333", GEMINI_API_KEY="", GROQ_API_KEY="",
        LANGFUSE_PUBLIC_KEY="", LANGFUSE_SECRET_KEY="", QUERY_CACHE_VALKEY_URL="",
    )
    data = args.dataset.read_bytes()
    if args.generate and (args.dataset.resolve() != DATASET.resolve()
                          or args.split != "held-out" or args.repeats != 1
                          or args.mode not in {"baseline", "dense", "hybrid"}):
        parser.error("Generation requires the built-in synthetic held-out corpus, one repeat and a dense profile")
    method = args.embedding if args.mode != "sparse" else "none"
    if method == "bge-onnx" and (not args.onnx_path or not args.tokenizer_path):
        parser.error("The pinned ONNX run requires --onnx-path and --tokenizer-path")
    embed = OfflineEmbeddings(method, onnx_path=args.onnx_path, tokenizer_path=args.tokenizer_path)
    generator = None
    if args.generate:
        from benchmarks.phase3_generation import LocalGenerator

        generator = LocalGenerator()
    result = evaluate(json.loads(data), args.mode, embed, args.split, args.k, args.repeats,
                      args.child, args.parent, args.overlap, args.candidates, args.rrf_k, generator=generator)
    configuration = {key: value for key, value in vars(args).items() if not isinstance(value, Path)}
    configuration["dataset"] = args.dataset.name
    configuration["embedding"] = method
    if method == "bge-onnx":
        result["model"] = {"id": "BAAI/bge-small-en-v1.5", "revision": PINNED_BGE_REVISION,
                           "onnx_sha256": PINNED_BGE_ONNX_SHA256,
                           "tokenizer_sha256": embed.model.tokenizer_sha256,
                           "runtime": version("onnxruntime"), "tokenizers": version("tokenizers"),
                           "model_input_tokens": embed.model.input_tokens,
                           "truncated_model_inputs": embed.model.truncated_inputs}
    result["environment"] = {"platform": platform.platform(), "python": platform.python_version(),
                             "logical_cpu_count": os.cpu_count(), "qdrant_client": version("qdrant-client")}
    print(json.dumps({"dataset_sha256": hashlib.sha256(data).hexdigest(), **configuration, **result}, indent=2))


if __name__ == "__main__":
    main()
