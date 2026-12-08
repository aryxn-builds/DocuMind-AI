# Public release qualification

## Turnstile signup hotfix

On December 8, production at `223f70b` generated a successful Turnstile challenge in regular Chrome and with its Pixel 9 device profile. The production hostname is on the Managed widget's allowlist. The site key rendered by production matches that widget, and Vercel lists a Production assignment for `NEXT_PUBLIC_TURNSTILE_SITE_KEY`. Supabase shows Turnstile configured with a masked secret. The production failure code and validation response require a failing live attempt. The historical `110200` record applies to a protected preview hostname.

The prior form cleared its token with a zero-delay timer and refreshed the widget while the submission could still be in flight. Signup navigated away when Supabase reported `captcha_failed`, losing the entered fields. The shared form now takes a fresh token into the request, blocks further submissions until completion, and refreshes the widget afterward. On signup rejection, it keeps the fields in the browser and shows inline feedback. Switching the widget to execution at submit time was an alternative. Early execution keeps Managed interaction available while people enter their details and requires the submit path to recheck token age. Supabase validates each submitted token.

The production-mode build and scoped ESLint passed. The loopback browser fixture verified that an expired token and a duplicate submit send zero additional requests. A forced Supabase rejection followed by a retry sent two distinct tokens and preserved all three signup fields. Verification resend, email confirmation, recovery, password reset, and login at 1366 and 390 px passed against fixtures. Chrome's device profile is emulation. Hosted mail delivery, token validation, and a physical mobile browser are separate checks. Added infrastructure cost was ₹0.

Rollback is a Vercel promotion of the prior deployment or a revert of the hotfix commit. The change requires no provider configuration or data migration. How do you make a single-use token safe across a slow request, repeated user input, and a lost response?

### Confirmation email investigation

On December 8 at 19:43:56 IST, production Supabase Auth returned HTTP 200 for `POST /signup`. Gmail's sender account recorded the confirmation one second earlier. The external Gmail account received it in Spam and reported that it resembled previously classified spam. SPF, DKIM and DMARC passed. The live exact-email Before User Created hook was disabled. Custom SMTP used Gmail on port 587, the sender address matched the SMTP username, and the Auth email limit was six messages per hour. The received message used the allowlisted production site and its `/auth/confirm` route with an email token hash. This request produced no server-side delivery error.

The signup status names the confirmation email so recipients can locate it in Spam. Server logs classify Auth email failures, request and email throttling, disabled providers and hook timeouts using the operation, a fixed reason and HTTP status. The browser continues to receive identical feedback for address-specific failures and accepted requests. The Gmail classification of a message is determined by Gmail. SMTP credential rotation would leave that classification unchanged and could interrupt valid delivery. No provider settings changed and no infrastructure was added.

## Frontend responsiveness qualification

The local benchmark compares the exact `9e36871` frontend with the optimized frontend using production-mode Next.js profiling builds in Edge at 1366 and 390 px. Both use the same loopback Auth, library, document, conversation, signing and PDF fixtures. The browser records frame timestamps for feedback and content visibility, Event Timing for interaction latency, the navigation and paint entries, and React commit data. It records route, Auth and API request counts separately. The synthetic network delays are fixed across builds. A public production readiness check took 1,249 ms on the first observed call and a 970 ms median on the next four calls. Provider suspension was unconfirmed.

The baseline requested a new server component payload when the active conversation changed in the same document. This repeated session checks, and switching back to an already read thread loaded it again. Mobile mounted both hidden side panels and signed the hidden PDF. Navigation generally left the previous page visible without progress while the server rendered the destination. The protected Preview still has a Google Safe Browsing warning, so the optimization remains a local release candidate.

The dashboard library has its own loading boundary. The workspace uses pending links and independent status indicators for the document, conversation and preview. The browser updates same-document conversation URLs with native history and restores them on Back, Forward or reload. The newest ready workspace can prefetch its authenticated route shell, with other workspaces prefetched on pointer or keyboard intent. The FastAPI document check still controls chat readiness. Its request, the sidebar read and preview signing can run independently when their panels are opened. Authenticated pages continue to verify the user on the server, and API reads and mutations continue to enforce ownership and eligibility.

The workspace can reuse up to eight recently read conversations for 15 seconds in component memory. Workspace, token and revocation changes discard that memory, and sending a message invalidates the affected entry. The server still authorizes every write. Signed URLs remain local to the viewer and no shared cache was introduced. Request failures keep retry controls available. Rollback uses the prior frontend artifact and requires no data, backend, migration or configuration changes.

### Measured results

Each build used eight interaction samples per viewport. Times are in milliseconds. Percentages compare the observed medians. The first conversation load and a revisit to the same conversation are distinct interactions.

| Metric | Desktop p50 before → after | Mobile p50 before → after |
| --- | ---: | ---: |
| Ask AI feedback | 263.8 → 7.9 (−97%) | 267.7 → 7.9 (−97%) |
| Workspace controls visible | 263.8 → 196.0 (−26%) | 267.7 → 263.5 (−2%) |
| Workspace chat ready | 426.1 → 358.3 (−16%) | 441.8 → 425.3 (−4%) |
| Back to Dashboard feedback | 228.5 → 7.6 (−97%) | 228.4 → 9.5 (−96%) |
| Back to Dashboard content | 529.6 → 442.1 (−17%) | 530.0 → 431.0 (−19%) |
| First conversation load | 208.8 → 225.1 (+8%) | 207.5 → 224.3 (+8%) |
| Recently viewed conversation | 209.9 → 26.3 (−87%) | 209.8 → 26.2 (−88%) |
| Dashboard library visible | 617.7 → 508.6 (−18%) | 606.7 → 516.3 (−15%) |
| Dashboard TTFB | 234.9 → 124.5 (−47%) | 220.0 → 122.9 (−44%) |
| Dashboard LCP | 300 → 500 (+67%) | 296 → 500 (+69%) |
| Lab INP | 32 → 40 (+25%) | 32 → 32 (0%) |
| JavaScript execution per interaction loop | 136.6 → 109.2 (−20%) | 167.8 → 130.1 (−22%) |
| React commits per interaction loop | 33 → 27 (−18%) | 38 → 31 (−18%) |

The final p95 for workspace chat ready was 376 ms desktop and 458 ms mobile. Dashboard library p95 was 1.03 s and 1.01 s. Lab INP p95 was 48 ms and 64 ms. CLS was zero and the browser recorded zero long tasks in the sampled loops. The dashboard loading boundary sends an earlier first byte, while the final largest paint arrives later. A workspace route loading fallback added roughly 200 ms in an intermediate trial, so the dashboard boundary is scoped to the library and the workspace uses link feedback and status at each panel.

Across both viewports, route requests dropped from 99 to 40, fixture Auth reads from 216 to 112, and conversation reads from 48 to 32. The browser regression observed zero server route requests during same-document switching and history traversal. Unopened mobile previews went from eight signing requests to zero. Desktop metadata, sidebar, signing and PDF transfer medians changed from 142/194/246/260 ms to 149/186/243/261 ms. Mobile metadata and sidebar medians changed from 146/187 ms to 142/190 ms. Auth calls remained near 100 ms each. During the sampled response, the chat panel committed three times and Markdown rendered once. The dashboard, history sidebar and PDF viewer recorded zero commits in that interval.

The production-mode browser fixture exercises both viewports, login and CAPTCHA retry, signup and recovery, upload and processing, preview and citations, chat persistence and cancellation, URL history, authorization revocation, quota feedback and foreign document access. The citation suite passed three tests and the API authorization, quota, persistence and RAG suites passed 27. The performance measurements use fixture network and browser conditions. Hosted authenticated field performance and a confirmed Render cold start remain unmeasured. No infrastructure was added.

Interview question. Which part of a route transition benefits from prefetching, and why can exposing a Suspense fallback improve feedback while delaying the final content?

## Controlled beta authorization candidate

The beta reuses the API and worker's exact account allowlist. An empty list or more than five accounts closes BGE admission. Uploads require a heartbeat for the same allowlist. Existing HTTP and ingestion limits still apply. Each account's Groq requests, including retry and citation repair, use the atomic per-account and shared quota transaction.

External inference settings show a versioned disclosure on the library and document workspace. The user's explicit grant, revocation state and latest change timestamp are stored in a server-owned table. The API derives the affected account from the authenticated session. Browser database roles cannot read or write the table. Chat checks the current grant before retrieval, and the Groq gateway checks again before each dispatch. A policy version change requires a new grant. Revocation stops new dispatches and cannot recall a request already sent. Browser-stored consent and inference settings in user-editable account metadata would not give the server a reliable, revocable authorization record.

Apply the additive migration before deploying this backend. Keep the beta allowlist closed to unapproved accounts until the matched protected frontend, exact-address email confirmation, live worker scope, quota recovery and five-account hosted acceptance pass. If validation fails, restore the prior secure owner-only image and settings. If an owner revokes authorization during beta, keep external inference closed for that owner during rollback because the earlier image cannot read the authorization record. Keep the table, account records, documents and rollback images. An interview question covers why the server rechecks authorization immediately before retrying a provider call.

## Shared inference quota follow-up

BGE chat charges each Groq call to the signed-in user's daily quota in the same database reservation as the model and configured shared quotas. This also covers an upstream retry and a citation repair. A user can reserve up to eight calls and one fifth of the effective daily token budget. Lower shared request limits reduce the per-user call cap. At the current 120,000-token ceiling, a user's token cap is 24,000. Existing per-minute limits, stream limits and shared ceilings still apply. A request without an owner fails before inference. The counters use existing database tables and the existing reservation RPC.

Prompt JSON omits formatting whitespace while preserving the question, evidence fields and source labels. The reservation still covers the full completion allowance. A refund based on reported usage would require reliable settlement for cancelled and incomplete streams. The current implementation keeps those reservations and never assumes provider-side caching. The focused quota, gateway and RAG tests passed locally for 27 cases. Rollback can restore the previous backend image with the same owner-only production settings and shared quota ledger. An interview question covers why account and shared limits need to be charged in the same transaction.

The requested external email address has no existing exact DocuMind account, and its underlying mailbox is outside the Supabase team. Google still flags the protected signup candidate, so signup remained closed with CAPTCHA enforced. The live daily quota window showed 117,601 of 120,000 tokens reserved and a reset at 05:30 IST on December 8. Hosted recovery needs a new successful answer after that boundary. General inference still requires a qualified audience and application evidence of authorization for sending document excerpts to Groq. [Groq Services Agreement](https://console.groq.com/docs/legal/services-agreement)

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
## BGE migration candidate

The BGE profile uses pinned ONNX and tokenizer files with normalized 384-dimensional vectors for both text excerpts and queries. The runtime validates both artifact digests and loads only the CPU execution provider. The existing 768-dimensional Gemini collection remains separate. The new collection name is `document_chunks_bge_small_en_v1_384`. Qdrant filters both the tenant and each document’s published BGE generation. PostgreSQL remains the source for answer text, chunk IDs and page numbers.

The operator can provision the BGE collection with `python -m app.embedding_migration provision` and enqueue one explicitly authorized ready document with `python -m app.embedding_migration enqueue --owner <uuid> --document <uuid>`. Run these commands from `apps/api` with the approved service configuration. Migration embeds the existing canonical excerpts to retain source, page and citation identities. Content omitted from legacy excerpts remains outside the migrated evidence. An expired lease leaves staged vectors inaccessible and queues cleanup. Publication requires the complete vector set and an exact match to the source chunk IDs. `unpublish --owner <uuid> --document <uuid> --generation <uuid>` clears only the matching migrated BGE generation and schedules its cleanup. Existing data and citations remain intact.

Select `EMBEDDING_PROVIDER=bge` on both the API and operator worker. Install the pinned model files into `BGE_ARTIFACT_DIR` with `python -m scripts.prepare_bge <directory>` when running outside the image. The dedicated worker verifies both the collection and encoder before publishing its 45-second availability heartbeat. Browser admission also requires `QUOTA_ENABLED`, `INGESTION_EXECUTION_MODE=dedicated_worker` and `BGE_ALLOW_UPLOADS`. The BGE path extracts native text locally and skips vision and remote summarization. Images and PDFs with pages that require OCR remain restricted.

The admission migration preserves up to five existing verified BGE, consent or active-ingestion owners in confirmation order. A verified, non-anonymous, active account can reserve an available seat through a validated upload request. Postgres locks seat creation so concurrent uploads cannot exceed capacity. Seats persist across restarts and are released if the associated Auth account is deleted. The dashboard's availability check does not reserve a seat. The worker claims only currently eligible seat holders, and the old UUID-scoped heartbeat cannot open uploads. This worker handles normal ingestion and vector cleanup. The operator migration queue stays separate.

Deploy the additive migration before switching the worker and API. Run `python -m app.ingestion_worker` on the existing operator host with the production service credentials kept in its protected environment. Keep a single worker at concurrency one and verify a fresh admitted-worker heartbeat before exposing candidate upload admission. Use the retained API image and its matching scoped worker for rollback. Keep the migration and all user data in place. If the host goes offline, the heartbeat expires and uploads pause. Queue rows and attempt fencing allow jobs to resume when the worker returns. Render Free does not host a continuous background worker.

Generation additionally requires `BGE_ALLOW_CHAT`, `GROQ_DOCUMENT_SCOPE=authorized_documents`, explicit shared quotas and the account's current inference consent. The release caps are 24 requests per minute, 800 per day, 6,400 estimated tokens per minute and 160,000 per day, or lower verified project limits. Requests reserve input, framing and the full output allowance before each Groq call. Citation repair uses a separate reservation. The gateway uses on-demand Qwen with zero SDK retries, no fallback and at most 2,500 completion tokens. Production controls default closed.

The live aggregate check returned zero current worker scopes, one active ingestion job and eighteen verified accounts. The existing capacity bound of five is therefore material. Two isolated SQL suites passed, including verification, capacity, idempotency, heartbeat expiry and exclusion of an unadmitted job. Focused API and worker tests passed. Hosted PDF and DOCX ingestion, answers and citations for the owner and a new external account remain release checks. How does a worker recover an expired attempt without admitting an account outside the active seat policy?
