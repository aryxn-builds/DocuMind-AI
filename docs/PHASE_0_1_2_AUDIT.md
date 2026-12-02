# Phase 2.5 implementation audit

**Decision · NO-GO for Phase 3.** The server-side conversation metadata path has a P0 tenant ownership gap. Actual recovery across the API, PostgreSQL and Qdrant after a worker process dies remains unverified. The quota ledger passes local tests when enabled, but the deployed no-billing policy is unverified. Dependency advisory findings also remain open. [Readiness decision](PHASE_3_READINESS_REPORT.md)

Audit date 2 December 2026. Started on branch `main` at `a2e9d40bc04e2470051c48c43649a454e8ae3e0a` with 43 tracked modifications and 32 untracked files. Earlier phase work was already in the working tree. The measurements apply to that implementation plus the specifically documented audit fixes. No production migration, deployment, account change or live provider call was made.

## What was checked

- **Phase 0 · 9/12 verified (75.0%).** Reconciled current flows with the historical audit, decision records and schema. The parse/chunk workload reproduced 209 pages and 218 chunks from the same fixture hash. Prior hosted performance and the original security boundary assessment need additional validation.
- **Phase 1 · 15/27 (55.6%).** Real native PostgreSQL verified queue mechanics, fencing and competing claims. A separately launched worker processed a PDF through SDK calls to loopback fixtures. Tests of either side alone leave gaps around stack-wide process death, recovery and physical Qdrant cleanup.
- **Phase 2 · 13/31 (41.9%).** Cache tests, mocked SSE routes, SQL admissions and frontend builds passed. At 25 test clients the warm cache removed 100 modeled embeddings per route. Frontend lint, private ownership, dependency advisories, complete free-tier protection and browser E2E remain open. [Traceability matrix](REQUIREMENTS_TRACEABILITY_MATRIX.md)

## Architecture observed

```mermaid
flowchart LR
    UI[Next.js browser UI] -->|JWT and requests| API[FastAPI API]
    UI -->|Signed upload| STO[Supabase Storage]
    API -->|Atomic registration RPC| PG[(PostgreSQL jobs and admission ledger)]
    W[Independent Python worker] -->|Claim, heartbeat and finish| PG
    W -->|Download| STO
    W -->|Embedding, optional enrichment| AI[Gemini and Groq]
    W -->|Generation-tagged points| Q[(Qdrant)]
    API -->|Authorized published generation| PG
    API -->|Tenant-scoped embedding| C[Bounded memory cache or optional Valkey]
    API -->|Dense page-aware query| Q
    API -->|Quota admission then generation| AI
    API -->|SSE| UI
```

Queue rows are the durable messages. Enqueue and the document state update share one commit. Workers lease an eligible row, and the attempt token gates state changes. RAG reads the document’s published generation before searching Qdrant. The cache holds an embedding only. Authentication and authorization must still hold for every query and every relationship traversed by a privileged repository. [Ingestion architecture](INGESTION_ARCHITECTURE.md) · [Security audit](SECURITY_AUDIT_REPORT.md)

## Evidence and changes

| Area | Initial evidence | Final outcome |
|---|---|---|
| Backend | 117 tests passed | 120 passed, 63% measured statement coverage |
| PostgreSQL | Queue and quota suites passed. The collection RLS test failed to compile when added to the harness. | All three SQL suites passed with two synthetic users in the RLS fixture. |
| Worker | Tests covered leases, child interruption and generation visibility in separate environments. | Actual CLI plus spawned children completed a valid and a corrupt PDF against loopback fixtures. |
| Frontend | Build and types passed. Lint reported 6 errors and 1 warning. | Same baseline applies. Browser E2E remains open. |
| Pagination | 2 new tests failed before the fix. | All 3 pagination tests and the backend suite passed. |
| Performance | The cold chat key could hit search’s warm cache. | Fixed the benchmark key and timestamp. Kept the original run for traceability. |
| Provider and dependencies | Public terms checked, account access unverified. | Public dependency advisory results recorded. No dependency or billing change. |

The audit reconciled the architecture and public limits with current code while keeping earlier benchmark documents as historical evidence. Use the current [performance report](PERFORMANCE_VALIDATION_REPORT.md) for the corrected cold-cache interpretation. Phase 0 roadmap table ordinals label work packages, while this audit uses the user’s Phase 0/1/2 labels. Older architecture text and configuration fields still refer to the prior embedding setup or queue plan. The observed embedding path is the Gemini client at 768 dimensions and the durable queue is the PostgreSQL job table.

## Files changed by this audit

| Change | Files |
|---|---|
| Correct the API cursor | `apps/api/app/services/document_service.py`, `apps/api/app/repositories/document_repository.py` |
| Add pagination regression | `apps/api/tests/api/test_document_pagination.py` |
| Exercise the actual worker | `apps/api/benchmarks/audit_worker_smoke.py` |
| Fix and run the collection RLS fixture | `supabase/tests/test_collection_rls.sql`, `apps/api/benchmarks/benchmark_ingestion_queue.cjs` |
| Correct benchmark measurement | `apps/api/benchmarks/benchmark_request_path.py` |
| Save machine-readable results | `apps/api/benchmarks/results/phase_2_5_audit.json` |
| Update existing documentation | `docs/API_SPEC.md`, `docs/PERFORMANCE.md`, `docs/UPGRADE_ROADMAP.md`, `docs/LEARNING_LOG.md` |
| Add the audit reports | `docs/PHASE_0_1_2_AUDIT.md`, `docs/REQUIREMENTS_TRACEABILITY_MATRIX.md`, `docs/TEST_REPORT.md`, `docs/SECURITY_AUDIT_REPORT.md`, `docs/PERFORMANCE_VALIDATION_REPORT.md`, `docs/FREE_TIER_AUDIT.md`, `docs/BUG_AND_TECHNICAL_DEBT_REPORT.md`, `docs/PHASE_3_READINESS_REPORT.md` |

[Commands and test report](TEST_REPORT.md) · [Issue register and fixes](BUG_AND_TECHNICAL_DEBT_REPORT.md) · [Free-tier audit](FREE_TIER_AUDIT.md) · [Learning log](LEARNING_LOG.md#phase-25--implementation-audit) · [Machine-readable evidence](../apps/api/benchmarks/results/phase_2_5_audit.json)
