"""Use an explicitly supplied CI service or a Redis process owned by the test."""

import os
import secrets
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from uuid import uuid4

import pytest
from qdrant_client import QdrantClient, models

from app.ai.embedding_profile import BGE, bge_point_id
from app.ai.qdrant_service import QdrantService
from app.core.config import Settings, settings
from app.repositories import chunk_repository, document_repository
from app.schemas.chat import SearchRequest
from app.services import retrieval_service as retrieval
from app.services.redis_cache import (
    FAILURE_COOLDOWN,
    MAX_BYTES,
    POOL_SIZE,
    SOCKET_TIMEOUT,
    LocalRedisCache,
)


@pytest.fixture
def managed_redis(tmp_path):
    executable = os.getenv("DOCUMIND_TEST_REDIS_SERVER")
    image = os.getenv("DOCUMIND_TEST_REDIS_IMAGE")
    if not executable and not image:
        pytest.skip(
            "A dedicated Redis process or container is required for lifecycle and memory tests"
        )
    from benchmarks.redis_lab_support import LabRedis

    with LabRedis(tmp_path, executable=executable, image=image) as server:
        yield server


@pytest.fixture
def live_cache():
    url = os.getenv("DOCUMIND_TEST_REDIS_URL")
    if not url:
        pytest.skip("An isolated Redis service is required")
    cache = LocalRedisCache.connect(url, secrets.token_hex(32), 10)
    assert cache and cache.client.ping()
    yield cache
    cache.client.close()


def test_process_reuse_integrity_and_payload_bounds(live_cache):
    cache = live_cache
    key = cache.key("embedding", [str(uuid4()), "synthetic fixture"])
    other = cache.key("embedding", [str(uuid4()), "synthetic fixture"])
    malformed = cache.key("embedding", [str(uuid4()), "malformed"])
    assert cache.get(key) is None
    cache.put(key, [0.125])
    raw = cache.client.get(key)
    assert b"synthetic fixture" not in raw and b"synthetic fixture" not in key.encode()

    network = cache.client.connection_pool.connection_kwargs
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import os; from app.services.redis_cache import LocalRedisCache; "
            "cache = LocalRedisCache.connect(os.environ['DOCUMIND_TEST_REDIS_URL'], "
            "os.environ['LAB_PROCESS_SECRET'], 10); "
            "assert cache.get(os.environ['LAB_PROCESS_KEY']) == [0.125]",
        ],
        env={**os.environ, "LAB_PROCESS_SECRET": cache.secret.decode(), "LAB_PROCESS_KEY": key},
        check=True,
        timeout=10,
    )
    assert network["socket_timeout"] == network["socket_connect_timeout"] == SOCKET_TIMEOUT

    cache.client.set(other, raw, ex=10)
    assert cache.get(other) is None
    cache.client.set(key, raw + b" ", ex=10)
    assert cache.get(key) is None
    payload = b"{"
    signature = cache._digest(malformed.encode() + b"\x00" + payload).encode()
    cache.client.set(malformed, signature + b":" + payload, ex=10)
    assert cache.get(malformed) is None
    cache.client.set(malformed, b"x" * (MAX_BYTES + 1), ex=10)
    assert cache.get(malformed) is None
    cache.client.delete(malformed)
    cache.put(malformed, "x" * MAX_BYTES)
    assert not cache.client.exists(malformed)


def test_concurrent_roundtrips_and_pool_exhaustion(live_cache):
    cache = live_cache

    def roundtrip(index):
        key = cache.key("embedding", [str(uuid4()), index])
        cache.put(key, [index])
        return cache.get(key)

    with ThreadPoolExecutor(max_workers=10) as pool:
        assert list(pool.map(roundtrip, range(80))) == [[i] for i in range(80)]
    pool = cache.client.connection_pool
    with ExitStack() as held:
        for _ in range(POOL_SIZE):
            connection = pool.get_connection()
            held.callback(pool.release, connection)
        started = time.monotonic()
        assert cache.get("fixture") is None
        assert time.monotonic() - started < SOCKET_TIMEOUT


def test_connection_timeout_uses_bounded_budget(live_cache, monkeypatch):
    """Inject the OS connect-timeout result at the socket boundary."""
    cache = live_cache
    cache.client.connection_pool.disconnect()
    connect_calls = []

    def timed_out(sock, address):
        connect_calls.append(sock.gettimeout())
        raise TimeoutError

    monkeypatch.setattr(socket.socket, "connect", timed_out)
    assert cache.get("fixture") is None
    cache.put("fixture", [1])
    assert connect_calls == [SOCKET_TIMEOUT]


def test_read_timeout_restart_and_eviction(managed_redis):
    server = managed_redis
    reader = LocalRedisCache.connect(server.url, secrets.token_hex(32), 20)
    key = reader.key("embedding", ["synthetic"])
    reader.put(key, [2])
    assert reader.get(key) == [2]

    server.client.execute_command("CLIENT", "PAUSE", 600, "ALL")
    started = time.monotonic()
    assert reader.get(key) is None
    assert SOCKET_TIMEOUT * 0.8 <= time.monotonic() - started < 0.9

    server.stop()
    time.sleep(FAILURE_COOLDOWN + 0.05)
    assert reader.get(key) is None
    server.start()
    time.sleep(FAILURE_COOLDOWN + 0.05)
    assert reader.get(key) is None
    reader.put(key, [3])
    assert reader.get(key) == [3]

    before = server.client.info("memory")["used_memory"]
    server.client.config_set("maxmemory", before + 512 * 1024)
    for index in range(80):
        reader.put(reader.key("embedding", ["pressure", index]), [0.125] * 4000)
    assert server.client.info("stats")["evicted_keys"] > 0
    assert server.client.dbsize() < 81
    # allkeys-lru uses sampling, so a particular key is never guaranteed to survive.
    assert any(reader.get(key.decode()) == [0.125] * 4000 for key in server.client.scan_iter())
    reader.client.close()


@pytest.mark.parametrize(
    "url",
    [
        "redis://[127.0.0.1",
        "redis://127.0.0.1:70000",
        "redis://127.0.0.1/not-a-db",
        "redis://127.0.0.1/0?socket_timeout=99",
        "redis://127.0.0.1/0?host=remote.invalid",
        "redis://remote.invalid/0",
        "rediss://localhost/0",
    ],
)
def test_invalid_config_disables_cache_with_redacted_logs(url, caplog):
    secret = secrets.token_hex(32)
    assert LocalRedisCache.connect(url, secret, 300) is None
    assert url not in caplog.text and secret not in caplog.text
    assert secret not in repr(Settings(redis_cache_url=url, redis_cache_signing_secret=secret))
    assert url not in repr(Settings(redis_cache_url=url))


@pytest.fixture
def pipeline(monkeypatch, live_cache):
    """Real Redis and Qdrant scoring, with rows supplied at the PostgREST boundary."""
    monkeypatch.setattr(settings, "embedding_provider", "bge")
    monkeypatch.setattr(settings, "redis_cache_url", "")
    monkeypatch.setattr(settings, "query_cache_entries", 128)
    client = QdrantClient(":memory:")
    client.create_collection(
        BGE.collection,
        vectors_config=models.VectorParams(
            size=BGE.dimension,
            distance=models.Distance.COSINE,
        ),
    )
    service = retrieval.RetrievalService()
    service.qdrant_service = QdrantService(BGE, client=client)
    service._redis = live_cache
    service.embedding_service = Mock(
        model_name=BGE.version, **{"embed_query.return_value": [1.0] + [0.0] * 383}
    )
    documents, chunks = {}, {}

    def add_document(owner):
        doc, source, vector = [str(uuid4()) for _ in range(3)]
        documents[doc] = {
            "id": doc,
            "user_id": owner,
            "status": "ready",
            "ingestion_generation": source,
            "bge_generation": vector,
            "file_path": f"{owner}/{doc}/fixture.pdf",
            "title": "Fixture",
        }
        return doc

    def add_chunk(doc, page, score):
        parent = documents[doc]
        chunk = str(uuid4())
        chunks[chunk] = {
            "id": chunk,
            "document_id": doc,
            "user_id": parent["user_id"],
            "chunk_type": "text",
            "ingestion_generation": parent["ingestion_generation"],
            "document": parent,
            "page_number": page,
            "content_preview": f"authoritative synthetic page {page}",
        }
        point_id = bge_point_id(parent["bge_generation"], chunk)
        client.upsert(
            BGE.collection,
            [
                models.PointStruct(
                    id=point_id,
                    vector=[score, (1 - score**2) ** 0.5] + [0.0] * 382,
                    payload={
                        "chunk_id": chunk,
                        "user_id": parent["user_id"],
                        "document_id": doc,
                        "page_number": page,
                        "ingestion_generation": parent["bge_generation"],
                    },
                )
            ],
        )
        return chunk

    # Deliberately return foreign ready rows. The retrieval ownership check must
    # hold even if a privileged data adapter returns more than the requested scope.
    scope = Mock(
        side_effect=lambda *_: [doc for doc in documents.values() if doc["status"] == "ready"]
    )
    monkeypatch.setattr(document_repository, "ready_vector_generations", scope)
    sql = MagicMock()
    sql.table.return_value = sql.select.return_value = sql.eq.return_value = sql
    requested_chunks = []

    def load_rows(_column, ids):
        requested_chunks[:] = ids
        return sql

    sql.in_.side_effect = load_rows
    sql.execute.side_effect = lambda: SimpleNamespace(
        data=[chunks[key] for key in requested_chunks if key in chunks]
    )
    monkeypatch.setattr(chunk_repository, "_client", lambda: sql)
    search_points = Mock(wraps=client.query_points)
    monkeypatch.setattr(client, "query_points", search_points)
    owner, outsider = str(uuid4()), str(uuid4())
    first, second, foreign = add_document(owner), add_document(owner), add_document(outsider)
    for document in (first, second, foreign):
        add_chunk(document, 1, 1.0)
        add_chunk(document, 2, 0.8)
    yield SimpleNamespace(
        owner=owner,
        outsider=outsider,
        first=first,
        second=second,
        foreign=foreign,
        service=service,
        qdrant=search_points,
        sql=sql,
        documents=documents,
        chunks=chunks,
        add_chunk=add_chunk,
        client=client,
    )
    client.close()


def test_pipeline_cache_hit_follows_current_authoritative_evidence(pipeline, caplog):
    p = pipeline
    query = "synthetic cache probe"
    req = SearchRequest(query=query, document_id=p.first, top_k=2)
    caplog.set_level("INFO", logger=retrieval.__name__)
    writes = Mock(wraps=p.service._redis.put)
    p.service._redis.put = writes
    cold = p.service.search(p.owner, req).results
    assert len(cold) == 2 and p.qdrant.call_count == p.sql.execute.call_count == 1
    key = writes.call_args.args[0]
    assert ":candidates:" in key
    # The real cache has only derived data. An evidence edit is read on the next hit.
    p.chunks[str(cold[0].chunk_id)]["content_preview"] = "revised synthetic evidence"
    warm = p.service.search(p.owner, req).results
    assert warm[0].content == "revised synthetic evidence"
    assert [(row.chunk_id, row.relevance_score) for row in cold] == [
        (row.chunk_id, row.relevance_score) for row in warm
    ]
    assert p.qdrant.call_count == 1 and p.sql.execute.call_count == 2
    reads = Mock(wraps=p.service._redis.get)
    p.service._redis.get = reads
    assert not p.service.search(p.outsider, req).results
    reads.assert_not_called()
    assert p.service.search(p.outsider, req.model_copy(update={"document_id": p.foreign})).results
    assert p.service.search(p.owner, req.model_copy(update={"document_id": p.second})).results
    assert p.service.embedding_service.embed_query.call_count == 2
    raw = p.service._redis.client.get(key)
    for marker in (
        query,
        p.owner,
        "authoritative synthetic page",
        "revised synthetic evidence",
        "fixture.pdf",
    ):
        assert marker not in key and marker.encode() not in raw and marker not in caplog.text


def test_stale_cached_set_reruns_qdrant_and_never_falls_back_on_db_error(pipeline):
    p = pipeline
    req = SearchRequest(query="fixture retrieval", document_id=p.first, top_k=2)
    cold = p.service.search(p.owner, req).results
    stale = str(cold[0].chunk_id)
    del p.chunks[stale]
    generation = p.documents[p.first]["bge_generation"]
    p.client.delete(BGE.collection, models.PointIdsList(points=[bge_point_id(generation, stale)]))
    replacement = p.add_chunk(p.first, 3, 0.99)
    refreshed = p.service.search(p.owner, req).results
    assert [str(row.chunk_id) for row in refreshed] == [replacement, str(cold[1].chunk_id)]
    assert p.qdrant.call_count == 2 and p.sql.execute.call_count == 3
    assert p.service.search(p.owner, req).results == refreshed
    p.sql.execute.side_effect = RuntimeError("synthetic evidence dependency unavailable")
    with pytest.raises(retrieval.EvidenceUnavailable):
        p.service.search(p.owner, req)
    assert p.qdrant.call_count == 2


def test_scope_changes_deletion_and_reindex(pipeline, monkeypatch):
    p = pipeline
    req = SearchRequest(query="scope fixture", document_id=p.first, top_k=2)
    old = p.service.search(p.owner, req).results
    for changes in ({"page_numbers": [2]}, {"top_k": 1}, {"similarity_threshold": 0.9}):
        rows = p.service.search(p.owner, req.model_copy(update=changes)).results
        assert len(rows) == 1
        if "page_numbers" in changes:
            assert rows[0].page_number == 2
    monkeypatch.setattr(retrieval, "BGE", replace(BGE, version="next-embedding-profile"))
    assert p.service.search(p.owner, req).results == old
    p.client.create_collection(
        "next_collection",
        vectors_config=models.VectorParams(
            size=BGE.dimension,
            distance=models.Distance.COSINE,
        ),
    )
    p.service.qdrant_service.COLLECTION_NAME = "next_collection"
    assert not p.service.search(p.owner, req).results
    p.service.qdrant_service.COLLECTION_NAME = BGE.collection

    p.documents[p.first]["ingestion_generation"] = str(uuid4())
    p.documents[p.first]["bge_generation"] = str(uuid4())
    new = p.add_chunk(p.first, 4, 1.0)
    assert [str(row.chunk_id) for row in p.service.search(p.owner, req).results] == [new]
    assert p.qdrant.call_count == 7
    p.documents[p.first]["status"] = "deleting"
    assert not p.service.search(p.owner, req).results
    assert p.qdrant.call_count == 7


def test_redis_failure_preserves_retrieval_and_tenant_scope(pipeline, managed_redis):
    p = pipeline
    p.service._redis = LocalRedisCache.connect(managed_redis.url, secrets.token_hex(32), 20)
    req = SearchRequest(query="outage fixture", document_id=p.first, top_k=2)
    expected = p.service.search(p.owner, req).results
    managed_redis.stop()
    assert p.service.search(p.owner, req).results == expected
    assert not p.service.search(p.outsider, req).results
    assert p.qdrant.call_count == 2
