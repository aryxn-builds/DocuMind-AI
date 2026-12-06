# Public release qualification

## December 6 functional recovery

PR 1 merged at `4957694190f6ae21f79a8674420e1aceebfaab1d`. The original natural-language overview query previously took the specific-query route. Separately, generation and citation failures shared a system response that presented the first 350 characters of one chunk. Historical logs cannot identify which failure affected the user's document.

The recovery changes sample section anchors and spaced chunks for a single authorized document, including legacy records without section headings. Selection reads at most the first and last 512 chunk descriptors. Extremely long documents may have unsampled middle sections. Physical pages and database generation checks survive selection. Scoped overviews skip query embedding. Factual and page queries retain tenant-filtered vector search. Explicit source numbers can be normalized deterministically. Invalid or missing citations yield labelled evidence only. Provider failure and incomplete output yield a service message. Neither case qualifies as a generated answer. Revert the recovery changes as a unit to restore the previous scoped retrieval and chat UI.

First-message creation now locks the composer immediately and preserves the draft after a failed request. History reads have deadlines and a retry control. The server persists before streaming, allowing the client to remove two fixed 400 ms delays from the empty-response recovery path.

Local CPU benchmark over the repository's 20 synthetic PDFs and 50 queries used BGE-small-en-v1.5 ONNX, 4 intra-op threads and cosine ranking over 209 passages. Expected-document hits at ranks 1 and 5 respectively were 29/30 and 30/30 for factual, 6/6 and 6/6 for table and 9/9 and 9/9 for analytical questions. Five out-of-scope questions have no expected document. This benchmark does not score abstention or generated answers. Across all queries, warm embedding plus ranking p50/p95 were 15.59/27.81 ms.

Production Edge login/recovery form visibility took 2,721 ms on the first desktop navigation, then 609/541 ms. Mobile-sized Edge took 641/523/427 ms. No page exceptions or horizontal overflow were observed across six loads. Interactive CAPTCHA completion and authenticated workspace acceptance require a signed-in browser. Production Auth still required CAPTCHA and email confirmation, the alias had zero records, the original account was confirmed, and the worker admission RPC returned false. No test used the private PDF with an external model.

Hosted vector verification used two synthetic owner IDs, documents and markers in a dedicated temporary collection on the existing Qdrant cluster. The recovery retrieval code returned only the expected owner marker and rejected the other document for each owner. The two measurements were 345.95 and 340.66 ms, including the foreign-scope check. Both exceeded 300 ms. Relational authorization and query vectors were fixture inputs. The collection was removed and absence verified. Browser component tests in desktop and mobile-sized Edge exercised duplicate Send, failed creation, draft retention, retry, Markdown rendering and physical page navigation. On production recovery, Edge observed HTTP 200 for the Turnstile SDK and navigation of a Cloudflare challenge frame. A human solve and delivery were not observed.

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
