# Bugs and technical debt

## Phase 2.7 status update

| Finding | Current disposition |
|---|---|
| Q25-01 | Legacy mismatch and staged FK validation verified on native PostgreSQL. Backend revision and production rollout remain unverified. |
| Q25-02 | Native atomic reservation reconfirmed. Hosted enablement, aggregate provider budgets and actual token reconciliation remain open. |
| Q25-03, Q25-06 | Local recovery evidence retained and browser fixture replay passed. Isolated real Supabase and Qdrant integration remains open. |
| Q25-10 | Fresh registry scan reproduces nine moderate nodes spanning three tooling advisories. Exact backend image scan and artifact match remain open. |
| Q26-01 | Generated PDF-to-page-filter regression passes. Existing unversioned page payloads and citation integrity require an approved reindex review. |

[Evidence, repair and rollback plan](PHASE_2_7_INTEGRATION_REPORT.md)

## Phase 2.6 status update

| Finding | Status after remediation |
|---|---|
| Q25-01 | Fixed locally. HTTP and native SQL checks passed. Hosted rollout and approved legacy cleanup remain pending. |
| Q25-02 | Local SQL quota reservation and rejection exercised. Deployed enablement, exact provider budgets and actual usage reconciliation remain open. |
| Q25-03 | Process death, lease recovery and cleanup tested with native PostgreSQL and Qdrant Local. Daemon and real Supabase service replay remain open. |
| Q25-06 | Two synthetic browser accounts exercised with loopback fixtures. Full Supabase browser integration remains open. |
| Q25-07 | ESLint and type checks pass. Dashboard cursor navigation remains outside the implemented UI. |
| Q25-10 | Critical and high npm entries closed in the lockfile. Python auth and trust-bundle updates tested. Exact release image and optional Docling assessment remain open. |
| Q26-01 | Fixed cross-page text attribution. The old chunk buffer merged content across pages under the first page number. The new buffer flushes per page. Existing content may require an approved reindex. |

The original register is preserved below. [Remediation and rollback](PHASE_2_6_REMEDIATION_REPORT.md)

Severity reflects release impact. The dependency advisories retain their registry ratings separately. “Open” includes release-critical verification gaps. All reproduction paths here use repository inspection or isolated fixtures.

| ID | Severity and phase | Status | Observation, root cause and impact | Remediation and verification |
|---|---|---|---|---|
| Q25-01 | P0 · 0, 2 | Open · approval required | Trace conversation creation, the document FK and the privileged list projection. The expected same-owner relationship is absent. `create_conversation` accepts the reference and `list_conversations` joins metadata without a parent owner check. A filename can be disclosed through the joined field, based on source inspection. | Add server-side ownership and matching database relationship constraints after approval. Run owner and foreign-owner checks through both API and RLS, with synthetic users. [Security details](SECURITY_AUDIT_REPORT.md) |
| Q25-02 | P1 · 2 | Open | Inspect `config.py` and `reserve_provider`. The expected budget enforcement depends on `QUOTA_ENABLED`, which defaults false, and explicit model limits. Local estimates use bytes and UTC windows, and do not reconcile provider-reported usage. Billing and fallback eligibility for existing accounts are unverified. | Validate deploy settings and exact account plans. Require known-safe budgets for expense-bearing paths, test missing budget and lost ledger, and reconcile measurable actual usage. [Free-tier audit](FREE_TIER_AUDIT.md) |
| Q25-03 | P1 · 1 | Open | Native SQL proves reclaim and fencing, and unit tests cover child exit and retry. Runtime stage kills with actual database and vector services together were not executed. Pending cleanup could leave invisible vectors consuming storage. | Run the isolated failure matrix, observe reclaim, final indexes and physical cleanup, and measure time and point counts. [Failure matrix](TEST_REPORT.md#failure-injection) |
| Q25-04 | P2 · 1, 2 | Fixed | `document_service.list_documents` emitted the extra row timestamp. `document_repository.list_documents` then filtered by strict timestamp, skipping that row and timestamp ties. Invalid input reached PostgREST. The targeted test run reproduced both failures. | Issue a cursor from the last emitted row and order on timestamp plus ID. Validate the pair before PostgREST. Three targeted tests pass, including compatibility with old timestamp input. |
| Q25-05 | P2 · 2 | Fixed | In `benchmark_request_path.py`, chat reused cold keys already exercised by search. ASGI instrumentation overwrote the first-content timestamp for streams with multiple frames. Reported cold comparisons could be misleading. | Use route-specific cold keys, retain the first content frame, and record measured batch throughput and cold success. The corrected 16-case replay completed without errors. |
| Q25-06 | P1 · 1, 2 | Open | Next build and types pass. There is no authenticated browser E2E evidence for login, viewer, polling and SSE against isolated Supabase services in this environment. | Stand up disposable Auth, Storage, PostgREST and vector services, and run the two-user browser and concurrent ingest/chat flows. |
| Q25-07 | P2 · 0, 2 | Open | `npm.cmd run lint` reports six errors and one warning. The browser pulls a limited document list and does not traverse subsequent pages. Some dashboard and stream lifecycle behavior still needs browser checks. | Resolve lint through small component changes and test terminal polling and browser state. Review explicit pagination separately from the fixed API. |
| Q25-08 | P2 · 0, 2 | Open | Run the same local PDF fixture or inspect `benchmark_rag_and_e2e.py`. Historical hosted conditions are incomplete, and current scripts expose benchmark-only scoring and mock conditions. Capacity and quality conclusions are limited. | Preserve the old artifacts. Measure compatible isolated workloads, quality and cold/warm independently. [Performance validation](PERFORMANCE_VALIDATION_REPORT.md) |
| Q25-09 | P2 · 2 | Open | Review the signed upload allocation and `create_budgeted_upload`. Declared bytes and document count differ from actual external Storage usage, especially for an abandoned upload. | Define expiration and reconciliation for allocations, validate both abandoned and successful cases in isolated Storage, and reconcile actual account usage. |
| Q25-10 | P1 · 0, 2 | Open · dependency review | `npm audit` and `pip_audit` reported advisories. Two npm packages carry critical ratings. Python’s 112 reported entries include enabled parsing and auth components plus dev or environment packages. | Triage reachability with the exact image and lockfile, approve compatible updates, rerun both scanners and security regressions. [Audit evidence](SECURITY_AUDIT_REPORT.md) |
| Q25-11 | P2 · 0, 1 | Fixed | Native PostgreSQL rejected `rls_policy_violation` in `test_collection_rls.sql`; it never ran the policy check. The standalone fixture also assumed users had been seeded. | Seed two users inside the rollback and assert the documented PostgreSQL `insufficient_privilege` condition. Native suite passes with the positive and negative branches. Test-only change. |
| Q25-12 | P3 · 0, 2 | Open | Documentation and source still carry historical descriptions, including a local embedding config field and hard-coded example model limits in comments. Ruff recorded 222 initial findings. | Mark legacy configuration and historical values clearly, and review lint and docs changes independently. |
| Q25-13 | P2 · 0, 2 | Open | The repository lacks a broad automated regression workflow. Existing GitHub Actions coverage centers on a Qdrant health workflow. | Add a reviewed CI gate around offline backend tests, types, lint, SQL migrations and redacted dependency reports, with free runner limits. |

## Remediation details and rollback

1. `document_service.list_documents` slices the lookahead before selecting the last visible row. `document_repository.list_documents` parses the timestamp and optional UUID, enforces a time zone, sorts by both keys, and uses an OR predicate for rows strictly after that pair in descending order. The user equality filter remains active. Clients should round-trip the string. Timestamp-only input remains accepted and cannot resolve equal timestamps. There is no schema migration. Reverting both functions reintroduces the original bug and clients should restart pagination with no stale cursor when rolling back.
2. `benchmark_request_path.py` names cold keys by route and scenario. The first SSE content frame sets the timestamp once. All latency and throughput calculations retain the earlier fixture delays and four warm batches. Rollback affects evidence collection only.
3. `benchmark_ingestion_queue.cjs` now provisions claim-aware `auth.uid()` and the local authenticated permissions needed by the isolated collection test. The SQL test’s exception handler recognizes only the policy-level error, so unexpected success fails the test. No production policy or migration changed. Reverting either file removes the added audit coverage.
4. `audit_worker_smoke.py` starts a loopback-only fixture and the existing CLI with a deliberately minimal child environment. It checks that successful finish references indexed point IDs and that the invalid PDF records a non-retryable code. Removing this harness affects audit coverage only.

The [test report](TEST_REPORT.md) preserves pre-fix failures and runs. No dependency, model, authentication, RLS policy, provider billing or production configuration change was made.
