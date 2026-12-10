"""Compare the production-shaped BGE LRU with optional Redis on synthetic PDFs.

Run on an isolated Redis/Qdrant/PostgreSQL/PostgREST stack. Only run IDs,
synthetic query indexes, aggregate sizes, and timings are written to evidence.
"""

import argparse
import json
import multiprocessing
import os
import platform
import random
import secrets
import subprocess
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import ExitStack, closing
from dataclasses import dataclass
from functools import wraps
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
from statistics import mean
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5

import httpx
import psutil
import psycopg
import pymupdf
from postgrest import SyncPostgrestClient
from qdrant_client import QdrantClient

from app.ai.adapters.factory import get_adapter
from app.ai.bge_embedding import BgeEmbeddingService
from app.ai.chunker import Chunker
from app.ai.embedding_profile import BGE, BGE_ARTIFACTS, BGE_REVISION
from app.ai.qdrant_service import QdrantService
from app.core.config import settings
from app.repositories import chunk_repository, document_repository
from app.schemas.chat import SearchRequest
from app.services.retrieval_service import RetrievalService
from benchmarks.benchmark_bge_runtime import peak_rss_bytes
from benchmarks.redis_lab_support import LabRedis
from benchmarks.run_all import BASE, distribution, normalized, scores

MODES = {"A_no_cache": 0, "B_lru": 128, "C_lru_redis": 128}
REDIS_MODE = "C_lru_redis"
CPU = psutil.Process
LOCAL_HOSTS = {"127.0.0.1", "::1"}
TRACE = threading.local()


def local(url, scheme):
    parts = urlsplit(url)
    if parts.hostname not in LOCAL_HOSTS or parts.scheme != scheme or parts.query or parts.fragment:
        raise ValueError("The benchmark requires literal loopback service addresses")
    return url


def fixture_id(label):
    return str(uuid5(NAMESPACE_URL, f"documind-redis-qualification/{label}"))


def seed(qdrant_url, evidence_url, db_url):
    docset = json.loads((BASE / "ground_truth_50.json").read_text(encoding="utf-8-sig"))
    held_out = json.loads((BASE / "held_out.json").read_text(encoding="utf-8-sig"))
    store = QdrantService(BGE, client=QdrantClient(url=qdrant_url))
    if store.client.collection_exists(BGE.collection):
        raise ValueError("Use a fresh Qdrant service for each run")
    store.provision_bge()
    encoder = BgeEmbeddingService()
    doc_rows, chunk_rows, documents, references = [], [], {}, {}
    for number, item in enumerate(docset["documents"]):
        key = item["id"]
        owner, doc, generation = map(fixture_id, (f"tenant-{number % 2}", key, f"{key}/gen-1"))
        data = (BASE / "dataset" / item["filename"]).read_bytes()
        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            pages = [normalized(page.get_text()) for page in pdf]
        parsed = get_adapter(doc, owner, item["filename"], "application/pdf", key).parse(data)
        chunks = Chunker().chunk(parsed)
        store.upsert(encoder.embed(chunks), owner, generation=generation)
        store.verify_bge_generation(doc, owner, generation, [chunk.chunk_id for chunk in chunks])
        doc_rows.append(
            (doc, owner, key, f"{owner}/{doc}/{item['filename']}", generation, generation)
        )
        chunk_rows.extend(
            (
                chunk.chunk_id,
                doc,
                owner,
                generation,
                chunk.chunk_type,
                chunk.page_number,
                chunk.content[:1200].strip(),
            )
            for chunk in chunks
        )
        references[key] = (owner, doc, pages)
        documents[key] = {
            "sha256": sha256(data).hexdigest(),
            "pages": len(pages),
            "chunks": len(chunks),
        }
    store.client.close()

    if urlsplit(db_url).path != "/documind_redis_lab":
        raise ValueError("A dedicated documind_redis_lab database is required")
    with psycopg.connect(db_url, connect_timeout=5) as conn, conn.cursor() as cursor:
        cursor.execute("""
            CREATE ROLE redis_lab_read NOLOGIN;
            CREATE TABLE documents (
                id uuid PRIMARY KEY, user_id uuid NOT NULL, title text NOT NULL,
                file_path text NOT NULL, ingestion_generation uuid NOT NULL,
                bge_generation uuid NOT NULL, status text NOT NULL DEFAULT 'ready'
            );
            CREATE TABLE document_chunks (
                id uuid PRIMARY KEY, document_id uuid NOT NULL REFERENCES documents(id),
                user_id uuid NOT NULL, ingestion_generation uuid NOT NULL,
                chunk_type text NOT NULL, page_number int, content_preview text NOT NULL,
                qdrant_point_id text
            );
            GRANT USAGE ON SCHEMA public TO redis_lab_read;
            GRANT SELECT ON documents, document_chunks TO redis_lab_read;
        """)
        cursor.executemany(
            "INSERT INTO documents (id,user_id,title,file_path,ingestion_generation,bge_generation) "
            "VALUES (%s,%s,%s,%s,%s,%s)",
            doc_rows,
        )
        cursor.executemany(
            "INSERT INTO document_chunks "
            "(id,document_id,user_id,ingestion_generation,chunk_type,page_number,content_preview) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s)",
            chunk_rows,
        )
        cursor.execute("NOTIFY pgrst, 'reload schema'")
    for _ in range(50):
        try:
            if httpx.get(f"{evidence_url}/documents?limit=1", timeout=0.5).status_code == 200:
                break
        except httpx.RequestError:
            pass
        time.sleep(0.2)
    else:
        raise RuntimeError("Synthetic PostgREST fixture did not become ready")
    questions = []
    for item in docset["queries"] + held_out:
        owner, doc, pages = references[item["doc_id"] or "doc01"]
        terms = [normalized(term) for term in item["key_snippets"]]
        relevant = item.get(
            "pages",
            [
                number
                for number, page in enumerate(pages, start=1)
                if item["doc_id"] and all(term in page for term in terms)
            ],
        )
        if item["doc_id"] and not relevant:
            raise ValueError(f"Fixture pages did not match {item['id']}")
        questions.append((owner, doc, item["query"], relevant))
    return documents, questions


def observed(fn, name):
    @wraps(fn)
    def measure(*args, **kwargs):
        trace = getattr(TRACE, "request", None)
        if trace is None:
            return fn(*args, **kwargs)
        stage = name(args) if callable(name) else name
        start = time.perf_counter_ns()
        try:
            value = fn(*args, **kwargs)
            if stage.startswith("cache_read_") and value is not None:
                trace["counts"][stage + "_value"] += 1
            if stage == "evidence":
                TRACE.candidates = args[2]
            return value
        finally:
            trace["stages_ms"].setdefault(stage, []).append(ms(start))
            trace["counts"][stage] += 1

    return measure


def ms(start):
    return round((time.perf_counter_ns() - start) / 1e6, 4)


def timing_summary(values):
    result = distribution(values)
    if len(values) < 1000:
        result.pop("p99", None)
    return result


@dataclass(frozen=True)
class Target:
    mode: str
    qdrant: str
    evidence: str
    redis: str
    secret: str
    ttl: int = 300


def service_for(target):
    settings.embedding_provider = "bge"
    settings.query_cache_entries = MODES[target.mode]
    settings.query_cache_ttl_seconds = 1 if target.ttl == 1 else 180
    settings.redis_cache_url = target.redis if target.mode == REDIS_MODE else ""
    settings.redis_cache_ttl_seconds = target.ttl
    settings.redis_cache_signing_secret = target.secret
    evidence = SyncPostgrestClient(target.evidence)
    # Use both real repository queries while isolating their transport from Supabase.
    document_repository._client = lambda: evidence
    chunk_repository._client = lambda: evidence
    store = QdrantService(BGE, client=QdrantClient(url=target.qdrant))
    store._initialize()
    retrieval = RetrievalService()
    retrieval.qdrant_service = store
    retrieval.embedding_service = BgeEmbeddingService()
    retrieval.embedding_service.embed_query("synthetic encoder and CPU warmup")
    retrieval.embedding_service.embed_query = observed(
        retrieval.embedding_service.embed_query, "embed"
    )
    store.client.query_points = observed(store.client.query_points, "qdrant")
    retrieval._query_vector = observed(retrieval._query_vector, "vector_lookup")
    retrieval._verified_results = observed(retrieval._verified_results, "evidence")
    return retrieval, evidence, store.client


def wire_observers(retrieval):
    cache = retrieval._redis
    if cache:
        cache.client.get = observed(cache.client.get, "redis_get")
        cache.client.set = observed(cache.client.set, "redis_set")
        cache._encode = observed(cache._encode, "encode")
        cache._decode = observed(cache._decode, "decode")
        cache.get = observed(cache.get, lambda args: "cache_read_" + args[0].split(":")[3])


def request(retrieval, questions, query_index, top_k=10):
    owner, doc, query, _ = questions[query_index]
    req = SearchRequest(query=query, document_id=doc, top_k=top_k)
    trace = TRACE.request = {"query_index": query_index, "stages_ms": {}, "counts": Counter()}
    TRACE.candidates = []
    start = time.perf_counter_ns()
    try:
        result = retrieval.search(owner, req)
        trace["total_ms"] = ms(start)
        # Keep evidence content and candidate IDs in process memory only.
        evidence = [(*row.model_dump().values(), row.document_title) for row in result.results]
        identity = tuple(
            sha256(repr(items).encode()).digest() for items in (TRACE.candidates, evidence)
        )
        pages = list(dict.fromkeys(row.page_number for row in result.results))
        trace["ok"] = True
        return trace, identity, pages
    except Exception as exc:
        trace["total_ms"] = ms(start)
        trace["ok"] = False
        trace["error_type"] = type(exc).__name__
        return trace, None, []
    finally:
        TRACE.request = None
        TRACE.candidates = None


def run_workload(target, questions, order, warm, concurrency=1, *, expiry=False, top_k=10):
    with ExitStack() as resources:
        setup_start = time.perf_counter_ns()
        retrieval, evidence, vector_client = service_for(target)
        setup_ms = ms(setup_start)
        resources.callback(evidence.aclose)
        resources.callback(vector_client.close)
        if retrieval._redis:
            resources.callback(retrieval._redis.client.close)
        wire_observers(retrieval)
        for i in warm:
            assert request(retrieval, questions, i, top_k)[0]["ok"]
        if expiry:
            time.sleep(1.15)
        proc = CPU()
        cpu_start = time.process_time()
        start = time.perf_counter()
        with ThreadPoolExecutor(max_workers=concurrency) as workers:
            results = list(workers.map(lambda i: request(retrieval, questions, i, top_k), order))
        cpu_seconds = time.process_time() - cpu_start
        elapsed = time.perf_counter() - start
        rows, signatures, pages = zip(*results, strict=True)
        counts = sum((row["counts"] for row in rows), Counter())
        total_ok = sum(row["ok"] for row in rows)
        stage_samples = {}
        for row in rows:
            for name, values in row["stages_ms"].items():
                stage_samples.setdefault(name, []).extend(values)
        hit_rows = [
            row["total_ms"]
            for row in rows
            if row["ok"]
            and row["counts"]["cache_read_candidates_value"]
            and not row["counts"]["qdrant"]
        ]
        miss_rows = [row["total_ms"] for row in rows if row["ok"] and row["counts"]["qdrant"]]
        l1_lookups = counts["vector_lookup"] if MODES[target.mode] else 0
        l1_hits = (
            l1_lookups - counts["embed"] - counts["cache_read_embedding_value"] if l1_lookups else 0
        )
        result = {
            "attempts": len(rows),
            "successful": total_ok,
            "error_rate": (len(rows) - total_ok) / len(rows),
            "requests_per_s": total_ok / elapsed,
            "elapsed_s": elapsed,
            "cpu_s": cpu_seconds,
            "cpu_pct_one_core": 100 * cpu_seconds / elapsed,
            "rss_end_bytes": proc.memory_info().rss,
            "process_peak_rss_bytes": peak_rss_bytes(),
            "service_setup_ms": setup_ms,
            "l1_entries_end": len(retrieval._embeddings),
            "l1_hits": l1_hits,
            "l1_lookups": l1_lookups,
            "candidate_hits": len(hit_rows),
            "candidate_lookups": counts["cache_read_candidates"],
            "embedding_l2_hits": counts["cache_read_embedding_value"],
            "embedding_l2_lookups": counts["cache_read_embedding"],
            "embedding_calls": counts["embed"],
            "qdrant_calls": counts["qdrant"],
            "redis_commands_attempted": counts["redis_get"] + counts["redis_set"],
            "stages_ms": {name: timing_summary(values) for name, values in stage_samples.items()},
            "retrieval_ms": timing_summary([row["total_ms"] for row in rows]),
            "candidate_hit_ms": timing_summary(hit_rows) if hit_rows else None,
            "candidate_miss_ms": timing_summary(miss_rows) if miss_rows else None,
            "samples": rows,
        }
        return result, signatures, pages


def server_stats(server):
    with server.client as client:
        info = client.info()
        commands = client.info("commandstats")
        return {
            "version": info["redis_version"],
            "entries": client.dbsize(),
            "memory_bytes": info["used_memory"],
            "rss_bytes": info["used_memory_rss"],
            "maxmemory_bytes": info["maxmemory"],
            "evictions": info["evicted_keys"],
            "expired": info["expired_keys"],
            "get_calls": commands.get("cmdstat_get", {}).get("calls", 0),
            "set_calls": commands.get("cmdstat_set", {}).get("calls", 0),
            "network_in_bytes": info["total_net_input_bytes"],
            "network_out_bytes": info["total_net_output_bytes"],
            "cpu_s": info["used_cpu_sys"] + info["used_cpu_user"],
        }


def report_workload(server, target, questions, order, warm, concurrency=1, **options):
    before = server_stats(server)
    result, signature, pages = run_workload(target, questions, order, warm, concurrency, **options)
    result["redis_before"] = before
    result["redis_after"] = server_stats(server)
    return result, signature, pages


def parity(expected, actual, order):
    comparisons = list(zip(order, expected, actual, strict=True))
    return {
        "compared": len(order),
        "mismatch_query_indexes": [
            index for index, left, right in comparisons if left is None or left != right
        ],
        "candidate_mismatch_query_indexes": [
            i for i, a, b in comparisons if a is None or b is None or a[0] != b[0]
        ],
        "evidence_mismatch_query_indexes": [
            i for i, a, b in comparisons if a is None or b is None or a[1] != b[1]
        ],
    }


def evaluate(args):
    cfg = (local(args.qdrant, "http"), local(args.postgrest, "http"))
    db_url = local(os.environ["DOCUMIND_LAB_PG_DSN"], "postgresql")
    documents, questions = seed(*cfg, db_url)
    with closing(QdrantClient(url=cfg[0])) as vector_client:
        qdrant_version = vector_client.info().version
    with psycopg.connect(db_url, connect_timeout=5) as conn:
        postgres_version = conn.info.server_version
    rng = random.Random(62206)
    unique = list(range(len(questions)))
    rng.shuffle(unique)
    seeds = [i for i in unique if questions[i][3]][:8]
    repeated = [seeds[i % len(seeds)] for i in range(160)]
    mixed = [rng.choice(seeds) for _ in range(104)] + unique
    rng.shuffle(mixed)
    quality_order = list(range(len(questions)))
    specifications = {
        "cold_unique": (unique, [], 1),
        "warm_repeated": (repeated, seeds, 1),
        **{f"mixed_c{c}": (mixed, seeds, c) for c in (1, 5, 10, 20)},
        "expired": (seeds, seeds, 1),
    }
    output = {
        "tested_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "environment": {
            "os": platform.platform(),
            "cpu": platform.processor() or platform.machine(),
            "logical_cpus": os.cpu_count(),
            "ram_bytes": psutil.virtual_memory().total,
            "python": platform.python_version(),
            "packages": {
                p: version(p)
                for p in (
                    "onnxruntime",
                    "tokenizers",
                    "qdrant-client",
                    "postgrest",
                    "pymupdf",
                    "numpy",
                    "redis",
                    "psutil",
                    "psycopg",
                )
            },
            "model": BGE.version,
            "model_revision": BGE_REVISION,
            "model_checksums": {name: spec[1] for name, spec in BGE_ARTIFACTS.items()},
            "scope": "RetrievalService, real local Redis/Qdrant/PostgREST/PostgreSQL, synthetic read-only repository transport",
            "qdrant": qdrant_version,
            "postgresql": postgres_version,
            "seed": 62206,
            "retrieval": {"top_k": 10, "threshold": 0.3, "candidate_limit": 30},
        },
        "corpus": {
            "documents": documents,
            "queries": len(questions),
            "answerable": sum(bool(q[3]) for q in questions),
            "tenants": 2,
            "pages": sum(doc["pages"] for doc in documents.values()),
            "chunks": sum(doc["chunks"] for doc in documents.values()),
        },
        "workloads": {},
        "quality": {},
    }
    assert output["corpus"]["pages"] == 209 and output["corpus"]["chunks"] == 228
    print("Seeded the isolated 20-PDF index and authoritative evidence store.", flush=True)
    with tempfile.TemporaryDirectory(prefix="documind-redis-benchmark-") as directory:
        with LabRedis(
            Path(directory), executable=args.redis_server, image=args.redis_image
        ) as server:

            def target(mode, ttl=300, secret=None):
                return Target(mode, *cfg, server.url, secret or secrets.token_hex(32), ttl)

            for number, (name, (order, warm, concurrency)) in enumerate(specifications.items()):
                print(f"Measuring {name}.", flush=True)
                modes = list(MODES)
                modes = modes[number % len(modes) :] + modes[: number % len(modes)]
                runs, signatures = {}, {}
                for mode in modes:
                    runs[mode], signatures[mode], _ = report_workload(
                        server,
                        target(mode, 1 if name == "expired" else 300),
                        questions,
                        order,
                        warm,
                        concurrency,
                        expiry=name == "expired",
                    )
                output["workloads"][name] = {
                    "order": order,
                    "warmup": warm,
                    "concurrency": concurrency,
                    "mode_order": modes,
                    "runs": runs,
                    "parity": {
                        mode: parity(signatures["A_no_cache"], signatures[mode], order)
                        for mode in list(MODES)[1:]
                    },
                }

            quality_signatures = {}
            print("Comparing ranked candidates and authoritative evidence.", flush=True)
            for mode in MODES:
                run, quality_signatures[mode], pages = report_workload(
                    server,
                    target(mode),
                    questions,
                    quality_order,
                    quality_order,
                    top_k=30,
                )
                per_query = [
                    scores(p, questions[i][3]) for i, p in enumerate(pages) if questions[i][3]
                ]
                output["quality"][mode] = {
                    "metrics": {key: mean(row[key] for row in per_query) for key in per_query[0]},
                    "parity": parity(
                        quality_signatures["A_no_cache"], quality_signatures[mode], quality_order
                    ),
                    "qdrant_calls": run["qdrant_calls"],
                    "candidate_hits": run["candidate_hits"],
                }

            process_order = repeated[:40]
            process_runs, process_signatures = {}, {}
            # Fresh interpreters avoid inheriting threaded ONNX and gRPC state from the parent.
            worker_context = multiprocessing.get_context("spawn")
            for mode in MODES:
                print(f"Measuring independent worker processes for {mode}.", flush=True)
                first = target(mode)
                # Prime candidate top_k=3 as well as embeddings. Use top_k=10 below to expose L2 embedding reuse.
                report_workload(server, first, questions, seeds, [], top_k=3)
                with (
                    ProcessPoolExecutor(1, mp_context=worker_context) as worker_a,
                    ProcessPoolExecutor(1, mp_context=worker_context) as worker_b,
                ):
                    a = worker_a.submit(run_workload, first, questions, process_order, [], 5)
                    b = worker_b.submit(run_workload, first, questions, process_order, [], 5)
                    parallel = [a.result(timeout=90), b.result(timeout=90)]
                with ProcessPoolExecutor(1, mp_context=worker_context) as restarted:
                    after_restart = restarted.submit(
                        run_workload, first, questions, process_order, [], 5
                    ).result(timeout=90)
                process_runs[mode] = [item[0] for item in (*parallel, after_restart)]
                process_signatures[mode] = [item[1] for item in (*parallel, after_restart)]
            output["processes"] = {
                "query_order": process_order,
                "concurrency_per_process": 5,
                "phases": ["first_process", "parallel_process", "fresh_process_after_restart"],
                "runs": process_runs,
                "parity": {
                    mode: [
                        parity(a, b, process_order)
                        for a, b in zip(
                            process_signatures["A_no_cache"], process_signatures[mode], strict=True
                        )
                    ]
                    for mode in list(MODES)[1:]
                },
            }

            outage = target(REDIS_MODE)
            print("Measuring Redis stop and recovery.", flush=True)
            _, expected, _ = report_workload(server, outage, questions, seeds, seeds)
            server.stop()
            offline = {}
            for mode in MODES:
                run, signature, _ = run_workload(
                    outage if mode == REDIS_MODE else target(mode), questions, seeds, []
                )
                offline[mode] = {"run": run, "parity": parity(expected, signature, seeds)}
            server.start()
            recovered, signature, _ = report_workload(
                server, outage, questions, repeated[:40], seeds
            )
            output["outage_recovery"] = {
                "offline": offline,
                "recovered": recovered,
                "parity": parity(
                    [expected[seeds.index(i)] for i in repeated[:40]], signature, repeated[:40]
                ),
            }
            output["redis_end"] = server_stats(server)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qdrant", default="http://127.0.0.1:6333")
    parser.add_argument("--postgrest", default="http://127.0.0.1:3000")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--redis-image")
    group.add_argument("--redis-server")
    parser.add_argument(
        "--output", type=Path, default=BASE / "results" / "redis_cache_benchmark.json"
    )
    args = parser.parse_args()
    output = evaluate(args)
    args.output.write_text(
        json.dumps(output, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8"
    )
    print(
        f"Recorded {len(output['workloads'])} workloads at {output['tested_commit']}.", flush=True
    )


if __name__ == "__main__":
    main()
