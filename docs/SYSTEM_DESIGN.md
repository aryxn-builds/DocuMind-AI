# DocuMind AI 2.0 target system design

The target was proposed in Phase 0. The [ingestion design](INGESTION_ARCHITECTURE.md) records the Phase 1 implementation. Broader provider quotas, retrieval and observability designs below remain proposals. The [audit](PRODUCTION_AUDIT.md) records the original behavior.

```mermaid
flowchart LR
    Browser[Next.js browser and server] -->|JWT and REST / SSE| API[FastAPI API]
    Browser -->|Scoped signed upload| Storage[Private object storage]
    API -->|Identity and lifecycle transaction| PG[(Supabase Postgres)]
    PG <-->|Claim, lease, publish| Worker[Python ingestion worker]
    Worker -->|Bounded download| Storage
    Worker -->|Write generation| Q[(Qdrant)]
    API -->|Authorized published generation| Q
    API --> Policy[Quota and data policy]
    Worker --> Policy
    Policy --> PG
    Policy --> Models[Approved model adapters]
    API -.-> Cache[Optional Valkey]
    API -.-> Metrics[Local metrics and traces]
    Worker -.-> Metrics
```

## Modular monolith

Keep Next.js and one Python backend source tree and release. Run the Python API and worker as separate processes with separate resource budgets. Module boundaries follow identity, documents/ingestion, retrieval, chat, providers, and infrastructure. API remains the authority for request admission, while the worker shares contracts and executes long jobs. A worker crash should affect processing latency while already-indexed chat stays available. Splitting every stage into a service would add network failure modes, releases, and operational state. The two Python entry points are sufficient for the initial reliability goal.

## Durable ingestion and publication

1. Registration authorizes the document and confirms the canonical object metadata. A database transaction moves the document out of `pending` and creates or returns one job for the same document and requested generation. PostgreSQL stores the authoritative state. Keep the existing response/status contract through the transition.
2. A worker claims eligible jobs using a short transaction with `FOR UPDATE SKIP LOCKED`. Locked rows are skipped by competing claimers. The worker commits its identity, a lease expiry, and an incremented attempt or fence before remote I/O. A heartbeat extends the lease only for the current owner. PostgreSQL uses its own clock for scheduling.
3. The worker downloads, parses, chunks, embeds, and writes a generation. Stable IDs make the same attempt repeatable. Fence-scoped staging prevents a worker whose lease expired from publishing after another worker takes over. No database lock stays open during Storage, AI, or Qdrant calls.
4. A fenced transaction publishes the manifest/active generation and completes the job only after required records and vectors exist. Retrieval verifies ready state and selected generation. The previous generation is retained while referenced by citations or needed for rollback. A reconciler cleans abandoned staging and deletes tombstoned data with bounded, repeatable work.
5. Use `queued`, `processing`, `retry_wait`, `completed`, `failed`, and `cancelled` as candidate job states. The stage and progress are independent fields. Transient errors get jittered backoff with a maximum attempt count and deadline. Permanent errors and exhausted retries retain a sanitized reason in a terminal job view. Authorized replay has its own audit record and idempotency key. A full worker outage leaves accepted work visible as queued.

**Why keep the job row as the queue?** The existing table already holds status and document ownership. A transaction against one authoritative row avoids synchronizing a separate message and job record. PGMQ offers visibility timeouts, batch reads and archival, and could share the enqueue transaction. It would still need domain state, lease fencing at external side effects, extension access tests, and lifecycle reconciliation. A broker would add a running dependency. The job-table choice incurs polling and index maintenance. Use capped/backing-off reads and measure the partial index for eligible work before changing engines. [PostgreSQL locking](https://www.postgresql.org/docs/current/sql-select.html) · [Supabase Queues](https://supabase.com/docs/guides/queues)

**Expected changes.** `document_service.py`, `job_repository.py`, `processing_orchestrator.py`, and `main.py`, plus a worker entry point and local Compose profile. Evolve `processing_jobs` with stage, availability, attempts, and lease fencing. Evolve `documents` and chunk/index metadata with revision and deletion state. Review each migration for old statuses, retention, and grants. Keep worker metrics and internal recovery operations private.

## Quota policy

- Define a versioned, explicit allowlist per profile, provider, model, and operation. Record the verified account tier, model/capability, published and account-set limits, reset rules, and a review date. Expired or incomplete entries deny remote calls. Admin configuration is necessary because an API key by itself does not prove billing is disabled.
- Reserve tenant and shared project budgets in one PostgreSQL transaction before each outbound attempt. Track applicable request, input/output token, image/page, byte, concurrent stream, and retention limits. Use conservative estimates, bounded `max_output_tokens`, idempotent attempt IDs, and a configurable margin below approved caps. Release unused reservations only based on reliable usage and expiry rules. Keep potentially consumed reservations on ambiguous timeouts until reconciliation or window reset.
- Keep `Retry-After` and provider rate-limit headers as additional restrictions. A `429` cools down the affected scope. Fallback needs separate admission, within provider/model terms and before streamed content. Avoid parallel fallback and key rotation as a response to rate limits. Prefer cached synthetic evidence, an approved local adapter, or an explicit unavailable response when the budget is closed.
- File and chat entry points enforce tenant resource limits first. Infra limits that depend on storage/disk/egress are checked with app accounting and periodic operator reconciliation. Cached free-tier counters can reduce reads after measurement. Keep authoritative counters in PostgreSQL and treat database failure as unavailable for remote inference.

Expected changes include a quota service/repository, private `quota_windows` and `quota_reservations` or an equivalent schema, provider policy at every adapter call, request admission at upload and chat entry points, and redacted quota metrics. Use a clean `429` for an application limit and bounded retry timing when known, and an explicit unavailable response for a dependency or policy outage.

## Retrieval, data scope, and operational profiles

Retrieve with a tenant and authorized document set derived by the application. Dense and sparse searches apply identical constraints. Evidence is a stable document, generation, chunk, page, and optional bounding box. Reauthorize when loading citations, issuing signed URLs, and serving cached content. See [AI architecture](AI_ARCHITECTURE.md) and [Guardrails](GUARDRAILS.md).

The cloud profile serves a small synthetic corpus with one lightweight API, a Next.js frontend, hosted Supabase, and optionally Qdrant Free and a reviewed free model. The API may serve prepared fixture answers or explicitly expose read-only demo behavior during a quota or index outage. A locally executed worker prepares demo data only when intentionally run for that purpose. The local profile owns user-supplied content, worker loops, OCR, embedding/reranking experiments, controlled load, and monitoring. A Linux container engine and local volumes enable repeatable runs. One host remains a single failure domain. See [Deployment](DEPLOYMENT.md) and [Scalability](SCALABILITY.md).

## Cache and observability

Cache repeated retrieval or embedding work after measuring cost and hit rate. A Valkey cache stores temporary derived values with TTLs and tenant, authorization scope, model and index generation in its keys. Validate access again when serving results. Revision change and deletion invalidate keys. On cache outage, use the bounded normal path. A process-local LRU is simpler for one instance, while local Valkey permits testing across replicas. Upstash adds a hosted command and bandwidth budget, so defer that dependency. Keep quota and document state in PostgreSQL.

Use structured logs for sanitized job/request events, OpenTelemetry for stage traces and cross-process correlation, Prometheus for numeric time series and Grafana for local inspection. Keep raw document and prompt payloads out of spans and metrics. Low-cardinality status, stage, provider and error classes limit dashboard and storage cost. Add optional redacted Langfuse only for measured AI tracing needs. Start with consistent log fields. Nginx balances local API replicas and should flush SSE frames promptly. Add local proxy and telemetry configuration after testing durable shared-state behavior.
