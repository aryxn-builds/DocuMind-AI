<div align="center">
  <h1>DocuMind AI</h1>
  <p><strong>A True Page-Aware Multimodal RAG Workspace</strong></p>
  
  [![TypeScript](https://img.shields.io/badge/TypeScript-007ACC?style=for-the-badge&logo=typescript&logoColor=white)](https://www.typescriptlang.org/)
  [![Next.js](https://img.shields.io/badge/Next.js-000000?style=for-the-badge&logo=nextdotjs&logoColor=white)](https://nextjs.org/)
  [![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
  [![Python](https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
  [![Supabase](https://img.shields.io/badge/Supabase-3ECF8E?style=for-the-badge&logo=supabase&logoColor=white)](https://supabase.com/)
  [![Qdrant](https://img.shields.io/badge/Qdrant-EF3956?style=for-the-badge&logo=qdrant&logoColor=white)](https://qdrant.tech/)
</div>

<br />

DocuMind AI is a full-stack, production-ready AI workspace that allows users to upload documents (PDFs, DOCX, images) and interact with them through natural language. Built with a focus on reliability, true page-aware citations, and streaming performance, DocuMind AI ensures that every answer is grounded in your actual documents—not hallucinated.

---


## Secure ingestion and answer restoration

The release uses the existing PostgreSQL ingestion queue and an operator-run worker on existing hardware. The Render API accepts a reservation only when quota enforcement is enabled and a compatible worker has announced its availability within 45 seconds. The worker claims fenced jobs, checks object metadata and version before processing, and publishes a generation only after its chunks and vectors are ready. Interrupted attempts are recovered by the database lease. The worker polls Supabase for work and does not send keepalive traffic to Render. Uploads are paused while the operator worker is unavailable.

The four December migrations must be rehearsed and explicitly approved before this candidate runs on the hosted database. Apply the additional write-boundary policies with the nine emergency restrictions in place. Owner reads remain available. Service-role signed URLs are scoped to reserved canonical keys and do not enable overwrite. No historical document or vector cleanup is part of this transition.

Before starting the operator worker, verify the existing Qdrant collection has the keyword index on `ingestion_generation`, in addition to the owner, document and page indexes. Strict Qdrant Cloud filtering needs these indexes for fenced cleanup. The worker refuses to advertise if a required index is missing. Supabase signed upload tokens remain valid for two hours after issuance, including if admission is later paused. Wait for previously issued tokens to expire before assuming direct upload writes have fully stopped.

Keep the emergency image and maintenance deployment available for rollback. If rollback is needed, stop admission and the worker, keep the migrations and data, and restore the last qualified application. The [policy apply](docs/evidence/restoration-write-boundary.sql) and [rollback](docs/evidence/restoration-write-boundary-rollback.sql) scripts are separate from the migrations.

Chat uses authoritative database excerpts and validates generated source labels before streaming a finalized Markdown answer. If the model omits valid citations, the response explains the limitation and shows a verified excerpt when available. The answer and its citations are saved in one transaction. This improves reload consistency and delays the first answer text until validation completes. Selected excerpts may only cover part of a document. Search checks the current document and chunk generation on each result so cache state cannot surface retired evidence.

## Table of Contents

- [What is DocuMind AI?](#what-is-documind-ai)
- [Why DocuMind AI is Different](#why-documind-ai-is-different)
- [Features](#features)
- [System Architecture](#system-architecture)
- [End-to-End Data Flow](#end-to-end-data-flow)
- [RAG Architecture](#rag-architecture)
- [Chat & Conversation Architecture](#chat--conversation-architecture)
- [AI Gateway](#ai-gateway)
- [Real-Time Streaming](#real-time-streaming)
- [Security](#security)
- [Database Design](#database-design)
- [Project Structure](#project-structure)
- [API Overview](#api-overview)
- [Tech Stack](#tech-stack)
- [Environment Variables](#environment-variables)
- [Local Development](#local-development)
- [Testing](#testing)
- [Production & Deployment](#production--deployment)
- [Performance Engineering](#performance-engineering)
- [Evaluation & Benchmark Metrics](#evaluation--benchmark-metrics)
- [Known Limitations](#known-limitations)
- [Future Improvements](#future-improvements)
- [Qdrant Cloud Keep-Alive](#qdrant-cloud-keep-alive)

---

## What is DocuMind AI?

Normal Retrieval-Augmented Generation (RAG) systems fail when asked specific, structural questions like *"What is on page 4?"* or *"Compare pages 10 and 12"*, because they rely entirely on semantic similarity rather than document structure. 

DocuMind AI solves this by combining semantic search with strict structural metadata filtering. It understands the physical structure of your documents (pages, ranges) and dynamically routes your queries to the right retrieval strategy, ensuring grounded, accurate answers with exact page citations.

---

## Why DocuMind AI is Different

- **Page-Aware Retrieval**: Ask for specific pages, and the backend explicitly filters the vector search by page number.
- **Multi-Page & Range Queries**: Ask to compare specific pages (e.g., *"Compare pages 10 and 15"*).
- **Persistent Conversation History**: A ChatGPT-style sidebar allows you to maintain multiple ongoing conversations per document.
- **Robust SSE Streaming**: A custom streaming parser that handles arbitrary TCP chunk boundaries without dropping tokens.
- **Resilient AI Fallback**: Groq handles primary generation for ultra-low latency, seamlessly falling back to Google Gemini on rate limits or failures.
- **Secure Isolation**: Supabase Row Level Security (RLS) ensures absolute data privacy across users.

---

## Features

- **Authentication**: Full signup, sign-in, forgot/reset password flows (via Supabase Auth) with password visibility toggles.
- **Document Management**: Upload PDFs, DOCX, and images. Documents are processed asynchronously via FastAPI BackgroundTasks.
- **Multimodal Intelligence**: Extracts text, tables, and processes images natively via Google Gemini.
- **ChatGPT-Style Chat**: 
  - Persistent chat history across page refreshes.
  - Multiple distinct conversations per document.
  - Sidebar for conversation switching and navigation.
  - Cross-document conversation navigation.
- **Advanced Querying**:
  - Page-specific questions (e.g., *"Summarize page 5"*).
  - Multi-page comparison.
  - Document summarization.
  - General semantic Q&A.
- **Reliability & UX**:
  - Real-time SSE streaming.
  - Automatic AI provider fallback.
  - Explicit inline citations linked to source pages.
  - Graceful error boundaries and frontend handling.

---

## System Architecture

```mermaid
graph TD
    %% Styling
    classDef frontend fill:#000,stroke:#333,stroke-width:1px,color:#fff
    classDef backend fill:#009688,stroke:#00695c,stroke-width:1px,color:#fff
    classDef db fill:#3ECF8E,stroke:#2e9668,stroke-width:1px,color:#fff
    classDef vector fill:#EF3956,stroke:#c2185b,stroke-width:1px,color:#fff
    classDef ai fill:#3776AB,stroke:#2b5b84,stroke-width:1px,color:#fff

    %% Nodes
    Client["Next.js 16.3.1 App Router<br>(React 19, Tailwind v4)"]:::frontend
    API["FastAPI Backend<br>(Python 3.11+)"]:::backend
    Supabase["Supabase<br>(Auth, Postgres DB, Storage)"]:::db
    Qdrant["Qdrant<br>(Vector Database)"]:::vector
    AIGateway["AI Gateway<br>(Groq + Gemini)"]:::ai
    Background["FastAPI BackgroundTasks<br>(Document Processing)"]:::backend

    %% Connections
    Client <-->|REST / SSE Streaming| API
    Client <-->|Direct Auth & Storage| Supabase
    API <-->|SQL Queries / RLS| Supabase
    API <-->|Semantic Search| Qdrant
    API <-->|LLM Generation| AIGateway
    API -->|Offload Ingestion| Background
    Background -->|Store Embeddings| Qdrant
```

Authentication is handled directly between the Client and Supabase via JWTs. The Client passes the JWT to the FastAPI backend, which enforces authorization against Supabase and Qdrant payloads. Storage is handled via Supabase Storage buckets.

---

## End-to-End Data Flow

1. **Upload**: User uploads a document. The client gets a signed URL from Supabase and uploads the file directly to Storage.
2. **Registration**: The frontend registers the document with the FastAPI backend.
3. **Processing**: FastAPI hands the processing off to a `BackgroundTask`.
4. **Chunking**: The document is parsed (PyMuPDF/python-docx), and text/images are chunked.
5. **Embedding**: `BAAI/bge-small-en-v1.5` generates embeddings.
6. **Storage**: Vectors are pushed to Qdrant (tagged with `user_id` and `document_id`).
7. **Querying**: User asks a question in the chat UI.
8. **Routing**: The backend `QueryRouter` classifies the intent (e.g., `PAGE_QUERY`).
9. **Retrieval**: Qdrant retrieves relevant chunks using payload filters.
10. **Context**: Context is injected into the LLM prompt with explicit `[Source: id]` tags.
11. **Generation**: The AI Gateway streams the response from Groq (or Gemini).
12. **Streaming**: The frontend parses the SSE stream and renders markdown/citations.
13. **Persistence**: The final message and citations are persisted to the Supabase PostgreSQL database.

### Workflow Visualization

```mermaid
sequenceDiagram
    actor User
    participant NextJS as Next.js (Client)
    participant Supabase as Supabase (Auth/Storage/DB)
    participant FastAPI as FastAPI (Backend)
    participant BG as Background Task
    participant Qdrant as Qdrant (Vector DB)
    participant LLM as AI Gateway (Groq/Gemini)

    %% 1. Upload Flow
    rect rgb(240, 240, 240)
        Note right of User: Document Ingestion
        User->>NextJS: Uploads Document
        NextJS->>Supabase: Direct Upload to Storage Bucket
        NextJS->>FastAPI: Register Document Metadata
        FastAPI->>Supabase: Save to 'documents' table
        FastAPI-->>BG: Spawn parsing job
        BG->>BG: Parse & Chunk (PyMuPDF)
        BG->>BG: Generate Embeddings (BGE-small)
        BG->>Qdrant: Store Vectors + Metadata
    end

    %% 2. Chat Flow
    rect rgb(230, 245, 255)
        Note right of User: Chat & RAG Flow
        User->>NextJS: Asks a question
        NextJS->>FastAPI: POST /messages
        FastAPI->>FastAPI: QueryRouter intent classification
        FastAPI->>Qdrant: Semantic Search + Strict Payload Filter
        Qdrant-->>FastAPI: Top-K Context Chunks
        FastAPI->>LLM: Prompt + Context (with [Source: id] tags)
        LLM-->>FastAPI: Stream generation
        FastAPI-->>NextJS: SSE Stream (Text + Citations)
        NextJS-->>User: Render real-time markdown
        FastAPI->>Supabase: Persist final message & citations
    end
```

---

## RAG Architecture

The RAG pipeline is built around a deterministic `QueryRouter` that classifies user intent via regex and NLP heuristics into five categories:
- `PAGE_QUERY`: "What is the total on page 4?" -> Applies a strict Qdrant payload filter for `page_number == 4`.
- `MULTI_PAGE_QUERY`: "Compare pages 10 and 18." -> Filters for `page_number IN [10, 18]`.
- `PAGE_RANGE_QUERY`: "Summarize pages 10-15." -> Filters for `page_number >= 10 AND page_number <= 15`.
- `DOCUMENT_SUMMARY`: "Summarize this document." -> Retrieves the introduction, conclusion, and a dense sample of chunks.
- `GENERAL_SEMANTIC`: Standard vector similarity search.

If retrieval yields zero results (e.g., asking about page 99 in a 5-page document), the system gracefully informs the user rather than hallucinating an answer.

---

## Chat & Conversation Architecture

DocuMind AI utilizes a persistent, ChatGPT-style conversation model:
- **Conversations**: A user can have multiple active conversations per document.
- **Persistence**: Chat history is persisted in PostgreSQL. refreshing the page or switching documents retains the exact chat state.
- **Lazy Creation**: A conversation is only created in the database when the user sends their *first* message, preventing empty orphaned threads.
- **Sidebar Navigation**: Users can instantly switch between ongoing conversations via the collapsible sidebar.

---

## AI Gateway

To guarantee uptime and minimize latency, DocuMind implements a custom `AIGateway` (`app.ai.gateway`). 

- **Primary Provider**: **Groq** (`qwen/qwen3.6-27b`) for ultra-fast text inference.
- **Primary Fallback**: **Google Gemini** (`gemini-3.5-flash`) takes over seamlessly if Groq hits rate limits (HTTP 429), goes offline (HTTP 503), or if the query requires multimodal vision context.
- **Secondary Fallback**: If `gemini-3.5-flash` fails, it cascades to `gemini-3.6-flash`.

The gateway is built with asynchronous Python, specifically catching `Event loop is closed` errors and re-instantiating clients to ensure long-running workers never hang.

---

## Real-Time Streaming

Instead of relying on brittle generic fetch loops, DocuMind AI implements a custom Server-Sent Events (SSE) parser (`extractSseEvents` in `ChatPanel.tsx`). 

TCP chunks do not respect application-level message boundaries. Our parser maintains a mutable string buffer, slicing off complete JSON payloads only when a `\n\n` boundary is detected. This prevents `JSONDecodeError`s when a single generated word is split across two network packets, ensuring a flawlessly smooth typing animation.

---

## Security

DocuMind AI employs strict security isolation:
- **Supabase Authentication**: Secure JWT generation and session management.
- **Supabase RLS**: PostgreSQL Row Level Security guarantees that users can only `SELECT`, `INSERT`, `UPDATE`, or `DELETE` documents, conversations, and messages where `user_id == auth.uid()`.
- **Backend Authorization**: The FastAPI backend validates the Supabase JWT on every request via dependency injection (`get_current_user`).
- **Qdrant Filtering**: Qdrant does *not* support database-level RLS. Therefore, the FastAPI backend strictly enforces a `Must(FieldCondition(key="user_id", match=MatchValue(value=current_user.id)))` filter on *every single* vector search.
- **Secrets Management**: All keys are loaded via `pydantic-settings` from environment variables.

---

## Database Design

The relational database is powered by PostgreSQL (via Supabase) with the following core entities:

- `users`: Managed entirely by Supabase Auth (`auth.users`).
- `profiles`: Application-level user data, synced via triggers.
- `documents`: Metadata, upload status, and page counts.
- `conversations`: Belongs to a user and a document. Allows multiple threads per document.
- `messages`: Belongs to a conversation. Stores the user query and assistant response.
- `citations`: Belongs to a message. Stores the exact document chunk and page number referenced by the LLM.

All user-facing tables enforce Foreign Key constraints cascading on delete, and strict RLS policies.

---

## Project Structure

```text
DocuMind AI/
├── apps/
│   ├── web/           # Next.js 15 frontend (React 19, Tailwind CSS v4)
│   └── api/           # FastAPI backend (Python 3.14)
├── docs/              # Comprehensive Architecture & Design Docs
│   ├── ARCHITECTURE.md           # System architecture & component design
│   ├── AI_ARCHITECTURE.md        # RAG pipeline, chunking, AI gateway
│   ├── BENCHMARK_REPORT.md       # Complete 21-part performance benchmark
│   ├── DATABASE_SCHEMA.md        # Supabase Postgres schema, triggers, RLS
│   ├── API_SPEC.md               # REST and SSE API endpoint contracts
│   ├── SECURITY.md               # Threat modeling, JWT JWKS, tenancy
│   ├── EVALUATION.md             # Quality evaluation framework
│   ├── PRODUCT_SPEC.md           # Product vision, requirements & scope
│   ├── USER_FLOWS.md             # End-to-end user journeys
│   ├── DESIGN_SYSTEM.md          # UI theme, typography, components
│   ├── AGENTS.md                 # Pair programming and engineering rules
│   └── DECISION_LOG.md           # Architectural Decision Records (ADRs)
├── LICENSE            # MIT License
├── README.md          # Project Overview & Benchmarks
├── .env.example       # Environment template
└── docker-compose.yml # Local infrastructure (Qdrant)
```

---

## API Overview

Key FastAPI endpoints:
- **Auth**: Handled by Supabase SDK natively on the frontend.
- **Documents**:
  - `POST /api/v1/documents` - Register a newly uploaded document.
  - `GET /api/v1/documents/{id}` - Fetch document status.
- **Conversations**:
  - `POST /api/v1/conversations` - Create a new chat thread.
  - `GET /api/v1/conversations/{id}` - Load chat history.
- **Chat**:
  - `POST /api/v1/conversations/{id}/messages` - Stream an AI response (SSE).

---

## Tech Stack

| Layer | Technology |
| :--- | :--- |
| **Frontend** | Next.js 16.3.1 (App Router), React 19.2.8, Tailwind CSS v4, shadcn/ui |
| **Backend API** | FastAPI 0.115+, Python 3.11+ |
| **Database** | PostgreSQL (Supabase) |
| **Vector DB** | Qdrant 1.9.0+ |
| **AI Generation** | Groq (`qwen/qwen3.6-27b`), Gemini (`gemini-3.5-flash`) |
| **AI Embeddings** | `BAAI/bge-small-en-v1.5` |
| **Auth & Storage**| Supabase Auth, Supabase Storage |
| **Deployment** | Docker |

---

## Environment Variables

Copy `.env.example` to `.env` and populate the values. **Never commit `.env`**.

- `NEXT_PUBLIC_SUPABASE_URL`: Supabase project URL (Frontend & Backend).
- `NEXT_PUBLIC_SUPABASE_ANON_KEY`: Supabase Anon key (Frontend & Backend).
- `NEXT_PUBLIC_API_URL`: FastAPI url (e.g., `http://localhost:8000`).
- `SUPABASE_SERVICE_ROLE_KEY`: Supabase Service Role key (Backend only).
- `DATABASE_URL`: Postgres connection string (Backend only).
- `QDRANT_URL`: URL for Qdrant (e.g., `http://localhost:6333`).
- `GROQ_API_KEY`: Key from console.groq.com.
- `GEMINI_API_KEY`: Key from aistudio.google.com.

---

## Local Development

### 1. Clone & Configure
```bash
git clone https://github.com/aryxn-builds/DocuMind-AI.git
cd "DocuMind AI"
cp .env.example .env
# Fill in your API keys in the .env file
```

### 2. Start Infrastructure (Qdrant)
Ensure Docker Desktop is running.
```bash
docker compose up -d qdrant
```

### 3. Start Backend (FastAPI)
```bash
cd apps/api
python -m venv .venv

# Activate virtual environment
# Windows:
.venv\Scripts\activate
# Mac/Linux:
source .venv/bin/activate

pip install -r requirements.txt
python -m uvicorn app.main:app --reload --port 8000
```

### 4. Start Frontend (Next.js)
Open a new terminal.
```bash
cd apps/web
npm install
npm run dev
```
Access the app at `http://localhost:3000`.

---

## Testing

The backend includes a robust Pytest suite, specifically focusing on the complex SSE streaming logic and parser framing.

To run backend tests:
```bash
cd apps/api
pytest tests/
```

To run frontend type checking:
```bash
cd apps/web
npm run build
```

---

## Production & Deployment

- **Frontend**: Deployable to Vercel via standard Next.js build presets. Ensure all `NEXT_PUBLIC_` variables are set in the Vercel dashboard.
- **Backend**: Containerize using Docker and deploy to Render, AWS ECS, or Google Cloud Run. Ensure `Uvicorn` workers are configured appropriately for production traffic.
- **Infrastructure**: Use managed Supabase for PostgreSQL/Auth/Storage and managed Qdrant Cloud for the vector database.
- **Auth Configuration**: Ensure your production frontend URL is added to the Supabase Auth "Redirect URLs" dashboard.

---

## Performance Engineering

- **SSE Buffering**: The frontend parsing loop prevents React re-renders on malformed TCP chunks, significantly reducing main-thread CPU load during fast generations.
- **AI Gateway Fast-Fails**: The AI gateway identifies non-recoverable HTTP 400 errors immediately, skipping retry loops to fail fast and fall back to secondary providers instantly.
- **N+1 Query Elimination**: Citations are fetched and embedded directly via PostgreSQL relationships, rather than looping individual lookups.
- **Event-Loop Safety**: Asynchronous Gemini clients are rigorously managed to prevent `Event loop is closed` fatal crashes under high concurrency.

---

## Evaluation & Benchmark Metrics

To ensure strict production credibility, DocuMind AI was evaluated under controlled, reproducible conditions using a **20-document enterprise dataset (209 pages, 218 chunks)** and a **50-query ground-truth labeled test suite**.

Every metric below is strictly measured from automated benchmark runs—never estimated or assumed. For the complete 21-part performance engineering report, raw command traces, and mathematical formulations, refer to [`docs/BENCHMARK_REPORT.md`](docs/BENCHMARK_REPORT.md).

### Empirical Results Summary

| Category | Metric | Measured Result | Sample Size | Measurement Method |
| :--- | :--- | ---: | :--- | :--- |
| **E2E Serving** | **Median Time-To-First-Token (TTFT)** | **205 ms** | 35 live RAG streams | SSE Chunk Timestamp Audit |
| **E2E Serving** | **Median End-to-End Latency** | **1.78 s** | 35 live RAG streams | End-to-End Benchmark Timer |
| **Retrieval** | **Recall@5** | **77.78%** | 45 in-scope queries | Ground-Truth Labeled Retrieval |
| **Retrieval** | **Mean Reciprocal Rank (MRR)** | **0.5958** | 45 in-scope queries | Ground-Truth Ranking Evaluation |
| **Retrieval** | **Hit Rate@5** | **77.78%** | 45 in-scope queries | Expected Chunk Presence in Top-5 |
| **Retrieval** | **Median Retrieval Latency** | **1,037.58 ms** | 50 queries | Gemini Embedding + Qdrant Search |
| **Vector DB** | **Top-5 Vector Search Latency** | **399.45 ms** | Qdrant Cloud (sa-east-1) | Direct Cluster Query Client |
| **RAG Quality** | **Context Faithfulness** | **92.86%** | 35 live queries | Labeled Ground-Truth Evaluation |
| **RAG Quality** | **Inline Citation Rate** | **85.71%** | 35 live queries | Source Verification Heuristic |
| **RAG Quality** | **Out-of-Scope Refusal Accuracy** | **100.00%** | Negative control probes | Hallucination Prevention Check |
| **Ingestion** | **Median Document Ingestion Time** | **5.60 s** | 20 documents | Parsing + Chunking + Indexing |
| **Ingestion** | **Ingestion Throughput** | **0.96 pgs/sec** | 209 pages | Single-Worker Pipeline |
| **API Serving** | **FastAPI Liveness Throughput** | **2,981.67 rps** | 50 requests @ C=5 | Async ASGI Concurrency Benchmark |
| **Footprint** | **Peak Memory Footprint (RSS)** | **103.74 MB** | Peak pipeline load | OS Process Profiling (`psutil`) |

### Automated Benchmark Suite

All benchmark scripts are fully automated and output machine-readable JSON:
```bash
# Ingestion performance (PyMuPDF parsing, sliding chunking, Gemini embeddings, Qdrant upsert)
python apps/api/benchmarks/benchmark_ingestion.py

# Retrieval quality & ranking (Recall@K, Precision@K, MRR, Hit Rate across 50 queries)
python apps/api/benchmarks/benchmark_retrieval.py

# End-to-end streaming latency & RAG quality (TTFT, total latency, faithfulness, citations)
python apps/api/benchmarks/benchmark_rag_and_e2e.py

# Multi-tier LLM router & failover resilience
python apps/api/benchmarks/benchmark_llm_routing.py

# FastAPI concurrency & throughput (concurrency levels 1, 5, 10)
python apps/api/benchmarks/benchmark_api_concurrency.py

# Vector DB query latency scaling (K=1..50) & process memory (RSS/VMS)
python apps/api/benchmarks/benchmark_resources_and_db.py
```

## Known Limitations

- **Background Jobs**: Currently utilizes FastAPI `BackgroundTasks`. If the backend process crashes or restarts (common on free-tier hosts like Render), pending document ingestions will be lost.
- **Vector Search Context Limits**: Extremely massive documents may exceed the context window if the `DOCUMENT_SUMMARY` heuristic pulls too many chunks.

---

## Future Improvements

- **Dedicated Worker Queue**: Migrate FastAPI `BackgroundTasks` to Celery or RQ with Redis to ensure ingestion durability.
- **Advanced Reranking**: Implement Cohere or mixedbread-ai rerankers after the initial Qdrant retrieval step to boost citation accuracy.
- **Hybrid Search**: Combine BM25 keyword search with Qdrant dense vectors for exact-match term queries (e.g., serial numbers).
- **Observability**: Complete the Langfuse integration for tracing LLM latency and prompt evaluation.

---

## Qdrant Cloud Keep-Alive

### Why it exists

Qdrant's free-tier clusters may be automatically suspended after a period of inactivity.
To prevent the cluster from going offline during active development and testing, this project
includes a lightweight GitHub Actions workflow that sends a periodic, authenticated, **read-only**
request to the cluster.

### How it works

The workflow runs **once per day at 02:00 UTC** via GitHub Actions and executes
`scripts/qdrant_health_check.py`.

The script:
- Reads `QDRANT_URL` and `QDRANT_API_KEY` exclusively from environment variables.
- Connects to Qdrant using the official `qdrant-client` library (already a project dependency).
- Calls `client.get_collections()` — a single authenticated read that proves the cluster is
  reachable without creating, modifying, or deleting any collections, vectors, or user data.
- Exits `0` on success and non-zero on any failure, so GitHub Actions marks the run as failed
  if the cluster is unreachable.

The workflow does **not** start the FastAPI backend, build the frontend, run tests, or interact
with any other infrastructure. It depends only on the Qdrant cluster being reachable.

### Required GitHub Repository Secrets

Add the following two secrets to your repository:

**GitHub → Repository → Settings → Secrets and variables → Actions → New repository secret**

| Secret name | Value |
|---|---|
| `QDRANT_URL` | Your Qdrant Cloud cluster URL (e.g. `https://xyz.qdrant.io:6333`) |
| `QDRANT_API_KEY` | Your Qdrant REST API key from the Qdrant Cloud dashboard |

> **Important**: Never commit actual credentials to this repository.
> The workflow reads values exclusively from GitHub Secrets at runtime.

### How to manually trigger the workflow

1. Go to your repository on GitHub.
2. Click the **Actions** tab.
3. Select **Qdrant Cloud Keep-Alive** from the left sidebar.
4. Click **Run workflow** → **Run workflow**.

### How to verify a run succeeded

1. Open the **Actions** tab on GitHub.
2. Find the latest **Qdrant Cloud Keep-Alive** run.
3. Open the **Qdrant Health Check** job.
4. Expand the **Run Qdrant health check** step.
5. Confirm the output contains:
   ```
   Qdrant health check started
   Connecting to Qdrant cluster at <your-host> ...
   Qdrant connection successful. Collections visible: N
   Qdrant health check completed successfully
   ```
6. The step should exit with code `0` and the job should show a green checkmark.

---

## License

Distributed under the MIT License. See [`LICENSE`](LICENSE) for more information.

## Author

Developed for DocuMind AI.
