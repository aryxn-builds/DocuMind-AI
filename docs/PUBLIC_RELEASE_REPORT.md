# Public release qualification

## Release decision

Public registration and private processing have separate gates. Production signup stays closed until the exact-address canary proves external confirmation, resend, recovery, session behavior, and profile creation, and the deployed API keeps ineligible inference inaccessible to new users. The production worker heartbeat was absent during this review. Private upload, OCR, indexing, and generation still need an eligible end-to-end pipeline and an available worker.

The live source baseline is `ee9bfa039bb4d1edcd9eee19d26f9102119074dc`. Production Vercel is `dpl_3GgBWrJ7WStxGtPsZwfqfv4Y8MnQ`. The previously verified secure Render deployment is `dep-dc9r20jm8hqs739duf2g`, image digest `sha256:2943eb94df68b1e747fa1fff70c234b2c856c3d0eb40f4535ba6d0fbba62ce53`. The production Auth settings retained Gmail SMTP, Turnstile, required email confirmation, six emails per hour, and closed signup. The user reported incoming email. The latest scoped recovery response was HTTP 200, with no matching new send timestamp or receipt evidence available to this session. Automated review rejected opening the production canary pending delivery evidence. No signup switch was changed.

## Candidate changes and local qualification

- Retrieval now resolves ready documents and validates their canonical owner paths before calling embeddings or Qdrant. Every search filters by the trusted tenant and the resolved document IDs. Returned evidence still goes through generation, parent, point, page, and database-content checks. An empty or unavailable authorization scope stops provider work.
- CORS now validates exact configured origins and exposes the browser API's GET, POST, and DELETE methods and Authorization and Content-Type headers. Configure `BACKEND_CORS_ORIGINS` on the qualified artifact with `["https://documind-ai-alpha-six.vercel.app","https://documind-auth-stage-aryans-projects-ed55c1f6.vercel.app"]`. The deployed Render runtime still rejects the staging origin. Rollback must retain the secure image and the approved inference restrictions.
- A targeted native Windows Python suite passed 63 tests. In-memory Qdrant used two synthetic tenants with different random evidence markers and identical query vectors. Both saw their own marker and got no evidence for the other's document. Additional checks covered unauthorized scope before embedding, mixed vector payloads, private file-path enforcement, conversation ownership, citation validation, partial streams, exact CORS, guarded ingestion, and worker admission. Zero unauthorized disclosures were observed in those tested paths. Hosted browser, actual hosted vector service and two-account production acceptance remain pending.

### New synthetic parser measurements

Native Windows Python, 20 warm in-memory iterations per format after two warmups. Samples contain synthetic text, tables and images. Timing covers image MIME/structure verification where applicable and local adapter parsing.

| Format | p50 / p95 | Observed result |
|---|---:|---|
| PDF | 1.336 / 1.612 ms | Two physical page markers retained. |
| DOCX | 9.399 / 9.672 ms | Unicode text and flattened table cells retained. |
| PNG | 0.037 / 0.045 ms | Image MIME checked and image block created. |
| JPEG | 0.047 / 0.050 ms | Image MIME checked and image block created. |

These measurements exclude Storage, OCR, the queue, embeddings, Qdrant writes, and upload-to-ready latency. Images require a separately qualified OCR or vision stage. The exact container qualification and its deployment status are separate from these native tests.

### Reused RAG and frontend baseline

The earlier Windows CPU held-out BGE/Qdrant Local run used 11 synthetic questions, 8 answerable. Recall@1/3/5 was 0.75/1.00/1.00, precision@1/3/5 was 0.875/0.417/0.250, MRR@5 was 0.938 and nDCG@5 was 0.954. Retrieval was 12.611/18.812 ms p50/p95. The local Qwen 0.5B comparison reached 27.3% exact evidence-answer accuracy, 50% citation evidence support and 0% negative-case abstention. One of 11 streams failed. Raw generation TTFT was 1.929/2.816 s and full request time was 4.890/6.821 s p50/p95. These results do not qualify that generator for serving.

Previously measured warm production Chromium p50/p95, five samples each, changed from 296/664 ms to 340/368 ms for landing LCP and 324/580 ms to 404/488 ms for login LCP. The scoped production SQL metadata projection, 20 samples on each path, changed from 0.104/0.170 ms to 0.060/0.083 ms. Warm Render readiness was 393/396 ms across five samples. SQL and readiness measurements exclude browser document visibility, authenticated API latency and cold start. Hosted model timing, concurrency capacity, INP, and upload-to-ready performance remain unmeasured for this candidate.

Additional infrastructure cost for this qualification was ₹0.
