"""Exercise real ASGI routes with fixed synthetic upstream latency and no external calls."""

import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx
import numpy as np
import psutil

from app.core.security import get_current_user
from app.main import app
from app.services import rag_service, retrieval_service


async def benchmark() -> None:
    user, document, chunk, conversation = (str(uuid4()) for _ in range(4))
    metrics = {key: [] for key in ("scope", "embedding", "vector", "generation_ttft")}

    def wait(stage, seconds, result):
        start = time.perf_counter()
        time.sleep(seconds)
        metrics[stage].append((time.perf_counter() - start) * 1000)
        return result

    async def model(_):
        start = time.perf_counter()
        await asyncio.sleep(0.012)
        metrics["generation_ttft"].append((time.perf_counter() - start) * 1000)
        yield {"content": "Synthetic answer.", "model": "fixture", "provider": "fixture"}
        await asyncio.sleep(0.003)

    async def instrument(scope, receive, send):
        async def timed_send(message):
            if message.get("type") == "http.response.body" and b'"type": "chunk"' in message.get(
                "body", b""
            ):
                if "documind_ttft" not in scope:
                    scope["documind_ttft"] = time.perf_counter()
            await send(message)

        started = time.perf_counter()
        await app(scope, receive, timed_send)
        if "documind_ttft" in scope:
            ttft.append((scope["documind_ttft"] - started) * 1000)

    def distribution(values):
        return [round(float(x), 3) for x in np.percentile(values, [50, 95, 99])] if values else []

    service = retrieval_service.retrieval_service
    ttft = []
    point = SimpleNamespace(
        id=chunk,
        score=0.9,
        payload={"document_id": document, "content_preview": "Synthetic evidence"},
    )
    vector_client = SimpleNamespace(
        query_points=lambda **_: wait("vector", 0.006, SimpleNamespace(points=[point]))
    )
    process = psutil.Process()
    app.dependency_overrides[get_current_user] = lambda: user
    with (
        patch.object(service.qdrant_service, "_initialize"),
        patch.object(service.qdrant_service, "client", vector_client),
        patch.object(
            service.embedding_service,
            "embed_query",
            side_effect=lambda _: wait("embedding", 0.018, [0.1] * 768),
        ),
        patch.object(
            retrieval_service.document_repository,
            "ready_vector_generations",
            side_effect=lambda *_: wait(
                "scope", 0.004, [{"id": document, "ingestion_generation": None}]
            ),
        ),
        patch.object(
            rag_service.document_repository,
            "get_document_by_id",
            return_value={"title": "Synthetic"},
        ),
        patch.object(
            rag_service.conversation_repository,
            "get_conversation_by_id",
            return_value={"id": conversation},
        ),
        patch.object(
            rag_service.conversation_repository, "update_conversation_timestamp_and_title"
        ),
        patch.object(
            rag_service.message_repository, "list_messages_for_conversation", return_value=[]
        ),
        patch.object(
            rag_service.message_repository, "create_message", return_value={"id": str(uuid4())}
        ),
        patch.object(rag_service.chunk_repository, "get_document_summary", return_value=None),
        patch.object(rag_service.gateway, "stream_chat", side_effect=model),
    ):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=instrument), base_url="http://fixture"
        ) as client:
            async def hit(path, query):
                start = time.perf_counter()
                response = await client.post(path, json={"query": query, "document_id": document})
                return (time.perf_counter() - start) * 1000, response.is_success and (
                    "messages" not in path or "[DONE]" in response.text
                )

            for path in ("/api/v1/search", f"/api/v1/conversations/{conversation}/messages"):
                for concurrency in (1, 5, 10, 25):
                    for values in metrics.values():
                        values.clear()
                    ttft.clear()
                    start_cpu = time.process_time()

                    cold = await hit(path, f"cold {path.split('/')[-1]} fixture {concurrency}")
                    await hit(path, "fixed warm fixture")
                    for values in metrics.values():
                        values.clear()
                    ttft.clear()
                    results = []
                    warm_started = time.perf_counter()
                    for _ in range(4):
                        results.extend(
                            await asyncio.gather(
                                *(hit(path, "fixed warm fixture") for _ in range(concurrency))
                            )
                        )
                    print(
                        json.dumps(
                            {
                                "route": path.split("/")[-1],
                                "clients": concurrency,
                                "samples": len(results),
                                "cold_ms": round(cold[0], 3),
                                "cold_success": cold[1],
                                "warm_requests_per_second": round(
                                    len(results) / (time.perf_counter() - warm_started), 2
                                ),
                                "warm_ms_p50_p95_p99": distribution([r[0] for r in results]),
                                "request_ttft_ms_p50_p95_p99": distribution(ttft),
                                "upstream_calls": {k: len(v) for k, v in metrics.items()},
                                "stage_ms_p50_p95_p99": {
                                    k: distribution(v) for k, v in metrics.items()
                                },
                                "errors": sum(not r[1] for r in results),
                                "rss_mib": round(process.memory_info().rss / 1024**2, 2),
                                "cpu_seconds": round(time.process_time() - start_cpu, 4),
                            }
                        ),
                        flush=True,
                    )


if __name__ == "__main__":
    asyncio.run(benchmark())
