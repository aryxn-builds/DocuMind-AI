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

DocuMind AI is a full-stack workspace for uploading PDFs, DOCX files, and images, asking questions about documents, and following page-aware citations. Start with the [Phase 0 production audit](docs/PRODUCTION_AUDIT.md), [upgrade roadmap](docs/UPGRADE_ROADMAP.md), and [learning log](docs/LEARNING_LOG.md). The audit identifies the gates for a public demo.

---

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
- [Qdrant Cloud Monitoring](#qdrant-cloud-monitoring)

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
- **Tenant scope**: Supabase RLS, ownership checks, and Qdrant tenant filters form the current controls. The [security audit](docs/PRODUCTION_AUDIT.md#prioritized-findings) documents privileged operations that need hardening.

---

## Features

- **Authentication**: Full signup, sign-in, forgot/reset password flows (via Supabase Auth) with password visibility toggles.
- **Document Management**: Upload PDFs, DOCX, and images. An independent Python worker processes durable PostgreSQL jobs. [Ingestion design](docs/INGESTION_ARCHITECTURE.md)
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
    Background["Python worker<br>(PostgreSQL queue consumer)"]:::backend

    %% Connections
    Client <-->|REST / SSE Streaming| API
    Client <-->|Direct Auth & Storage| Supabase
    API <-->|SQL Queries / RLS| Supabase
    API <-->|Semantic Search| Qdrant
    API <-->|LLM Generation| AIGateway
    Supabase -->|Claim durable job| Background
    Background -->|Store Embeddings| Qdrant
```

Authentication is handled directly between the Client and Supabase via JWTs. The Client passes the JWT to the FastAPI backend, which enforces authorization against Supabase and Qdrant payloads. Storage is handled via Supabase Storage buckets.

---

## End-to-End Data Flow

1. **Upload**: User uploads a document. The client gets a signed URL from Supabase and uploads the file directly to Storage.
2. **Registration**: The frontend registers the document with the FastAPI backend.
3. **Processing**: FastAPI atomically queues the upload. A separate Python worker claims it.
4. **Chunking**: The document is parsed (PyMuPDF/python-docx), and text/images are chunked.
5. **Embedding**: Gemini `gemini-embedding-2` generates 768-dimensional embeddings.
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
    participant BG as Ingestion worker
    participant Qdrant as Qdrant (Vector DB)
    participant LLM as AI Gateway (Groq/Gemini)

    %% 1. Upload Flow
    rect rgb(240, 240, 240)
        Note right of User: Document Ingestion
        User->>NextJS: Uploads Document
        NextJS->>Supabase: Direct Upload to Storage Bucket
        NextJS->>FastAPI: Register Document Metadata
        FastAPI->>Supabase: Accept upload and insert one job
        BG->>Supabase: Claim job and acquire lease
        BG->>BG: Parse & Chunk (PyMuPDF)
        BG->>BG: Generate Embeddings (Gemini)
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

The text gateway uses configured Groq and Gemini models and attempts fallback on eligible failures. Embedding and vision use separate Gemini clients. Model availability and quota vary by account. See [AI architecture](docs/AI_ARCHITECTURE.md) and [free-tier limits](docs/FREE_TIER_LIMITS.md).

---

## Real-Time Streaming

Instead of relying on brittle generic fetch loops, DocuMind AI implements a custom Server-Sent Events (SSE) parser (`extractSseEvents` in `ChatPanel.tsx`). 

TCP chunks do not respect application-level message boundaries. Our parser maintains a mutable string buffer, slicing off complete JSON payloads only when a `\n\n` boundary is detected. This prevents `JSONDecodeError`s when a single generated word is split across two network packets, ensuring a flawlessly smooth typing animation.

---

## Security

DocuMind AI employs strict security isolation:
- **Supabase Authentication**: Secure JWT generation and session management.
- **Supabase RLS**: Checked-in policies scope direct row access. Backend service-role calls and relationships also require explicit ownership checks. See [security audit](docs/PRODUCTION_AUDIT.md#prioritized-findings).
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
  - `POST /api/v1/documents/register` - Register a newly uploaded document.
  - `GET /api/v1/documents/{id}/status` - Fetch document status.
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
| **AI Generation** | Configurable Groq and Gemini models |
| **AI Embeddings** | Gemini `gemini-embedding-2` (768 dimensions) |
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

The checkout has a shared backend image and a Compose profile for the API, worker and Qdrant. The [proposed profiles](docs/DEPLOYMENT.md) use local infrastructure for worker and scalability experiments and verified free hosting for an eligible synthetic portfolio demo. See [provider limits](docs/FREE_TIER_LIMITS.md) and [recovery](docs/RUNBOOK.md).

---

## Performance Engineering

Phase 0 measured PDF parse/chunk and the in-process liveness route. See the [baseline](docs/PERFORMANCE.md), [evaluation protocol](docs/EVALUATION.md), and [scalability plan](docs/SCALABILITY.md).

## Evaluation & Benchmark Metrics

The [archived benchmark report](docs/BENCHMARK_REPORT.md) and [raw outputs](apps/api/benchmarks/results/) retain the historical results. The historical retrieval and answer scoring use heuristics, and the first-token timer starts at generation. The cloud-oriented runners can write state or use model quota. Review their inputs and isolate their credentials before running them. [Evaluation corrections](docs/EVALUATION.md#phase-0-evidence-and-scoring-corrections)

## Known Limitations

Ingestion depends on a separately running worker. Provider-wide budgets are incomplete and deployed service capacity remains unmeasured. See the [prioritized audit](docs/PRODUCTION_AUDIT.md#prioritized-findings).

## Future Improvements

The [roadmap](docs/UPGRADE_ROADMAP.md) defines phases, acceptance tests, rollbacks and review gates. See the [target system design](docs/SYSTEM_DESIGN.md), [architecture decisions](docs/DECISION_LOG.md#documind-20-architecture-decision-records), and [learning log](docs/LEARNING_LOG.md).

## Qdrant Cloud Monitoring

The checked-in [workflow](.github/workflows/qdrant-health-check.yml) makes a manual authenticated read to diagnose Qdrant connectivity. Free-tier pauses are part of expected demo operation. See the [monitoring rules](docs/AGENTS.md#health-monitoring-rules) and [provider limits](docs/FREE_TIER_LIMITS.md).

---

## License

Distributed under the MIT License. See [`LICENSE`](LICENSE) for more information.

## Author

Developed for DocuMind AI.
