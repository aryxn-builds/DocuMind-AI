# Portfolio handoff · DocuMind AI

## Résumé bullets

### AI/ML Engineer

- Evaluated BGE and Qdrant page retrieval on 56 synthetic questions across 20 PDFs, achieving 49/49 Hit@3 and 97.22% Recall@3 on answerable questions.
- Benchmarked CPU preprocessing on 209 PDF pages and 228 chunks, measuring median parse, embedding and local vector-write times of 10.41, 530.25 and 5.29 ms per document.
- Implemented checksum-pinned 384-dimensional embeddings and versioned vector publication, then verified all 20 synthetic PDF indexes and a DOCX cleanup that left zero residual points.

### GenAI/LLM Engineer

- Built and evaluated document-scoped RAG with page-conditioned retrieval, reporting MRR@10 of 0.9490 and nDCG@10 of 0.9598 across 49 answerable questions.
- Designed a Groq generation path that honors revocable consent, reserves model and account budgets, and validates and persists physical-page citations before streaming readable content.
- Audited 56 retrieval cases, including six held-out questions and seven without a unique positive page label, and documented rank-one failures, evidence coverage and the boundary between page relevance and factual support.

### Full Stack AI Engineer

- Shipped a Next.js and FastAPI document workspace with Supabase authentication, private storage, durable processing and persistent citation-linked chat. Verified 179 API tests and six isolated SQL suites.
- Profiled scripted dashboard-to-composer workflows at 1,366 px and 390 px, measuring local medians of 405 ms and 449 ms across eight cycles per width.
- Implemented cancellable, read-only recovery for Render cold starts with a 150-second budget and verified retry, cancellation and write-safety behavior in three focused tests.

Metrics refer to the isolated lab and published qualification records. The hosted deployment supports generation. Hosted quality and latency remain unmeasured. [Benchmark report](BENCHMARK_REPORT.md) · [Release qualification](FEATURE_FREEZE.md)

## 50-word project description

DocuMind AI turns private PDFs and DOCX files into a searchable workspace with persistent chat and clickable PDF citations. A durable worker indexes native text with BGE and Qdrant. FastAPI enforces ownership, consent and quotas before Groq generation. In local evaluation, all 49 answerable questions retrieved a top-three reference page.

## 100-word portfolio description

DocuMind AI helps users verify answers against their private PDFs and DOCX files. The Next.js workspace pairs a document viewer with persistent conversations. FastAPI validates identity and ownership, then queues uploads in PostgreSQL. A Windows worker extracts text, creates BGE embeddings and publishes a verified Qdrant generation. Document-scoped retrieval supplies page evidence to Groq after the user grants inference consent. Verified citation references are stored with each answer, and selecting one opens the corresponding PDF page. In a local synthetic benchmark, all 49 answerable questions found a reference page within the top three. Hosted generation quality and latency remain unmeasured.

## 30-second explanation

I built DocuMind AI to make answers from private documents easier to verify. You upload a PDF or DOCX, and a durable worker indexes its text with BGE and Qdrant. After you authorize inference, the app uses Groq to answer from the selected document and links you to the source page. In a local test across 20 synthetic PDFs, all 49 answerable questions found a reference page in the top three. I measured retrieval separately from answer quality.

## Two-minute technical explanation

The production frontend is Next.js on Vercel, with FastAPI on Render and Supabase for identity, PostgreSQL and private Storage. The API authorizes an upload and issues a signed URL. Registering the uploaded file creates a durable job. A Windows worker claims the job under a lease, extracts native text and embeds page-aware chunks with a checksum-pinned BGE ONNX model. It writes the vectors into a staged generation and publishes only after verification. A stale attempt cannot make a partial index visible.

On a chat request, FastAPI checks the bearer token, document ownership, published generation and inference consent. The retrieval path embeds the query, searches an owner- and document-scoped Qdrant collection, and resolves candidates back to canonical chunks. The gateway reserves usage before calling Groq. The service buffers the draft, validates citation labels, optionally repairs them within budget and saves the answer and citations before displaying content. That delays the first readable token but makes reloads and page navigation reliable.

I evaluated retrieval against physical page labels on 20 synthetic PDFs. Hit@3 was 49 of 49 and Recall@3 was 97.22 percent, because several questions had more than one relevant page. In the local lab, query encoding and vector search took medians of 10.31 and 5.04 milliseconds. Separately, fixture-based browser checks covered consent, history and page navigation. Those measurements establish local retrieval and regression results. The freeze recorded zero hosted generation attempts, so hosted answer quality and latency remain unmeasured.

## Architecture and trade-offs

1. **Identity and files.** Supabase issues sessions and stores private objects. JWT verification at the API gates business routes. RLS and server-side owner predicates protect SQL rows. Short-lived signed transfers avoid routing entire documents through the API. Paths and ownership are rechecked before signing.
2. **Durable ingestion.** Registration and durable job state decouple uploads from processing. Leases allow reclaim after a crash. Fenced publication keeps partial generations out of retrieval. The CPU worker shares the encoder profile with the API, avoids a remote embedding bill and depends on the operator host staying online.
3. **Retrieval.** Explicit page routes and broad overview sampling complement semantic ranking. Queries are scoped to the active document and generation. The service resolves vector candidates to authorized canonical evidence before constructing context. This reduces stale-index and tenant-isolation risks at the cost of extra checks and a narrower search scope.
4. **Generation and citations.** Consent is revocable and the quota ledger reserves per-model and per-user capacity. The answer is buffered for validation and storage. PDF navigation uses one-based physical pages. DOCX opens in the chat workspace without forcing a file download. Evidence provenance and factual entailment require distinct checks.
5. **Operations.** Upload admission closes when the independent worker heartbeat expires. Workspace GET retries absorb transient Render failures within a cancellable 150-second budget. Mutation requests wait on readiness where applicable and use the normal authenticated path. The free-tier deployment limits seat count, SMTP and inference capacity. [Architecture](../README.md#architecture) · [Operational limits](FEATURE_FREEZE.md)

## 25 technical interview questions and answers

| # | Question | Answer |
|---:|---|---|
| 1 | What problem does DocuMind solve? | It lets users check document answers against source pages inside a persistent private workspace. |
| 2 | Why issue a signed upload URL? | It lets the client transfer bytes directly to private Storage after the API authorizes a canonical object path. |
| 3 | What makes ingestion durable? | PostgreSQL stores job state and leases, so a worker restart does not erase queued work. |
| 4 | What if a worker crashes mid-index? | The lease permits a later attempt to reclaim the job. A failed or incomplete generation stays staged. |
| 5 | What fences a late worker? | Attempt identity and generation checks protect publication from a stale attempt. |
| 6 | How does a worker outage appear to the user? | Upload admission closes after the public-scope heartbeat expires. |
| 7 | Why use local BGE inference? | The pinned CPU encoder avoids external embedding quota and ensures ingestion and query embeddings share a model contract. It adds process startup and memory costs. |
| 8 | Why checksum model artifacts? | It detects incompatible or changed weights and tokenization data before indexing. |
| 9 | How do chunks retain citation provenance? | PDF extraction records physical pages and the chunker flushes at page boundaries. |
| 10 | Why have multiple retrieval routes? | Explicit pages constrain the candidates, overviews need representative coverage, and specific questions benefit from semantic similarity. |
| 11 | How do you isolate tenants in the vector index? | Scope retrieval by owner, document and published generation, then verify candidates against the canonical chunk store. |
| 12 | Why have Postgres as well as Qdrant? | Postgres stores canonical state and relationships. Qdrant provides vector similarity over indexed evidence. |
| 13 | What goes to Groq? | The authorized question, relevant history and selected evidence excerpts under size and usage constraints. |
| 14 | How does revocation work? | The service checks consent before dispatch. Future generation is denied after revocation, and saved conversations remain readable. |
| 15 | Why reserve inference budget in advance? | Atomic reservations bound concurrent shared usage and include repeated dispatches from retries or repair. |
| 16 | Why buffer the model answer? | The service can validate citation labels and persist the answer before exposing readable content. |
| 17 | Does a valid page reference prove a claim? | The reference establishes provenance. Inspect the cited evidence separately to judge factual support. |
| 18 | How does a PDF citation open? | The client resolves the one-based physical page against the active document and rejects stale or invalid targets. |
| 19 | How do you handle an idle Render service? | The browser retries eligible transient GET failures with backoff and cancellation for up to 150 seconds. |
| 20 | Why avoid automatic mutation retries? | A timed-out request may already have written state. Blind retries can duplicate side effects. |
| 21 | What does deletion verify? | Authorized removal excludes evidence from retrieval and initiates storage and vector cleanup. The local DOCX test confirmed zero residual vectors. |
| 22 | Why do Hit@3 and Recall@3 differ? | A hit needs at least one reference page. Recall uses the fraction of all reference pages returned. |
| 23 | What is the held-out evaluation limitation? | Only six queries are held out and their documents overlap the existing corpus. Four held-out cases have positive page labels. |
| 24 | What does the latency benchmark measure? | Warm local encoding and in-memory vector search, plus separate local browser and ingestion tests. Hosted time to first readable answer remains unmeasured. |
| 25 | What evidence would establish a quality improvement? | A matched evaluation with locked prompts and page labels, atomic claim review, the same serving conditions and all failed attempts retained. |

## Verified metrics and interpretation

| Boundary | Measurement | Meaning |
|---|---|---|
| Local corpus | 20 PDFs, 209 pages, 228 chunks | Native text indexed and generation verified |
| Query set | 56 total, 49 answerable, 7 without positive page labels, 6 held out | 49 scored for page relevance and all 56 timed |
| Hit@1 / @3 / @5 / @10 | 44/49 / 49/49 / 49/49 / 49/49 | Any reference page among the top k distinct pages |
| Recall@1 / @3 / @5 / @10 | 85.81% / 97.22% / 98.42% / 98.89% | Macro fraction of all relevant pages retrieved |
| Precision@1 / @3 / @5 / @10 | 89.80% / 35.37% / 22.45% / 12.24% | Relevant distinct pages divided by fixed k |
| MRR@10 / nDCG@10 | 0.9490 / 0.9598 | First relevant rank and discounted page ranking quality |
| Top-ten expected-term coverage | 100% | Term presence across top ten chunks on answerable queries |
| Encoder / vector search | 10.31 / 5.04 ms median | Warm local query operations, n = 56 |
| Parse / chunk / embed / index | 10.41 / 0.12 / 530.25 / 5.29 ms median | Local document stages, n = 20 |
| Cold encoder | 1,980.4 ms and 292,192,256 bytes peak working set | Imports, load and first encode, one process run |
| In-process health | 0.81 / 2.65 ms median | One / four concurrent requests, n = 40 each |
| Isolated SQL lookup | 0.65 ms median, 1.18 ms p95 | n = 40 primary-key lookups |
| Workspace opened | 405.2 / 449.3 ms median | Desktop / mobile fixture browser, n = 8 per width |
| Cached conversation switch | 20.1 / 23.3 ms median | Desktop / mobile fixture browser, n = 8 per width |
| Regression | 179 API, 6 isolated SQL, 21 browser checkpoints, 3 citation checks and 3 cold-retry checks | Separate test units with reused historical API and SQL results |
| Hosted generation | 0 attempts | No denominator for quality, citations, reliability or latency |
| Additional infrastructure cost | ₹0 | Existing free-tier services and operator hardware |

[Full performance tables and browser results](BENCHMARK_REPORT.md) · [Per-query raw evidence](../apps/api/benchmarks/results/final_local.json) · [Hosted preflight](FEATURE_FREEZE.md)

## Local OCR qualification

The Windows lab exercised hybrid PDF extraction with PyMuPDF/Tesseract, bounded OCR in the existing spawned worker, and published-generation retrieval with the pinned BGE model and Qdrant Local. It fixed worker classification for missing or invalid English language data. The deterministic fixtures keep OCR reference text independent from recognition and link every expected result to its physical page.

The 60-page corpus measured 8.56% CER and 13.48% WER at 200 DPI. Sideways pages returned alphanumeric text while losing all labeled terms, so successful processing alone could not qualify content. Local OCR retrieval reached 90% Recall@10 and verified 36 physical-page citations out of 40 positive questions. The Windows timeout and recovery test, full API suite, six SQL regressions, and 21 browser checkpoints passed.

The decision is **NO-GO** for production enablement. A standalone-server integration and a verified Windows operator profile remain release gates. Roll back through the existing worker drain and restart flow with the OCR flag off. Additional infrastructure cost was ₹0. [OCR results, reproduction and interview questions](OCR_BENCHMARK.md) · [Release and rollback sequence](LOCAL_OCR_LAB.md)

## Local OCR blocker resolution

Render once at 200 DPI, run embedded Tesseract, and try the remaining quarter turns only if the upright reading does not meet the stronger readability threshold. The score uses English word matches, function words and readable characters. Large image coverage with small margin text or an unreliable hidden layer selects full-page fallback. This keeps the physical page and avoids concatenating a native layer with its OCR copy.

The unchanged 60-page set reached 0.086% CER and 100% Recall@10 with all 40 physical-page evidence checks. It recovered all six sideways pages. The extra candidates increased document extraction p95 from 2.04 s to 7.61 s. A fresh corrected worker under the scheduled owner used 598.89 MiB RSS on ten near-limit pages, versus 587.51 MiB for a separate baseline process. An unreadable candidate fails before publication. Roll back by draining the worker and disabling OCR via the existing flag.

- **Why prefer an embedded engine here?** It avoids a separate executable and calls on the Windows worker. The Python integration gives no native confidence output, so the release uses measurable vocabulary and layout signals.
- **How do you bound recovery cost?** Render once, keep the page and pixel caps, count up to four recognition attempts per page, check the shared elapsed budget, and retain the supervisor's hard deadline.
- **What separates local success from release approval?** Synthetic accuracy, worker account execution, service integration, and the scheduled or hosted acceptance each test a different boundary.

[Follow-up measurements, remaining gates and reproduction](OCR_BENCHMARK_V2.md)

## Windows OCR operational gate

A temporary task launched under the real operator and verified the pinned OCR and BGE assets in the qualified Python environment. Scheduler recorded exit 17 and did not retry within 135 seconds. The original task's only trigger is interactive operator logon, and its file was created after the current session began. No Windows-reachable isolated services were available. The temporary task and marker files were removed. The release decision remains **NO-GO**. [Operational results and prerequisite](OCR_WINDOWS_OPERATIONAL_GATE.md)

**What is the distinction between launch and recovery?** A successful task trigger proves the execution principal and environment can launch a process. Recovery also requires observing a new worker attempt after interruption and confirming that the old lease cannot publish.

## Final OCR operational qualification

A 2-core Codespace ran the pinned disposable Supabase and Qdrant stack over authenticated private forwarding. All six SQL suites passed. Under the approved Windows operator, the temporary scheduled supervisor restarted the actual worker 2.09 seconds after a controlled exit. The previous Scheduler-only trial had no retry in 135 seconds. After natural lease expiry, the replacement published a new generation, retrieved the physical page 2 citation and rejected the old attempt. Tenant isolation, cancellation and deferred deletion passed. The operator task, credentials, tunnel and Codespace were removed. Additional infrastructure cost was ₹0. The decision is **GO** for controlled rollout pending separate production authorization. [Final results and rollback](OCR_FINAL_RELEASE_GATE.md)

- **Why use both a supervisor and a lease?** The supervisor restores process availability. The database lease and generation prevent a returning stale attempt from publishing.
- **Why verify vector deletion separately from retrieval?** Removing the published generation immediately prevents authoritative retrieval. Deferred cleanup allows in-flight attempts to drain before the worker removes physical vectors.

## Laptop-independent OCR infrastructure audit

The cloud release decision is **NO-GO**. OCI Ampere A1 is the leading zero-cost candidate. Account eligibility, home-region capacity, ARM64 container behavior and an independent browser run still need evidence. The audit reran 197 API tests and verified the English language data checksum. The prior Windows child used 598.89 MiB on the near-limit fixture. Future qualification will measure the entire Linux container and retest the durable queue, tenant boundaries and physical citations. No infrastructure or billing changed. Revert the audit documents to roll back this phase. [Cloud audit and rollback](CLOUD_OCR_INFRASTRUCTURE_AUDIT.md)

- **Why keep query embeddings in FastAPI?** The public API can encode questions even while the worker is restarting. Using the same BGE profile and generation metadata lets it search the published vectors safely.
- **Why does hardware eligibility matter if the OCI price is zero?** Quota measures what a tenancy is allowed to request. Capacity determines whether Oracle can actually place the VM in the eligible home region. Free-tier reclamation also affects whether the worker remains available during quiet periods.
- **Why run one job at a time?** It limits the number of simultaneous OCR rasters and model processes. PostgreSQL keeps the work durable while users queue behind the active job.

## Vercel Hobby OCR runtime qualification

The isolated Vercel Python preview ran the existing Tesseract pipeline and pinned BGE profile without a local worker. A Linux dependency install and the pinned model totaled about 553 MB with staged source and language data. An attempt to write the model at runtime failed with `ENOSPC`. Size-bounded, checksum-verified in-memory loading recovered the hosted path and produced identical vectors to file-backed loading for three synthetic queries. A rotated mixed document recovered the scanned evidence on physical page 2, and ten near-limit inverted pages completed in 19.36 seconds with 868.58 MiB peak process RSS. The existing file-backed encoder remains the standard application path. The public release decision remains **NO-GO** pending private Storage and queue qualification in an isolated stack. Rollback for this phase is to retire the test deployment and revert the benchmark and optional encoder loading path. [Vercel qualification and production gates](VERCEL_OCR_QUALIFICATION.md)

- **What proves this runs without the laptop worker?** The function constructs its own synthetic PDF, recognizes it and encodes the resulting text on Vercel. The test client sends only a fixture selector and authentication.
- **Why do you still need lease fencing after platform timeouts?** The platform handles process lifetime. PostgreSQL decides whether the old attempt may publish, whether the job can be reclaimed, and which generation a recruiter can retrieve.
- **Why retain the existing embedding profile?** Loading the same verified bytes from memory and from a file yielded identical vectors on the comparison set. Changing model, pooling or normalization would require new compatibility evidence and could require a separate vector generation.

## Serverless OCR integration and browser qualification

Vercel now has a signed ingestion entry point that invokes the existing durable processing pipeline. A database-owned slot caps OCR at one attempt across workers. A separate lease fences publication and a bounded `pg_net` dispatcher can wake the queue. The existing parser, private Storage identity, BGE profile, Qdrant and physical citation checks are reused. The policy defaults to disabled.

The disposable Codespace passed seven SQL suites, 200 API tests and the real Chromium workflow for native, scanned, rotated and mixed PDFs. Mixed evidence landed on physical page 2. The browser used the signed handler on Codespace loopback and deterministic generation from actual retrieved evidence. The preview rejected a request with an invalid signature in 12 ms. The signed request failed at its first database RPC in 2.932 s. These preview measurements ended before OCR, so the separate 19.36 s compute result remains the hosted OCR measurement. GitHub reported USD 0 net after cleanup.

The public release is **NO-GO** until the private worker transport and hosted retry gates pass. Rollback after a separately authorized launch would stop Cron, disable the policy, drain or fence active leases, and restore the prior worker route. The integration branch remains local for review. [Release gates, rollback and interview questions](SERVERLESS_OCR_RELEASE.md) · [Machine-readable evidence](evidence/ocr-ops/serverless-ocr-integration.json)

### Hosted environment audit

Both active Free Supabase projects have deployed consumers and recent application activity. The audit used read-only SQL and service counts without reading document contents. A canary on a shared project needs a tenant-bound processing policy and scoped credentials because the current candidate uses the project-wide service role. The qualification branch opts out of Vercel Git deployments for review. The public release remains **NO-GO**. [Release gates and canary constraints](SERVERLESS_OCR_RELEASE.md)

### Synthetic hosted canary preparation

The prepared preview uses separate browser and worker identities, a digest allowlist, a private bucket, and one collection-scoped Qdrant key. Its durable queue distinguishes the lease from the compute slot, and canonical SQL evidence supplies the physical page for the answer citation. The normal BGE worker keeps its existing queue. The previous 150-second Vercel function limit still applies. The canary reduces the window to 40 minutes and adds a 120-second processing checkpoint limit, eight document reservations and twelve attempts.

The local API run passed 197 tests with nine skipped. All eight isolated SQL suites passed, including simulated expiry, replay, cancellation and scope denial. Local staging succeeded. No hosted changes were made. The hosted decision is **NO-GO** until scope approval and current account capacity checks pass. The rollback begins by disabling the policy and unscheduling the single canary job. [Exact approval scope, hosted tests, rollback and interview questions](OCR_HOSTED_CANARY.md)
