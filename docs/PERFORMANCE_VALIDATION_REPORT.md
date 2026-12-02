# Performance validation

## Phase 2.6 · Remediation replay

The synthetic SQL comparison used 100 paired requests after five warm-up pairs on the same PostgreSQL fixture. It models the conversation list's ownership join and compares one DB call per request, without the Data API or browser latency. Before scope checking p50/p95 was **1.217/1.682 ms**. With the owner and deletion predicates it was **1.277/1.729 ms**. The paired p95 difference was **+0.047 ms** (+2.8%). Single-document creation uses one authorization read and one write. Detail/list retain one metadata round trip each. SQL post-filters in this comparison approximate the API's handling of legacy invalid links.

The existing mocked request-path benchmark completed 16 cases without errors. At 25 clients, cache-off and warm search p95 were **57.717** and **42.283 ms**. Chat p95 was **136.899** and **124.017 ms**. Full ASGI TTFT p95 was **111.918** and **99.191 ms**. These are paired mock timings, with 100 warm samples per route per mode. The warm mode bypassed 100 synthetic embedding calls per route. Cold unique-key search was **32.360/32.063 ms** and cold chat **77.983/78.543 ms**, off/on, one request each. Independent Phase 2.5 measurements differed, so the cross-session replay cannot establish a causal speedup from the authorization fix. A real backend, model and client may have different timing.

At 25 clients the mocked chat RSS snapshots were 140.50/140.20 MiB with 0.4375/0.4062 CPU seconds off/on. Those are point-in-time memory and aggregate CPU time, not measured peak memory or CPU utilization. The native DB-only ingestion queue completed 20 jobs per case at 1/2/4 lanes with zero failures, at 4,393/8,645/14,339 DB jobs/min. The current replay does not establish consumer or production throughput.

Worker crash and vector cleanup timings are recorded in the [Phase 2.6 report](PHASE_2_6_REMEDIATION_REPORT.md). The per-page correctness fix changes the number of chunks on some inputs. Comparing its updated embedding throughput to earlier chunk counts would require a fresh paired dataset run. No production capacity is inferred.

## Historical Phase 2.5 performance evidence

Evidence is from 2 December 2026 on one Windows host with 12 logical CPUs, 12,161,040,384 bytes RAM, Python 3.14.4 and native PostgreSQL 19.0. The [test report](TEST_REPORT.md#commands) records commands and isolation. Full data are in the [JSON artifact](../apps/api/benchmarks/results/phase_2_5_audit.json). Other local audit jobs overlapped measurements. Read each run as a snapshot with scheduling noise.

## 25-client ASGI samples

Each mode used 100 warm samples per route, over four batches, plus one cold query at each setting. Real ASGI routes were used with 32 local admission slots and quota disabled for the fixture. The scope read took a mocked 4 ms, embeddings 18 ms, vector lookup 6 ms and first generation content 12 ms plus scheduling. All values below are milliseconds unless marked as a count.

| Metric | Phase 0 | Phase 1 | Phase 2 reported baseline / off / warm | Phase 2.5 off / warm | Paired current change |
|---|---|---|---|---|---|
| Search p50/p95/p99 | — | — | 59.125/66.549/69.820 · 93.041/115.601/117.962 · 39.175/52.906/55.362 | 73.386/107.075/111.309 · 42.718/56.559/63.486 | p95 47.2% lower |
| Chat end-to-end p50/p95/p99 | — | — | 798.006/843.172/850.705 · 283.775/603.608/616.438 · 149.629/172.096/177.376 | 184.862/203.214/212.729 · 138.505/176.533/179.013 | p95 13.1% lower |
| Full ASGI TTFT p50/p95/p99 | — | — | 773.204/827.182/839.297 · 218.649/557.611/575.528 · 124.195/148.693/152.731 | 154.321/173.667/175.747 · 111.591/150.408/153.773 | p95 13.4% lower |
| Generation-only TTFT p50/p95/p99 | — | — | 334.507/678.807/726.483 · 18.836/24.022/29.048 · 17.170/22.127/22.195 | 19.462/23.827/25.517 · 20.023/24.588/25.549 | p95 3.2% higher |
| Synthetic embedding calls per route | — | — | 100 / 100 / 0 | 100 / 0 | 100 avoided |
| Request failures per route | — | — | 0 / 0 / 0 | 0 / 0 | 0 absolute |

“Phase 2 reported baseline” refers to its saved pre-optimization mock run. Changes above compare contemporaneous cache configurations only. An initial Phase 2.5 replay already reproduced search benefit at 25 clients (p95 77.420 off and 60.028 warm), while chat p95 was 162.236 off versus 171.074 warm. The corrected run produced a search benefit again and faster chat. The repeat disagreement makes the exact chat improvement unstable. Scope and vector calls stayed at 100 per route in both modes. The 100/100 expected warm embedding reuses are inferred from fixture call counts, not a production hit ratio.

| Chat clients | Warm samples | Full TTFT p95 off | Full TTFT p95 warm | Requests/s off / warm | Errors off / warm |
|---:|---:|---:|---:|---:|---:|
| 1 | 4 each | 69.148 | 42.816 | 12.87 / 20.17 | 0 / 0 |
| 5 | 20 each | 71.105 | 82.67 | 57.85 / 66.31 | 0 / 0 |
| 10 | 40 each | 102.309 | 78.621 | 82.54 / 116.02 | 0 / 0 |
| 25 | 100 each | 173.667 | 150.408 | 121.58 / 155.09 | 0 / 0 |

At 25 clients chat cache-off RSS was 139.92 MiB with 0.7656 CPU seconds. Warm RSS was 139.75 MiB with 0.6406 CPU seconds. Those are process RSS snapshots and aggregate process CPU time through each block, which includes cold/warm-up calls. The warm throughput timer covers the timed batches only. They are different resource measures. No CPU utilization percentage or instrumented peak API RSS was measured. At 25 clients the corrected cold requests took 33.243/32.451 ms for search and 77.256/68.664 ms for chat, cache off/on. Each cell is one cold query with otherwise warm runtime. Prior cold-chat numbers could reuse search keys and are unsuitable for comparison.

## Database and ingestion

| Metric | Phase 0 | Phase 1 | Phase 2 report | Independently replayed | Scope |
|---|---|---|---|---|---|
| Parse + chunk p50 / p95 | 5.688 / 19.043 ms | 14.725 / 49.388 ms replay | — | 12.044 / 42.587 ms | 100 samples, exact synthetic corpus digest and size. Different worktree and host load. |
| Liveness at 20 lanes | 3,225.7 requests/s, 0.437 ms p95 | — | — | 1,421.5 requests/s, 1.218 ms p95 | 200 ASGI requests per setting. Present run is slower. No causal attribution or capacity claim. |
| Registration p50, legacy vs atomic | — | 2.271 vs 1.241 ms | — | 2.483 vs 1.451 ms | Native DB, 20 serial items per case, 41.6% lower in the paired run. |
| Native one-lane ready p95 | — | 205.643 ms | — | 215.130 ms | 20 prefilled synthetic jobs, database operations only. |
| History 500 vs last 10 | — | — | Scoped context query | 217,501 vs 2,291 JSON bytes, 1.213 vs 0.322 ms | One native plan execution for each shape. Plan top nodes Sort and Limit. No repeated latency distribution. |

| Native consumers | Jobs | Queue wait p50, ms | Ready p95, ms | DB-only jobs/min | Failures |
|---:|---:|---:|---:|---:|---:|
| 1 | 20 | 126.127 | 215.130 | 5,309 | 0 |
| 2 | 20 | 68.266 | 108.773 | 10,715 | 0 |
| 4 | 20 | 54.739 | 97.348 | 11,716 | 0 |

| Python processes | Documents/min | Pages/s | Parse p50, ms | Stub embed p50, ms | Local index p50, ms | Stages p95, ms | Largest sampled RSS, MiB | Active child CPU, s | Unexpected points |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 293.29 | 51.08 | 27.746 | 0.046 | 9.345 | 96.306 | 122.28 | 0.938 | 0 |
| 2 | 299.14 | 52.10 | 20.793 | 0.048 | 9.001 | 243.528 | 121.34 | 1.188 | 0 |
| 4 | 313.73 | 54.64 | 22.118 | 0.032 | 7.419 | 189.309 | 121.02 | 1.281 | 0 |

Each pipeline run processed 20 PDFs, 209 pages and 218 logical chunks, with distinct local vector collections per process. Pipeline wall time includes process setup. Child RSS is the largest per-process sample at 10 ms, not total host or process-group peak. More processes increased CPU time and tail latency relative to one. The 4-process rate was 7.0% higher than one in this run. Phase 1 reported higher rates under different scheduling conditions. Replaying documents through the actual independent worker on a real full stack, including recovery and physical point counts, needs a separate test.

## Remaining measurement gaps

50-client load, prolonged saturation, actual network and browser timing, live provider cost/tokens and per-batch latency, real external vector index and retrieval-quality evaluation, remote cache latency, actual connection peaks, Qdrant disk and realtime queue high-water marks, and a concurrent genuine ingest/chat workload were not measured. Docker and dedicated isolated service processes were unavailable. No load was sent to a provider's free API. Keep the initial and corrected artifacts and use repeated runs for regression thresholds. The [Phase 0 and Phase 2 historical report](PERFORMANCE.md) supplies earlier conditions and the corpus recipe.
