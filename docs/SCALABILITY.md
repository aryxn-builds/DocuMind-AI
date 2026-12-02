# Local scalability experiments

Phase 2 exercised 1, 5, 10 and 25 concurrent ASGI clients with mocked providers. The HTTP harness uses permissive test limits and cannot establish free-host capacity. Use independent mixed-workload runs with a real local stack to validate pool pressure, Qdrant networking, and concurrent ingestion. [Measured comparison](PERFORMANCE.md#phase-2-bottleneck-and-verification-report)

The [performance baseline](PERFORMANCE.md) covers parse/chunk and in-process liveness. Phase 1 adds a native PostgreSQL transaction experiment with one, two and four independent SQL consumer connections. Use the local Compose ingestion profile for pipeline capacity tests with one, two and four worker replicas. Consumer-only SQL numbers cover queue bookkeeping. Serving capacity remains unmeasured.

## Experiment design

Use an isolated Docker network with local Supabase, Qdrant, the same FastAPI image across replicas, and a deterministic model stub for capacity runs. Use Nginx as reverse proxy after durable identity, quota and work state are shared. Keep SSE proxy buffering disabled on stream routes and test timeouts and client cancellation over real sockets. Run one API and one worker first. Change only API replicas or worker count per experiment. Keep the dataset, storage backend, resource limits, connection settings and offered load fixed. Use local LLM quality results for a separate question about inference trade-offs.

1. Record commit, dataset/model digests, image versions, CPU/RAM limits, database size, index configuration, and whether each test starts cold or warm. Start from a clean disposable namespace.
2. Exercise low, stepped and short burst load profiles against upload/register, job completion, retrieval and the full SSE response. Include mixed workload and worker-loss scenarios. Set a maximum run duration and request count. Terminate on starvation, persistent errors or resource limits. Use no cloud API keys.
3. Report offered and completed throughput, p50/p95/p99 (with adequate sample count), first content and completion latency, errors and timeouts, queue lag and oldest age, retries and dead letters, event-loop lag, CPU/RSS, and database/Qdrant saturation. Use repeated runs and surface variation. Evaluate representative worst-case files separately.
4. Look for the first saturation point. Increasing API replicas can't increase throughput if embedding, worker CPU or PostgreSQL is the bottleneck. Inspect authorized query plans before adding DB indexes. Compare vector index settings and payload filter cost against a quality baseline before tuning Qdrant. Report per-host resource contention alongside speedup.

Pass criteria and actual measurements will be set with the Phase 5 workload and hardware. Example functional gates are no duplicate published jobs, preserved tenant scope, successful stream termination, and no health/readiness false positives during injected outages. [Roadmap](UPGRADE_ROADMAP.md)
