# Redis cache qualification

**NO-GO for hosted production.** Keep the existing in-process LRU enabled and the Redis URL unset. The free Render web service runs one instance, which limits opportunities for distributed reuse. Hosting would require a separate retention and access-control review for derived data and a measured Render-to-cache path. [Render free limits](https://render.com/docs/free#free-web-services)

The 160-request mixed workload at concurrency 1 went from 4.98 to 3.31 ms p50 and from 12.07 to 13.89 ms p95 when Redis was added. That is a 33.5% median improvement and a 15.0% p95 regression against LRU. The 56 cold unique requests were 10.2% slower at p50. The percentage change uses the difference divided by the LRU baseline. GitHub Actions measured commit e50551a18422ab262fd2f36af0050235560a40f4. Additional infrastructure cost was ₹0.

## Implementation audit

| Finding | Fix and behavior |
| --- | --- |
| Authoritative SQL could reject stale cached candidates and leave a shorter answer set than a fresh search. | Revalidate the entire list. If any candidate fails, run one fresh, scoped Qdrant search and verify its results. A database outage retains the existing evidence-unavailable error. |
| The original service cached candidates before SQL validation. | Cache candidates only after all proposed identities and evidence pass validation. Empty and partially valid sets remain uncached. |
| Redis URL options could override socket timeouts, retry and pooling settings. A malformed URL could escape the setup handler. | Parse and pass fields explicitly, reject URL options and fragments, and accept literal loopback addresses. The localhost alias maps to IPv4 loopback. Redact the URL and signing secret in settings representations and errors. |
| An outage could add a timeout for each sequential Redis operation. | Use 150 ms connect and read timeouts, no client retries and a 16-connection nonblocking pool. The first failed operation suppresses cache attempts in that process for one second. In-flight operations retain their individual socket budgets. |
| Signed candidate sets could be structurally invalid. | Require unique canonical UUIDs, the authorized source generation, finite descending scores and the requested threshold. Limit values to 64 KiB and roll the namespace. Old lab keys expire via TTL. |

The LRU uses a lock around mutations. An authorized candidate hit skips the encoder and Qdrant, while scope and authoritative evidence queries still run. On a candidate miss, L1 precedes Redis in the embedding path. A fresh encoder and vector search populate Redis when eligible. Concurrent cold misses can duplicate work. Keeping L1 alone avoids repeated encoding in a single process without Redis round trips or storage. Candidate caching can save more work in repeated single-document traffic. It adds calls and serialization when queries are unique.

Deletion and publication change the authoritative scope. The old candidate key becomes unreachable for retrieval as soon as that state changes. Redis still retains the bytes until TTL, eviction or container shutdown. Tenant-scoped query embeddings expire independently. The ranking guarantee assumes a published generation is immutable. An in-place vector change can alter ranking while old cached candidates still pass evidence checks. HMAC authenticates the value under a particular key. Anyone with direct Redis read access can see the serialized derived data. A hosted rollout needs an explicit deletion policy covering replicas, backups and server access.

## Benchmark method and reproduction

- The GitHub Actions x86-64 Linux runner reported four logical CPUs and 15.33 GiB usable memory. It ran Python 3.13.18, redis-py 8.2.0, Redis 7.4.12, ONNX Runtime 1.32.0, Qdrant 1.20.3, PostgreSQL 17.12 and PostgREST 16.3. Compare A with both caches off, B with the existing 128-entry, 180-second LRU and C with the same LRU plus Redis. Redis uses a 300-second TTL and a 16 MiB cap with allkeys-LRU and persistence disabled. The expiry trial uses a one-second TTL for both levels.
- Use the same pinned BGE artifacts, synthetic corpus, Qdrant settings and query/filter sequences. The API retrieval service executes the existing repository queries against PostgreSQL through PostgREST, using an isolated fixture schema and read-only query role. The timing boundary excludes authentication, SSE, generated answers and browser calls.
- Cold unique contains 56 requests. Warm repeated uses 160 requests over eight primed queries. The mixed workloads each run 160 requests at 1, 5, 10 and 20 concurrent calls. Each uses 56 distinct corpus queries and 104 seeded repeats. The benchmark rotates mode order, warms the encoder outside the request timer and starts each workload with a fresh service. Two worker processes exercise cross-process reuse, then a fresh process runs while Redis stays online. The outage experiment stops and restarts its owned Redis container.
- Per-request evidence records use a monotonic clock. CPU percentage is process CPU divided by wall time relative to one logical core. Peak RSS is process-lifetime high water. Reference and benchmark timings come from different environments. Redis server snapshots include warm-up, monitoring commands, protocol handshakes, allocator overhead and earlier live keys. Timed GET/SET counters exclude warm-up. p99 is omitted below 1,000 samples.
- Reproduction uses a fresh Linux Docker stack with Qdrant v1.20.3, PostgreSQL 17, PostgREST v16.3 and Redis 7.4.12. Use a disposable database named documind_redis_lab and point DOCUMIND_LAB_PG_DSN to loopback. The fixture creates a read-only role named redis_lab_read and refreshes the PostgREST schema. See the [workflow](../.github/workflows/redis-cache-lab.yml) for exact ports, settings and Python dependencies. Run from apps/api and install matplotlib to regenerate the chart.

~~~sh
python -m scripts.prepare_bge /tmp/documind-bge
BGE_ARTIFACT_DIR=/tmp/documind-bge python -m benchmarks.benchmark_redis_cache --redis-image redis:7.4.12-alpine
python -m benchmarks.plot_redis_cache results/redis_cache_benchmark.json results/redis_cache_benchmark.png
~~~

## Results

### Retrieval latency and work avoided

Each A/B/C latency cell shows p50 / p95 in milliseconds. The final columns compare Redis to LRU. The median percentage uses (LRU median − Redis median) ÷ LRU median × 100. Positive savings indicate lower latency.

| Workload | n per mode | A · none | B · LRU | C · LRU + Redis | C p50 vs B | Qdrant avoided vs B | Embeddings avoided vs B |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Cold unique | 56 | 10.18 / 12.90 | 10.65 / 12.91 | 11.74 / 13.69 | 10.2% higher | 56 → 56 (0) | 56 → 56 (0) |
| Warm repeated | 160 | 11.26 / 13.42 | 4.76 / 5.24 | 3.13 / 3.37 | 34.4% lower | 160 → 0 (160) | 0 → 0 (0) |
| Mixed × 1 | 160 | 11.37 / 13.72 | 4.98 / 12.07 | 3.31 / 13.89 | 33.5% lower | 160 → 48 (112) | 48 → 48 (0) |
| Mixed × 5 | 160 | 35.14 / 40.35 | 19.73 / 36.10 | 11.69 / 43.05 | 40.8% lower | 160 → 48 (112) | 48 → 48 (0) |
| Mixed × 10 | 160 | 75.52 / 83.37 | 45.58 / 162.38 | 35.74 / 62.52 | 21.6% lower | 160 → 48 (112) | 48 → 48 (0) |
| Mixed × 20 | 160 | 148.79 / 160.36 | 87.10 / 127.52 | 74.99 / 128.10 | 13.9% lower | 160 → 48 (112) | 48 → 48 (0) |
| Expired | 8 | 13.90 / — | 14.26 / — | 15.79 / — | 10.7% higher | 8 → 8 (0) | 8 → 8 (0) |

### Cache efficiency and resource use

| Workload | L1 in B | L1 in C | Embedding L2 in C | Candidate L2 in C | Redis GET + SET in C |
| --- | ---: | ---: | ---: | ---: | ---: |
| cold unique | 0/56 (0.0%) | 0/56 (0.0%) | 0/56 (0.0%) | 0/56 (0.0%) | 223 |
| warm repeated | 160/160 (100.0%) | — | — | 160/160 (100.0%) | 160 |
| mixed c1 | 112/160 (70.0%) | 0/48 (0.0%) | 0/48 (0.0%) | 112/160 (70.0%) | 303 |
| mixed c5 | 112/160 (70.0%) | 0/48 (0.0%) | 0/48 (0.0%) | 112/160 (70.0%) | 303 |
| mixed c10 | 112/160 (70.0%) | 0/48 (0.0%) | 0/48 (0.0%) | 112/160 (70.0%) | 303 |
| mixed c20 | 112/160 (70.0%) | 0/48 (0.0%) | 0/48 (0.0%) | 112/160 (70.0%) | 303 |
| expired | 0/8 (0.0%) | 0/8 (0.0%) | 0/8 (0.0%) | 0/8 (0.0%) | 32 |

Dashes indicate zero eligible lookups. A usable candidate hit bypasses the embedding tiers.

| Concurrency | A / B / C success per second | A / B / C CPU (% of one logical core) | A / B / C API RSS at end (MiB) |
| ---: | ---: | ---: | ---: |
| 1 | 86.1 / 147.6 / 164.5 | 180.8 / 170.0 / 171.9 | 1022.1 / 1159.5 / 878.0 |
| 5 | 139.3 / 224.9 / 271.8 | 235.8 / 228.1 / 240.4 | 1213.4 / 1216.6 / 1285.3 |
| 10 | 129.4 / 181.2 / 251.4 | 235.8 / 227.9 / 238.3 | 1149.9 / 1103.5 / 1104.2 |
| 20 | 130.9 / 210.8 / 242.7 | 235.8 / 229.7 / 235.4 | 1252.9 / 1253.2 / 1202.8 |

- The A, B and C mixed runs each completed all 160 requests with a 0% error rate at all four concurrency levels.
- Mixed × 1 median Redis GET 0.108 ms (n=208), SET 0.145 ms (n=95), JSON/HMAC encode 0.179 ms (n=95) and decode 0.015 ms (n=208). BGE encode 6.036 ms (n=48), Qdrant search 1.976 ms (n=48) and authoritative evidence validation 1.764 ms (n=160). Candidate hits had a median of 3.21 ms (n=112). Candidate misses had a median of 12.04 ms (n=48).
- Mixed × 1 Redis server used memory went from 1.68 to 2.19 MiB, and entries went from 127 to 238. Aggregate loopback Redis bytes in and out increased by 633.6 KiB, including setup, protocol and snapshot traffic. Redis CPU increased by 0.0157 s. The workload had 0 evictions. A separate pressure test forced real eviction.
- Two worker processes and the restarted process each handled 40 requests. B / C Qdrant calls were [40, 40, 40] / [8, 0, 0]. B / C embedding calls were [10, 9, 8] / [0, 0, 0]. C observed L2 embedding hits [8, 0, 0] and candidate hits [32, 40, 40].
- Fresh worker peak RSS was about 412–413 MiB across modes. End-of-workload RSS in the single-process table includes allocations from earlier trials and model setup. These measurements apply to the harness and leave container-level memory under the Render plan unqualified.
- During Redis shutdown, C completed 8/8 requests with equal evidence and median latency of 13.00 ms. This phase uses a fresh API service and includes its first failed Redis attempt. After restart, 40/40 requests succeeded with equivalent evidence and 40 candidate hits.

### Retrieval parity and isolation

- Across 2,080 mode-to-baseline comparisons, candidate identities, order, scores and authoritative evidence matched. API-boundary results include the physical page and canonical chunk. There were no generation calls in the benchmark.
- On the 49 answerable questions across all three policies, Hit Rate@3 was 100.00%, Recall@3 97.22%, Recall@5 98.42%, Recall@10 98.89%, MRR@10 0.9490, nDCG@10 0.9598. These reproduce the historical reference metrics. The seven questions without positive page labels were still exercised for retrieval parity.
- Linux tests passed 198/198, including 19 Redis-specific cases. Real-service checks covered ping, miss/hit, serialization, TTL, cross-client and cross-process reuse, HMAC tamper and replay rejection, signed malformed or oversized values, concurrent operations, pool saturation, read timeout, shutdown, restart and evictions. The TCP connect-timeout result was injected at the local socket boundary.
- Tests used two synthetic tenants and three documents for evidence isolation, checked ownership before cache access, revalidated cached evidence, checked page filters, top-K, threshold, embedding/profile and collection changes, proved immediate logical exclusion on deletion/re-index, and verified retrieval during Redis outage. Existing API tests exercised inference-consent admission, revocation during the inference path, citation validation and conversation persistence. Those API tests use synthetic dependencies, and the benchmark database uses a minimal schema. Live Supabase RLS remains unqualified.
- Initial Windows execution was blocked by Application Control. An offline rerun with synthetic Supabase configuration passed 189 with 9 expected skips. CI setup corrections addressed workflow context, fixture collection provisioning, approximate eviction and fresh interpreter isolation. A local advisory scan found zero known findings across 126 isolated Python distributions after updating the disposable pip installation.

[CI run](https://github.com/aryxn-builds/DocuMind-AI/actions/runs/48566800328) · [Raw timing and verification records](../apps/api/benchmarks/results/redis_cache_benchmark.json)

![Six comparisons using measured Redis qualification data](../apps/api/benchmarks/results/redis_cache_benchmark.png)

## Hosted feasibility (10 December 2026)

| Provider | Free limits | Render compatibility and retention |
| --- | --- | --- |
| Upstash Redis | One database, 500,000 commands/month, 250 MB advertised storage, 10 GB/month bandwidth, up to 10,000 concurrent connections and 10,000 commands/s. Oregon, Ohio, Virginia, Frankfurt and Singapore are listed. | TLS Redis TCP and HTTPS REST are documented. Confirm free-account ACL provisioning and scope. Encryption at rest is a paid add-on and persistence is always on. An inactive free database can be removed after about 30 days and backed up for restore. Published security measures allow terminated-cluster backups to persist for up to four weeks. Confirm the applicable terms, DPA and deletion deadlines before sending private derived data. [Pricing](https://upstash.com/pricing/redis) · [Connection limits](https://upstash.com/blog/limits-increase) · [Regions and provider latency](https://upstash.com/docs/redis/features/globaldatabase) · [TLS and ACL](https://upstash.com/docs/redis/features/security) · [Persistence](https://upstash.com/docs/redis/features/durability) · [Inactivity](https://upstash.com/docs/redis/help/faq) · [Terms](https://upstash.com/trust/terms.pdf) · [DPA](https://upstash.com/static/trust/dpa.pdf) · [Backup retention](https://upstash.com/static/trust/security-measures.pdf#page=6) |
| Render Key Value | One free Valkey instance per workspace, 25 MB and 50 connections. No monthly command quota is published for the plan. Two 16-connection pools could use 32, and three could use 48 before operational connections. | Free web services can initiate same-region private connections to datastores. The internal URL uses RESP without TLS and offers optional authentication. External connections require authentication and allowlisting and support TLS. Free Key Value is memory-only and loses data on restart. Verify effective ACLs and applicable deletion requirements. [Plans](https://render.com/docs/compute-plans.md#render-key-value-plans) · [Regions](https://render.com/docs/regions) · [Connectivity](https://render.com/docs/key-value) · [Free services](https://render.com/docs/free) · [DPA](https://render.com/dpa) |
| Redis Cloud Free Essentials | 30 MB, 30 connections, 100 ops/s and 5 GB/month bandwidth. Verify the free region in the account. Two 16-connection processes could exceed the connection cap. | Free Essentials excludes TLS and persistence. Public transit of derived data rules it out for this integration. Applicable deletion terms would still need account review. [Essentials details](https://redis.io/docs/latest/operate/rc/subscriptions/view-essentials-subscription/essentials-plan-details/) · [TLS](https://redis.io/docs/latest/operate/rc/security/database-security/tls-ssl/) · [Regions](https://redis.io/docs/latest/operate/rc/supported-regions/) |

The mixed × 1 workload issued 303 GET/SET attempts over 160 requests (1.89 commands/request). At that observed mix, 10,000 monthly requests project to 18,938 application commands. A 500,000-command allowance equates to roughly 264,026 requests or 211,221 at 80% of the cap, before connection setup, probes, admin activity, replication or retries. A workload of four-command full misses would reach 500,000 at 125,000 requests. Free Upstash rejects excess commands. Cross-region read replicas would add write command consumption. [Pricing and replicas](https://upstash.com/pricing/redis) · [Free limit behavior](https://upstash.com/docs/redis/help/faq)

Render-to-cache latency is unmeasured. Upstash publishes same-region internal p99s under 1 ms for reads and 5 ms for writes. That is a provider-side expectation, while actual Render network and TLS latency remain unknown. A candidate hit adds one Redis read and saves one Qdrant request versus LRU. A cold miss can make up to four serial Redis calls. Render's outbound-traffic restrictions and the absence of free instance scaling also affect the case for hosting. [Provider benchmarks](https://upstash.com/docs/redis/features/globaldatabase) · [Render limits](https://render.com/docs/free)

## Rollback and open gates

Unset the Redis URL and restart the API to return to the existing LRU. Lab entries then age out or disappear with the disposable server. A future hosted decision needs a separately authorized synthetic test in the actual Render region, improvement against the LRU under a realistic traffic mix, TLS and scoped credentials, confirmed account caps and approved physical deletion terms. Keep access controls, quota admission, consent checks and ingestion queue durability independent of the cache.

## Resume options

- Qualified a local Redis cache-aside layer for BGE retrieval alongside a process-local LRU, preserving ranked candidates and authoritative evidence across 2,080 synthetic parity comparisons with Hit Rate@3 of 100%.
- Validated distributed Redis reuse across two API worker processes and a restart, reducing the restarted worker's Qdrant searches from 40 to 0 and BGE evaluations from 8 to 0 over 40 synthetic requests.
- Verified tenant-scoped HMAC integrity, TTL and generation-scoped invalidation in 19 Redis-specific tests, and preserved authorized retrieval for all 8 requests during a deliberate Redis outage.

## Redis interview questions

| # | Question | Project answer |
| ---: | --- | --- |
| 1 | What goes into Redis? | Tenant-scoped BGE query vectors and single-document candidate identities, generations and scores. Evidence content comes from the authoritative chunk store. |
| 2 | How do the cache levels interact? | Validated candidate hits bypass embedding. On other requests, the service checks the LRU, then Redis, then the encoder. |
| 3 | When is a candidate cache entry written? | After Qdrant identity checks and authoritative validation of every proposed chunk. Empty results are left uncached. |
| 4 | How do you enforce tenant isolation? | Verify owner, ready state and canonical path before lookup. Scope the key by tenant and generation, and verify chunk rows on every hit. |
| 5 | What prevents replay under another key? | The HMAC covers the full key and serialized value, separated unambiguously. Changing the key invalidates the signature. |
| 6 | How does re-indexing invalidate results? | Either generation change produces a different candidate key. Qdrant is also filtered to the active vector generation. |
| 7 | What happens to cached bytes after deletion? | The authoritative scope excludes those candidates immediately. Old bytes age out via TTL or eviction. Embedding retention is separate. |
| 8 | What if a cached candidate is missing from SQL? | Run one fresh Qdrant search and validate again. If SQL is unavailable, fail closed with the existing evidence error. |
| 9 | Why include top-K, threshold and page filters in the key? | They change the candidate set and ranking cutoff. Sharing the wrong population could change citations or recall. |
| 10 | How do timeouts and pool saturation behave? | Redis operations are bounded, client retries are disabled and a brief per-process cooldown keeps repeated failures off the request path. |
| 11 | Why use a byte limit, TTL and maxmemory? | They bound different dimensions of the cache: entry size, lifetime and total server memory. |
| 12 | How do you expose L2 embedding hits experimentally? | Prime the same embeddings under a separate top-K candidate scope, then start two workers with empty L1 caches. |
| 13 | Why is LRU-only the primary comparison? | It already saves repeated embeddings in an API process. It is the current cache policy and isolates Redis's incremental value. |
| 14 | What is retrieval parity? | Match candidate identities, ordering and scores and verify the same authoritative content and physical page. Answer faithfulness needs a separate generation evaluation. |
| 15 | Why keep the lab out of production? | Synthetic loopback results do not establish hosted latency, free-tier sustainability or the retention policy for private derived data. |
