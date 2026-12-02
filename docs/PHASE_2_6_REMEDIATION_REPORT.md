# Phase 2.6 security remediation and runtime verification

Date 2 December 2026.

**Phase 3 decision · NO-GO.** The conversation authorization fix and database guard passed local regressions. The verified Vercel deployment record is for the previous commit. Full fidelity with the hosted service stack, deployed quota and billing, and remaining dependency checks are release conditions. No production changes were made.

## Before remediation

Authentication verifies the JWT and gives the API the caller's server-side identity. Authorization uses that identity to decide which objects the caller can act on. A UUID identifies an object. It does not establish permission to use it.

Supabase RLS can restrict queries issued as an ordinary authenticated user. The FastAPI repositories use the backend service role, so each privileged query must explicitly enforce the relevant tenant boundary. The original conversation write checked the caller's own conversation identity but accepted its document reference without resolving ownership. A later metadata join followed that reference. A frontend filter cannot protect an API that accepts requests independently of the UI.

```mermaid
sequenceDiagram
    participant Browser
    participant API as FastAPI
    participant DB as PostgreSQL via service role
    Browser->>API: Create or list conversations
    API->>API: Verify identity
    API->>DB: Write or read the caller's conversation
    Note over API,DB: Referenced document ownership was unchecked
    DB-->>API: Conversation and joined document metadata
    API-->>Browser: Conversation response
```

The pre-fix FastAPI regression reached a stub that rejects any unchecked write. The route returned **500** where **404** was expected, and the stub prevented database persistence. That evidence reproduces the missing guard at runtime without querying private data or observing a production disclosure.

## After remediation

```mermaid
sequenceDiagram
    participant Browser
    participant API as FastAPI
    participant DB as PostgreSQL via service role
    Browser->>API: Conversation request and signed identity
    API->>DB: Resolve owner and current document state
    alt Scope missing or unavailable
        API-->>Browser: Generic 404 or an empty filtered list
    else Scope authorized
        API->>DB: Write with same-owner foreign key or read a scoped join
        DB-->>API: Authorized metadata
        API-->>Browser: Conversation or authorized SSE stream
    end
```

- `require_owned_document` reuses the document repository's owner predicate. A missing, foreign or deleting document produces a uniform 404 before a conversation write. Invalid UUIDs, injected request identities and unsupported document arrays fail request validation. The existing chat API accepts one explicit document.
- `_visible_conversations` scopes the conversation and its embedded document in one Data API request. The parent query has an owner predicate. The embedded query independently has the same owner and deletion predicates. An unavailable linked document results in a hidden legacy conversation. An unbound conversation is still visible to its owner.
- `send_message_stream` uses the stored document for a bound conversation. It refuses a mismatched explicit ID before saving content or entering RAG. Unbound conversations can use an owned explicit document or the existing owner-scoped search. Retrieval separately rechecks the ready generation before a cache or vector lookup.
- `get_citations_for_messages` filters the citation, document and chunk by owner. It requires document/chunk agreement and restricts bound conversations to their document. Existing preview and ingestion endpoints retain their owner checks.
- The additive foreign key on `(document_id, user_id)` guards future relationship writes even when the service role bypasses RLS. It keeps the existing document-only nulling behavior on deletion. `NOT VALID` avoids rewriting or rejecting the migration because of historical records. Existing invalid links are filtered at read time.
- Native PostgreSQL verified correct owner inserts, rejection under both service and authenticated roles, support for unbound conversations, and retention of a conversation after its document is removed.

### Historical data and rollback

Before any approved release, use a read-only owner reconciliation in the target environment. Count conversations with a non-null document link whose joined document is missing or belongs to a different user. Review the count privately, without dumping conversation content or names. A separately approved data repair can detach invalid links and validate the constraint. Do not automatically show or recover affected histories. Check the index build and foreign-key lock against the rollout window.

For rollback, keep the owner-scoped query and API guard in the rollback release. Leave the additive index and constraint in place if the application rollback supports them. Removing them is a separately approved database change. Rolling back to the original API reopens the ownership defect and should be avoided. Browser fixture and benchmark changes have no runtime schema effects. The page-boundary correction applies to newly generated chunks. Previously indexed files require a separately approved reindex if their page provenance needs repair.

## Runtime verification

The harness combines the actual FastAPI ASGI app, real signed JWT validation, real Python worker processes, PyMuPDF, PostgreSQL 19, and disk-backed Qdrant Local. A loopback adapter maps a limited Data API contract to native PostgreSQL. Object Storage and Gemini use deterministic HTTP fixtures. The official Qdrant daemon download succeeded, but Windows returned WinError 4551 before executing it. The managed application-control policy was left in place. The fallback tests verify actual vector operations in Qdrant Local. Qdrant server and real Supabase HTTP service behavior remain open.

The 15-second lease used real database time. The runner ended the active worker process tree and started two competitors. Its in-process vector adapter records point writes before withholding the test response. The same job ID remains after repeat registration. A different attempt token is required for recovery, and late finish under the old token fails. The final vector-generation pointer, relational chunks and exact physical counts are checked independently.

| Termination boundary | Time from process death to READY | Total attempts | Points at crash | Points before cleanup | Points after cleanup |
|---|---:|---:|---:|---:|---:|
| before parsing | 17.898 s | 2 | 0 | 2 | 2 |
| during embedding | 15.542 s | 2 | 0 | 2 | 2 |
| during indexing | 21.025 s | 2 | 100 | 201 | 101 |
| before finish | 16.018 s | 2 | 2 | 4 | 2 |

All four jobs reached `ready/completed` and rejected the old attempt's finish. Physical point counts after cleanup matched the logical chunk counts. The partial-indexing run stopped after 100 of 101 points in the first attempt. The replacement published 101 points, and cleanup removed the stale 100. Page-filtered search returned page 101. The local integration run completed with exit 0. An expected connection reset surfaced in the test HTTP server during deliberate process termination.

The design uses a PostgreSQL transaction for the document and its active generation. Qdrant and Storage commit independently. While a document is deleting, the API refuses fresh preview URLs and retrieval ignores the generation. Workers retry vector cleanup out of band. For verification only, the test made cleanup entries eligible early in the disposable database. It did not change the two-minute production safety delay or retry policy. A previously issued signed URL is governed by the provider's expiration and object availability. Real-world signed URL invalidation was not tested here.

The queued-document case showed a 503 after a simulated Storage failure, with the document still deleting and fresh previews denied. Retrying deletion returned 204. Repeated deletion and attempts to retry the deleted job returned 404. Deletion during indexing and a retry after simulated vector cleanup failure both left zero vectors for the deleted documents. The schema retains previously generated chat history when the document link is cleared. Citation and preview access follow the document's lifecycle.

With quotas enabled, the real API and native ledger returned 429 with Retry-After for the exhausted synthetic request window. The next permitted request after resetting the fixture window returned 200. An injected ledger outage returned 503 before any embedding call. Provider fallback and atomic SQL admission passed their respective regression tests. Actual usage reconciliation remains unimplemented and the hosted ledger settings were not read.

The first recovery run exposed page attribution loss: the chunker could hold content from two pages in a buffer stamped with the first page. The new fixture initially expected pages 1 and 2 and got one mixed chunk. The fix flushes on a page change, clears the previous page heading, and retains short nonempty page-scoped text. This keeps provenance tied to chunk boundaries without introducing a new retrieval algorithm.

## Frontend remediation

| Initial finding | Change and reason |
|---|---|
| `app/page.tsx:2` unused icon | Removed the unused import. |
| `ChatHistorySidebar.tsx:60` synchronous effect update | Resolved the fetch from external I/O and tied its result to the current access token. An aborted response cannot repopulate the sidebar. |
| `ChatPanel.tsx:160` synchronous effect update | Tied loaded and streamed messages to their conversation ID. Switching chats hides the previous thread immediately and ignores stale updates for another thread. |
| `DocumentViewer.tsx:34` unsafe `any` and line 84 JSX apostrophe | Narrowed unknown errors, escaped the apostrophe, and tied signed preview state to both document ID and session token. A rejected preview cannot retain a previous document's URL. |
| `utils/supabase/middleware.ts:38` two unsafe `any` values | Narrowed the optional recovery authentication-method metadata at runtime. Existing route checks and redirects are retained. |

## Dependency triage

The frontend registry scan initially reported 2 critical, 5 high and 9 moderate affected dependency nodes. The compatible Next.js 16.3.1 → 16.4.6 update addressed the runtime framework advisories. The lockfile moved cross-spawn 7.0.6 → 7.1.2 and refreshed affected transitive versions within their ranges. The final npm report contains **0 critical, 0 high and 9 moderate** entries. Moderate entries are the Tailwind typography / PostCSS selector parser path and ESLint / TypeScript ESLint / minimatch tooling. The registry-proposed typography change would downgrade the direct package. It was left for separate compatibility review. [Next.js advisories](https://github.com/vercel/next.js/security/advisories) · [cross-spawn Windows advisory](https://github.com/advisories/GHSA-ghv9-86vm-4v8m)

The Python scan from Phase 2.5 covered the development venv, including packages outside the production requirements. The first fresh scan timed out against PyPI. Targeted PyPI records confirmed fixed ranges for PyJWT, certifi and Pillow and candidate versions for optional Docling packages. PyJWT 2.15.1 and certifi 2026.11.20 passed local checks. Pillow 13.0.0 passed the full suite with a temporary overlay and passed PNG/JPEG handling checks. The app dependency minimum now selects Pillow 13, with no runtime dependency on Docling. The optional Docling environment still pins Pillow below 13 and must be upgraded or isolated separately. A fresh lean resolve was consistent, but Windows blocked the fresh cryptography binary at import. The exact deployed Python 3.12 image remains unaudited. Refer to the machine-readable evidence and the [security report](SECURITY_AUDIT_REPORT.md). [PyJWT advisories](https://github.com/jpadilla/pyjwt/security/advisories) · [Pillow advisories](https://github.com/python-pillow/Pillow/security/advisories)

The repeated workstation scan returned 95 advisory entries across 13 packages. It still includes the installed optional environment's Pillow 12.3.0, whereas the staged and tested runtime floor is Pillow 13.0.0. Public version-specific records returned zero entries for PyJWT 2.15.1, certifi 2026.11.20 and Pillow 13.0.0. [Machine-readable results](../apps/api/benchmarks/results/phase_2_6_remediation.json)

## Verification conditions and definitions

- **Local authorization verified.** Source fix, HTTP regressions and native constraints passed. Production application and migration rollout require approval.
- **Worker recovery verified in the local engine profile.** Actual process termination is covered. Re-run with a Qdrant daemon and the real isolated Supabase stack for release fidelity.
- **Authenticated browser contract verified separately from service integration.** The browser executes the actual Next.js app against synthetic wire endpoints. It cannot validate the deployed Auth, Storage or database policies.
- **Deployed accounting remains unverified.** Local estimation and SQL reservations can be tested with a small quota. They do not reconcile actual provider spending. Existing account status, provider rates, and runtime settings require the [operator verification checklist](FREE_TIER_AUDIT.md).

## Final local regression results

- Backend **132 passed, 0 failed or skipped**, 3 warnings, in the offline suite. Statement coverage increased from **63% to 64%**, with 1,596 of 2,513 statements executed. The target of 80% was not reached. Worker loop and quota service still need wider failure-branch coverage. Process, browser, and database runs are tracked separately from this coverage.
- Native PostgreSQL verified four SQL suites, overlapping claims, and atomic quota reservations. One of four competitors received the available reservation. The owner and authenticated role tests ran against a disposable database.
- Frontend ESLint, TypeScript and production build passed. The build reports a Next.js middleware convention deprecation. Playwright 1.65.2 used local Edge with two synthetic accounts and completed all six flow groups. It checked login, upload, queued refresh, failure/retry, terminal polling, preview, chat/SSE, citations, conversation switching, foreign metadata suppression, deletion, logout and simulated session invalidation.
- The PostgreSQL plan and request-path metrics are in the [performance report](PERFORMANCE_VALIDATION_REPORT.md). The database list reads remain one call. Single-document creates add one owner-scoped read. Browser load-more navigation is still absent. The paginated API is verified separately.

## Files changed in this phase

| Area | Files |
|---|---|
| API authorization and parser | `apps/api/app/api/v1/endpoints/chat.py`, `apps/api/app/repositories/conversation_repository.py`, `apps/api/app/repositories/citation_repository.py`, `apps/api/app/schemas/chat.py`, `apps/api/app/ai/chunker.py` |
| Backend regressions | `apps/api/tests/api/test_conversation_scope.py`, `apps/api/tests/api/test_chat_persistence.py`, `apps/api/tests/api/test_chat_sidebar.py`, `apps/api/tests/ai/test_chunker.py` |
| Database | `supabase/migrations/20261202043310_constrain_conversation_document_owner.sql`, `supabase/tests/test_conversation_scope.sql` |
| Frontend state and lint | `apps/web/app/page.tsx`, `apps/web/components/ChatHistorySidebar.tsx`, `apps/web/components/ChatPanel.tsx`, `apps/web/components/DocumentViewer.tsx`, `apps/web/utils/supabase/middleware.ts` |
| Dependency changes | `apps/api/requirements.txt`, `apps/web/package.json`, `apps/web/package-lock.json` |
| Integration and artifact | `apps/api/benchmarks/benchmark_ingestion_queue.cjs`, `apps/api/benchmarks/verify_runtime_recovery.py`, `apps/web/tests/phase_2_6_browser.mjs`, `apps/api/benchmarks/results/phase_2_6_remediation.json` |
| Documentation | This report, `SECURITY_AUDIT_REPORT.md`, `REQUIREMENTS_TRACEABILITY_MATRIX.md`, `TEST_REPORT.md`, `PERFORMANCE_VALIDATION_REPORT.md`, `FREE_TIER_AUDIT.md`, `BUG_AND_TECHNICAL_DEBT_REPORT.md`, `PHASE_3_READINESS_REPORT.md`, `LEARNING_LOG.md`, `API_SPEC.md`, `DATABASE_SCHEMA.md` |

[Gate and decision](PHASE_3_READINESS_REPORT.md) · [Verification matrix](REQUIREMENTS_TRACEABILITY_MATRIX.md) · [Test commands](TEST_REPORT.md) · [Performance evidence](PERFORMANCE_VALIDATION_REPORT.md) · [Engineering lessons](LEARNING_LOG.md)
