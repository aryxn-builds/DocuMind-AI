# Performance baseline

## Functional and static checks

| Check | Result | Scope |
| --- | --- | --- |
| Python pytest | **91 passed, 4 failed**, 5 warnings, 8.05 s | Entire collected suite, isolated working directory, dummy Supabase and Groq variables, blank Gemini/Langfuse keys, and an outbound socket guard permitting only Python's internal Windows event-loop socket pair. Three embedding tests exercise the live client and require Gemini. The citation test reaches a document repository call outside its mocks and fails with outbound connections blocked. [Embedding tests](../apps/api/tests/ai/test_embedding_service.py#L28) · [Citation test](../apps/api/tests/services/test_rag_security.py#L106) |
| Python `ruff check app tests --no-cache --statistics` | **238 findings** | 108 long lines and 81 whitespace-on-blank-line findings, plus other rules. No fixes applied. |
| Frontend `npm.cmd run lint` | **6 errors, 1 warning** | Effect state updates, explicit `any` annotations, a JSX escape and unused import. |
| Frontend `node node_modules/typescript/bin/tsc --noEmit --incremental false` | **Passed** | Existing dependency install. |
| Frontend `npm.cmd run build` | **Passed** | Dummy public Supabase and API settings, telemetry disabled. Next.js reported the deprecated `middleware` convention. This build does not establish browser auth or E2E behavior. |
| SQL RLS, Docker, live E2E and cloud model checks | **Unverified** | Docker, Supabase CLI and `psql` were unavailable in the session, and the WSL launcher reported no installed subsystem. The checked-in cloud-oriented scripts can write DB/object/vector state or spend provider quota. Phase 0 used no hosted credentials for baseline execution. |

An inherited `DEBUG=release` caused Pydantic to reject startup on the first test attempt. The final run set `DEBUG=false` and isolated `.env` resolution. Use a clean Python 3.12 job and replace unintended network calls with explicit mocks or a selected integration profile before requiring a green CI gate.

## PDF parsing and chunking

Used the 20 checked-in synthetic PDFs in filename order, 206,109 bytes, 209 pages, and 218 chunks per pass. Loaded fixture bytes before timing. Ran one unmeasured warm-up pass followed by five passes, yielding 100 observed documents. Timed the existing adapter construction/parse and chunker with `perf_counter_ns` and NumPy linear percentiles. Corpus digest is SHA-256 over the concatenation of binary SHA-256 digests of each PDF in sorted filename order. It was `0882260290c8f9e9bf24d3a037e0f6ebaa612e8786976e0bf72da7cdb3450712`.

| Stage | p50 | p95 |
| --- | ---: | ---: |
| PDF adapter construction and parsing | 5.630 ms | 18.877 ms |
| Chunking | 0.068 ms | 0.183 ms |
| Combined parse and chunk | 5.688 ms | 19.043 ms |

To repeat, run from a clean shell with dummy config. Use `sorted(Path("benchmarks/dataset").glob("doc*.pdf"))` from `apps/api`. Read each file once and call `PdfAdapter(dummy_doc, dummy_user, file.name, "application/pdf", file.name).parse(payload)` then `Chunker().chunk(doc)` inside the timed loop. Time each section independently and compute percentiles across the five measured passes using `numpy.percentile(samples, [50, 95])`. The run used `str(UUID(int=1))` and `str(UUID(int=2))` as document/user IDs and reused the chunker. The numbers cover in-memory parse and chunk work and exclude I/O, OCR, AI, Qdrant, PostgreSQL, and queueing. [Corpus generator](../apps/api/benchmarks/generate_dataset.py) · [PDF adapter](../apps/api/app/ai/adapters/pdf_adapter.py#L25) · [Chunker](../apps/api/app/ai/chunker.py#L7)

## In-process liveness

For each lane count, warmed `GET /health` with one request per lane, then ran 200 requests in total using sequential requests per lane and `asyncio.gather` across lanes. `httpx.ASGITransport(app=app)` called FastAPI directly without lifespan or sockets. Measured elapsed wall time with `perf_counter_ns`. Verified HTTP 200 and JSON `status=ok` for every measured request. The workload is a small routing check and provides no socket, database, model, or concurrent ingest capacity claim. [Health route](../apps/api/app/main.py)

| Concurrent lanes | Requests | Errors | p50 | p95 | Requests/s |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 200 | 0 | 0.274 ms | 0.395 ms | 3,322.5 |
| 5 | 200 | 0 | 0.279 ms | 0.447 ms | 3,302.6 |
| 10 | 200 | 0 | 0.292 ms | 0.534 ms | 3,058.3 |
| 20 | 200 | 0 | 0.277 ms | 0.437 ms | 3,225.7 |

## Historical comparison and next measurements

The archived report lists 10.1 ms median PDF parsing, 0.1 ms median chunking, and roughly 1.04 s median retrieval for a prior run. The new test reproduced 209 pages and 218 chunks on the checked-in corpus. The measured run used a different interpreter/dependency environment and repeated parse/chunk in memory. Phase 0 had no upgraded implementation and establishes no speedup. Hosted retrieval, embeddings, Qdrant upserts, queue time, first SSE content, memory under sustained load and quality remain open baselines. Keep historical raw artifacts and use paired comparisons after correcting scoring and timing. [Archived report](BENCHMARK_REPORT.md) · [Evaluation](EVALUATION.md) · [Scalability](SCALABILITY.md)

## Phase 1 verification and measurements

The backend suite passed **106 tests**, with **3 warnings**, under an outbound network guard and dummy provider values. The suite includes a real Python child exiting unexpectedly, a simulated interrupted lease, authorization, stage sequencing, replacement of a stored object during download, and in-memory Qdrant visibility. Next.js TypeScript, the production build, and lint on the changed dashboard passed. Full frontend lint still reports its Phase 0 six errors and one warning in other files. Native PostgreSQL 19.0 from Embedded Postgres applied every migration to a disposable database with synthetic Auth and Storage schema stubs. The SQL assertions and four simultaneous enqueue and claim calls passed under the tested permission model. The native test confirms transactional behavior and does not exercise hosted PostgREST or the Storage HTTP SDK. [Integration assertions](../supabase/tests/test_durable_ingestion.sql) · [SQL benchmark](../apps/api/benchmarks/benchmark_ingestion_queue.cjs)

### Native PostgreSQL queue benchmark

Compared the original two-statement database registration, `UPDATE documents` plus `INSERT processing_jobs`, with the atomic RPC on the same local engine. Each row uses 20 synthetic items. Registration calls are serial, while claim, stage changes and acknowledgement run over the indicated consumer connections after registration. The queue and completion durations include the prefilled backlog. Latency percentiles use nearest-rank. No PDF bytes, file handling, model calls, HTTP API requests, or Qdrant operations are timed here.

| Registration path | DB call p50 | DB call p95 |
| --- | ---: | ---: |
| Before, update and insert (2 round trips) | 2.271 ms | 3.072 ms |
| After, transactional enqueue (1 round trip, one-lane run) | 1.241 ms | 2.003 ms |

| SQL consumers | Completed | Queue wait p50 | Register to SQL acknowledgement p95 | DB-only jobs/min | Failed |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 20 | 111.482 ms | 205.643 ms | 5,627 | 0 |
| 2 | 20 | 79.355 ms | 104.837 ms | 11,019 | 0 |
| 4 | 20 | 32.586 ms | 59.241 ms | 19,900 | 0 |

To repeat on Windows, install `embedded-postgres@19.0.0-beta.20` and its `pg` client in a separate temporary npm prefix. Set `DOCUMIND_PG_TEST_DIR` to that prefix and run `node apps/api/benchmarks/benchmark_ingestion_queue.cjs` from the repo root. The script starts a fresh loopback-only instance using a temporary directory, applies migrations and verifies queue behavior before measuring. It stops the server after the run. [Embedded Postgres](https://github.com/leinelissen/embedded-postgres)

### Mocked-embedding pipeline microbenchmark

The same 20 PDF fixtures generated 209 pages and 218 chunks in each run. Separate Python processes ran real parsing, chunking and in-memory Qdrant upserts. The embedding stage allocated fixed test vectors. Each process owned its own test collection. Time includes process startup and teardown for wall throughput. Per-document timers exclude input reads and process startup. RSS is the largest per-child sample at 10 ms intervals. CPU seconds sum user and system time in the active child measurement window. Duplicate points and document failures were zero in each completed run. [Pipeline benchmark](../apps/api/benchmarks/benchmark_ingestion_pipeline.py)

| Child processes | Wall seconds | Docs/min | Pages/s | Parse p50 | Stub embed p50 | Index p50 | Stage total p95 | Largest child RSS | Active child CPU seconds |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 2.124 | 564.89 | 98.39 | 7.102 ms | 0.021 ms | 3.807 ms | 49.282 ms | 121.93 MiB | 0.484 |
| 2 | 1.826 | 657.26 | 114.47 | 7.195 ms | 0.021 ms | 4.036 ms | 109.978 ms | 121.47 MiB | 0.500 |
| 4 | 2.100 | 571.33 | 99.51 | 13.035 ms | 0.023 ms | 4.345 ms | 136.116 ms | 120.54 MiB | 0.859 |

Run the Python benchmark from `apps/api` with the API environment on `PYTHONPATH`, the existing `psutil` dev tool, and dummy AI/Supabase settings. The checked-in script rerun recorded 545.72, 539.54, and 536.90 docs/min for 1, 2, and 4 child processes, respectively. All three runs had zero unexpected points. Four processes used more active CPU than two in both runs. The small corpus and variation between runs do not establish a best replica count. A separate replay of the original parse/chunk benchmark, while verification jobs were running, measured 14.725 ms p50 and 49.388 ms p95 combined. Phase 0 measured 5.688 ms and 19.043 ms. Different concurrent host activity and a single replay prevent attributing the change to the new code.

Docker was unavailable in this session. The real Compose flow, live Qdrant and Supabase HTTP integration, real embedding latency, and simultaneous API latency during ingestion remain unmeasured. One targeted PostgreSQL test reclaimed a forced expired lease and rejected the old attempt, and one Python test detected a crashed child. Those targeted checks do not establish an end-to-end recovery rate. No cloud capacity estimate is inferred from either benchmark.

## Phase 2 bottleneck and verification report

The independent Phase 2.5 replay retained this historical warm run and corrected the cold benchmark setup. The original cache-enabled chat path could reuse a cold key exercised by search. Use the [current results and methods](PERFORMANCE_VALIDATION_REPORT.md) for cold-cache comparisons.

Final offline regression suite **117 passed, 3 warnings**. Next.js production build and TypeScript passed. Full frontend lint reproduced six existing errors and one warning. The Valkey Compose profile passed static YAML checks. Docker and a Valkey server were unavailable for live validation.

On 2 December 2026 the Phase 1 regression baseline passed 106 tests. The fresh [request-path benchmark](../apps/api/benchmarks/benchmark_request_path.py) used the real ASGI search and SSE routes on the same Windows hardware, Python virtual environment and synthetic query corpus across runs. Upstreams used 4 ms for document scope, 18 ms for embedding, 6 ms for vector search and 12 ms of async delay until the first modeled token. Each warm run sent four batches of simultaneous requests with identical queries and one preceding warm-up. The migration and remote throttles were bypassed in this benchmark. Post-change runs configured 32 local I/O, stream and embedding slots to admit the workloads. First-token latency measures the first ASGI content frame, which excludes real network and browser rendering time.

| Path at 25 clients | Measure | Baseline p50 / p95 / p99 | After, cache disabled | After, cache warm |
| --- | --- | --- | --- | --- |
| Search | Request latency, ms | 59.125 / 66.549 / 69.820 | 93.041 / 115.601 / 117.962 | 39.175 / 52.906 / 55.362 |
| Chat | End-to-end, ms | 798.006 / 843.172 / 850.705 | 283.775 / 603.608 / 616.438 | 149.629 / 172.096 / 177.376 |
| Chat | Request TTFT, ms | 773.204 / 827.182 / 839.297 | 218.649 / 557.611 / 575.528 | 124.195 / 148.693 / 152.731 |
| Chat | Mock generation-only TTFT, ms | 334.507 / 678.807 / 726.483 | 18.836 / 24.022 / 29.048 | 17.170 / 22.127 / 22.195 |
| Chat | Synthetic embedding calls | 100 | 100 | 0 |

| Warm chat clients | Baseline request TTFT p95 | After, cache disabled | After, cache warm |
| ---: | ---: | ---: | ---: |
| 1 | 46.705 ms | 68.524 ms | 38.866 ms |
| 5 | 177.188 ms | 97.109 ms | 66.783 ms |
| 10 | 465.370 ms | 134.862 ms | 77.730 ms |
| 25 | 827.182 ms | 557.611 ms | 148.693 ms |

The repeated fixture lowered chat p95 TTFT by 82.0% with zero HTTP/SSE failures in sampled runs. The cold unique-key chat request at the 25-client setting took 112.481 ms at baseline and 53.810 ms with caching configured. This is a single request with no warm cache entry for that key. Search p95 with caching disabled regressed 73.7% at 25 clients in this run. Thread scheduling and host load contribute noise. At 25 clients the baseline saw 139.58 MiB endpoint RSS and 0.250 CPU seconds for the chat block, compared with 140.10 MiB and 0.656 seconds warmed. Those are process RSS snapshots and aggregate CPU time. The generation-only TTFT includes event-loop scheduling around the fixed delay, explaining why it grew with concurrency in the baseline. At 25 clients the baseline median modeled scope, query embedding and Qdrant stages were 4.295, 18.387 and 6.347 ms. The warmed run still performed 100 scope and 100 vector calls.

| Bottleneck and source | Cause | Change and verification |
| --- | --- | --- |
| [RAG stream](../apps/api/app/services/rag_service.py) | Synchronous retrieval and persistence blocked progress on the event loop. | Use bounded thread offload with finite client timeouts. Verify mocked route TTFT and cancellation-safe generator close. Extra handoffs raise CPU and can hurt light or uncached requests. |
| [Retrieval](../apps/api/app/services/retrieval_service.py) | Every identical authorized search embedded again. | Cache query vectors only. Scope and generation checks still run for every search. Compare warm and disabled runs and check same-key coalescing. |
| [Message repository](../apps/api/app/repositories/message_repository.py) | Chat fetched complete history before slicing the last ten messages. | Use the existing conversation/time index to retrieve the ten newest rows and only their role and content. Full history endpoint still returns complete rows. Verify with the native PostgreSQL harness. |
| [Client lifecycle](../apps/api/app/core/backend_io.py) | Most repository calls built a fresh Supabase client. | One shared bounded HTTP transport per API or worker process avoids repetitive TCP/TLS setup. Provider clients reuse their event loop, and app lifespan closes managed API transports. |
| [Browser chat](../apps/web/components/ChatPanel.tsx) | Each frame caused a separate React state update within a single read. | Batch decoded text and citations per network read and close the reader on a terminal error. Type and build checks cover the code. Browser render counts remain unmeasured. |

To reproduce the fixture, use dummy public/local settings and the API environment on `PYTHONPATH`. Run `python apps/api/benchmarks/benchmark_request_path.py`. For optimized runs use `QUOTA_ENABLED=false`, set `CHAT_STREAM_SLOTS`, `REQUEST_IO_SLOTS` and `EMBEDDING_SLOTS` to 32, and compare `QUERY_CACHE_ENTRIES=0` with 128. Fix host load where possible. Hosted connection counts, provider token usage, live Valkey latency, full ingestion throughput before versus after, and browser traffic remain open measurements. Use the controlled benchmarks for local design comparisons only.

The disposable native PostgreSQL history fixture contained 500 messages. The original full query returned 500 rows and 217,501 bytes of serialized JSON in the harness. The limited context query returned ten rows and 2,291 bytes, a 98.9% reduction for that fixture. One `EXPLAIN ANALYZE` returned 1.44 ms for the full history with a top-level Sort and 0.79 ms for the context query with a top-level Limit. Those timings are single local plans, and no new history index was added. The same run passed Phase 1 SQL assertions and four simultaneous quota reservations for one unit admitted exactly one caller. [Harness](../apps/api/benchmarks/benchmark_ingestion_queue.cjs) · [Admission tests](../supabase/tests/test_resource_admission.sql)

### Phase 2 file inventory and completion checklist

| Area | Files changed or added in Phase 2 |
| --- | --- |
| Application primitives | `apps/api/app/core/backend_io.py`, `config.py`, `request_timing.py`; `apps/api/app/main.py`, `ingestion_worker.py` |
| Retrieval and providers | `apps/api/app/services/query_cache.py`, `quota_service.py`, `rag_service.py`, `retrieval_service.py`, `document_service.py`, `storage_service.py`; `apps/api/app/ai/embedding_service.py`, `gateway.py`, `qdrant_service.py`, `vision_service.py` |
| Routes and repositories | `apps/api/app/api/v1/endpoints/chat.py`, `documents.py`; `apps/api/app/repositories/chunk_repository.py`, `citation_repository.py`, `conversation_repository.py`, `document_repository.py`, `job_repository.py`, `message_repository.py` |
| Deployment and database | `docker-compose.yml`, `apps/api/Dockerfile`, `apps/api/.dockerignore`, `apps/api/requirements-cache.txt`, `supabase/migrations/20261201183047_resource_admission.sql`, `supabase/tests/test_resource_admission.sql` |
| Frontend and measurement | `apps/web/components/ChatPanel.tsx`, `apps/api/benchmarks/benchmark_request_path.py`, `benchmark_ingestion_queue.cjs` |
| Tests | `apps/api/tests/ai/test_gateway.py`; `apps/api/tests/services/test_backend_io.py`, `test_ingestion_vector_visibility.py`, `test_query_cache.py`, `test_quota_service.py`, `test_rag_security.py` |
| Documentation | `docs/ARCHITECTURE.md`, `AI_ARCHITECTURE.md`, `API_SPEC.md`, `DATABASE_SCHEMA.md`, `DECISION_LOG.md`, `DEPLOYMENT.md`, `FREE_TIER_LIMITS.md`, `LEARNING_LOG.md`, `PERFORMANCE.md`, `SCALABILITY.md`, `SECURITY.md`, `UPGRADE_ROADMAP.md` |

- [x] Phase 1 regressions, fresh baseline, cache-disabled and warmed comparisons, and a native PostgreSQL query comparison.
- [x] Local cache security, TTL, same-key coalescing, corrupt-value and failure handling checked. Live scope still governs retrieval on a warm key.
- [x] Bounded I/O, connection reuse and cleanup, quota and stream leases, model-preserving embedding reuse, and terminal streaming errors.
- [x] Reduced context-history query, reduced Qdrant payload, and frontend stream batching.
- [x] Deployment and rollback guide, engineering notes, and ₹0 additional infrastructure.
- [ ] Full Docker integration and live Valkey comparison, hosted Supabase and Qdrant timings, real provider token consumption, and browser network/render counts.
- [ ] Account-level entitlement verification and explicit authorization for any production migration or deployment.
