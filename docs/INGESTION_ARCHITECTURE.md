# Durable document ingestion

The API uses the [deployment profile](DEPLOYMENT.md#free-cloud-worker) to accept intake for a dedicated worker or reject new work during an ingestion pause. The pause preserves stored documents and the existing queue. The worker refuses to start in the disabled profile, and its claim, lease, fencing and recovery protocol continues to govern the dedicated profile.

## Phase 1 design briefing

The dashboard calls `get_upload_url` in `document_service.py`, receives a signed URL for an owned object path, uploads directly to Supabase Storage, and calls `register_document`. Registration originally updated the pending document, inserted `processing_jobs`, and attached `run_as_background_task` in separate steps. Starlette schedules a synchronous callback in its thread pool after sending the HTTP response. A thread shares the API process memory and lifetime. A coroutine cooperatively yields on asynchronous I/O in a process. A separate worker process has its own memory and lifecycle and can be restarted independently.

```mermaid
sequenceDiagram
    participant UI as Next.js dashboard
    participant API as FastAPI
    participant Store as Supabase Storage
    participant DB as PostgreSQL
    participant Task as API thread pool
    UI->>API: Request signed upload URL
    API->>Store: Sign canonical object path
    API->>DB: Insert pending document
    UI->>Store: Upload bytes
    UI->>API: Register document
    API->>Store: Check object exists
    API->>DB: Update document, then insert job
    API-->>UI: Return job ID
    API->>Task: Dispatch in-process callback
    Task->>Task: Parse, enrich, chunk and embed
    Task->>DB: Save job progress and chunks
    Note over Task,DB: API restart can discard execution or fail rows owned elsewhere
```

An interrupted registration could strand a queued document without a callback. Repeated registration often rejected the second call after state changed, and two registrations could both pass the initial pending check. The semaphore was local to a process, waited up to 30 seconds, and could fail excess callbacks. Storage, PostgreSQL, embedding and Qdrant failures could leave partial work. The startup sweep marked queued and processing jobs failed and the periodic sweep missed rows whose status had been replaced by stage names. Vision and summarization were best-effort. [Previous registration entry point](../apps/api/app/services/document_service.py) · [Pipeline](../apps/api/app/ai/processing_orchestrator.py) · [Phase 0 evidence](PRODUCTION_AUDIT.md)

## Proposed design before implementation

```mermaid
sequenceDiagram
    participant UI as Next.js dashboard
    participant API as FastAPI producer
    participant DB as PostgreSQL queue
    participant W as Python worker supervisor
    participant P as Ingestion child process
    participant Q as Qdrant
    UI->>API: Register verified upload
    API->>DB: Commit document transition and job together
    API-->>UI: Return stable job ID
    W->>DB: Claim one eligible job with lease and attempt ID
    W->>P: Start existing ingestion pipeline
    W->>DB: Renew lease within execution deadline
    P->>Q: Stage attempt-scoped vectors
    P->>DB: Commit chunks, published attempt and acknowledgement
    UI->>API: Poll lightweight status
    Note over W,DB: An expired lease can be reclaimed with a new attempt ID
```

A queue records work for later execution. The API is the producer and the Python worker is the consumer. PostgreSQL commits state and queue insertion together and locks a candidate row only long enough to claim it. `SKIP LOCKED` lets competing consumers move on. An unexpired lease is the visibility timeout. At expiry a second consumer may claim the work, so external calls may happen more than once. An attempt ID fences progress and publication. Acknowledgement is the SQL transaction that commits the document and job result. Writing a unique attempt generation keeps late writes out of the published search scope. Reconciliation removes abandoned vector generations. Exactly-once external execution would require coordination across systems that do not share a transaction.

PGMQ supplies visibility, read and archival primitives and would be appropriate when the target database and local test environment support it. Supabase documents the extension, but installation and grants in the target project have not been verified. The existing job table supports the same domain transaction with fewer tables to keep in sync. A Redis queue adds a datastore and requires an outbox or equivalent to coordinate with SQL. PostgreSQL adds polling and index overhead, so use an idle backoff and narrow indexes. [Supabase Queues](https://supabase.com/docs/guides/queues) · [PostgreSQL locking](https://www.postgresql.org/docs/current/sql-select.html)

The additive migration will version ingestion through an immutable document upload ID and an attempt ID, add lease/stage/retry fields, preserve completed legacy documents and citations, and normalize interrupted legacy jobs. Privileged RPCs use explicit grants and scoped identities. Cutover requires stopping old API callback writers before applying the migration, starting the new API and worker against the same schema, and verifying a synthetic upload. Test concurrent registration and claims, expired leases, deletion/cancellation and stale publication on isolated infrastructure. Rollback retains existing volumes and the additive schema while claims are paused and jobs are reconciled.

## Implemented lifecycle

```mermaid
stateDiagram-v2
    [*] --> pending: signed upload reservation
    pending --> queued: Storage verified plus enqueue transaction
    queued --> processing: lease claimed
    processing --> ready: vectors acknowledged plus SQL commit
    processing --> retrying: retryable failure with budget
    retrying --> processing: retry time reached
    processing --> processing: expired lease reclaimed with new token
    processing --> failed: permanent failure or exhausted attempts
    queued --> cancelled: owner cancels
    processing --> cancelled: owner cancels
    retrying --> cancelled: owner cancels
    failed --> queued: owner retries
    cancelled --> queued: owner retries
    queued --> deleting: owner requests deletion
    processing --> deleting: owner requests deletion
    ready --> deleting: owner requests deletion
    deleting --> [*]: Storage removed plus SQL deletion and cleanup recorded
```

The diagram omits the delete arrows from `pending`, `retrying`, `failed`, and `cancelled`. Those states also permit deletion. `UPLOADED` is verified during the enqueue operation. The job row stores lifecycle separately from downloading, parsing, enrichment, chunking, summarizing, embedding, indexing and persisting. `ready` describes the document and `completed` describes the corresponding job. Document deletion uses a transient tombstone and completes by removing the row. The vector-cleanup task survives that removal.

### Registration and processing code

1. `get_upload_url` reserves the document ID and signs its tenant-scoped path. `register_document` validates the owner, exact path, type, filename and byte length. For pending rows, it also checks Storage metadata and records the object's version fingerprint. The worker checks that fingerprint before and after downloading. Legacy queued uploads have a size check and no recorded fingerprint. [Document service](../apps/api/app/services/document_service.py) · [Storage adapter](../apps/api/app/services/storage_service.py)
2. `ingestion_enqueue` acquires a document row lock, returns the existing job on an accepted repeat, or inserts one job and moves the row to `queued` in the same transaction. A partial unique index enforces one active job per upload even if a caller makes a mistake. The HTTP response keeps `id`, `job_id`, and `status`. [Migration](../supabase/migrations/20261201164249_durable_document_ingestion.sql)
3. `ingestion_claim` uses `FOR UPDATE SKIP LOCKED` on the eligible document rows, then `pg_try_advisory_xact_lock` and a fresh owner-capacity check to enforce the per-user limit across workers. It locks the job, updates the attempt token, attempt count and lease, and commits before loading the file. A stale row from an expired attempt either gets a new token or moves to terminal failure once attempts are exhausted. [Migration](../supabase/migrations/20261201164249_durable_document_ingestion.sql)
4. `run_worker` polls with capped empty-queue backoff, starts a bounded number of child processes, and renews each active lease independently of parsing. SIGTERM stops new claims and gives active jobs a short grace period. Past the execution deadline or grace period, it terminates the child and attempts a fenced retry transition. When the database is unavailable, expiry makes the job discoverable again. [Worker](../apps/api/app/ingestion_worker.py)
5. `ProcessingOrchestrator.run` validates the object and reuses parsing, existing image enrichment, chunking, summarization, and Gemini embeddings. It advances the stage only while it holds the current lease. Each vector gets a UUIDv5 derived from the attempt token and chunk position. Repeating a write under the same attempt ID upserts the same point. A replacement attempt gets a fresh generation, so its output can differ without overwriting the current attempt. The worker waits for Qdrant upserts and checks its lease between batches. Existing vision and summary failures can still degrade to the text path. [Pipeline](../apps/api/app/ai/processing_orchestrator.py) · [Qdrant adapter](../apps/api/app/ai/qdrant_service.py)
6. `ingestion_finish` locks the owned processing document and verifies the current attempt, status, expiry and final stage. It inserts relational chunks, publishes the attempt ID, marks the document ready, and completes the job in one transaction. Retrieval exposes points only within ready document scopes and the published generation. Existing ready documents continue to use legacy points with no generation field. [Retrieval](../apps/api/app/services/retrieval_service.py) · [Migration](../supabase/migrations/20261201164249_durable_document_ingestion.sql)

### Failure and recovery

The order of the key SQL statements matters. The claim query's `available_at` predicate filters future retries and active leases. `FOR UPDATE OF doc SKIP LOCKED` locks a document row and skips documents another transaction is changing. The owner advisory lock serializes the live-count check across that owner's different documents. The job update records a new token and deadline only after those checks. The finish query locks the document first to match claim and cancellation. Its job predicate checks the token and expiry before inserting chunks. The final document update exposes the generation to readers, and the job update acknowledges it in the same commit. A failure before commit rolls back both updates. [SQL migration](../supabase/migrations/20261201164249_durable_document_ingestion.sql)

| Failure | Outcome |
| --- | --- |
| API crashes before or after returning registration | The transaction either commits both changes or neither. A repeated call returns the same accepted job. |
| Worker crashes during parse, embedding or indexing | After expiry, a new claim gets a new attempt token. Existing staged vectors stay outside normal search, and the old generation becomes eligible for cleanup. |
| Vector write succeeds before the SQL acknowledgement | A replacement attempt may repeat provider work. Its token differs, and only the fenced published result becomes visible. |
| PostgreSQL becomes unavailable after the Qdrant write | The worker or supervisor attempts to record the failure. Recovery uses expiry if PostgreSQL could not be reached. An ambiguous lost response from a successful commit leaves the document ready. |
| Transient provider error | Retryable HTTP errors and connection failures get bounded exponential backoff with jitter. A valid `Retry-After` can extend the delay beyond the normal cap. A crash recovered by lease expiry uses the lease window as its delay. |
| Invalid file or exhausted attempts | The job stays in a terminal failed state with a safe error code. This is the dead-letter record. The owning user can retry to create a new job. |
| Cancellation or deletion during processing | The document lock orders cancellation against completion. Status and lease checks fence the child, and the worker stops on its next heartbeat or stage. A pending deletion can be retried by the owner after a Storage outage. |
| Qdrant cleanup outage | Persisted cleanup intent is claimed with increasing delay, with six attempts before it requires operator review. Abandoned generations stay excluded by PostgreSQL publication state. |

This design guarantees one published generation per document under the API and worker lifecycle. Acknowledgement covers SQL and assumes a successful Qdrant write acknowledgement. A late remote operation beyond the cleanup grace can leave an invisible point that requires reconciliation. The two stores do not share atomic commit, and external provider calls can repeat after a lost attempt. Tenant-wide search reads ready generation IDs from PostgreSQL, so large tenants need a measured alternative. [Performance](PERFORMANCE.md) · [Scalability](SCALABILITY.md)

### Dashboard and operation

`DocumentDashboard` makes one list request per poll at four-second intervals while visible jobs are active. Failed polls back off up to 30 seconds and hidden tabs skip requests. The API batches current stage lookup for the displayed documents. Polling is a periodic request. SSE holds a server-to-client HTTP stream, while WebSockets hold a bidirectional connection. Processing state changes infrequently, and polling preserves progress after a reload without using a persistent progress connection. The pipeline exposes actual stage names, an indeterminate spinner, and a completion value of `1` from SQL. [Dashboard](../apps/web/components/DocumentDashboard.tsx) · [API](API_SPEC.md) · [Deployment and rollback](DEPLOYMENT.md)

### Phase 1 file inventory

| Area | Files |
| --- | --- |
| Database | `supabase/migrations/20261201164249_durable_document_ingestion.sql`, `supabase/migrations/README.md`, `supabase/tests/test_durable_ingestion.sql` |
| API and settings | `apps/api/app/main.py`, `apps/api/app/api/v1/endpoints/documents.py`, `apps/api/app/core/config.py`, `apps/api/app/core/security.py`, `apps/api/app/schemas/document.py` |
| Data and service boundaries | `apps/api/app/repositories/job_repository.py`, `document_repository.py`, `chunk_repository.py`; `apps/api/app/services/document_service.py`, `storage_service.py`, `retrieval_service.py` |
| Processing | `apps/api/app/ingestion_worker.py`, `apps/api/app/ai/processing_orchestrator.py`, `embedding_service.py`, `qdrant_service.py`, `adapters/pdf_adapter.py` |
| Dashboard and packaging | `apps/web/components/DocumentDashboard.tsx`, `apps/api/Dockerfile`, `apps/api/.dockerignore`, `docker-compose.yml`, `.github/workflows/qdrant-health-check.yml` |
| Regression tests and benchmarks | `apps/api/tests/ai/test_embedding_service.py`, `test_processing_orchestrator.py`; `apps/api/tests/api/test_auth.py`, `test_ingestion_registration.py`; `apps/api/tests/services/test_rag_security.py`, `test_ingestion_worker.py`, `test_ingestion_vector_visibility.py`; `apps/api/benchmarks/benchmark_ingestion_queue.cjs`, `benchmark_ingestion_pipeline.py` |
| Documentation | `README.md`; `docs/AGENTS.md`, `API_SPEC.md`, `ARCHITECTURE.md`, `DATABASE_SCHEMA.md`, `DECISION_LOG.md`, `DEPLOYMENT.md`, `INGESTION_ARCHITECTURE.md`, `LEARNING_LOG.md`, `PERFORMANCE.md`, `PRODUCTION_AUDIT.md`, `RUNBOOK.md`, `SCALABILITY.md`, `SECURITY.md`, `SYSTEM_DESIGN.md`, `UPGRADE_ROADMAP.md` |

### Completion checklist

- [x] Transactional queue registration, owner checks, repeat response, and concurrent claim verification on disposable PostgreSQL.
- [x] Standalone worker, bounded execution, stage and retry persistence, stale-worker fencing, and terminal failure recovery tests.
- [x] Generation-scoped Qdrant publication and cleanup with in-memory index tests.
- [x] Dashboard progress, retry, cancellation, and build and type checks.
- [x] Offline API, auth, chat, citation and SSE regression suite.
- [x] Before/after database registration comparison and separate 1/2/4-process mocked pipeline measurements.
- [ ] Full Docker integration with Supabase Auth/Storage HTTP, PostgreSQL, containerized Qdrant, and a separate worker. The local toolchain lacks Docker.
- [ ] Hosted verification and production migration/deploy approval. The existing hosted resources were outside the test scope.
