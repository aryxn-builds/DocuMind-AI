# DocuMind AI

Ask questions about a private PDF or DOCX and follow the answer back to its evidence. DocuMind pairs a document viewer with a persistent chat workspace. Each answer is scoped to a selected document, and PDF citations open the physical source page.

[Live application](https://documind-ai-alpha-six.vercel.app) · [Repository](https://github.com/aryxn-builds/DocuMind-AI) · [Benchmark report](docs/BENCHMARK_REPORT.md) · [Evaluation methodology](docs/EVALUATION.md) · [Feature freeze](docs/FEATURE_FREEZE.md)

**Portfolio result.** The release encoder and a local Qdrant index processed 20 synthetic PDFs into 228 chunks. Across 49 answerable questions, a reference page appeared first for 44 and within the first three distinct pages for all 49. Warm query encoding took 10.31 ms at the median. The evaluation includes seven additional ambiguous or unanswerable questions. **Feature-frozen.** Vercel and Render were verified live on 10 December 2026. Hosted generation quality is unmeasured.

![Desktop document workspace showing the synthetic Harbor Garden PDF, chat history, answer and page citation](docs/evidence/workspace-1366.png)

*Release UI running locally with synthetic accounts, a fixture PDF and a scripted answer.* [Mobile workspace screenshot](docs/evidence/workspace-390.png)

## From a file to a verifiable answer

A fluent answer can be difficult to check when a document spans dozens of pages. DocuMind keeps the physical page, document owner and published index generation attached to the evidence throughout retrieval, chat and navigation.

1. **Sign in.** The account flow supports signup, Turnstile, confirmation, resend, login, password recovery and logout. A verified account sees its private library. Upload admission also depends on seat capacity, quotas and a fresh worker heartbeat.
2. **Upload and track.** FastAPI issues a scoped upload URL. Registration records the document and durable job. The dashboard shows progress, failures and available retry or cancellation actions.
3. **Parse and index.** An operator-hosted worker claims the job, extracts native text and writes a staged vector generation. A fenced publication step makes completed evidence visible. Retries can reclaim expired work.
4. **Authorize AI.** The user consents before Groq receives a question, relevant history and selected excerpts with document references. Revocation stops future inference. Saved conversations remain accessible.
5. **Ask and verify.** The user selects answer depth and asks a question. The server sends progress over SSE, validates the proposed citations and persists the verified response. Selecting a citation opens the corresponding PDF page. The workspace supports conversation switching, reload and mobile chat/preview controls.
6. **Remove a document.** The API checks ownership, excludes the document from retrieval and coordinates file and vector cleanup. Retryable worker cleanup handles the external index.

## Architecture

```mermaid
flowchart LR
    U[Browser] --> W[Next.js on Vercel]
    W --> A[Supabase Auth and Turnstile]
    W --> F[FastAPI on Render]
    W -->|Signed file transfer| S[Private Supabase Storage]
    F -->|Ownership, jobs, consent, messages| P[(PostgreSQL with RLS)]
    F -->|Scoped file URLs| S
    J[Operator-hosted worker] -->|Claim and publish| P
    J -->|Read native text| S
    J -->|BGE passage vectors| Q[(Qdrant Cloud)]
    F -->|BGE query and scoped cosine search| Q
    F -->|Authorized evidence and budget| G[Groq Qwen]
    F -->|SSE progress and verified answer| W
```

| Component | Responsibility |
|---|---|
| Next.js App Router, React, TypeScript, Tailwind | Auth flows, dashboard, PDF preview, citation navigation, consent controls and responsive conversation UI |
| FastAPI, Pydantic | JWT validation, document admission, tenant-scoped retrieval, inference dispatch and SSE |
| Supabase Auth, PostgreSQL, private Storage | Identity, profiles, object ownership, job leases, published generations, quotas, conversations and citations |
| PyMuPDF, python-docx | Native text extraction. PDFs keep one-based physical pages. DOCX has no equivalent fixed page layout. |
| BGE-small-en-v1.5, ONNX Runtime | Local normalized 384-dimensional embeddings on CPU for passages and queries |
| Qdrant | Versioned cosine index scoped by owner, document and published generation |
| Groq | Qualified Qwen text generation under explicit per-account and shared admission controls |

**Trust boundary.** The API validates the Supabase token signature via JWKS and checks issuer and authenticated audience. RLS protects scoped SQL reads. Privileged service-role operations perform explicit ownership checks. Canonical object paths restrict signing and deletion. A vector candidate must survive document ownership, generation and canonical chunk checks before its content can enter an answer. [Security design](docs/SECURITY.md) · [Release qualification](docs/PUBLIC_RELEASE_REPORT.md)

**Ingestion.** PostgreSQL provides durable queue state, leases, attempt fencing and bounded retries. The independent worker lets API requests finish while extraction runs. The chunker flushes at PDF page boundaries and carries heading context. It targets 800 characters and uses two-sentence overlap when splitting long text. BGE embeds up to 1,200 characters of each passage. The worker verifies the candidate generation before publication. [Worker implementation](apps/api/app/ingestion_worker.py) · [BGE encoder](apps/api/app/ai/bge_embedding.py)

**Retrieval and generation.** Specific questions use BGE similarity. Explicit page requests constrain the search. Broad overviews can sample sections and spaced chunks from the owned document. The gateway reserves provider budget before dispatch. For the qualified route it uses `qwen/qwen3.8-27b` with bounded output and no secondary model. The server buffers a draft and checks citation labels against selected evidence. A bounded repair can address malformed labels. Verification and persistence precede delivery of answer content, so first SSE progress and first readable answer represent different events. [Retrieval](apps/api/app/services/retrieval_service.py) · [RAG service](apps/api/app/services/rag_service.py)

## API surface

Business routes below use `/api/v1` and require a bearer token. Root liveness and readiness probes are public.

| Routes | Responsibility |
|---|---|
| GET /health, /ready | Process liveness and dependency readiness |
| GET /me · GET/POST /me/inference-authorization | Identity, read consent and grant or revoke consent |
| POST /documents/signed-url, /documents/register | Admit an upload and enqueue processing |
| GET /documents/, /documents/{id}, /documents/{id}/status, /documents/{id}/debug-status | Owned library, metadata and processing state |
| GET /documents/{id}/download-url · DELETE /documents/{id} | Private preview and removal |
| POST /documents/{id}/retry, /documents/{id}/cancel | Control ingestion |
| POST /search | Search authorized evidence |
| GET/POST /conversations · GET /conversations/{id} · POST /conversations/{id}/messages | History, document-bound chat and SSE |

## Evaluation and benchmarks

**Evaluation snapshot — 10 December 2026.** The production release and Redis lab are separate experiments. All latency figures below are measured, not estimates. Local component timings are not hosted request or answer-generation timings. The release retrieval lab used Windows and in-memory Qdrant; the later Redis experiment used Linux CI with real Redis, Qdrant, PostgreSQL and PostgREST.

### Retrieval quality — BGE + Qdrant

20 synthetic PDFs, 209 pages, 228 chunks and 56 queries (50 published, 6 held out by question; 49 answerable, 7 without positive page labels). Selected-document search, ranked distinct physical pages.

| Metric | @1 | @3 | @5 | @10 |
|---|---:|---:|---:|---:|
| Mean page recall | 85.81% | 97.22% | 98.42% | 98.89% |
| Mean page precision (fixed k denominator) | 89.80% | 35.37% | 22.45% | 12.24% |
| Page hit rate | 44/49 (89.80%) | 49/49 (100%) | 49/49 (100%) | 49/49 (100%) |

| Ranking / coverage | Result |
|---|---:|
| MRR@10 | 0.9490 |
| nDCG@10 | 0.9598 |
| Top-ten chunk reference-term coverage | 100% |
| Published / held-out answerable queries | 45 / 4 |
| Published / held-out Hit@1 | 88.9% / 100% |
| Easy / medium / hard Hit@1 | 85.0% / 95.8% / 80.0% |

Five rank-one misses recovered by rank three. One held-out multi-hop query recovered both required pages by rank five. A repeated-reference document has 22 positive pages, limiting maximum recall at k=10. Four answerable held-out questions do not establish generalization. Term coverage and retrieval parity do not measure LLM faithfulness or citation correctness.

![Page precision and recall, and latency distributions for local query encoding and vector search](docs/evidence/final-evaluation.png)

### Ingestion, embedding and vector search

| Local operation | Samples | Mean (ms) | p50 (ms) | p95 (ms) |
|---|---:|---:|---:|---:|
| PDF parse | 20 | 12.66 | 10.41 | 22.61 |
| PDF chunk | 20 | 0.13 | 0.12 | 0.20 |
| PDF embedding (includes first model load) | 20 | 633.51 | 530.25 | 1,244.49 |
| In-memory vector write | 20 | 5.84 | 5.29 | 12.29 |
| Warm query embedding | 56 | 10.68 | 10.31 | 14.58 |
| Filtered local vector search | 56 | 6.56 | 5.04 | 10.71 |

- 20/20 PDFs indexed with generation verification; a separate DOCX component smoke indexed one chunk and cleaned it up with zero remaining points.
- Component processing rates: 92.0 documents/min and 1,048.9 chunks/min, based on summed stage durations. Excludes uploads, queues, publication and cleanup.
- Separate cold encoder process: 1,980.4 ms imports/load/first encode, 10.9 ms median for 12 warm queries, 292,192,256 bytes peak working set (~279 MiB). Full retrieval experiment: 26.75 process CPU seconds, 326,090,752 resident bytes at end (~311 MiB), not peak memory.

### API and database component performance

| Local test | Samples | p50 (ms) | p95 (ms) | Throughput |
|---|---:|---:|---:|---:|
| In-process ASGI /health, concurrency 1 | 40 | 0.81 | 1.75 | 536.0 req/s |
| In-process ASGI /health, concurrency 4 | 40 | 2.65 | 3.50 | 1,126.8 req/s |
| Isolated SQL primary-key lookup | 40 | 0.65 | 1.18 | Not measured |

Both health workloads completed 40/40 requests. The liveness route excludes database, network and model work. The SQL fixture used two synthetic profiles; these are not production capacity results.

### Frontend performance — production-built browser fixture

Eight scripted cycles per width with Edge and loopback fixture services. Median timings in milliseconds.

| Metric | Desktop 1,366 px | Mobile 390 px |
|---|---:|---:|
| TTFB | 140.8 | 133.3 |
| LCP | 564 | 544 |
| CLS (unitless) | 0 | 0 |
| Event Timing interaction proxy | 48 | 40 |
| Reload to dashboard action | 586.2 | 566.5 |
| Workspace to enabled composer | 405.2 | 449.3 |
| Switch thread | 223.5 | 239.1 |
| Return to cached thread | 20.1 | 23.3 |

AI consent changed composer position by at most one CSS pixel in x and y at both widths. This is a browser lab, not field Core Web Vitals; the interaction proxy is not field INP.

![Local document stages, frontend timings and regression results](docs/evidence/freeze-performance.png)

### Regression and security qualification

| Suite / check | Result | Scope |
|---|---|---|
| Release API pytest | 179/179 passed | Default settings, synthetic dependencies |
| SQL suites | 6/6 passed | Committed migrations in disposable PostgreSQL/WASM |
| Browser workflow checkpoints | 21/21 passed | Desktop/mobile fixture, 17 baseline + 4 recovery |
| Citation navigation | 3/3 passed | Node checks |
| Cold-read recovery | 3/3 passed | Node checks |
| Frontend production build | Passed | Next.js 16.5.0, fixture settings |
| Deployed backend image scan | 0 critical, 0 high; 38 medium, 31 low, 9 unknown | Archived scan of pinned image; 0 secret/config findings |

The browser suite exercises authentication, upload/register/Ready, history, consent revocation, isolation, citations, deletion and recovery with controlled fixtures. The earlier API default run had six failures and SQL had two; subsequent handoff reruns corrected fixture assumptions and exercised the clean-install write boundary. The new migration is not applied in production. The Redis lab's 198 tests include the existing API suite; counts are not additive. A scan result does not establish that a system is vulnerability-free.

[Detailed benchmark report](docs/BENCHMARK_REPORT.md) · [Methodology](docs/EVALUATION.md) · [Raw retrieval measurements](apps/api/benchmarks/results/final_local.json) · [Component measurements](apps/api/benchmarks/results/final_components.json) · [Browser evidence](docs/evidence/final-regression.json) · [API evidence](docs/evidence/handoff-api.json) · [SQL evidence](docs/evidence/handoff-sql.json) · [Engineering decisions and résumé bullets](docs/LEARNING_LOG.md)

## Redis caching — experimental qualification

A separate [Redis lab branch](https://github.com/aryxn-builds/DocuMind-AI/tree/feature/redis-cache-lab) implements a cache-aside L2 for BGE query embeddings and retrieval candidates alongside the existing process-local LRU. It uses tenant-scoped HMAC keys and signed values, generation-aware logical invalidation, a 300-second TTL, bounded connections and graceful fallback. Cached candidates still require authoritative evidence validation; raw document text and generated answers are not cached.

| Workload (p50 / p95, ms) | n per mode | No cache | LRU only | LRU + Redis |
|---|---:|---:|---:|---:|
| Cold unique | 56 | 10.18 / 12.90 | 10.65 / 12.91 | 11.74 / 13.69 |
| Warm repeated | 160 | 11.26 / 13.42 | 4.76 / 5.24 | 3.13 / 3.37 |
| Mixed, concurrency 1 | 160 | 11.37 / 13.72 | 4.98 / 12.07 | 3.31 / 13.89 |
| Mixed, concurrency 5 | 160 | 35.14 / 40.35 | 19.73 / 36.10 | 11.69 / 43.05 |
| Mixed, concurrency 10 | 160 | 75.52 / 83.37 | 45.58 / 162.38 | 35.74 / 62.52 |
| Mixed, concurrency 20 | 160 | 148.79 / 160.36 | 87.10 / 127.52 | 74.99 / 128.10 |
| Expired (p50 only) | 8 | 13.90 | 14.26 | 15.79 |

| Mixed retrieval throughput (req/s) | No cache | LRU only | LRU + Redis |
|---|---:|---:|---:|
| Concurrency 1 | 86.1 | 147.6 | 164.5 |
| Concurrency 5 | 139.3 | 224.9 | 271.8 |
| Concurrency 10 | 129.4 | 181.2 | 251.4 |
| Concurrency 20 | 130.9 | 210.8 | 242.7 |

All mixed workloads completed 160/160 requests per mode at each concurrency. At concurrency 20, Redis increased throughput by 15.1% relative to LRU.

| Cache efficiency and reliability | Measured result |
|---|---|
| Mixed p50 / p95 change versus LRU | 33.5% lower / 15.0% higher |
| Cold median change versus LRU | 10.2% higher |
| Warm median change versus LRU | 34.4% lower |
| Mixed candidate hit rate | 112/160 (70%); Qdrant calls 160 → 48 |
| Warm candidate hit rate | 160/160 (100%); Qdrant calls 160 → 0 |
| Mixed embedding computations | 48 in both cached modes |
| Redis GET / SET median | 0.108 / 0.145 ms (208 / 95 operations) |
| Mixed candidate hit / miss median | 3.21 / 12.04 ms (112 / 48 requests) |
| Mixed Redis commands | 303 GET/SET attempts per 160 requests |
| Redis memory / entries after mixed c1 | 2.19 MiB / 238 entries |
| Fresh worker peak RSS | ~412–413 MiB across modes |
| Restarted worker (40 requests) | Qdrant calls 40 → 0; BGE calls 8 → 0 |
| Outage / recovery | 8/8 during shutdown; 40/40 after restart |
| Candidate and evidence parity | 2,080 matching synthetic comparisons |
| API/lab test suite | 198/198, including 19 Redis-specific tests |
| Retrieval quality reproduced | Hit@3 100%; Recall@3 97.22%; Recall@5 98.42%; MRR@10 0.9490 |

The lab used Redis 7.4.12, Python 3.13.18, Redis-py 8.2.0, real Qdrant and an isolated PostgreSQL/PostgREST fixture. LRU is the actual production comparison baseline. Benchmarks exclude authentication, SSE, generation and hosted network transit. No production RLS or remote cache latency is inferred.

![Redis latency, throughput, cache hit rate and resource comparison](https://raw.githubusercontent.com/aryxn-builds/DocuMind-AI/ed47dc88d67f91cdca36bb0c7ffb5c589eadba4f/apps/api/benchmarks/results/redis_cache_benchmark.png)

**Deployment decision: NO-GO for hosted Redis.** Production retains its existing LRU; the lab runtime is not merged or deployed. Single-instance hosting, unmeasured remote cache latency, unverified production RLS and derived-data retention require further qualification before any hosted rollout. Additional infrastructure cost for the experiment: ₹0.

[Qualification report and interview Q&A](https://github.com/aryxn-builds/DocuMind-AI/blob/ed47dc88d67f91cdca36bb0c7ffb5c589eadba4f/docs/REDIS_CACHE_BENCHMARK.md) · [Implementation](https://github.com/aryxn-builds/DocuMind-AI/blob/ed47dc88d67f91cdca36bb0c7ffb5c589eadba4f/apps/api/app/services/redis_cache.py) · [Raw results](https://github.com/aryxn-builds/DocuMind-AI/blob/ed47dc88d67f91cdca36bb0c7ffb5c589eadba4f/apps/api/benchmarks/results/redis_cache_benchmark.json) · [Comparison charts](https://github.com/aryxn-builds/DocuMind-AI/blob/ed47dc88d67f91cdca36bb0c7ffb5c589eadba4f/apps/api/benchmarks/results/redis_cache_benchmark.png) · [Passing CI](https://github.com/aryxn-builds/DocuMind-AI/actions/runs/48567865200)

## OCR — Experimental Implementation & Serverless Qualification

### Capabilities

- CPU-based Tesseract OCR with automatic per-page detection of native text or the need for OCR.
- Scanned, rotated, and mixed-content PDF processing with page-aware chunking and citations to physical PDF pages.
- Pinned BGE-small-en-v1.5 embeddings using ONNX Runtime.
- Durable ingestion with lease fencing and bounded resource consumption.
- Experimental serverless OCR and embedding execution on Vercel Hobby.

### Accuracy and retrieval benchmarks

Recognition was measured across 60 OCR pages. Retrieval and citation scores use 40 labeled questions.

| Metric | Result |
| --- | ---: |
| Benchmark OCR pages | 60 |
| Character accuracy | 99.914% |
| Character Error Rate | 0.086% |
| Word Error Rate | 0.582% |
| Exact numeric field accuracy | 89.29% |
| Recall@5 | 100% |
| MRR@10 | 1.00 |
| nDCG@10 | 1.00 |
| Correct physical page citations | 40/40 |
| Sideways page recovery | 6/6 |

### Optimization results

| Metric | Baseline | Optimized |
| --- | ---: | ---: |
| Character Error Rate | 8.560% | 0.086% |
| Word Error Rate | 13.481% | 0.582% |
| Character accuracy | 91.440% | 99.914% |
| Recall@5 | 90% | 100% |
| Correct physical page citations | 36/40 | 40/40 |

![OCR benchmark comparison showing recognition errors, preserved evidence, extraction latency, and retrieval scores](https://raw.githubusercontent.com/aryxn-builds/DocuMind-AI/38f2706afb06e01af3ab06c83fc108ccf20c315e/docs/evidence/ocr-v2/ocr-followup-comparison.png)

[Baseline report](https://github.com/aryxn-builds/DocuMind-AI/blob/38f2706afb06e01af3ab06c83fc108ccf20c315e/docs/OCR_BENCHMARK.md) · [Optimized benchmark report](https://github.com/aryxn-builds/DocuMind-AI/blob/38f2706afb06e01af3ab06c83fc108ccf20c315e/docs/OCR_BENCHMARK_V2.md) · [Raw benchmark results](https://github.com/aryxn-builds/DocuMind-AI/blob/38f2706afb06e01af3ab06c83fc108ccf20c315e/apps/api/benchmarks/results/ocr_benchmark_v2.json)

### Performance

The local figures measure extraction at 200 DPI. The Vercel figures measure isolated compute with staged input. Handler timings exclude Storage, Qdrant, and queue round trips. The cold-model result measures model loading inside an already initialized function instance.

| Metric | Result |
| --- | ---: |
| Local OCR per page, p50 | 306 ms |
| Local OCR per page, p95 | 1,399 ms |
| Local OCR extraction throughput | 87.3 pages/min |
| Vercel mixed PDF, cold model | 2.809 s |
| Vercel mixed PDF, warm model | 1.465 s |
| Vercel ten inverted scanned pages | 19.364 s |
| Vercel peak function memory | 1,410 MB / 2,048 MB |
| Additional infrastructure spending | ₹0 |

[Vercel compute qualification](https://github.com/aryxn-builds/DocuMind-AI/blob/38f2706afb06e01af3ab06c83fc108ccf20c315e/docs/VERCEL_OCR_QUALIFICATION.md) · [Raw Vercel measurements](https://github.com/aryxn-builds/DocuMind-AI/blob/38f2706afb06e01af3ab06c83fc108ccf20c315e/docs/evidence/ocr-ops/vercel-ocr-qualification.json)

### Release status

**Experimental implementation and isolated qualification are complete. Public release remains NO-GO.** Serverless OCR compute was validated on Vercel. Complete hosted ingestion, automatic durable replay, and a real browser-to-LLM workflow remain unverified. OCR is disabled in the live production application.

Development is frozen locally on `feature/vercel-ocr-qualification` at `ac9e2e1`. The linked GitHub snapshot contains the published benchmark and qualification evidence. Accuracy and retrieval results are specific to the controlled English-document fixture corpus and do not establish performance on arbitrary real-world documents. [Published feature-branch snapshot](https://github.com/aryxn-builds/DocuMind-AI/tree/38f2706afb06e01af3ab06c83fc108ccf20c315e) · [Integration qualification report](https://github.com/aryxn-builds/DocuMind-AI/blob/38f2706afb06e01af3ab06c83fc108ccf20c315e/docs/SERVERLESS_OCR_RELEASE.md) · [Raw integration evidence](https://github.com/aryxn-builds/DocuMind-AI/blob/38f2706afb06e01af3ab06c83fc108ccf20c315e/docs/evidence/ocr-ops/serverless-ocr-integration.json)

## Hosted verification and evaluation limits

| Check (10 December 2026) | Observed result |
|---|---|
| Vercel | READY; public HTTP 200 |
| Render | Pinned backend image live; auto-deploy disabled |
| Cold liveness probe | Client timeout at 35 s, later HTTP 200 |
| Supabase readiness | HTTP 200 |
| Qdrant BGE collection | Metadata HTTP 200, green, 384 dimensions |
| Worker heartbeat / admission | Fresh at preflight; 3/5 seats occupied |
| Render health-check workflow | First run HTTP 200 in 150.43 ms; one observation |
| Keep-alive cadence | Every five minutes, 09:33–23:28 IST |
| Additional infrastructure spend | ₹0 |

The [keep-alive workflow](.github/workflows/render-health-check.yml) reduces idle spin-down without changing API routes. Scheduled delays and overnight cold starts remain possible; 150-second cancellable GET recovery remains in place. Liveness does not prove worker or database availability. The shared Render free-hour budget and long-term effectiveness require monitoring.

**Hosted generation evaluation: 0 attempted questions, 0 graded answers** at the freeze. An authorized isolated session and provider/account headroom were not established. No fresh hosted TTFT, answer latency, token throughput, correctness, faithfulness, groundedness, hallucination, abstention, citation accuracy, prompt-injection resistance, upload-to-Ready distribution, sustained uptime or field performance metric is claimed. Earlier component and acceptance checks are not substitutes for this evaluation.

[Freeze evidence](docs/evidence/feature-freeze.json) · [Hosted scoring protocol](docs/HOSTED_EVALUATION.md) · [Health-check CI](https://github.com/aryxn-builds/DocuMind-AI/actions/runs/48547469847)

## Release and recovery

Vercel serves the Next.js frontend. Render runs a pinned FastAPI image, and the Windows worker runs independently. The deployed API tree matches the GitHub release. Recovery added first-visit handling for metadata, preview, consent and history, plus a readiness check before document mutations. The local regression and hosted preflight records describe the evidence for each path. [Release qualification](docs/FEATURE_FREEZE.md) · [Hosted evaluation protocol](docs/HOSTED_EVALUATION.md)

## Local setup

Use an isolated Supabase development project or local stack with Auth, private Storage and reviewed migrations from `supabase/migrations`. The repository Compose file supplies Qdrant. The committed migrations include the API write boundary. Use the API for document mutations and signed uploads. [Release notes](docs/PUBLIC_RELEASE_REPORT.md) · [Write-boundary migration](supabase/migrations/20261209190000_enforce_api_write_boundary.sql)

```sh
git clone https://github.com/aryxn-builds/DocuMind-AI.git
cd DocuMind-AI
docker compose up -d qdrant
cd apps/api
python -m venv .venv
```

Activate the virtual environment (`.venv\Scripts\Activate.ps1` in PowerShell or `source .venv/bin/activate` in a POSIX shell). Use Python 3.13 for deployment parity. Install the dependencies and prepare the checksum-pinned model.

```sh
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m scripts.prepare_bge ./bge-model
```

Configure the API and worker for the same isolated services, BGE artifact directory and collection. Provision the BGE collection in that **disposable instance** with `python -m app.embedding_migration provision`. Start the API with `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000`. In a second shell with the same API environment, run `python -m app.ingestion_worker`. In `apps/web`, run `npm ci`, then `npm run dev`. The local web default is localhost:3000. A secrets-free deployment-bundle check uses `npm run build` with fixture public settings.

| Configuration | Environment variable names |
|---|---|
| Browser and auth flows | NEXT_PUBLIC_SUPABASE_URL, NEXT_PUBLIC_SUPABASE_ANON_KEY, NEXT_PUBLIC_API_URL, NEXT_PUBLIC_TURNSTILE_SITE_KEY, DOCUMIND_AUTH_SITE_URL, DOCUMIND_PUBLIC_SIGNUP |
| API identity, private data and browser origins | SUPABASE_URL, SUPABASE_ANON_KEY, SUPABASE_SERVICE_ROLE_KEY, BACKEND_CORS_ORIGINS |
| Index and worker | QDRANT_URL, QDRANT_API_KEY, EMBEDDING_PROVIDER, BGE_ARTIFACT_DIR, INGESTION_EXECUTION_MODE, BGE_ALLOW_UPLOADS |
| Authorized generation | BGE_ALLOW_CHAT, DEFAULT_LLM_PROVIDER, GROQ_MODEL, GROQ_API_KEY, GROQ_DOCUMENT_SCOPE, QUOTA_ENABLED, PROVIDER_FREE_BUDGETS |

Select `bge` and `dedicated_worker` for the BGE worker profile. The release requires an available worker, admission, quota policy and user consent for the corresponding operations. Keep privileged keys on the server. The offline retrieval benchmark needs only the model artifacts and Python dependencies. [Configuration definitions](apps/api/app/core/config.py) · [Offline evaluation setup](docs/EVALUATION.md)

## Operating limits and repository guide

**The ingestion worker runs on the operator’s Windows machine.** Startup at operator sign-in and bounded crash recovery are configured. Uploads pause when its heartbeat expires. Public admission is capped at five accounts. Groq and SMTP are rate limited. Render free-tier cold starts can delay the workspace; scheduled daytime liveness monitoring reduces but does not eliminate them. Read-only workspace requests have cancellable recovery for up to 150 seconds. Native-text PDF and DOCX are supported. OCR-dependent scans are outside the parser's scope. The clean-install API write-boundary migration remains unapplied in production, where recovery reported existing restrictive policies. Recovery preserved the 93 historical pending-upload records. [Production verification and recovery evidence](docs/FEATURE_FREEZE.md)

| Directory | Contents |
|---|---|
| apps/web | Next.js application and browser regression fixtures |
| apps/api/app | API, repositories, parsing, chunking, retrieval, generation and worker |
| apps/api/benchmarks | Synthetic PDFs, references, executable evaluations and machine-readable results |
| apps/api/tests · supabase/tests | Python and SQL regressions |
| supabase/migrations | Relational schema, policies, durable jobs, budgets and admission |
| docs · .github/workflows | Design history, evidence, release qualification and CI |

Developed by **aryxn-builds**. [GitHub profile](https://github.com/aryxn-builds) · [Project repository](https://github.com/aryxn-builds/DocuMind-AI)
