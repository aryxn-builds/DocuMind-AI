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

## Evaluation at a glance

| Local measurement | Result |
|---|---|
| Corpus and split | 209 PDF pages, 228 chunks, 50 previously published queries and 6 new held-out queries |
| Page Recall@1 / @3 / @5 / @10 | 85.81% / 97.22% / 98.42% / 98.89% across 49 answerable queries |
| Page Precision@1 / @3 / @5 / @10 | 89.80% / 35.37% / 22.45% / 12.24%, fixed k denominator |
| Page Hit@3 | 49/49 answerable questions |
| Ranking | MRR@10 0.9490, nDCG@10 0.9598 |
| Warm embedding / local vector search | Median 10.31 / 5.04 ms, 56 queries |
| Document processing | 20/20 PDFs indexed and verified. Median parse / chunk / encode / write 10.41 / 0.12 / 530.25 / 5.29 ms. Separate DOCX component smoke passed. |
| Browser lab | Median dashboard-to-enabled-composer 405 ms at 1,366 px and 449 ms at 390 px, eight cycles each |
| Regression suites | API defaults 179 passed. Isolated SQL 6 passed. 21 desktop/mobile browser fixture checkpoints passed. Citation navigation and cold-read recovery each passed three checks. |
| Answer quality and service performance | 0 hosted answers graded. Hosted TTFT, answer faithfulness, abstention, upload-to-Ready and uptime unmeasured. |

![Page precision and recall, and latency distributions for local query encoding and vector search](docs/evidence/final-evaluation.png)

![Local document stages, frontend timings and regression results](docs/evidence/freeze-performance.png)

The detailed tables include latency distributions, API concurrency, SQL, memory, cold encoder startup, browser timings, category splits and individual failures. The follow-up verified the API-only document and Storage write boundary from committed migrations in isolated PostgreSQL/WASM. Earlier Gemini and document-hit benchmarks have different contracts. [Detailed results](docs/BENCHMARK_REPORT.md) · [Per-query evidence](apps/api/benchmarks/results/final_local.json) · [Engineering decisions and résumé bullets](docs/LEARNING_LOG.md)

## Redis caching — experimental qualification

A separate [Redis lab branch](https://github.com/aryxn-builds/DocuMind-AI/tree/feature/redis-cache-lab) implements a cache-aside L2 for BGE query embeddings and retrieval candidates alongside the existing process-local LRU. It uses tenant-scoped HMAC keys and signed values, generation-aware logical invalidation, a 300-second TTL, bounded connections and graceful fallback. Cached candidates still require authoritative evidence validation; raw document text and generated answers are not cached.

| Isolated benchmark (real Redis, Qdrant and PostgreSQL/PostgREST) | LRU only | LRU + Redis |
|---|---:|---:|
| Cold unique p50, 56 requests/mode | 10.65 ms | 11.74 ms |
| Warm repeated p50, 160 requests/mode | 4.76 ms | 3.13 ms |
| Mixed p50, 160 requests/mode, concurrency 1 | 4.98 ms | 3.31 ms |
| Mixed p95, same workload | 12.07 ms | 13.89 ms |
| Qdrant calls, same workload | 160 | 48 |
| Mixed throughput, concurrency 20, 160 requests/mode | 210.8 req/s | 242.7 req/s |

Redis reduced mixed median retrieval latency by **33.5%** and Qdrant calls by **70%**, with a **15.0% p95 regression** and a **10.2% cold median regression**. BGE computations remained 48 in both mixed modes. All 2,080 synthetic parity comparisons matched; 198 API/lab tests passed, including 19 Redis-specific cases. The 20-PDF corpus retained 100% page Hit Rate@3 and 97.22% page Recall@3. These are isolated retrieval measurements, not hosted or generation latency.

**Deployment decision: NO-GO for hosted Redis.** Production retains its existing LRU; the lab runtime is not merged or deployed. Single-instance hosting, unmeasured remote cache latency, unverified production RLS and derived-data retention require further qualification before any hosted rollout. Additional infrastructure cost for the experiment: ₹0.

[Qualification report and interview Q&A](https://github.com/aryxn-builds/DocuMind-AI/blob/ed47dc88d67f91cdca36bb0c7ffb5c589eadba4f/docs/REDIS_CACHE_BENCHMARK.md) · [Implementation](https://github.com/aryxn-builds/DocuMind-AI/blob/ed47dc88d67f91cdca36bb0c7ffb5c589eadba4f/apps/api/app/services/redis_cache.py) · [Raw results](https://github.com/aryxn-builds/DocuMind-AI/blob/ed47dc88d67f91cdca36bb0c7ffb5c589eadba4f/apps/api/benchmarks/results/redis_cache_benchmark.json) · [Comparison charts](https://github.com/aryxn-builds/DocuMind-AI/blob/ed47dc88d67f91cdca36bb0c7ffb5c589eadba4f/apps/api/benchmarks/results/redis_cache_benchmark.png) · [Passing CI](https://github.com/aryxn-builds/DocuMind-AI/actions/runs/48567865200)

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

**The ingestion worker runs on the operator’s Windows machine.** Startup at operator sign-in and bounded crash recovery are configured. Uploads pause when its heartbeat expires. Public admission is capped at five accounts. Groq and SMTP are rate limited. Render free-tier cold starts can delay the workspace. Read-only workspace requests have cancellable recovery for up to 150 seconds. Native-text PDF and DOCX are supported. OCR-dependent scans are outside the parser?s scope. The clean-install API write-boundary migration remains unapplied in production, where recovery reported existing restrictive policies. Recovery preserved the 93 historical pending-upload records. [Production verification and recovery evidence](docs/FEATURE_FREEZE.md)

| Directory | Contents |
|---|---|
| apps/web | Next.js application and browser regression fixtures |
| apps/api/app | API, repositories, parsing, chunking, retrieval, generation and worker |
| apps/api/benchmarks | Synthetic PDFs, references, executable evaluations and machine-readable results |
| apps/api/tests · supabase/tests | Python and SQL regressions |
| supabase/migrations | Relational schema, policies, durable jobs, budgets and admission |
| docs · .github/workflows | Design history, evidence, release qualification and CI |

Developed by **aryxn-builds**. [GitHub profile](https://github.com/aryxn-builds) · [Project repository](https://github.com/aryxn-builds/DocuMind-AI)
