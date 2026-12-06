# Public release qualification

## December 7 follow-up

GitHub confirmed PR 1 merged at `4957694190f6ae21f79a8674420e1aceebfaab1d` and PR 2 at `4f389ce896538450302e8b7c90722e6b042793f0`. The follow-up branches from that main commit and reuses its scoped overview route and direct RLS library reads.

The gateway calls the explicitly selected provider. An optional secondary model on that provider has its own 12-second attempt deadline. Authentication and permission errors pause both models for five minutes. A missing model pauses its route for five minutes. Unavailability, timeout, rate limiting, and empty generation pause a route for 15 seconds per API process. Provider TTFT, attempt latency, and sanitized failure codes are logged separately from the time to a persisted answer. A bounded six-second regeneration for citation failures uses the same model and previously verified evidence. The first draft is discarded. Evidence is checked again before persistence. Users receive a labelled evidence-only result or a service message if verification fails. An allowlisted label confirms the source identity. Claim-level support still needs evaluation.

Scoped overviews retain physical pages, select representative section anchors, and trim repeated overlapping text. Explicit introduction and conclusion comparisons use that path. Isolated language follow-ups retrieve using the last substantive user question in the authorized conversation. Page and factual requests retain their original retrieval paths. Whole-answer validation remains in place because segment-by-segment publication would require support and persistence checks for each segment.

Turnstile has a 60-second widget deadline and checks token age at submission even if the browser delays timers. The mobile workspace exposes its history and preview independently. Dashboard actions, history, metadata, and preview reads have deadlines. Document status and preview failures offer retry. Active jobs continue to refresh through RLS-protected metadata reads after a dashboard reload.

### Acceptance results

| Check | Result |
|---|---|
| API regression suite | 170 passed with synthetic configuration, including single-provider routing, cooldown, the exact overview wording, regeneration, evidence changes during regeneration, and physical citation pages. |
| Frontend build and checks | Built Next.js 16.5.0, linted the changed UI and passed 3 citation unit tests. Next.js reports the existing middleware convention deprecation. |
| Authenticated Edge fixture | Passed at 1366 and 390 px. Covered exact-address signup, confirmation, recovery, password change, login, CAPTCHA retry, dashboard, upload, processing retry, PDF preview, both answer depths used by the test, copy, citation navigation, cancel, conversation switching, synthetic deletion, logout and stale sessions. The test substitutes Auth, mail delivery, Storage, ingestion and generation. Zero foreign document or conversation renderings in these fixture cases. |
| Live unauthenticated Edge | Email field visibility was 2.606 s on the first desktop login, then 1.193 s recovery and 0.546 s login. Mobile was 0.524, 0.456 and 0.424 s. Three navigations per viewport, no overflow or page exceptions. Turnstile SDK returned HTTP 200 and a challenge iframe loaded in both. Human solve and authenticated dashboard timing remain unverified. |
| Held-out synthetic retrieval | 50 queries, 20 PDFs, 209 passages, local BGE ONNX. Document hit@1/@5 was 29/30 and 30/30 factual, 6/6 and 6/6 table, 9/9 and 9/9 analytical. Five out-of-scope items had no expected document. Warm embedding plus ranking p50/p95 was 15.57/45.19 ms. This measures local document ranking, excluding authorization, hosted vector latency and answer generation. |
| Local real generation | Qwen 2.5 3B CPU with synthetic evidence, 14 queries and a 220-token cap. One of 12 answerable queries produced a cited answer. Seven failed on truncation and four yielded evidence-only. The unrelated question abstained and the foreign fixture provided zero evidence to generation. First run TTFT and visible response were 11.96 and 36.62 s. Among 12 later model calls the medians were 5.05 and 24.36 s, with maxima of 8.99 and 34.16 s. The experimental adapter used the request deadline, so these timings do not predict latency under the serving gateway's 12-second attempt cap. |

The exact overview query reached generation over the synthetic study and then exceeded its output cap. On the physical page 10 question, the local model correctly answered that search time improved at the pilot library and recommended a second library trial. That response referenced source 1, mapped to physical page 10. The 3B model failed quality and latency acceptance and is ineligible for serving. The prior Qwen 0.5B result also remains disqualifying. No external service received `mini_project.pdf` or its contents.

### Production gates and recovery

- Gemini's configured IDs resolved in the authenticated catalog. Groq's catalog exposed the configured Qwen model and both GPT-OSS sizes. Catalog reads establish model visibility. Hosted inference, ₹0 account limits and private processing terms need independent verification. Cloudflare Workers AI documents 10,000 free neurons a day and is a candidate for a stateless synthetic trial once the account, no-billing status and relevant data terms are verified. [Workers AI pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/) · [Data usage](https://developers.cloudflare.com/workers-ai/platform/data-usage/)
- Supabase reported signup closed, confirmation required, Turnstile enabled, SMTP configured and worker admission false. The connected Gmail inbox contained a December 6 DocuMind recovery message. Exact-address signup delivery, hosted confirmation, full session and recovery acceptance, and two-account hosted acceptance remain open. The UI fixture has separate coverage for those flows.
- Production login responded with HTTP 200. The staging login redirected behind deployment protection. The cached Vercel session returned HTTP 403. The deployment IDs in the December 6 report are historical. Current control-plane identities, exact CORS behavior, a hosted provider benchmark and upload-to-ready remain unverified in this run. GitHub CI is the exact-image qualification path for this recovery branch.
- Rollback uses the last verified secure frontend and backend and the existing signup, inference and worker admission gates. There are no database migrations in this follow-up. Preserve the active generation pointers and retain the old vulnerable service in its suspended state.

Interview questions to revisit after rollout. What does a valid citation label actually prove? Why should the second generation use an unchanged evidence snapshot? How does a route cooldown affect rate limits across replicas? What distinguishes model TTFT from first persisted, verified content?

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
