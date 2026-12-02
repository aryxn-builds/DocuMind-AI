# DocuMind AI — Decision Log

**ADR-016 · Use the existing database for admission and cache only pure query vectors.** PostgreSQL atomically accounts for reservations across replicas. Application-level windows are simple to operate on the existing free infrastructure. An optional local Valkey cache accelerates derived vectors and can fail independently. Hosted cache use requires benchmarks showing that a remote lookup saved enough work. Versioned keys fence incompatible embeddings. Always check live document scope before Qdrant retrieval. [Design and verification](PERFORMANCE.md#phase-2-bottleneck-and-verification-report)

This log records major architectural and technical decisions made during the pre-implementation phase to ensure stability before scaffolding begins.

---

### DEC-001: Background Job Processing
**Date:** 2024-05
**Decision:** Use `FastAPI BackgroundTasks` for the MVP instead of Celery + Redis.
**Rationale:** The MVP is a single-server application. Celery and Redis add operational complexity that isn't justified for the initial launch. The processing flow will be implemented behind a `DocumentProcessor` interface, allowing Celery to be swapped in later if scale demands it.

### DEC-002: Maximum Document Upload Size
**Date:** 2024-05
**Decision:** 25 MB per document for MVP.
**Rationale:** Prevents excessive memory consumption during extraction and chunking on the single server. Balances capability with resource protection.

### DEC-003: Upload Flow Atomicity
**Date:** 2024-05
**Decision:** Backend-orchestrated atomic registration (Option A).
**Rationale:** The two-step upload flow (Storage -> API registration) risks orphaned files in cloud storage. By having the backend generate the signed URL *and* create the `documents` row atomically, we guarantee no orphaned files. The background worker will simply verify the file's presence before processing.

### DEC-004: API Versioning
**Date:** 2024-05
**Decision:** All API endpoints must be versioned under `/api/v1/`.
**Rationale:** Harmonizes a contradiction between `AGENTS.md` and `API_SPEC.md`. Ensures future backward compatibility.

### DEC-005: Real-Time Chat Streaming
**Date:** 2024-05
**Decision:** Server-Sent Events (SSE) for chat responses.
**Rationale:** SSE provides a simpler, stateless mechanism for streaming LLM responses compared to WebSockets, which are overkill for unidirectional text streaming.

### DEC-006: Primary LLM Provider
**Date:** 2024-05
**Decision:** Groq.
**Rationale:** Fast inference speed, ideal for the primary text generation and Q&A tasks. Capability-based routing will fall back as needed.

### DEC-007: Multimodal / Vision Provider
**Date:** 2024-05
**Decision:** Gemini.
**Rationale:** High-quality multimodal capabilities available via API for processing charts and images during MVP.

### DEC-008: Local LLM Fallback
**Date:** 2024-05
**Decision:** Ollama is an optional local fallback.
**Rationale:** Relegating Ollama to an optional fallback rather than a peer dependency simplifies local setup while retaining an offline option.

### DEC-009: Embedding Model
**Date:** 2024-05
**Decision:** BGE model family via Sentence Transformers (local execution).
**Status:** DEPRECATED (Superseded by `gemini-embedding-2`)
**Rationale (Historical):** High quality, free local inference. Start with `BAAI/bge-small-en-v1.5` for speed, with `bge-base` as a fallback if quality requires it.

### DEC-010: Vector Database Architecture
**Date:** 2024-05
**Decision:** Single Qdrant collection with `user_id` payload filtering.
**Rationale:** Creating per-user or per-document collections adds significant management overhead. A single collection with strict metadata filtering is standard practice for multitenant MVP vector databases.

---

## DocuMind 2.0 architecture decision records

These records originated in Phase 0. Phase 1 implements ADR-011 and ADR-012 for ingestion. The cloud rollout, broader retrieval evaluation and shared provider quotas remain design work.

### ADR-011 · API and worker from one backend release

**Context.** In-process dispatch couples API availability to CPU, memory, and worker lifetime. **Decision.** Add an independent worker entry point in the same backend, with a real lifecycle and a shared release. **Alternatives.** Continue in-process work or deploy separate services per stage. **Consequences.** Restart boundaries improve and operation gains a second process. Run worker-loss and API availability checks before switching. [System design](SYSTEM_DESIGN.md#modular-monolith)

### ADR-012 · PostgreSQL job table and fenced leases

**Context.** `processing_jobs` is already the user-visible job record. **Decision.** Integrate transactional enqueue, leases, attempt fencing, dead-letter state, and idempotent publication there. **Alternatives.** Supabase Queues/PGMQ offers visibility and archival. Redis/Celery adds a broker. **Consequences.** One source of truth and fewer services, with SQL polling and recovery responsibility. Revisit PGMQ if measured contention, retention needs, or maintenance justify it. Supersedes the proposed migration direction from DEC-001 after cutover. [Queue design](SYSTEM_DESIGN.md#durable-ingestion-and-publication)

### ADR-013 · Synthetic cloud demo and local processing

**Context.** Free services have cold starts, finite quotas and limited resources. Unpaid AI data handling affects privacy. **Decision.** Use an eligible free hosted profile for synthetic examples with an explicitly bounded feature set and run heavy work locally. **Alternatives.** Local-only delivery is a fallback. Hosting all workloads continuously would require assumptions that free tiers do not support. **Consequences.** The demo can degrade gracefully and local setup owns processing capacity. Verify the exact plan and terms before enabling anything. [Deployment](DEPLOYMENT.md) · [Quotas](FREE_TIER_LIMITS.md)

### ADR-014 · Versioned dense/hybrid validation and cutover

**Context.** A vector dimension match alone does not make embedding spaces compatible. The old evaluator overweights its known target document. **Decision.** Establish a corrected dense baseline, then stage versioned collections for local embedding and hybrid experiments. Keep evidence IDs stable and make reranking, OCR and query expansion optional. **Alternatives.** In-place re-embedding complicates recovery. A separate search service adds hosting and index consistency costs. **Consequences.** Temporary disk use increases, while validation and rollback can compare generations against the same evidence labels. [Evaluation](EVALUATION.md) · [Roadmap](UPGRADE_ROADMAP.md)

### ADR-015 · Durable quota accounting and optional caching

**Context.** SDK entry points and concurrent requests compete for provider and infrastructure allowances. **Decision.** Reserve capacity atomically through one PostgreSQL service before each governed operation. Keep Valkey as optional acceleration for derived values. **Alternatives.** In-memory counters reset on restart. Valkey atomic scripts can serve a later measured optimization with durable state and reconciliation. **Consequences.** Each admitted call incurs accounting cost. Shared counters preserve limits across replicas and restarts, and policy downtime closes remote inference. [Quota design](SYSTEM_DESIGN.md#quota-policy)
