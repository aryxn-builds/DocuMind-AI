# DocuMind AI — System Architecture

> **Status:** Draft v1.0
> **Last updated:** 2026-08-15
> **Decision key:** DECIDED · PROPOSED · OPEN DECISION

---

## 1. System Overview

DocuMind AI is a full-stack web application with a decoupled frontend and backend, connected to managed services for authentication, storage, and vector search.

```mermaid
graph TB
    subgraph Client["Browser (Client)"]
        FE["Next.js Frontend<br/>TypeScript + Tailwind + shadcn/ui"]
    end

    subgraph Backend["Backend Services"]
        API["FastAPI<br/>Python"]
        Workers["Celery Workers<br/>Background Processing"]
    end

    subgraph Data["Data Layer"]
        PG["Supabase PostgreSQL<br/>Relational Data + RLS"]
        QD["Qdrant<br/>Vector Embeddings"]
        S3["Supabase Storage<br/>Document Files"]
        RD["Redis<br/>Task Queue + Cache"]
    end

    subgraph AI["AI Layer"]
        GW["AI Gateway"]
        GQ["Groq"]
        GM["Google Gemini"]
        OL["Ollama"]
    end

    subgraph Observability["Observability"]
        LF["Langfuse<br/>LLM Tracing"]
    end

    FE -->|"REST API"| API
    FE -->|"Auth (JWT)"| PG
    API --> PG
    API --> QD
    API --> S3
    API --> GW
    API --> RD
    Workers --> PG
    Workers --> QD
    Workers --> S3
    Workers --> GW
    GW --> GQ
    GW --> GM
    GW --> OL
    API --> LF
    Workers --> LF
```

---

## 2. Major Components

| Component | Technology | Responsibility |
|-----------|-----------|----------------|
| Frontend | Next.js, TypeScript, Tailwind CSS, shadcn/ui | UI, user interactions, auth state, document viewing |
| Backend API | FastAPI, Python | Business logic, document processing orchestration, RAG pipeline, API endpoints |
| Background Workers | FastAPI BackgroundTasks | Async document processing, embedding generation, long-running tasks |
| Relational Database | Supabase PostgreSQL | Users, documents, conversations, messages, citations, jobs, metadata |
| Vector Database | Qdrant | Document chunk embeddings, semantic search |
| File Storage | Supabase Storage | Original uploaded documents |
| Authentication | Supabase Auth | User registration, login, JWT tokens, session management |
| AI Gateway | Custom Python abstraction | LLM provider routing (Groq, Gemini, Ollama) |
| Observability | Langfuse | LLM call tracing, latency monitoring, cost tracking |

**DECIDED:** All above technology choices.

---

## 3. Frontend Responsibilities

The Next.js frontend is responsible for:

- **Authentication UI:** Login, signup, password reset forms (using Supabase Auth client SDK)
- **Dashboard:** Document list, upload interface, processing status
- **Document viewer:** Display uploaded documents alongside chat
- **Chat interface:** Send questions, display AI answers with citations
- **Collections UI:** Create/manage document groups
- **Settings:** User preferences, account management
- **State management:** Client-side state for UI interactions

The frontend does **NOT**:
- Process documents
- Call LLM providers directly
- Access Qdrant directly
- Store or cache document content outside the browser session

**DECIDED:** The frontend communicates with the backend exclusively via REST API, except for Supabase Auth which uses the client SDK directly.

---

## 4. Backend Responsibilities

The FastAPI backend is responsible for:

- **API layer:** All REST endpoints for documents, conversations, chat, collections
- **Authentication verification:** Validate Supabase JWT tokens on every request
- **Document processing orchestration:** Dispatch processing jobs using FastAPI BackgroundTasks behind a replaceable `DocumentProcessor` interface
- **RAG pipeline:** Query Qdrant, construct context, call AI Gateway, return cited answers
- **AI Gateway:** Abstract LLM provider selection and call routing
- **Storage management:** Generate signed URLs, manage file lifecycle
- **Business logic:** Authorization checks, rate limiting, input validation

---

## 5. Authentication Flow

**DECIDED:** Supabase Auth with JWT tokens.

```mermaid
sequenceDiagram
    participant U as User (Browser)
    participant FE as Next.js Frontend
    participant SA as Supabase Auth
    participant API as FastAPI Backend
    participant PG as Supabase PostgreSQL

    U->>FE: Enter credentials
    FE->>SA: signUp() / signInWithPassword()
    SA->>SA: Validate credentials
    SA->>PG: Create/verify user in auth.users
    SA-->>FE: Return JWT + refresh token
    Note over FE: Store tokens in Supabase client

    FE->>API: API request + Authorization: Bearer <JWT>
    API->>API: Verify JWT signature + expiry
    API->>PG: Query with user_id from JWT
    PG->>PG: RLS enforces row-level access
    API-->>FE: Return user-scoped response
```

**Key decisions:**
- Frontend uses `@supabase/supabase-js` for auth flows
- Backend validates JWT on every request (no trust of frontend-only filtering)
- User profile record created via database trigger on `auth.users` insert
- RLS policies enforce data isolation at the database level

---

## 6. Document Ingestion Flow

```mermaid
flowchart TD
    A[User uploads file] --> B[Frontend validates type + size (max 25MB)]
    B --> C[Frontend calls POST /api/v1/documents]
    C --> D[Backend validates file, atomically creates document record + signed URL]
    D --> E[Frontend uploads to Supabase Storage using signed URL]
    E --> F[Frontend notifies backend upload complete]
    F --> G[Backend verifies file and dispatches BackgroundTask]
    G --> H{Background Task}

    H --> I[Download file from Storage]
    I --> J[Detect content type]
    J --> K{Scanned/Image?}

    K -->|Yes| L[Run OCR]
    K -->|No| M[Extract text + tables<br/>via Docling]
    K --> L

    L --> M[Chunk document]
    M --> N[Generate embeddings<br/>Gemini Embeddings]
    N --> O[Store chunks in Qdrant<br/>with user_id + document_id metadata]
    O --> P[Store chunk metadata in PostgreSQL]
    P --> Q[Update document status: ready]
    Q --> R[Document available for Q&A]

    H -->|Error| S[Update document status: failed<br/>Store error details]
```

**Processing steps in detail:**

1. **Upload Initiation:** File validated client-side (type, size max 25MB). Frontend requests upload URL.
2. **Atomic Registration (OD-13 Option A):** Backend atomically creates `documents` row (status: `awaiting_upload`) and generates signed URL.
3. **Upload:** Frontend uploads file to Supabase Storage.
4. **Dispatch:** Frontend notifies backend of completion. Backend verifies file exists, enqueues processing via FastAPI `BackgroundTasks`.
5. **Extraction:** Docling extracts text, tables, and structural metadata.
6. **OCR:** If scanned content detected, run OCR pipeline.
7. **Chunking:** Document split into semantically meaningful chunks.
8. **Embedding:** Each chunk embedded using the configured embedding model.
9. **Vector storage:** Embeddings stored in Qdrant with `user_id` and `document_id` metadata.
10. **Relational metadata:** Chunk metadata (page numbers, positions) stored in PostgreSQL.
11. **Completion:** Document status updated to `ready` or `failed`.

**DECIDED (OD-13):** Upload flow uses backend-orchestrated atomic registration (Option A) to prevent orphaned files in Storage.
**OPEN DECISION:** Exact chunking strategy (fixed-size, semantic, hybrid).


---

## 7. RAG Flow

```mermaid
flowchart TD
    A[User asks question] --> B[Frontend sends POST /api/chat]
    B --> C[Backend receives query + conversation_id]
    C --> D[Load conversation history]
    D --> E[Generate query embedding]
    E --> F[Search Qdrant<br/>filtered by user_id + document_id]
    F --> G[Retrieve top-K chunks]
    G --> H{Reranking?}
    H -->|Yes| I[Rerank chunks]
    H -->|No| J[Use retrieval order]
    I --> J
    J --> K[Construct prompt<br/>system + context + history + query]
    K --> L[Call AI Gateway → LLM]
    L --> M[Parse response + extract citations]
    M --> N[Validate citations against source chunks]
    N --> O[Store message + citations in PostgreSQL]
    O --> P[Return answer + citations to frontend]
```

**Key design points:**
- Retrieval is always scoped by `user_id` and optionally `document_id(s)`
- Context window managed by truncation/selection strategy
- Citations are structured references (document, page, chunk) — not just inline text
- Citation validation ensures references point to actual retrieved chunks

**OPEN DECISION:** Reranking model selection (cross-encoder vs. none for MVP).

---

## 8. Multimodal Processing Flow

```mermaid
flowchart TD
    A[Document contains<br/>image/chart/diagram] --> B[Docling extracts image regions]
    B --> C{Image type?}
    C -->|Chart/Graph| D[Send to Vision Model<br/>for chart understanding]
    C -->|Photo/Diagram| E[Send to Vision Model<br/>for description]
    C -->|Text in image| F[Run OCR]
    D --> G[Generate text description]
    E --> G
    F --> G
    G --> H[Include description<br/>in chunk text]
    H --> I[Embed and store<br/>as regular chunk]
```

**DECIDED:** Multimodal processing uses vision-capable models (Gemini or open-source VLM) to generate text descriptions of visual content, which are then embedded and searchable like text.

**OPEN DECISION:** Specific vision model (Gemini vs. open-source VLM like LLaVA).

---

## 9. AI Gateway Architecture

**DECIDED:** The application uses a provider abstraction layer, not direct LLM calls.

```mermaid
graph LR
    subgraph Application
        RAG["RAG Pipeline"]
        SUM["Summarizer"]
        EXT["Extractor"]
    end

    subgraph Gateway["AI Gateway"]
        Router["Provider Router"]
        Config["Model Config"]
        Retry["Retry + Fallback"]
        Trace["Langfuse Tracing"]
    end

    subgraph Providers
        GQ["Groq<br/>Fast inference"]
        GM["Gemini<br/>Multimodal + reasoning"]
        OL["Ollama<br/>Local / private"]
    end

    RAG --> Router
    SUM --> Router
    EXT --> Router
    Router --> Config
    Router --> Retry
    Router --> Trace
    Router --> GQ
    Router --> GM
    Router --> OL
```

**Provider characteristics (PROPOSED):**

| Provider | Strength | Use Case |
|----------|----------|----------|
| Groq | Fast inference, low latency | Primary chat/Q&A for text-only queries |
| Gemini | Multimodal, large context | Vision tasks, chart understanding, long documents |
| Ollama | Local, private, no API cost | Development, privacy-sensitive workloads, fallback |

**OPEN DECISION:** Exact routing rules (cost-based, capability-based, user-configurable).

---

## 10. Storage Architecture

### 10.1 Supabase Storage (File Storage)

- **Purpose:** Store original uploaded document files
- **Organization:** Buckets per content type or single bucket with path prefixes
- **Access:** Signed URLs generated by the backend, scoped to authenticated user
- **Retention:** Files persist until user deletes the document

**PROPOSED:** Single bucket `documents` with path structure: `{user_id}/{document_id}/{filename}`

### 10.2 Supabase PostgreSQL (Relational Data)

- **Purpose:** All structured application data
- **Contents:** Users, documents, conversations, messages, citations, jobs, chunk metadata, collections
- **Security:** Row Level Security (RLS) on all user-scoped tables
- **Connection:** Backend connects via connection pooler (Supavisor)

### 10.3 Qdrant (Vector Data)

- **Purpose:** Store and search document chunk embeddings
- **Organization:** Single collection with metadata filtering
- **Metadata per point:** `user_id`, `document_id`, `chunk_id`, `page_number`, `chunk_type`
- **Search:** Filtered by `user_id` and optionally `document_id(s)` on every query
- **Isolation:** No cross-user retrieval is possible when filters are applied correctly

**DECIDED:** Single Qdrant collection `document_chunks` with payload-based filtering.

---

## 11. Background Jobs Architecture

**DECIDED:** FastAPI `BackgroundTasks` via a replaceable `DocumentProcessor` interface for MVP. Celery and Redis are intentionally excluded to minimize operational complexity.

| Job Type | Trigger | Worker Action |
|----------|---------|---------------|
| Document processing | Document upload | Extract, OCR, chunk, embed, store |
| Re-processing | User request or admin | Re-extract and re-embed document |
| Batch embedding | System task | Generate embeddings for pending chunks |
| Cleanup | Document deletion | Remove vectors from Qdrant, files from Storage |

**Job lifecycle:**
1. API creates `processing_jobs` record with `status: queued`
2. Background task dispatched in FastAPI
3. Processor updates status: `queued` → `processing` → `completed` / `failed`
4. Frontend can poll job status via API
5. Failed jobs store error details for debugging

**DECIDED:** Use SSE for chat streaming in MVP. Processing status updates via polling or SSE (TBD).

---

## 12. External Services

| Service | Purpose | Self-hosted? | Cost |
|---------|---------|-------------|------|
| Supabase | Auth, PostgreSQL, Storage | Cloud (free tier available) | Free tier for dev |
| Qdrant | Vector search | Self-hosted via Docker | Free (OSS) |
| Groq | LLM inference | Cloud API | Free tier available |
| Google Gemini | LLM + vision | Cloud API | Free tier available |
| Ollama | Local LLM | Self-hosted | Free (OSS) |
| Langfuse | LLM observability | Cloud or self-hosted | Free tier / OSS |

---

## 13. Failure Boundaries

| Failure | Impact | Mitigation |
|---------|--------|------------|
| Supabase down | Auth, DB, storage unavailable | Application is unavailable; no self-hosted fallback |
| Qdrant down | Vector search unavailable | Chat/Q&A fails gracefully; documents still viewable |
| Groq API down | Primary LLM unavailable | AI Gateway falls back to Gemini or Ollama |
| Gemini API down | Vision/multimodal unavailable | Degrade to text-only processing; fallback to Groq |
| Ollama down | Local LLM unavailable | Fall back to cloud providers |
| BackgroundTask crash | Processing job fails | Job marked as `failed`; user can retry |
| Langfuse down | No LLM tracing | Non-critical; application continues without observability |

**Design principle:** Failures in the AI/vector layer should degrade gracefully (show error, suggest retry) rather than crash the application. Failures in auth/database are hard dependencies.

---

## 14. High-Level Deployment Architecture

**PROPOSED:** Docker Compose for development and initial deployment.

```mermaid
graph TB
    subgraph Docker Compose
        FE["next-frontend<br/>:3000"]
        API["fastapi-backend<br/>:8000"]
        QD["qdrant<br/>:6333"]
        OL["ollama<br/>:11434"]
    end

    subgraph External
        SB["Supabase Cloud<br/>Auth + PostgreSQL + Storage"]
        GQ["Groq API"]
        GM["Gemini API"]
        LF["Langfuse"]
    end

    FE --> API
    API --> SB
    API --> QD
    API --> GQ
    API --> GM
    API --> OL
    API --> LF
```

**DECIDED:** Development uses Docker Compose with locally-run Qdrant and Ollama alongside cloud services (Supabase, Groq, Gemini).

**OPEN DECISION:** Production deployment target (VPS, cloud VM, container platform, serverless). Deferred until post-MVP.

---

## 15. Health Monitoring & Service Availability

### 15.1 Purpose

The backend exposes a health endpoint for **legitimate operational monitoring**: verifying that the process is running and that critical infrastructure dependencies are reachable. This is not a mechanism for defeating cloud provider inactivity policies — it is standard production observability practice.

### 15.2 Liveness vs. Readiness

| Concept | Question | Failure Meaning |
|---------|----------|-----------------|
| **Liveness** | Is the backend process alive? | Process has crashed or is deadlocked |
| **Readiness** | Can the backend serve requests? | A critical dependency (database, vector store) is unreachable |

The eventual implementation may expose both as separate endpoints:

| Endpoint | Concept | Description |
|----------|---------|-------------|
| `GET /health` | Liveness | Backend process is running; lightweight, always fast |
| `GET /ready` | Readiness | All critical dependencies are reachable; slightly heavier |

Neither endpoint is implemented yet. See `API_SPEC.md` for the conceptual design.

### 15.3 Dependency Checks

The readiness probe checks the following infrastructure boundaries:

| Dependency | Check | Method |
|------------|-------|--------|
| Supabase PostgreSQL | Database is reachable | Lightweight query (e.g., `SELECT 1`) |
| Qdrant | Vector store is reachable | Qdrant status or collections API |

Dependency checks are **read-only** and return no user data, no document content, and no secrets.

### 15.4 Health Check Architecture

```mermaid
flowchart TD
    M["Scheduled External Monitor<br/>(GitHub Actions / external service)"]
    H["FastAPI Health Endpoint<br/>GET /health or GET /ready"]
    DB["Supabase PostgreSQL"]
    V["Qdrant"]
    R["Health Result<br/>{ status, timestamp, dependencies }"]

    M --> H
    H --> DB
    H --> V
    DB --> R
    V --> R
```

The monitor calls the backend health endpoint, which checks its infrastructure dependencies and returns a structured status result. The monitor then alerts on failure.

### 15.5 Infrastructure Abstraction

Health checks interact with the infrastructure layer — the same boundary used by all other services — and do not embed provider-specific logic in business logic:

```
FastAPI Health Endpoint
        ↓
Health Check Service
        ↓
Infrastructure Interfaces
        ├── Database Repository   (Supabase)
        └── Vector Store Client  (Qdrant)
```

This keeps provider-specific connection details inside their respective infrastructure adapters, not scattered through application code.

### 15.6 Scheduled External Monitoring

In production, an external scheduler periodically calls the health endpoint to detect outages. Candidates include:

- GitHub Actions (scheduled workflow)
- A free uptime monitoring service
- Another appropriate scheduler

**Scheduling guidance:**
- The cadence should be appropriate for operational awareness — not unnecessarily frequent
- Every few minutes to every few days depending on the production SLA
- Do **not** use per-minute or per-second polling for a portfolio or early-stage deployment
- Do **not** use browser-based polling or client-side loops for infrastructure health
- The scheduler is for operational visibility, not for gaming provider inactivity policies

### 15.7 Supabase Free-Tier Availability

Supabase free-tier projects may be paused after a period of low activity. The following positions are documented explicitly:

| Position | Statement |
|----------|-----------|
| Health checks do NOT guarantee activity prevention | Supabase's inactivity policy is not defeated by external pings |
| No circumvention intent | The monitoring system is designed for operational health, not policy gaming |
| Manual resume is always available | If a dev/portfolio project is paused, it can be resumed manually through the Supabase dashboard |
| Paid plans for guaranteed availability | If continuous availability is required for production, a paid Supabase plan (or alternative provider) should be evaluated |
| Free-tier behaviour is not permanent | Supabase's inactivity policy may change; do not design the system around any assumption about it |

### 15.8 Health Response Contract

The health endpoint returns a structured response with no sensitive information:

```json
{
  "status": "healthy",
  "timestamp": "2026-08-15T12:00:00Z",
  "dependencies": {
    "database": "healthy",
    "vector_store": "healthy"
  }
}
```

What the response MUST NOT include:

- Database connection strings or credentials
- API keys or tokens
- Internal hostnames or ports
- Stack traces or error details
- User data or document content

See `SECURITY.md` §15 for full security requirements for this endpoint.

---

## 16. Open Decisions Summary

| ID | Decision | Status |
|----|----------|--------|
| OD-ARCH-01 | Chunking strategy (fixed-size, semantic, hybrid) | OPEN DECISION |
| OD-ARCH-04 | AI Gateway routing rules | OPEN DECISION |
| OD-ARCH-07 | Production deployment target | OPEN DECISION |
| OD-ARCH-08 | External monitoring provider (GitHub Actions / uptime service) | OPEN DECISION |
| OD-ARCH-09 | Health check cadence for production monitoring | OPEN DECISION |
| OD-ARCH-10 | Separate `/health` + `/ready` vs. single endpoint | PROPOSED: separate |

## Public release qualification

Supabase Auth remains the account authority. Configure the public application origin without a trailing slash and allow only the exact callback URLs. The confirmation and recovery templates in `supabase/templates` target an interstitial that consumes the one-time token only after a user submits the form. Recovery binds the form to the verified Supabase session and gives it a ten-minute window. Registration stays closed until the application switch, confirmed-email enforcement, a verified SMTP sender and server-side Turnstile are all in place. Configure a 12-character minimum on Supabase as well as in the application. Leave link tracking disabled and test a real external recipient before opening registration.

Use the operator worker with one concurrent ingestion and existing fenced retries. Render Free does not provide a background worker, and its web instance can sleep or restart. An API-spawned processing task or request-bound run shares the serving budget and has not demonstrated safe cold-start, memory and crash recovery behavior. No additional host or keepalive traffic is used. New uploads pause when the operator heartbeat expires.

The API startup path no longer calls the model catalog. Configured provider fallback stays in the gateway, quota accounting applies to every retry, and the gateway discards partial answers when generation fails. The readiness endpoint checks database access separately from process liveness. API timers use the route pattern and a generated request ID. Retrieval times the embedding, index and authoritative validation steps without including inputs. A bounded cache holds only model-specific query vectors, partitioned by owner and exact query digest. Qdrant retrieval and authoritative ownership, page and generation validation run on every search.

The application displays real upload progress, reports the current generation stage and allows cancellation. Answer text is still released only after verification and persistence. The document list insert and registration path keeps the existing 15 MB production cap and all emergency policies. Upload retries retain the existing durable job fences.

### Qualification evidence

Eight warm public requests per endpoint from the developer machine returned HTTP 200. The median server-response start was 373 ms for the Vercel login page and 411 ms for Render health. The observations include internet and TLS latency. The service state before the series was unknown, so the slowest observation is not a verified cold start or p95 estimate. A separate eight-run isolated lifecycle test with a deterministic 250 ms model-catalog response measured median time to lifecycle yield at 260.41 ms before and 0.04 ms after, with eight catalog calls removed. This measures application lifecycle work only. Actual provider generation time, hosted cold starts and production frontend vitals need a post-deploy measurement.

Public release requires a permitted scope for AI processing. Gemini unpaid terms exclude sensitive, personal and confidential content and restrict age and regional availability. A public synthetic-document demo and a public private-document service have different provider requirements. Keep public signup closed until the chosen scope and its controls are approved. For rollback, keep the existing deployment identities available, close signup first, and leave all existing ownership and write protections active. No schema migration is required for this candidate.

### Public launch prerequisites and performance baseline

On 6 December 2026, the hosted Auth settings confirmed that email/password is enabled, confirmation is required, and signup is disabled. Custom SMTP and CAPTCHA are unset, the redirect allowlist is empty and the Auth password floor is six characters. The built-in sender is restricted to project team addresses. It cannot validate public email delivery. The schema provisions profiles from the Auth insert trigger. A real external signup must confirm that trigger and the current hosted policies together. [Supabase SMTP](https://supabase.com/docs/guides/auth/auth-smtp)

Mailjet Free is the preferred transactional SMTP provider. The plan includes SMTP relay and 200 messages per day, 6,000 per month, and 1,000 stored contacts. In Mailjet, confirm **Free** under **Account settings → Subscription**. Under **Add a Sender Domain or Address**, add the sender and complete mailbox verification until its status is **Active**. Authenticate an existing owned domain with SPF and DKIM if available. A verified freemail address can still fail delivery. Under **Account tracking settings**, disable click and open tracking for the sending API key. Under **SMTP and SEND API settings**, retrieve its SMTP credentials. [Mailjet Free](https://www.mailjet.com/pricing/) · [Sender activation](https://documentation.mailjet.com/hc/en-us/articles/360042759253-How-to-add-a-sender-address) · [Tracking controls](https://documentation.mailjet.com/hc/en-us/articles/51109335532571-Email-Tracking-Pixels-and-Consent-CNIL-and-Garante-Guidance)

| Supabase custom SMTP field | Mailjet Free | Dedicated Gmail beta fallback |
| --- | --- | --- |
| Host | `in-v3.mailjet.com` | `smtp.gmail.com` |
| Port | `587` with STARTTLS | `587` with STARTTLS |
| Username | Mailjet API key | Full dedicated Gmail address |
| Password | Matching Mailjet secret key | App password from a dedicated Google account with two-step verification |
| Sender email and name | Active Mailjet sender, `DocuMind AI` | Same dedicated Gmail address, `DocuMind AI` |
| Minimum interval | 60 seconds per address | 60 seconds per address |
| Supabase project email rate | 6 messages per hour initially | 2 messages per hour for a bounded beta |

Enter credentials in **Supabase Authentication → Email → SMTP Settings**. Six sends per hour allow 144 per day with headroom below the Mailjet cap when the account is dedicated. Other traffic counts against that allowance. Gmail sending and abuse limits can interrupt delivery. Use the Gmail fallback only for a bounded beta after external acceptance. [Mailjet SMTP](https://documentation.mailjet.com/hc/en-us/articles/37251169295003--Quick-Start-with-Mailjet) · [Gmail SMTP](https://support.google.com/mail/answer/7104828) · [Google app passwords](https://support.google.com/accounts/answer/185833)

For staged acceptance, use `https://documind-ai-alpha-six.vercel.app` as the canonical Auth site. Allow the exact application callback and recovery callback URLs (`/auth/callback` and `/auth/callback?next=/reset-password`). Install the repo's confirmation and recovery templates and set the Auth password floor to 12. Configure the same Turnstile widget on the staged frontend and in Supabase. Supabase enforces CAPTCHA and Auth rate limits at the API boundary. Enable CAPTCHA only after the sign-in and recovery pages equipped with the widget are ready to serve traffic. Keep the signup switch closed until the delivery and data-scope plan is approved. During an approved cutover, test a real external mailbox and a second isolated identity, then close signup again if delivery, session or tenant checks fail. [Auth rate limits](https://supabase.com/docs/guides/auth/rate-limits) · [Auth CAPTCHA](https://supabase.com/docs/guides/auth/auth-captcha)

The pinned legacy RAG path uses Gemini for embeddings, optional enrichment, summarization and text fallback. The document library is the default authenticated dashboard. With `DOCUMIND_PUBLIC_DEMO=true`, its **Try the preset demo** link opens a separate view of the versioned Harbor Garden synthetic PDF and fixed questions. Answers carry a visible preset demonstration label. Rendering Markdown on the server and switching answers locally keeps the demonstration independent of Render and model latency. `ALLOW_LEGACY_MODEL_PIPELINE=false` is the qualifying API and worker default. It rejects private upload signing, registration, retry, vector search and message generation before Storage, quota or model work. Deploying this guard to production pauses those operations for existing users too, so the release requires an explicit rollout decision. Keep the current data, owner-scoped reads, restrictive policies, fenced job state and held job. The signup and demo frontend switches are independent. Verify an eligible or disabled inference path before opening registration. [Gemini terms](https://ai.google.dev/gemini-api/terms)

Keep `DOCUMIND_PUBLIC_SIGNUP=false` on production during preflight. Both hosted Free slots are occupied. Use a local Supabase Auth and Mailpit pair when available. This Windows environment has neither Docker nor WSL, so the native acceptance uses a loopback Auth fixture for browser behavior and disposable PostgreSQL for the signup guard. Neither fixture verifies Mailjet delivery. Keep email confirmation required, set a 12-character password floor for cutover, and retain the existing per-address and per-IP limits. Install the token-hash templates only after `/auth/confirm` is available and tested.

### Restricted external email acceptance on the existing project

1. First restore existing-user login with the matched frontend. Verify an Active Mailjet Free sender and matching SMTP credentials, and authorize distinct synthetic test identities whose mailbox is outside the Supabase team. The current connected inbox belongs to the team. Keep the production Site URL and exact callback allowlist. Install the confirmation and recovery templates after the frontend route is verified. Record the existing Auth settings and demonstrate that private routes for the pilot identities cannot reach the ineligible legacy inference lane. A frontend signup flag or the absence of a signup link cannot restrict direct Auth or API requests.
2. Review [the empty-by-default signup canary](evidence/auth-canary-gate.sql). Install it with hosted signup still disabled, authorize only the SHA-256 hashes of the exact test addresses with an expiry of at most 30 minutes, and attach it as `pg-functions://postgres/documind_auth_canary/before_user_created`. The production project has no existing Before User Created hook. Recheck this before attaching. The Supabase Auth administrator gets read and execute access. Browser roles have no access to the table or function. [Supabase Before User Created Hook](https://supabase.com/docs/guides/auth/auth-hooks/before-user-created-hook)
3. Review the exact window and verify the hook and CAPTCHA before opening Supabase signup. Use a protected candidate for the signup form. The hosted switch enables direct public requests even while the public UI hides signup. Only the exact canary identities may pass the Auth hook. First check that a synthetic address outside the list is rejected with a valid challenge; close signup and stop if the gate is bypassed or the test is ambiguous. Keep an operator ready to close the switch throughout the window.
4. Register the canary with normal email/password signup. Verify external Mailjet delivery, resend with the existing interval, click confirmation, confirm profile creation, sign in, refresh the session, sign out, and complete recovery with the new password. Verify two-account isolation without private data and capture only sanitized outcomes. Close production signup immediately on failure or completion, verify closure with the management endpoint, then restore the previous hook configuration. Let the canary entries expire. Preserve any created test records and existing production data. Open public signup only after acceptance and a verified inference rollout. No other Supabase project is used.

### Minimum production change and rollback

The verified Render baseline is `documind-api-secure`, service `srv-dc9eigjl550s73bsujjg`, live deployment `dep-dc9r20jm8hqs739duf2g` and image `sha256:2943eb94df68b1e747fa1fff70c234b2c856c3d0eb40f4535ba6d0fbba62ce53`. It is Free in Oregon with auto-deploy disabled. The older vulnerable service stays suspended.

Production Supabase now has Turnstile enabled with a stored secret and signup disabled. The active login frontend lacks the challenge and `/auth/confirm` returns 404. A synthetic password grant without a challenge returned `captcha_failed`. Prepare a widget-equipped Vercel deployment with the matching public site key, retain the stored secret in Supabase, and keep signup closed. Check the widget's production and canary hostnames, complete a real sign-in on the staged frontend, and then promote the frontend with approval. This login repair can preserve the current Render deployment and database. If a temporary restoration of the previous CAPTCHA-off setting is needed, require explicit approval, retain signup closure and rate limits, and return CAPTCHA to enabled when the matching frontend passes. Never roll back to a frontend without a widget while CAPTCHA remains enforced or to a frontend without the interstitial while token-hash templates are active.

Separately, the same production approval can condition public activation on the staged external Mailjet signup and recovery acceptance, production template and password-floor cutover, an explicitly approved inference policy and verified backend artifact, and a two-tenant production acceptance run. Keep production data and migrations intact. If the guarded backend is selected, the feature impact on existing users is an explicit pause of ineligible private upload and generation. Restore the prior safe frontend or Auth configuration on failure while keeping signup closed. Backend rollback must retain the approved data-handling boundary.

The frontend-only follow-up passed scoped lint, a production build, and a Chromium fixture that covered missing and expired challenges, forwarding a completed challenge through the existing login action, default library navigation, the preset disclosure, and a physical-page citation. Backend, migration, and dependency inputs match `28622b1`. Reuse that backend's 59 container regressions and image scan. Real hosted verification still requires the matched Vercel site key and authorized SMTP acceptance.

The protected deployment of `75b12ac` reported “Unable to connect to website.” A browser probe with the real public key loaded both the Cloudflare script and iframe with HTTP 200 on the production and staged hostnames. Neither challenge completed and neither produced error 110200 within the observation window. Hostname authorization and the stored key pair therefore still require confirmation. The focused frontend revision reports the callback code, distinguishes a rejected hostname from script or iframe failures, limits manual retries to two per form, and removes the previous widget before rendering a retry. The production CAPTCHA bypass remains temporary, with signup closed and rate limits retained. [Turnstile error codes](https://developers.cloudflare.com/turnstile/troubleshooting/client-side-errors/error-codes/)

The revised frontend passed lint, build, and Chromium fixtures for SDK failure and recovery, iframe and hostname errors, expiry, timeout, the retry cap, and removal of the previous widget. PostgreSQL 17 passed the canary tests for an empty allowlist, an exact address, expiration, alternate providers, anonymous and malformed events, and client access restrictions. The SQL is an operator-reviewed artifact outside the migration directory, and remains unapplied to production.

The authenticated Chromium fixture rejected unauthenticated and unverified sessions, exercised both answer tables and physical-page links, and verified the abstention. Twenty warm loopback navigations with stub Supabase Auth reached the demo dashboard in 110.1 ms p50 and 123.7 ms p95. Twenty preset selections displayed the answer in 43.6 ms p50 and 67.5 ms p95, including browser automation overhead. There were no failures and zero calls to the application API. The focused API suite passed 20 tests, including the no-provider boundary and fenced-worker cases. These results measure the demo and local Auth fixture. Hosted login, actual email delivery, and upload-to-ready measurements still need a qualified external test. An interview question for this change is where to enforce a data-handling boundary so that a client cannot bypass it with a direct API request.

### Private inference options

- **Extraction and OCR.** Keep PDF and DOCX extraction local. Any privacy-eligible scan or image workflow needs a separately qualified local OCR path or a reviewed equivalent. Keep the Gemini vision and summarization paths disabled for private jobs. Local execution has no per-document provider fee or external retention, with throughput limited by the measured worker hardware.
- **Embedding.** Reuse the pinned BGE ONNX CPU experiment as the starting point. Run the same model, tokenizer and normalization on ingestion and queries, with model version on each vector generation. A parallel index can be populated and compared without deleting the existing Gemini index. Measure model memory, throughput and retrieval quality on the target host, including non-English queries before offering language coverage. Local CPU inference has no provider quota or geographic service restriction. Model and runtime licenses, hardware limits, egress isolation and a reversible read-pointer switch remain rollout gates. [BAAI model card](https://huggingface.co/BAAI/bge-small-en-v1.5) · [FastEmbed releases](https://github.com/qdrant/fastembed/releases)
- **Generation.** Cloudflare Workers AI standard stateless inference is a candidate because it publishes zero data retention and no training commitments, subject to stated exceptions. Workers Free includes 10,000 neurons per day shared across the account. Before any private use, verify the exact supported model, license, account entitlement, permitted audience and processing regions, acceptable data residency, and effective cost, with paid usage and stateful logging disabled. Groq publishes free limits for `openai/gpt-oss-20b` and offers a zero-data-retention setting with U.S. data handling. Its Services Agreement limits its services to developer/business use; confirm the customer application's audience is permitted, and verify the account's retention, terms and budgets before reliance. Local generation remains a candidate where an external transfer is unsuitable, subject to model license, hardware availability and measured answer quality. None is qualified for unrestricted private processing. [Cloudflare data usage](https://developers.cloudflare.com/workers-ai/platform/data-usage/) · [Cloudflare Free allowance](https://developers.cloudflare.com/workers-ai/platform/pricing/) · [Groq rates](https://console.groq.com/docs/rate-limits) · [Groq data controls](https://console.groq.com/docs/your-data) · [Groq terms](https://console.groq.com/docs/legal/services-agreement)

`@cf/openai/gpt-oss-20b` is the first Cloudflare candidate to benchmark on synthetic RAG questions. The published rates are 18,182 and 27,273 neurons per million input and output tokens, respectively. A request using 3,000 input and 500 output tokens would use about 68 neurons, an arithmetic ceiling of roughly 146 such requests per day within the shared Free allocation before reasoning overhead, retries and competing usage. Reserve conservatively and stop on budget exhaustion. Cloudflare lists Workers AI as incompatible with Regional Services. Country-local processing cannot be inferred from a regional Worker or a metadata boundary. Use local generation for residency-bound data unless a supported contract and processing location are verified. Account access, operational limits and answer-quality results remain open. [Model](https://developers.cloudflare.com/workers-ai/models/gpt-oss-20b/) · [Pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/) · [Localization compatibility](https://developers.cloudflare.com/data-localization/compatibility/)

On the two-page Harbor Garden fixture, the pinned local BGE model ranked the correct physical page first for four new answerable paraphrases. Both unrelated questions still returned a nearest page, with cosine scores of 0.4494. The four positive scores ranged from 0.6275 to 0.6966. The median embedding and ranking time was 9.3 ms across these six CPU queries. This small check explains why a nearest neighbor cannot substitute for evidence sufficiency or justify a production score threshold. Extend the labelled corpus to multi-document, multilingual and adversarial questions and measure abstention before selecting a private retrieval profile.

Retain the operator-driven worker. Its heartbeat gates fresh uploads, registration and retry while existing indexed reads remain available. The existing database leases, fencing and retry cleanup support an operator starting the same worker on another approved host. Request-triggered work would compete with chat under the Render Free web instance's 0.1 CPU and 512 MB allocation. A Render background worker has no Free plan. OCI Always Free compute is a potential independent host if an account and capacity are available, but idle instances can be reclaimed and no such host has been qualified here. [Render Free](https://render.com/docs/free) · [Render compute plans](https://render.com/docs/compute-plans) · [OCI Always Free](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)

| Public endpoint | Warm HTTP 200 samples | Median TTFB | TTFB range |
| --- | ---: | ---: | ---: |
| Vercel `/login` | 8 | 438 ms | 385–906 ms |
| Render `/health` | 8 | 403 ms | 385–927 ms |
| Render `/ready` | 8 | 412 ms | 383–926 ms |

The first Render health request took 46.55 seconds and a later initial readiness request took 12.48 seconds. The prior idle state was unknown. These are public HTTP time-to-first-byte measurements from one network, including TLS and network transit. The single observations do not establish platform cold-start duration. Eight samples per endpoint are insufficient for a useful p95 estimate. Authenticated dashboard, RAG and upload timings and browser vitals still require controlled acceptance runs with the matching deployment identities. No additional infrastructure was used.

The workspace now subscribes to Supabase browser session updates and clears its private workspace when sign-out or an account change removes the expected identity. Server rendering still verifies the user and confirmed email. The API still validates each bearer token. RAG loads at most ten recent message rows using the existing conversation/timestamp index, carries up to four short prior questions as reference, and reuses the authorized parent title from the chunk lookup. This removes one database request per distinct document in the generation path. Broad retrieval prioritizes the first candidate from each page under the byte budget. That improves evidence diversity and leaves whole-document coverage and semantic claim verification open. No new index, migration or provider call is required. Roll back by selecting the previous secure artifact and keeping the hosted policy controls in place. An interview question for this change is how cached client credentials can expire during a long session and where authorization should still be enforced after refresh.

The local qualification passed 139 backend tests, the frontend build and Chromium fixture checks for anonymous routes, session refresh and sign-out. The production login page had median LCP of 676 ms in three fresh browser contexts and 364 ms on their warm repeat navigations. CLS was 0 in all six observations. The three fresh navigations transferred approximately 147 kB of JavaScript each. These are lab observations, with no representative INP measurement. Three native loopback API process starts took 2.60–3.70 s to the first successful liveness request. Sixty warm liveness requests had p50 15.69 ms, p95 18.32 ms and zero failures. The loopback run isolates process startup and excludes Render sleep, database access and model inference. The Linux test image includes the same pinned async pytest plugin used for local RAG tests. The test dependencies belong to the qualification stage only.
