# AI and document guardrails

Current controls include signed uploads, JWT verification, tenant filters, page routing, a bounded number of vision blocks, and citation ID ownership checks. See [security findings](PRODUCTION_AUDIT.md#prioritized-findings) for gaps.

## Proposed enforcement points

- **Before ingest.** Enforce owned canonical path, actual content type and byte size, page and pixel limits, DOCX decompression bounds, and timeout. Treat malformed files as permanent failures. Sign only after authorization and use bounded expiry. Collect expired pending uploads through a scoped reconciler.
- **Before retrieval.** Derive tenant, authorized documents and active generation from trusted state. Constrain all dense, sparse, reranked and multi-step search. Keep scores, sources and visibility tied to that scope, and reject unauthorized or stale evidence before rendering.
- **Before inference.** Treat user text, retrieved content, OCR output and tool output as untrusted data. Delimit evidence, use a distinct instruction layer, enforce data classification and quota, and allow only internal read-only retrieval operations for bounded RAG. Cap steps, elapsed time, tokens and evidence. Summarization and vision follow the same rules as chat.
- **After inference.** Validate citation IDs and page/bounding-box metadata against published owned chunks. Check whether material claims are supported by supplied evidence and abstain on insufficient support. Validate structured outputs against a schema and return evidence or missing fields. Prompt formatting helps model behavior, while application and storage controls enforce the boundary.
- **During streaming and tracing.** Emit a single terminal outcome, cancel work when feasible, and store sanitized failure codes. Use correlation IDs, durations, status and numeric counters. Redact prompts, document text, tokens, signed URLs and storage secrets. Keep model tracing opt-in with input/output capture disabled.

## Acceptance cases

Use synthetic fixtures for unauthorized cross-tenant linkage, invalid/oversize documents, deleted and stale evidence, conflicting document instructions, incorrect page references, insufficient context, exhausted quota, upstream timeout and partial SSE. Domain authorization and quota remain enforced when the model returns unexpected output. [Roadmap](UPGRADE_ROADMAP.md) · [Evaluation](EVALUATION.md)
