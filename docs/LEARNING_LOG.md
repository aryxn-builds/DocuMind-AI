# DocuMind AI 2.0 learning log

## Phase 2 security triage and authenticated browser closure

A CVE identifies a published vulnerability. Trivy matches installed version and component identifiers against its advisory database. A single Debian source package can produce several binary packages, so one advisory can appear across several rows. An SBOM lists those components and versions for a particular image. Severity describes the potential impact under stated conditions. Practical exposure also depends on use, permissions, configuration and data flow. A transitive dependency arrives through another component. Its code can still be reached through that component. A missing patch only describes current package availability.

VEX communicates whether a specific advisory affects a specific product or remains under investigation. A release exception would require human approval, an owner, reasoning for the exact image and package, compensating controls, a review date and expiration. The high findings remain visible and the container policy is unchanged.

The container build removes the unused mount command with APT and pins a patched pip. The runtime still uses Debian and Python 3.12, with non-root UID 10001. A normal Docker volume is mounted by the container runtime outside the app process. The pip upgrade changes build and CI tooling, while application imports and dependencies are verified in the rebuilt candidate. Keeping TLS and OS shared libraries preserves normal runtime behavior. Container policy covers its packaged code. Application-side authorization has separate cross-user tests.

The browser replay launches Next.js and two isolated Chromium contexts. Disposable Supabase creates synthetic users and issues sessions through the real login form. A real signed PUT writes the PDF to test Storage. The packaged API registers it, the independent worker updates progress and real Qdrant indexes each page. The browser captures the SSE completion and uses the saved conversation link after refresh. The second user opens the same document and conversation links and must receive denials. A citation click checks the viewer's PDF page target independently of the stored citation page. Only stage names and exception classes leave the runner as browser diagnostics. A fixed fixture progress delay gives Chromium a chance to observe the worker's in-progress state without stalling the normal worker path. [Container triage](SECURITY_AUDIT_REPORT.md#final-phase-2-container-triage)

## Targeted Linux chat and container remediation

The authorized request wrote a user message, analyzed the question, resolved ready vector generations within the user's document scope, retrieved Qdrant chunks, loaded optional document summary/metadata and recent messages, and then updated the conversation's title and timestamp. That last step uses a PostgREST PATCH before the AI gateway. The historical CI fixture inherited Python's HTTP handler with no PATCH method. It returned HTML and HTTP 501 before forwarding the request. With the same client library, the old handler reproduced `APIError.code == "501"` on a synthetic update. The repaired handler forwarded the original body and owner-scoped filter and returned HTTP 200 in the fixture regression. An actual PostgREST error code was absent in the original proxy response because the request never reached PostgREST.

- `Fixture.handler` registers PATCH with its existing request reader. `LiveFixture.handler` passes the request to the disposable PostgREST and forwards the selected response headers. The client and schema can keep the same query. Changing database grants or deleting the conversation update would change the product without repairing the proxy.
- `chat_stage` times specific boundaries and logs fixed field names, an exception class, a validated code, and status when known. The existing ASGI request ID joins the response header, request timing and chat stage diagnostics without identifying a user. SQLSTATE is the database's five-character error identifier. PostgREST also uses `PGRSTnnn` codes for API-layer errors. Raw exception messages, payloads, keys, credentials and signed URLs stay out of diagnostics. A missing document summary is optional. A failed ownership check for a cited chunk propagates as a failure.
- `inspect_tenants` tests a real owned chat, a page-specific source, persisted messages/citation and refetched history. It also injects a conversation update failure and checks that the stream gives a generic error without `[DONE]`. The recovery replay runs separately, and either group's failure fails CI.
- The base image supplies Python and Debian filesystem layers. A digest is a content identifier. The selected digest pins the starting base, while Debian security updates and floating Python requirements can change at rebuild time. The pip and Debian inventories show what actually shipped. An SBOM lists component identities and versions. A CVE identifies a published vulnerability, and exploitability depends on the installed package and how the app uses it. Removing graphics packages reduces attack surface by removing code and transitive dependencies. Build tools and test dependencies are unnecessary for a deployed runtime. A non-root runtime reduces process privileges, and the startup shell hands termination signals to Uvicorn through `exec`.
- This replay uses public standard GitHub runners and only disposable local containers. Reverting the isolated feature commit would restore the old packages and reproduce the CI proxy defect. Neither rebuilding nor pushing applies a production migration.

Interview prompts. Why can HTTP 200 hide an SSE failure? How can a correlation ID locate a failing operation without linking logs to a customer? How do the base digest, candidate digest and SBOM answer different supply-chain questions?

The final replay demonstrated why a negative quota test needs a real owned document and an uncached query. Bypassing admission could otherwise still make zero embedding calls because no valid data is visible. Both rejected requests now use the same kind of data a successful request uses. The final artifact also joins chat-stage logs to the request timing ID and keeps the candidate scan findings visible even when functional integration passes.

## Stable publication and Linux integration

A local worktree has separate files and a separate index but shares history and remote metadata. Committing the stable index preserved the experimental changes. Pushing advanced only the feature ref. Vercel and GitHub Actions respond independently to that ref. Vercel's exact exclusion blocks a hosted frontend deployment. Actions can still start ephemeral, local Supabase and Qdrant containers on a standard runner.

The first real-service replay exposed that a mock LLM used by both the worker and chat can change indexed chunk counts. The fix made the chat response conditional and preserved the physical page assertion. The next replay reached authenticated streaming and failed at completion. The final run counted one error event and zero calls to the chat fixture. That puts the observed failure before chat generation and leaves the precise backend operation open. Reporting only allowlisted error categories helps locate the failing boundary without leaking documents or credentials. A successful Git push leaves these integration checks and candidate package findings to resolve before any production decision. [Published branch integration evidence](PHASE_2_7_INTEGRATION_REPORT.md#published-branch-integration-evidence)

## Final publication blocker review

A Git worktree separates checkouts and staging indexes while preserving the same commit ancestry. The stable worktree keeps Phase 2.7 application code and the manual Linux runner. The original Phase 3 checkout still contains its uncommitted experiments.

Removing a file from a candidate changes its future tree, while the old blob remains reachable through ancestors already on the remote. We inspected the legacy PDF without printing it, found that no automated test depended on it, and excluded it and the manual script from the stable candidate. Gitleaks checked for known secret patterns, while the file history and callers established what it could safely be excluded from. GitHub authentication is now verified. Branch-driven deployment settings still need evidence before push. [Verification and dashboard checks](PRE_PUSH_VERIFICATION_REPORT.md#final-blocker-resolution-follow-up)

## Pre-push audit

The working tree contained two phases and the Git index was empty. The audit tested both phases locally without turning them into one remote commit. The next stable snapshot needs explicit staging and a scan of the staged content. The public history scan and working-tree scan returned zero detected secrets. A tracked PDF with credential language still required provenance review, illustrating why a pattern scanner and a document inventory answer different questions.

A Git ref update can also trigger a preview with hosted environment variables. The local tests establish application behavior in fixtures. Before publishing, verify branch-specific deployment settings and keep the actual Supabase/Qdrant job on the disconnected CI path. The [verification report](PRE_PUSH_VERIFICATION_REPORT.md) records the commands, 69% coverage, worker measurements and five separate gate decisions.

## Isolated Linux CI follow-up

| Mechanism | How it works in DocuMind |
|---|---|
| GitHub runner and manual trigger | GitHub allocates an Ubuntu VM for one dispatched job. The guard requires a marked public sandbox and excludes the production-linked repository. Standard public runners, a 25-minute cap and three-day artifact retention bound usage. |
| Ephemeral containers | Supabase CLI starts Auth, PostgREST, Storage and PostgreSQL. Auth issues JWTs and publishes keys for FastAPI. PostgREST maps HTTP roles to database policies and invokes queue RPCs. Storage signs access to private objects. The VM and Docker state are disposable. |
| Server versus unit test | The separate Qdrant process accepts actual HTTP connections and manages its own indexes. Embedded Qdrant is useful for filter logic. The CI replay exercises storage, parser, queue and vector consistency together using deterministic provider replies. |
| Fault injection | The proxy pauses before parsing, during embedding, after a real 100-point batch and before publication. Killing a real worker lets the lease expire. A replacement claims the job, and stale point counts and finish rejection show whether recovery preserves the published generation. |
| Immutable identity | The Git SHA identifies source. The image ID and manifest digest identify assembled bytes. A mutable base and package ranges can change between builds. Match the scanned candidate digest with the hosted artifact before using scan evidence for release. |

The workflow and evidence sections are described in the [integration report](PHASE_2_7_INTEGRATION_REPORT.md#isolated-github-actions-workflow-follow-up). The real-service run remains pending.

## Phase 2.7 · Infrastructure and release evidence

| Interview question | DocuMind example and trade-off |
|---|---|
| What does an actual vector daemon test prove? | `QdrantService._initialize` creates a shared client per process. A separate server can accept competing connections, manage payload indexes and interrupt a real request. The embedded run checks filters, IDs and cleanup but leaves that transport behavior open. Linux CI combines reproducibility with startup time and runner usage. |
| Why run both native PostgreSQL and real Supabase? | The native harness exercises RLS predicates, constraint checks and lease transactions. The full stack checks if GoTrue's issued JWT fits `get_current_user`, if PostgREST exposes RPCs and resolves the named FK, and if Storage actually honors signed URLs. |
| Why install a constraint before validating it? | PostgreSQL guards new links immediately and gives the operator time to inspect legacy rows. The synthetic migration test proves validation fails on an old mismatch and passes after detachment. A real thread may already contain wrong-document text, so review or quarantine before making a detached thread visible. |
| How can a reindex preserve citations? | `ingestion_finish` publishes a generation pointer. It carries an attempt identity, and an explicit version is needed to identify the chunker. The generated PDF verified page 3 stays page 3 across a blank page. Retaining old SQL chunk IDs preserves the rows referenced by historical citations while shadow generation checks protect live retrieval. |
| Why scan the built image? | `apps/api/Dockerfile` resolves packages from Python and the OS at build time. Source review finds settings such as the missing `USER`. The image scanner checks what was actually installed and any sensitive content copied into layers. The host image digest connects those findings to the release. |
| What happens to a quota reservation after cancellation? | `reserve_provider` records a pre-call estimate. Closing SSE frees the stream lease, while the reservation is retained even if observed tokens are fewer. Charging the estimate conservatively limits work. Exactly-once reconciliation needs reliable completion usage and a policy for ambiguous failures. |
| What does zero incremental cost prove? | No paid resource was added. A Free plan label or READY build leaves actual usage, enabled add-ons, overages and provider token limits open until account settings are matched to the running app. |

[Practical checks, limitations and rollback](PHASE_2_7_INTEGRATION_REPORT.md)

## Phase 2.6 · Security remediation and runtime verification

The [remediation report](PHASE_2_6_REMEDIATION_REPORT.md) shows the before and after data flow. Read the code, then compare what each layer of testing established.

1. **What is broken object-level authorization?** The server knows the caller's identity but fails to check access to a referenced object. In `chat.py`, the old create route passed the document reference to a privileged insert directly.
2. **Why isn't a UUID enough?** IDs can appear in URLs or logs. The owner predicate in `require_owned_document` determines access even when someone knows the ID.
3. **Why does the service role change the trust boundary?** It can bypass RLS. `_visible_conversations` needs one predicate on the conversation and a separate one on the referenced document.
4. **Why return a generic 404?** Missing, foreign and deleting resources look alike to the caller, so the response does not disclose existence.
5. **What does the composite FK guarantee?** Every new document link matches both primary ID and owner. It restricts all writers, including privileged writers and clients that do not use FastAPI.
6. **Why use `NOT VALID`?** It enforces future writes without rewriting existing rows. Legacy remediation and later validation require a reviewed operation. The API already withholds invalid relationships.
7. **Why scope citation reads again?** A valid conversation can contain older references. `get_citations_for_messages` independently checks the document and chunk and drops mismatches.
8. **Why authorize before streaming?** A rejection can use normal HTTP semantics before sending SSE headers, saving a message or calling retrieval.
9. **What can a write-boundary regression prove without a leak?** A guarded test double establishes whether untrusted input reaches the privileged operation. It can fail before data is stored or returned.
10. **How does a worker crash test differ from throwing an exception?** An actual killed process cannot run its ordinary cleanup or acknowledge the job. The recovery test makes PostgreSQL wait for the real lease and creates a new claim.
11. **Why measure physical vectors and logical chunks separately?** A new generation can be published while stale vectors remain on disk. The recovery harness checks both counts and the cleanup task, so storage usage regressions are visible.
12. **What does a browser fixture miss?** It proves the actual UI, session handling and rendering contract with synthetic responses. It leaves real provider behavior, row policies and network outages for full-stack tests.
13. **Why tag browser state with its resource or session?** A late response from a previously viewed conversation or signed document preview cannot overwrite the current selection. The sidebar and preview check the current session before displaying stored data.
14. **Why flush the chunk buffer at a page boundary?** The first block stamps the chunk's page. Mixing text from other pages makes Qdrant page filters and citations inaccurate.
15. **Why distinguish fixed-window quota rejection from billing assurance?** The app can reject concurrent reservations before provider calls. The provider decides which calls, tokens and windows count for billing.
16. **What is the purpose of dependency reachability triage?** An advisory on a public server dependency deserves different treatment from a lint-only path. Test the exact resolved release image and compatible upgrade.
17. **Why compare a joined query with the old query on identical data?** It isolates the authorization cost from unrelated infrastructure, network, cache and model changes.
18. **What should a rollback preserve here?** Keep server authorization and the same-owner constraint. Reverting them together can restore the vulnerability.

## Phase 0 · Audit and design · 1 December 2026

| Concept | Practical application and trade-off | Code to read |
| --- | --- | --- |
| Request tracing and trust boundaries | Follow identity from the Next.js session through bearer authentication, repositories and signed URLs. Row ownership and ownership of the referenced object need independent enforcement when privileged credentials are involved. Caller-JWT operations constrain access but require correct grants and policies. | [Auth dependency](../apps/api/app/core/security.py#L23) · [Storage service](../apps/api/app/services/storage_service.py#L34) · [RLS policies](../supabase/migrations/20260815000000_initial_schema.sql#L155) |
| Durable state and execution | A database record survives restart. Execution survives restart when another worker can discover it, claim it and resume safely. Leases enable recovery and may repeat work. Fencing prevents a stale owner from committing; idempotency makes retries converge. | [Register](../apps/api/app/services/document_service.py#L159) · [Job claim](../apps/api/app/repositories/job_repository.py#L83) · [Proposed design](SYSTEM_DESIGN.md#durable-ingestion-and-publication) |
| Atomicity and reconciliation | A PostgreSQL transaction can commit document and job state together. Storage, Postgres and Qdrant lack a shared transaction. A ready-generation pointer controls visibility while cleanup reconciles external side effects. Keeping previous generations uses disk and preserves recovery options. | [Current publish flow](../apps/api/app/ai/processing_orchestrator.py) · [Vector upsert](../apps/api/app/ai/qdrant_service.py#L220) |
| Resource and provider admission | A central ledger reserves estimated cost before the request. Atomic counters limit parallel callers even when there are multiple processes. Conservative reservations may decline work earlier than a provider would and preserve headroom. | [Gateway](../apps/api/app/ai/gateway.py#L44) · [Embedding](../apps/api/app/ai/embedding_service.py#L142) · [Quota design](SYSTEM_DESIGN.md#quota-policy) |
| SSE and latency boundaries | A stream can return HTTP 200 before generation succeeds. Distinguish response headers, first content, final completion and persistence. Model TTFT omits retrieval and client transport time. Sync network calls on an async path may stall other work. | [SSE endpoint](../apps/api/app/api/v1/endpoints/chat.py#L106) · [Client parser](../apps/web/components/ChatPanel.tsx#L46) · [Legacy benchmark](../apps/api/benchmarks/benchmark_rag_and_e2e.py#L145) |
| Retrieval evaluation | Give the system only the user-visible authorization scope and label relevant evidence ahead of the run. Recall uses the count of relevant evidence items. Hit rate checks whether any relevant item appears. Answer citations need a separate support check. Honest labels take manual effort. | [Current scorer](../apps/api/benchmarks/benchmark_retrieval.py#L127) · [Evaluation](EVALUATION.md) |
| Percentiles and capacity | p50 summarizes the middle sample and p95 the 95th percentile. A low p95 on `/health` covers little of a full RAG path. Change one variable per test and include errors, offered load and queue age. | [Health implementation](../apps/api/app/main.py) · [Measured baseline](PERFORMANCE.md) · [Experiment design](SCALABILITY.md) |

### Interview questions and answers

- **Why can a job stay stuck when its row is present?** The process that held its callback can disappear. A separate consumer needs to discover eligible jobs and recover expired claims using durable metadata.
- **How do you prevent two workers from publishing one document after a timeout?** Make claim and completion conditional on a lease fence. Each claimant writes to isolated staging and only the active claimant can publish the generation pointer.
- **What gap remains when RLS checks `user_id` on a document?** A privileged API can use a resource pointer stored on that row. The API or database must establish that the referenced object and related rows belong to the same owner.
- **Why reserve quota before a provider call?** Multiple replicas can read the same available balance and oversubscribe it. The reservation transaction accounts for in-flight calls before any replica sends a request.
- **How would you defend a claim that hybrid retrieval improved quality?** Freeze a corpus and relevance labels, compare dense and hybrid runs with identical authorized scopes, then report recall, ranking, latency, and the error categories that changed.
- **What does a fast in-process health benchmark tell you?** It measures application dispatch and liveness response overhead under the test harness. Measure live SSE, worker throughput and downstream resource usage separately to estimate capacity.

Add one entry per implemented phase. Record the motivating problem, flow, alternatives, code and schema references, failure handling, test results, matched before/after measurements, rollback, remaining debt, and interview questions with answers. [Roadmap](UPGRADE_ROADMAP.md)

## Phase 1 · Durable document ingestion

**What changed.** FastAPI records jobs through PostgreSQL transactions and a separate Python supervisor owns execution. Attempt leases, stage tracking, deterministic vector IDs and a published generation prevent duplicate results from appearing. The dashboard supports retry and cancellation and reads persisted state. No broker or provider was added to the runtime. [Before/after diagrams and function walkthrough](INGESTION_ARCHITECTURE.md) · [Verification](PERFORMANCE.md) · [Recovery and rollback](DEPLOYMENT.md#cutover-rollback-and-recovery)

### Read the critical paths

| Code | What to study |
| --- | --- |
| [Document service](../apps/api/app/services/document_service.py) | `register_document` gets tenant identity from the route, checks the file reservation and Storage metadata, then uses one RPC. If the response is lost, repeating the API call returns the durable job ID. |
| [Queue migration](../supabase/migrations/20261201164249_durable_document_ingestion.sql) | `ingestion_claim` filters by state and deadline, locks an available document, guards per-user capacity, and saves a fresh attempt token. The staged writes can proceed outside the database transaction. `ingestion_finish` takes the same lock order and commits publication and acknowledgement together. |
| [Worker supervisor](../apps/api/app/ingestion_worker.py) | `run_worker` manages child count, lease renewal, timeout and SIGTERM. `execute_job` hands off to the existing pipeline, and `classify_failure` and `retry_delay` produce a safe outcome with finite retries. |
| [Orchestrator](../apps/api/app/ai/processing_orchestrator.py) | `run` verifies the stored object, records stage boundaries, derives UUIDv5 point IDs, checks the lease before Qdrant batches, and publishes through the fenced RPC. |
| [Retrieval service](../apps/api/app/services/retrieval_service.py) | The published generation filter makes PostgreSQL the read-visibility authority during cross-store inconsistency. Legacy ready documents still use their old vectors. |
| [Dashboard](../apps/web/components/DocumentDashboard.tsx) | Only active visible jobs require polling. Retry and cancellation use authenticated actions, and the spinner represents unknown fractional progress. |

### Interview questions and answers

1. **What is a work queue?** It is a record of requests that a consumer can execute later. It lets the upload API respond after accepting a job while the worker carries out the slow pipeline.
2. **What does “durable” mean here?** A committed job lives in PostgreSQL independently of API and worker processes. A future worker can discover an eligible row after restart.
3. **Why put a job in the same transaction as the document update?** A crash between separate calls could leave a queued document with no dispatch. One commit makes both state changes visible together.
4. **When would a transactional outbox help?** It helps when the destination broker is separate from the database. The database commits an event record and a dispatcher forwards it, with duplicate protection at the consumer.
5. **Why use the existing table instead of PGMQ?** The table already stores the lifecycle, works with plain PostgreSQL and needs no verified extension. PGMQ offers queue primitives and archival that could be adopted after compatibility testing.
6. **How does a Redis queue differ?** Redis offers efficient in-memory operations and can persist them depending on configuration. A separate Redis queue requires cross-store publication and recovery alongside the PostgreSQL document transaction.
7. **What does `SKIP LOCKED` do?** A claim skips rows locked by other transactions. Workers can claim different documents without waiting for the first eligible row. Ordering becomes best-effort under contention.
8. **Why use a per-user advisory lock?** Row locks on two different documents cannot prevent two workers from simultaneously exceeding an owner-wide capacity limit. The advisory lock serializes that owner's count-and-claim step for the transaction.
9. **What is a visibility timeout?** It is the interval during which an active claim excludes other consumers. PostgreSQL makes the job eligible again when the lease expires.
10. **What does the heartbeat do?** It renews the current lease while the job still holds the correct token. The supervisor can renew while the child spends time in native PDF or network code.
11. **How does fencing differ from a lock?** A fence is a value checked by a later write. An expired worker with an old token cannot publish even if it wakes up after another worker claims the row.
12. **Why can the pipeline run more than once?** A child can finish a remote write and crash before acknowledging the job. The queue needs to recover by allowing a new attempt.
13. **How do deterministic point IDs help?** Repeating the same attempt and chunk position yields the same UUID, so an upsert replaces the point. Distinct attempts get distinct generations.
14. **When is a job acknowledged?** After Qdrant confirms vector writes, PostgreSQL commits relational chunks, the publication pointer, and job completion in one transaction.
15. **How do you reconcile PostgreSQL with Qdrant?** PostgreSQL determines visibility. A durable cleanup instruction identifies an abandoned generation or deleted document so a worker can remove its vectors safely later.
16. **Why record job stage separately?** Lifecycle status decides eligibility, retries and terminal states. Stage reports progress through the pipeline. Keeping them separate prevents parsing or embedding labels from breaking the queue's recovery logic.
17. **What does exponential backoff with jitter achieve?** It lengthens delays across attempts and spreads workers out after a shared failure. This reduces retry storms and respects provider cooldowns.
18. **What is the dead letter in this implementation?** It is the retained terminal failed job, with an error code and attempt count. An authorized user can create a new job to retry after the cause is addressed.
19. **Why use an OS process for an attempt?** A process has separate memory and can be terminated when parsing or SDK calls hang. Threads share process memory and cannot be stopped safely by Python while executing arbitrary code.
20. **How do you cancel processing safely?** Change the state under the document lock and invalidate the lease. The child stops on renewal or the next stage, and an already-sent vector write stays unpublished.
21. **Why poll instead of using SSE for processing status?** Ingestion stages change infrequently and the database already contains the state. Polling during visible active work avoids holding a connection solely for progress. Chat still streams with SSE.
22. **Why do multiple SQL consumer lanes not establish ingestion capacity?** The SQL benchmark skips PDF CPU work, storage, model calls, vector indexing, and HTTP. Measure the complete pipeline separately before choosing replica counts.
23. **What can go wrong if you scale only the API?** The queue can accept registrations faster than workers can process them. Watch oldest job age and worker contention before interpreting API latency alone.

## Phase 2 · Performance and resource controls

Read the [bottleneck report](PERFORMANCE.md#phase-2-bottleneck-and-verification-report), [cache and quota architecture](ARCHITECTURE.md#phase-2-performance-path), and [configuration and rollback](DEPLOYMENT.md#phase-2-configuration-and-rollback) alongside the code.

1. **What is p95 latency?** Ninety-five percent of observed requests took that long or less. It exposes slow experiences that an average can mask.
2. **What does p99 add?** It gives a view into the slowest one percent. Small samples give an unstable estimate at that percentile.
3. **What is request TTFT?** It measures elapsed time from request start to the first visible answer token or content frame.
4. **How is generation TTFT different?** It starts at the provider attempt, after authorization, retrieval and prompt assembly.
5. **Why separate cold and warm requests?** Initial setup and misses incur work that repeat requests can avoid, so mixing them obscures what changed.
6. **What is cache-aside?** Read the cache first, compute missing data from the source, then store eligible results for later reuse.
7. **Why cache query vectors here?** The same query under the same embedding model gives reusable input to live retrieval. The cache stores no source documents or query answers.
8. **Why include the user in the cache key?** Even a query embedding may represent private text. Tenant scoping avoids sharing the derived vector across users.
9. **How is deletion respected with a warm key?** The app looks up current ready document scope before touching the cache and filters Qdrant on that scope and generation.
10. **What invalidates an embedding-model change?** A model/version key change makes old values unreachable. TTL removes the old values later.
11. **What is TTL?** The period after which a cached value expires. It bounds how long inactive values remain reusable.
12. **How does LRU eviction work?** Once capacity is reached, discard the least recently used entry. A hot entry still follows the TTL.
13. **What is a cache stampede?** Many callers miss the same key and repeat expensive work. A bounded lock stripe makes same-key callers wait for one computation in each process.
14. **Why can a cache make latency worse?** A remote miss adds a network round trip to the computation, and serialization or lock contention can dominate small saved work.
15. **Why does a Valkey outage not stop retrieval?** It holds an optional derived value. The bounded embedding path can recompute it when the cache is unavailable.
16. **Why does a quota database outage reject work?** It controls permission to spend shared resources. Continuing without a reservation would undermine the cap.
17. **What is an event loop?** It schedules coroutines and other callbacks. One synchronous network wait can stall unrelated coroutines on that loop.
18. **When should you use threads?** Threads let synchronous I/O wait without blocking the loop. Limit the thread count so waits cannot grow without bound.
19. **How does the GIL affect CPU-bound work?** Python threads can contend for interpreter execution. Separate worker processes have independent interpreters and are separately terminable.
20. **What does HTTP keep-alive save?** Reusing an established socket avoids repeated TCP and TLS handshakes.
21. **What is pool exhaustion?** Every available connection is in use. A finite pool acquisition timeout bounds how long callers wait.
22. **What is admission control?** Check resources before accepting expensive work. Return a controlled busy response when the work cannot start safely.
23. **How does a fixed-window limiter work?** Compute the bucket as floor of seconds divided by the window width. Atomically compare the bucket total plus the new charge against the ceiling.
24. **What can happen near a window boundary?** A client can exhaust two adjacent buckets in a short span. Sliding windows smooth that burst with more tracking.
25. **How does a token bucket differ?** It refills credits continuously up to a maximum and spends credits per request, so burst capacity and long-term rate are separately tunable.
26. **Why lock quota rows in consistent order?** Competing reservations touch common counters. A consistent order reduces deadlock risk and lets the transaction decide the complete charge.
27. **Why are estimated input and actual billed usage separate?** Tokens depend on provider tokenization and policy. Estimates provide headroom and upstream usage can inform calibration.
28. **What does a circuit breaker do?** Repeated failures or a provider throttle temporarily remove an unhealthy upstream from routing. Exponential cooldown and jitter reduce synchronized retry bursts.
29. **Why stop provider fallback after content begins?** Concatenating two model streams can give contradictory output. The client gets one explicit interruption instead.
30. **What is a composite B-tree index?** It sorts rows by several keys in sequence. A conversation/time index helps retrieve recent history, while extra indexes add storage and write work.
31. **What is HNSW and why keep it unchanged here?** It is a graph-based approximate nearest-neighbor index. Changing search depth or vector precision can trade recall for speed and needs a representative real Qdrant benchmark.
32. **Why batch SSE updates in the browser?** Several complete frames can arrive in one read. One state update per read reduces repeated array copies and renders without delaying the next read.

## Phase 2.5 · Implementation audit

[Audit walkthrough](PHASE_0_1_2_AUDIT.md) · [Tests and failure scenarios](TEST_REPORT.md) · [Benchmark interpretation](PERFORMANCE_VALIDATION_REPORT.md) · [Readiness](PHASE_3_READINESS_REPORT.md)

| Concept | Where to look | What the evidence means |
|---|---|---|
| Transaction and lease | `ingestion_enqueue`, `ingestion_claim` and `ingestion_finish` in the durable migration | The native database test proves commit and fencing under real row locks. It cannot time recovery across external services. |
| Worker and protocol integration | `run_worker`, `execute_job` and `audit_worker_smoke.py` | Starting the CLI exercises process spawning, configuration and real SDK serialization. A loopback test can validate a service contract even when real provider behavior is unavailable. |
| Generation isolation | `ProcessingOrchestrator.run` and `RetrievalService.search` | The worker labels vectors with the attempt. A visible generation changes only on successful finish. Cleanup still matters for the disk quota. |
| Tenant identity and RLS | `create_conversation`, `list_conversations` and `test_collection_rls.sql` | A table can protect access to its own rows while a privileged join traverses a relationship whose owner has never been checked. |
| Stable cursor | `document_service.list_documents` and `document_repository.list_documents` | The last emitted pair defines the next page. Use the second key only when the first is equal. A real PostgREST request builder test checks the URL predicate without a live service. |
| Correct performance signals | `benchmark_request_path.py` and `request_timing.py` | One response frame sets request TTFT once. Warm queries should skip embeddings while scope and vector work remain. Timing changes with scheduling and must be reproduced. |
| Admission versus billing | `reserve_provider` and the `reserve_resources` RPC | A local lock protects budget consistency across callers. Actual plan, model and quota eligibility must be verified at the provider boundary. |
| Advisory triage | `package-lock.json` and audited Python venv | A scan tells you that a version is in an affected set. Prioritize reachable public code and upload parsers, then confirm the real release image. |

### Interview questions

1. **How do you test a PostgreSQL queue without the cloud?** Apply the real migrations to native PostgreSQL in an isolated database. Use separate connections for claim and quota races so the database must arbitrate.
2. **Why are PostgreSQL tests and loopback HTTP tests both needed?** One proves constraints and transaction ordering. The other proves that the worker sends requests and consumes replies in the right shape. A live system test additionally checks their composition.
3. **What does an expired lease prove?** After expiry, a new attempt can claim the job and the old token cannot finalize it. Timing real crash recovery also includes polling, service startup, and indexing.
4. **What is a fencing token?** An identifier issued to a particular claim. A write must name that claim. A delayed worker holding the old token fails the conditional update.
5. **Why could generation isolation leave physical duplicates?** Different attempts write different sets of points. Only the published set is visible to search. Cleanup removes older sets and is independently observable.
6. **Why does a foreign key fail to establish tenancy by itself?** A single ID reference guarantees the parent exists. Same-owner consistency requires the owner relationship to be enforced too.
7. **Why does RLS need independent verification?** Service-role calls can bypass row policies. Test privileged API checks and direct database role policies on their own paths.
8. **What is a reliable negative RLS test?** Seed two users inside a rolled-back transaction. Prove that the owner operation succeeds, the foreign relation fails with the expected privilege error, and an unexpected success fails the test.
9. **What makes keyset paging stable?** A strict order with a unique tie-breaker. With descending timestamps and IDs, the next page includes older timestamps or the same timestamp with a smaller ID.
10. **Why does the lookahead row exist?** It tells the server that another page exists. The cursor still points to the last row already delivered.
11. **Why test an old timestamp cursor?** Deployed consumers may persist it. Compatibility allows reads while newer responses provide a UUID tie-breaker.
12. **How do you measure request TTFT correctly?** Start before ASGI dispatch and record the first content frame once. Start a second timer at provider invocation for generation-only TTFT.
13. **Why can a synthetic warm-cache benchmark still run database and vector operations?** The cache stores the query embedding. Authorization and retrieval still depend on the current document and vector state.
14. **How do you interpret zero errors in 100 mocked requests?** That fixture and sample completed successfully. It cannot establish a hosted service error rate or prove production concurrency.
15. **Why do four workers sometimes have worse tail latency?** They contend for CPU, connection pools and scheduler time. Fixed startup overhead is also large for a small corpus.
16. **Why measure RSS and CPU separately?** RSS is resident memory at a sample time. CPU seconds accumulate compute time and can rise independently of latency and memory.
17. **How can app quota and upstream quota disagree?** Providers may use token counts and reset calendars different from byte estimates and UTC windows. Keep budget headroom and confirm actual plan state independently.
18. **How should a security scanner result change a release decision?** Check the affected installed version, dependency path and runtime reachability. Patch in a reviewed release, then repeat the scan and relevant regression tests.
19. **What does 63% statement coverage measure?** The offline pytest suite executed 1,563 of 2,484 measured app statements. It leaves branch, workflow and external behavior coverage open.
20. **Why is the gate NO-GO even with green backend tests?** Security and crash-safety have explicit acceptance criteria. Passing unrelated tests does not satisfy them.
