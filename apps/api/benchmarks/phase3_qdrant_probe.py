"""Compatibility probe for the disposable GitHub Actions Qdrant server."""

import json
import os
import statistics
import time
from importlib.metadata import version
from uuid import NAMESPACE_URL, uuid4, uuid5

from qdrant_client import QdrantClient, models

from app.ai.experimental_chunking import IndexProfile, chunk_document
from app.ai.experimental_ranking import BM25Index
from app.ai.models import BlockType, DocumentBlock, NormalizedDocument


def benchmark_search(client: QdrantClient, collection: str) -> dict:
    profile = IndexProfile("fixture-basis-v1", 768, "fixture-term-v1", "named-vector-v1")
    rows, queries, points = [], [], []
    for index, code in enumerate(("PZ-940", "WT-315", "KF-827", "MX-148")):
        document = NormalizedDocument(
            f"fixture-{index}", "owner", "", "application/pdf", 2, f"fixture-{index}", [
                DocumentBlock(f"evidence-{index}", BlockType.TEXT, f"The calibrated valve {code} uses a tungsten seal.", 1),
                DocumentBlock(f"decoy-{index}", BlockType.TEXT, f"Older service notes mention {code}.", 2),
            ], {},
        )
        indexed = chunk_document(document, index_profile=profile)
        assert len(indexed.parents) == 2 and len(indexed.chunks) == 2
        rows.extend(indexed.chunks)
        vector = [0.0] * 768
        vector[index] = 1.0
        sparse = models.SparseVector(indices=[index], values=[1.0])
        target = indexed.chunks[0]
        queries.append((code, target, vector, sparse))
        for chunk in indexed.chunks:
            points.append(models.PointStruct(
                id=chunk.chunk_id, vector={"dense": vector, "lexical": sparse},
                payload={"tenant": chunk.user_id, "document": chunk.document_id,
                         "version": chunk.index_generation, "page": chunk.page_number},
            ))
    client.upsert(collection, points, wait=True)
    client.upsert(collection, points, wait=True)
    assert client.count(collection, exact=True).count == len(points) + 3
    lexical = BM25Index(rows)
    samples = {method: [] for method in ("qdrant_dense", "qdrant_sparse", "qdrant_rrf", "in_process_bm25")}
    for code, target, dense, sparse in queries * 3:
        scope = models.Filter(must=[models.FieldCondition(key=key, match=models.MatchValue(value=value))
                                   for key, value in {"tenant": target.user_id, "document": target.document_id,
                                                      "version": target.index_generation, "page": 1}.items()])
        branches = [models.Prefetch(query=value, using=kind, filter=scope, limit=3)
                    for value, kind in ((dense, "dense"), (sparse, "lexical"))]
        for method, branch in zip(("qdrant_dense", "qdrant_sparse", "qdrant_rrf"), (*branches, None), strict=True):
            begin = time.perf_counter()
            options = (dict(query=branch.query, using=branch.using) if branch else
                       dict(query=models.FusionQuery(fusion=models.Fusion.RRF), prefetch=branches))
            hits = client.query_points(collection, query_filter=scope, limit=3, **options).points
            latency = (time.perf_counter() - begin) * 1000
            assert [hit.id for hit in hits] == [target.chunk_id]
            samples[method].append(latency)
        begin = time.perf_counter()
        refs = lexical.search(code, target.user_id, {target.document_id: target.index_generation}, pages=[1], limit=3)
        samples["in_process_bm25"].append((time.perf_counter() - begin) * 1000)
        assert refs == [target.chunk_id]
    return {key: {"attempts": len(values), "recall_at_3": 1, "mrr_at_3": 1, "candidate_count": 1,
                  "latency_ms_p50": statistics.median(values),
                  "latency_ms_p95": statistics.quantiles(values, n=20, method="inclusive")[18]}
            for key, values in samples.items()}


def verify(client: QdrantClient, *, verify_payload_indexes: bool = False) -> dict:
    collection = "phase3_probe_" + uuid4().hex
    client.create_collection(
        collection,
        vectors_config={"dense": models.VectorParams(size=768, distance=models.Distance.COSINE)},
        sparse_vectors_config={"lexical": models.SparseVectorParams()},
    )
    if verify_payload_indexes:
        for key, field_type in {"tenant": models.PayloadSchemaType.KEYWORD, "document": models.PayloadSchemaType.KEYWORD,
                                "version": models.PayloadSchemaType.KEYWORD, "page": models.PayloadSchemaType.INTEGER}.items():
            client.create_payload_index(collection, key, field_schema=field_type, wait=True)
            assert client.get_collection(collection).payload_schema[key].data_type == field_type
    good, foreign, stale, wrong_page, wrong_document = [str(uuid5(NAMESPACE_URL, f"documind-qdrant-probe/{role}"))
                                                       for role in ("good", "foreign", "stale", "page", "document")]
    dense = [1.0, *([0.0] * 767)]
    sparse = models.SparseVector(indices=[482], values=[1.0])
    points = [
        models.PointStruct(
            id=key, vector={"dense": dense, "lexical": sparse},
            payload={"tenant": owner, "document": document, "version": revision, "page": page},
        )
        for key, owner, document, revision, page in (
            (good, "owner", "fixture", "v2", 2), (foreign, "foreign", "fixture", "v2", 2),
            (stale, "owner", "fixture", "v1", 2), (wrong_page, "owner", "fixture", "v2", 1),
            (wrong_document, "owner", "other", "v2", 2),
        )
    ]
    for points_to_write in (points, points[:1]):
        client.upsert(collection, points_to_write, wait=True)
    assert client.count(collection, exact=True).count == 5, "Repeated write duplicated a point"
    def scope_for(revision):
        return models.Filter(must=[models.FieldCondition(key=key, match=models.MatchValue(value=value))
                                   for key, value in {"tenant": "owner", "document": "fixture",
                                                      "version": revision, "page": 2}.items()])

    def branches_for(scope):
        return [models.Prefetch(query=query, using=vector, filter=scope, limit=4)
                for query, vector in ((dense, "dense"), (sparse, "lexical"))]

    scope = scope_for("v2")
    branches = branches_for(scope)
    for branch in branches:
        result = client.query_points(collection, query=branch.query, using=branch.using, query_filter=scope)
        assert [item.id for item in result.points] == [good], "Scoped branch returned unauthorized data"
    fusion = models.FusionQuery(fusion=models.Fusion.RRF)
    result = client.query_points(collection, prefetch=branches, query=fusion, limit=5)
    assert [item.id for item in result.points] == [good], "Native fusion returned unauthorized data"
    previous = scope_for("v1")
    assert [item.id for item in client.query_points(
        collection, prefetch=branches_for(previous), query=fusion, limit=5,
    ).points] == [stale], "Previous generation was unavailable for rollback"
    client.delete(collection, points_selector=models.FilterSelector(filter=previous), wait=True)
    assert [item.id for item in client.query_points(collection, prefetch=branches, query=fusion, limit=5).points] == [good]
    client.delete(collection, points_selector=models.FilterSelector(filter=scope), wait=True)
    result = client.query_points(collection, prefetch=branches, query=fusion, limit=5)
    assert not result.points and client.count(collection, exact=True).count == 3, "Scoped delete failed"
    # The workflow owns and stops the entire disposable server.
    return {"qdrant_client": version("qdrant-client"), "scoped_branches": 2, "synthetic_search": benchmark_search(client, collection),
            "qdrant_boundary": "loopback HTTP" if verify_payload_indexes else "embedded client",
            "native_rrf": "passed", "idempotent_upsert": "passed", "scoped_delete": "passed",
            "generation_rollback_and_cleanup": "passed", "payload_indexes": "passed" if verify_payload_indexes else "unmeasured"}


if __name__ == "__main__":
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("This probe requires the disposable CI container")
    with_client = QdrantClient(url="http://127.0.0.1:6333", timeout=5)
    try:
        server_version = with_client.info().version
        if server_version != "1.16.3":
            raise SystemExit("Expected the workflow's disposable Qdrant 1.16.3 server")
        print(json.dumps({"qdrant_server": server_version, **verify(with_client, verify_payload_indexes=True)}))
    finally:
        with_client.close()
