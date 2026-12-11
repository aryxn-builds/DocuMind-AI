# Vercel Hobby OCR qualification

**Public release decision: NO-GO pending end-to-end qualification.** This phase starts from `05aa296fa182db95ca92642dee4fc9c66c04280a` on `feature/vercel-ocr-qualification`. Oracle is unavailable without a payment card. Azure is unavailable due to account access. The previous Windows release evidence remains in the [cloud infrastructure audit](CLOUD_OCR_INFRASTRUCTURE_AUDIT.md).

## Account and package measurements

The authenticated Vercel dashboard showed the following team-wide usage for the last 30 days on 11 December 2026. Remaining values are the arithmetic difference from the displayed cap. Invocation counts are rounded by the dashboard.

| Limit | Observed use | Remaining |
| --- | ---: | ---: |
| Fluid Active CPU, 4 h | 9 min 30 s | 3 h 50 min 30 s |
| Fluid Provisioned Memory, 360 GB-hours | 0.83 GB-hours | 359.17 GB-hours |
| Function Invocations, 1 million | about 6.6K | about 993.4K |

Vercel documents 1 vCPU, 2 GB memory and up to 300 seconds on Hobby Fluid Compute. The function HTTP payload limit is 4.5 MB. Hobby cannot purchase overage usage. The project uses a shared portfolio allowance, so OCR needs its own application-side admission budget with measured headroom for the existing app, retries, and cold starts. [Function limits](https://vercel.com/docs/functions/limitations) · [Hobby pricing](https://vercel.com/pricing)

| Measured input | Uncompressed bytes |
| --- | ---: |
| Linux CPython 3.13 runtime dependencies from the existing requirements, with PyMuPDF 2.2 pinned for the probe | 414,086,701 |
| Staged app source, probe and language data | 4,728,419 |
| Pinned BGE FP32 ONNX file | 133,093,490 |
| Pinned BGE tokenizer | 711,396 |
| English Tesseract language data, included in staged source | 4,113,088 |

The standard Python limit is 500 MB uncompressed. The estimate with BGE bundled is 552,620,006 bytes before platform overhead. Vercel also documents a Large Functions beta that could fit a baked artifact on eligible projects. Writing the model to `/tmp` failed inside Vercel with `ENOSPC` (`OSError` 28). The revised probe loads bounded bytes from the pinned model and tokenizer URLs and checks both SHA-256 hashes before passing them to ONNX Runtime and the tokenizer. A warm process can reuse its verified session. The existing file-backed encoder remains the default, and an actual comparison of three queries returned 384-dimensional vectors with zero maximum absolute difference between file-backed and in-memory input. The download introduces a cold-start dependency on the model host. A production candidate should qualify build-time packaging or a smaller worker dependency set. [Python runtime](https://vercel.com/docs/functions/runtimes/python) · [Large Functions beta](https://vercel.com/changelog/vercel-functions-can-now-be-up-to-5-gb-in-package-size)

## Isolated probe

Vercel would not accept the first deployment as Preview, including after creating an empty project. The owner explicitly authorized the separate test project's first deployment. The `documind-ocr-fluid-qualification` deployment used `--skip-domain` and has no live environment variables or live domain. Subsequent deployments used Preview. Vercel Authentication redirected anonymous requests with HTTP 302. With an owner-authorized test automation credential, the Python handler separately returned HTTP 401 for missing or incorrect passwords. The handler accepts only predefined synthetic fixtures. It uses the existing parser, English data, chunker and BGE encoder and reports timings, memory and detected physical pages without emitting document contents. [Probe source](../apps/api/benchmarks/vercel_ocr_probe.py) · [Source staging](../apps/api/benchmarks/stage_vercel_ocr_probe.py) · [Focused tests](../apps/api/tests/services/test_vercel_ocr_probe.py)

The passing Preview reported Linux x86-64, CPython 3.13.18, PyMuPDF 2.2, a 49.21 MB build artifact in the Vercel inspector, and 384-dimensional vectors under the existing BGE profile. The 49.21 MB inspector value and the 414 MB unpacked dependency measurement describe different artifacts. No PDF, model file, or local worker crossed the request boundary. Vercel generated the synthetic PDFs and ran OCR and inference itself. [Isolated Preview build](https://vercel.com/aryans-projects-ed55c1f6/documind-ocr-fluid-qualification/A95HZupPDUG69m46s8ZLxv21Bssc)

| Synthetic check | Handler wall time | Process CPU time | Process peak RSS | Vercel peak / allocation | Result |
| --- | ---: | ---: | ---: | ---: | --- |
| Mixed PDF, cold model | 2.809 s | 2.659 s | 540.38 MiB | 1,095 / 2,048 MB | Native page 1 preserved, scanned reference found on physical page 2 |
| Mixed PDF, warm model | 1.465 s | 1.447 s | 559.91 MiB | 1,102 / 2,048 MB | Same physical page and profile |
| Ten inverted pages, 7,717,284 pixels per page | 19.364 s | 19.264 s | 868.58 MiB | 1,410 / 2,048 MB | Reference recovered on physical pages 1–10 |

RSS is the process high-water mark and can carry forward between warm invocations. Vercel reports memory separately for the function and includes runtime overhead. The cold-model measurement happened after the authentication probe had initialized the function instance. Vercel reported a 2.88-second platform cold start on the authentication request. These timings exclude real Storage, Qdrant and queue round trips. The tests establish compute headroom for these fixtures on 2 GB Hobby instances. One sample of each workload gives limited evidence about sustained production traffic.

The deliberately stalled request hit the configured 150-second runtime limit. Vercel returned HTTP 504 `FUNCTION_INVOCATION_TIMEOUT` after 150.396 seconds as measured by the HTTPS client. A subsequent request initialized BGE again and returned HTTP 200 with the expected physical page in 2.663 seconds of handler time. Durable recovery of the interrupted job still requires the isolated Postgres and Storage test.

Two simultaneous near-limit requests produced one HTTP 200 with all ten expected pages and one HTTP 409 `busy`. The successful request took 20.029 seconds of handler time. This exercises the local process lock. A separate database-backed cap is required across scaled-out instances. The temporary automation credential was revoked and its absence verified. The final branch passed 31 focused tests covering probe authentication and input limits, changed-artifact rejection, the ingestion worker, upload registration, BGE retrieval and RAG authorization. [Machine-readable evidence](evidence/ocr-ops/vercel-ocr-qualification.json)

## Durable job integration gates

Read-only Supabase account metadata confirmed two active projects on the Free plan across the available organizations. Both available Free slots are occupied. Neither active project is identified as an isolated test service. The owner chose to finish Vercel qualification only. Direct private-Storage retrieval from Vercel, durable job recovery and the independent full-app browser test remain pending an approved disposable stack. This audit did not access the two projects' data or keys. [Supabase Free project limits](https://supabase.com/docs/guides/platform/billing-on-supabase)

1. Keep Supabase PostgreSQL as the durable source of truth. Existing registration atomically enqueues the object identity, owner, version and attempt budget. An authenticated server-to-server trigger should carry a wake-up signal. The function should claim the row through a service-role RPC and derive the canonical Storage key from trusted job data. The existing processing orchestrator verifies object size and version, downloads from private Storage, and checks the version again. The PDF should flow directly from Storage to the function so larger supported files never pass through the function's HTTP request body. [Ingestion queue](../supabase/migrations/20261201164249_durable_document_ingestion.sql) · [Processing orchestrator](../apps/api/app/ai/processing_orchestrator.py)
2. Vercel Hobby Cron is limited to daily scheduling and is too slow as the sole recovery trigger. Supabase Cron and `pg_net` are candidates for dispatch when work or cleanup is due. Vercel Queues could carry retryable wake-ups, but Postgres and broker publication are separate operations and still need a durable reconciliation path. Confirm the actual dispatch timeout, authentication, and quota before choosing. Scope any invocation secret to the isolated destination. Keep the scheduler out of the document data path and avoid transferring Supabase keys in wake-up payloads. [Vercel schedule limits](https://vercel.com/i/event-driven-architecture) · [Supabase Cron](https://supabase.com/docs/guides/cron) · [Supabase async HTTP](https://supabase.com/docs/guides/database/extensions/pg_net) · [Vercel Queues](https://vercel.com/docs/queues)
3. An instance lock protects only one process. Enforce global concurrency and per-user limits at the database claim boundary across instances. Keep the existing attempt token and lease checks for heartbeat, progress and publication. After a timeout, a scheduler must redispatch once the lease expires, even if the user leaves the browser. Reject stale attempts and retain generation-scoped deletion. Reuse the existing supervisor deadline and child-process isolation where supported, with an inner deadline shorter than the platform timeout. [Worker](../apps/api/app/ingestion_worker.py) · [Lease repository](../apps/api/app/repositories/job_repository.py)
4. The current API admission depends on an expiring worker heartbeat. Add explicit readiness for the deployed dispatch path before changing upload admission, and preserve per-user limits and the existing verified-user gate. Run a crash and a platform termination with an in-flight lease, then measure reclaim latency and exercise concurrent invocations against the isolated stack. Qualify full scan and native PDF/DOCX paths, private storage, cross-tenant access, cancellation, stale delivery, query compatibility, answer grounding, physical citations, and deletion from a separate browser. Keep real user data and keys out of the test project. [BGE admission](../supabase/migrations/20261208190000_verified_bge_admission.sql)

## Alternatives and rollback

Cloudflare's free Workers AI tier advertises 10,000 Neurons daily, and its BGE Small v1.5 produces 384-dimensional vectors. Its default mean pooling differs from the current local CLS pooling. The API offers explicit CLS pooling, but matching dimensions and pooling still leave tokenization, model revision, precision and normalization unverified. A switch would require consent for external processing, parity tests and a separate vector profile and generation until compatibility is proved. The candidate does not require that switch. [Cloudflare model](https://developers.cloudflare.com/workers-ai/models/bge-small-en-v1.5/) · [Workers AI pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/)

The browser alternative would render pages with PDF.js, run Tesseract.js WebAssembly in a Web Worker, and display progress on the recruiter's device. It would vary with the device, require the tab to stay active, and produce client-supplied text. A client response, a PDF hash and a page number cannot prove the response matches the page. Treat results as an untrusted preview unless the server can independently verify them against the stored PDF before indexing or citation. [PDF.js rendering](https://mozilla.github.io/pdf.js/examples/) · [Tesseract.js](https://github.com/naptha/tesseract.js)

To roll back a later authorized dispatch release, stop new admission into the affected mode, disable its scheduler, and allow active leases to drain or expire. Preserve queue rows, generation pointers and cleanup work. Restore the prior qualified deployment and verify native upload and retrieval. The standalone probe has no connection to those production controls.
