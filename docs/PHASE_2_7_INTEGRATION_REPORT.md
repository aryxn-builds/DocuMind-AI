# Phase 2.7 infrastructure verification

## Final Phase 2 closure run

The preserved original image evidence is from commit `ec2c7514a80cb3afb93236f1d9bc4f9649dcf838`, candidate `sha256:cfb25333591684fdc723ca7a177e5ad76aad1051910a2f20e9dadc5a791858b9`, Trivy 0.74.0 and artifact 15662640994. Its scanner DB was updated at 2026-12-02 19:16:36 UTC and downloaded at 22:35:27 UTC. The 15 sanitized artifact files were preserved outside the checkout. The original structured report preserves counts and critical, high and moderate detail. The updated workflow also publishes the complete vulnerability results, without secret match payloads. [Original evidence](https://github.com/aryxn-builds/DocuMind-AI/actions/runs/46985904724#artifacts)

The authenticated browser step uses the actual Next.js build and package lock, pinned Playwright, disposable endpoints and in-memory browser sessions. The browser, API replay, and scan outcomes are recorded independently. The six prior fixture flows relied on synthetic HTTP services. [Browser workflow setup](https://github.com/aryxn-builds/DocuMind-AI/actions/runs/47064546898)

## Targeted Linux remediation

The historical proxy returned HTTP 501 and the PostgREST client created `APIError(code="501")` at the conversation timestamp/title update. The before-and-after loopback regression sent the same PostgREST PATCH with owner filters to both versions of the handler. The original failed before dispatch. The fixed handler accepted the request with status 200. The focused Linux replay also tests the real upstream update, successful and failed SSE shapes, page-2 citation persistence, refresh and tenant isolation. The worker fault replay continues independently.

The candidate removes `libgl1` and `libglib2.0-0`, applies Debian security updates, pins the known Python 3.12 Trixie base and starts as UID/GID 10001. Real-image smoke verifies required imports, PDF parsing/rendering, image extraction and DOCX. Explicit Python lock pins remain follow-up work because published requirements still permit compatible versions and upstream packages may change. Base tags without a digest, a distribution migration and a multi-stage build were considered. The first is mutable, the second changes binary/runtime compatibility, and the third does little for these prebuilt wheels without a separate compilation stage. Keep the scanner gate and compare findings on the rebuilt candidate.

Local regression. 133 passed, 67% statement coverage, with synthetic Supabase configuration. Staged diff and Gitleaks checks passed. [First remediation run](https://github.com/aryxn-builds/DocuMind-AI/actions/runs/46985046624)

### Final Linux results

Commit `ec2c7514a80cb3afb93236f1d9bc4f9649dcf838` passed the packaged-image runtime and both isolated integration groups. The workflow failed only on the image scan gate. The local backend suite passed **136 tests, 67% statement coverage and zero skips**, including three diagnostics redaction cases.

The real-service replay passed synthetic user/JWT verification, signed upload and download, document registration and idempotent queue publication, independent worker processing, page-preserving indexing, readiness and same-owner migration validation. It also passed conversation authorization, successful and failed SSE, page-2 citation persistence and refresh, direct cross-tenant RLS, page filters and tenant cache isolation. Search returned HTTP 429 for an owned ready document after exhaustion, and search and chat returned HTTP 503 when the ledger failed. Neither rejection triggered embeddings or generation. The recovery tests verified lease expiry, duplicate prevention, late-worker fencing, retry cleanup and deletion. Recovery took 16.004, 15.992, 16.238, 15.999 seconds in order from pre-parse to pre-finish. In the partial indexing case 201 points dropped to 101, matching the published logical chunks. Authenticated browser testing against this stack was unexecuted.

The runtime used UID 10001 and passed default startup on custom `PORT`, health, readiness, pip consistency, PDF rendering and image extraction, and DOCX parsing. The exact image was `sha256:cfb25333591684fdc723ca7a177e5ad76aad1051910a2f20e9dadc5a791858b9`, 584,233,312 bytes, built from `python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016`. The earlier failed candidate did not record a comparable size. Trivy 0.74.0 (DB v2, 2026-12-02 19:16:36 UTC) found 0 critical, 53 high, 88 moderate, 85 low, 9 unknown, 0 secrets and one low configuration finding, matching the first rebuilt scan. The OS `libxml2` finding and the fixed `libzstd1` advisory are gone. Remaining high entries span 13 advisories and include no scanner-listed patched version. No ignore or exception was applied. The candidate SBOM and installed package inventories were generated. [Final workflow and machine-readable evidence](https://github.com/aryxn-builds/DocuMind-AI/actions/runs/46985904724#artifacts)

### First remediation run results

Both Linux groups passed on commit `2104865`. The focused scenario forwarded the owned conversation PATCH to real PostgREST with 200, received the deterministic answer then `[DONE]`, persisted user and assistant messages, and checked the page-2 citation against the owned database chunk and refetched conversation. A second tenant could access neither the source nor its citation or conversation. Injecting an update error produced SQLSTATE `57014` in the sanitized log, one generic SSE error, zero chat-generation calls and no `[DONE]`. The actual earlier error was an HTTP 501 generated by the proxy.

All four worker crash boundaries recovered. The pre-parse, during-embedding, during-indexing and pre-finish recoveries took 16.273, 16.010, 16.268 and 16.288 seconds. The incomplete indexing attempt left 100 points. The replacement added 101, then cleanup reduced 201 physical points to the 101 current logical chunks. The old attempts' finish calls were rejected. Deletion and retries, queue/lease behavior, scoped page search/cache, quota reset, HTTP 429 and fail-closed HTTP 503 passed. Browser tests against the disposable stack were unexecuted.

| First rebuilt image finding | Original | Rebuilt |
|---|---:|---:|
| Critical | 1 | 0 |
| High | 68 | 53 |
| Moderate | 116 | 88 |
| Low | 120 | 85 |
| Unknown | 16 | 9 |
| Secret | 0 | 0 |
| Configuration | 1 high, 1 low | 1 low |

Trivy 0.74.0, database version 2 updated 2026-12-02 19:16:36 UTC. First rebuilt digest `sha256:c53984cc6117a23ca73e2a47b892711b4403df36c308b0433ad0aa5f3c3929ca`, 584,233,794 bytes reported by Docker. The old artifact didn't record a comparable image size. The package diff showed 44 removed advisory/package pairs across critical, high and moderate and zero new pairs in that range. The report, installed package inventories, Docker metadata and CycloneDX SBOM are in the GitHub artifacts. [First rebuilt evidence](https://github.com/aryxn-builds/DocuMind-AI/actions/runs/46985046624#artifacts)

| Package or advisory | Analysis |
|---|---|
| OS `libxml2`, CVE-2026-6653 | Removed the graphics dependency chain and verified the vulnerable OS package is absent. Debian Trixie still lists the old version as vulnerable. The direct DOCX parser uses the transitive Python `lxml` wheel, which remains installed and was smoke-tested. Disappearance of the OS-package finding does not assess every embedded native library. [Debian advisory](https://security-tracker.debian.org/tracker/CVE-2026-6653) |
| OS `libzstd1`, CVE-2026-124851 | Rebuilt with the Trixie security version `1.5.7+dfsg-1+deb13u1`. The high finding is gone. The prior advisory concerns exposure of data when affected decompression output is observable. [Debian advisory](https://security-tracker.debian.org/tracker/CVE-2026-124851) |
| Remaining OS high findings | Primarily `util-linux` source package binaries and libraries, along with OpenSSL and SQLite. There was no fixed version field for any remaining high finding. Library availability and application reachability differ. The Uvicorn process does not serve QUIC directly, and the application has no mount operation. Those facts are relevant to review but the gate still fails. Bookworm avoids some affected code paths, but changing the base also changes installed security inventory and runtime dependencies and needs its own verified build. [util-linux advisory](https://security-tracker.debian.org/tracker/CVE-2026-76642) [OpenSSL advisory](https://security-tracker.debian.org/tracker/CVE-2026-124709) |

## Published branch integration evidence

| Run | Candidate | Observed outcome |
|---|---|---|
| [Initial replay](https://github.com/aryxn-builds/DocuMind-AI/actions/runs/46980587661) | `d7fd356` | Image, Supabase and Qdrant started. Same-owner migration checks passed. The first worker recovered, but the chunk-count assertion caught extra summary chunks because the mock answered both ingestion summaries and chat. Candidate scan gate failed. |
| [Chat fixture correction](https://github.com/aryxn-builds/DocuMind-AI/actions/runs/46981433221) | `8ca9ec5` | Physical-page chunk count passed, along with setup and owner migration checks. The replay stopped at the authenticated SSE completion assertion before citation and remaining recovery checks. Candidate scan gate failed. |
| [Sanitized diagnostics](https://github.com/aryxn-builds/DocuMind-AI/actions/runs/46982212762) | `6b826c5` | Failed. The authorized SSE request returned one error event, no completion event, and zero chat-generation mock calls. FastAPI logged the allowlisted exception class APIError. |

The Ubuntu 24.04 runner built the deployment Dockerfile and started Qdrant Server 1.16.3 and disposable Supabase PostgreSQL, GoTrue, PostgREST and Storage containers. The workflow uses an exact, non-delete push trigger on the approved public branch, read-only repository contents permission, a 25-minute job timeout and three-day evidence retention. It applies the copied migrations only to runner-local PostgreSQL. The FastAPI and worker processes use ephemeral service credentials and deterministic AI fixtures. The older manual workflow notes below record the earlier access blocker.

| Integration checks | Latest Linux evidence |
|---|---|
| Auth and JWT validation | Passed. Issued asymmetric JWT reached the authorized identity endpoint and an invalid JWT returned 401. |
| Signed upload, registration, durable queue, duplicate submission | Passed. Synthetic uploads used signed URLs. Registration returned a durable job and duplicate submission returned the same job. |
| Worker processing, parsing, page preservation, vector indexing, readiness | Passed for the initial and second tenant fixtures where checked. SQL verified two physical-page chunks and a completed generation, and Qdrant Server collection/schema checks passed. |
| Conversation authorization and tenant isolation | Passed for document Data API reads, signed download, document binding, conversation detail, sidebar and foreign stream rejection. |
| Worker crash recovery | The worker restarted after termination before parsing. Two replacement workers completed the job on attempt 2. The later crash boundaries and stale-attempt fencing assertions were not reached. |
| Page-aware retrieval, cache tenant isolation, citations | Unverified. The owner stream returned one error event and zero provider calls. Citation persistence, citation RLS and scoped page/cache checks follow the failing assertion. |
| Partial-index cleanup, deletion, quota enforcement, ledger failure | Unverified in this run. The harness exits at the stream failure before these assertions. |
| Same-owner migration | Passed. Historical cross-owner data prevented validation, and enforcement/validation passed on valid owner relationships. |

The candidate failed at `verify_ci_integration.py:228`. FastAPI returned HTTP 200 with an SSE error of class `APIError` before the chat mock was called. The sanitized evidence does not identify the precise failing backend operation. Integrated browser testing was unexecuted. The prior fixture-based Playwright results still apply to the unchanged frontend.

Trivy **0.74.0** scanned candidate commit `6b826c5a242b29270fb486feda0aa17309e85ff6` at image digest `sha256:fbb5bd9a1dd7064be3911a44a1109fec640831752bde44dc1f1e3d66c5bb7d6d`. It found **1 critical, 68 high, 116 moderate, and 0 secrets**, plus one high and one low configuration finding. Earlier candidate scans returned the same counts. Debian lists the installed `libxml2` version as affected by CVE-2026-6653. Trivy reported no fixed Trixie version. Debian lists `1.5.7+dfsg-1+deb13u1` as the fixed `libzstd1` version for CVE-2026-124851. The scan covers candidate images. [GitHub Actions evidence](https://github.com/aryxn-builds/DocuMind-AI/actions/runs/46982212762) [Debian libxml2 advisory](https://security-tracker.debian.org/tracker/CVE-2026-6653) [Debian libzstd advisory](https://security-tracker.debian.org/tracker/CVE-2026-124851)

## Isolated GitHub Actions workflow follow-up

The starting branch was `main` at `a2e9d40bc04e2470051c48c43649a454e8ae3e0a`, with the Phase 2.6–2.7 changes in the working tree. The GitHub connector confirmed that origin is public and defaults to `main`. Standard runners for public repositories are free. The local GitHub CLI credential is invalid and no disconnected CI repository was provided. No push or run occurred. [Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions)

Vercel can create previews on feature-branch pushes and deploy production on production-branch pushes. The linked repository has an identified production deployment from `main`. Preview exclusions and backend auto-deploy configuration remain unconfirmed. The workflow excludes the linked repository and requires an explicitly marked public CI repository. [Vercel Git deployments](https://vercel.com/docs/git)

| Workflow section | Purpose |
|---|---|
| Trigger and runner | Manual dispatch, read-only checkout without persisted credentials, one active run, standard Ubuntu 24.04 and a 25-minute job limit. |
| Temporary services | Pinned Supabase CLI initializes an unlinked project and applies copied migrations. Docker supplies real Auth, PostgreSQL, Data API and Storage. Qdrant v1.16.3 runs independently on loopback with a 1 GiB limit. |
| Candidate build | Build the actual Dockerfile and record the image ID, available manifest digest, observed base pull digest and Python version. The Dockerfile's base tag and Python requirement ranges remain mutable. |
| Replay | The image runs the real FastAPI and worker processes. The loopback proxy forwards ordinary HTTP to the actual services and simulates AI providers and selected failure responses. The test also makes direct authenticated Data API reads to verify RLS independently of the backend. |
| Scan and evidence | Trivy 0.74.0 scans candidate layers and config. High or critical vulnerabilities and secret findings fail the scan gate. Three-day sanitized artifacts record outcomes, recovery timings, vector counts, CPU/RAM samples and duration. Cleanup stops services. |

YAML and Python structure passed local validation. Real Supabase/Auth/Storage, Qdrant Server, candidate build and Trivy all remain **UNVERIFIED**. The existing Playwright coverage still uses fixture services. Integrated Playwright is unexecuted. The missing Linux run is an access and infrastructure blocker, and establishes no new application defect.

The existing Windows replay passed four native PostgreSQL suites and the synthetic historical migration check. The four real worker restarts took 21.281, 23.125, 22.416 and 23.583 seconds. The partial-batch replay kept 101 valid points after removing 100 stale points. Deletion, expiry/reset and fail-closed checks passed, including 503 with zero provider calls. This compatibility run used Qdrant Local and fixture HTTP services. The Windows shutdown helper stalled and the disposable PostgreSQL cluster was stopped with `pg_ctl`. The commands and setup are the same as the local recovery profile below.

### Publish and dispatch the isolated snapshot

Authenticate with `gh auth login`. Use an owner-approved empty public repository with standard GitHub runners enabled and paid spend disabled. Verify that Vercel, Render, other hosts, deployment GitHub Apps, webhooks and production secrets are absent. Review the staged source before publishing it. From the DocuMind root, substitute the approved destination below. This creates a standalone snapshot without pushing origin history or copying the existing cloud health workflow.

```powershell
$ciRepo = 'OWNER/APPROVED-ISOLATED-REPO'
if ($ciRepo -ieq 'aryxn-builds/DocuMind-AI') { throw 'Use the isolated CI repository' }
$ciVisibility = gh repo view $ciRepo --json visibility --jq .visibility
if ($LASTEXITCODE -ne 0 -or $ciVisibility -ne 'PUBLIC') { throw 'Public CI repository required' }
$ciSnapshot = Join-Path ([IO.Path]::GetTempPath()) ('documind-ci-' + [guid]::NewGuid())
New-Item -ItemType Directory -Path $ciSnapshot | Out-Null
$ciPaths = git ls-files --cached --others --exclude-standard -- apps/api/app apps/api/Dockerfile apps/api/.dockerignore apps/api/requirements.txt apps/api/requirements-cache.txt apps/api/benchmarks/verify_runtime_recovery.py apps/api/benchmarks/verify_ci_integration.py supabase/migrations supabase/tests/test_conversation_scope.sql .github/workflows/integration-tests.yml
foreach ($ciPath in ($ciPaths | Sort-Object -Unique)) {
    if (!(Test-Path -LiteralPath $ciPath -PathType Leaf)) { throw "Missing $ciPath" }
    $ciDestination = Join-Path $ciSnapshot $ciPath
    New-Item -ItemType Directory -Force -Path (Split-Path $ciDestination) | Out-Null
    Copy-Item -LiteralPath $ciPath -Destination $ciDestination
}
git -C $ciSnapshot init -b integration-only
git -C $ciSnapshot add -- .
git -C $ciSnapshot diff --cached
# After reviewing the staged snapshot
git -C $ciSnapshot commit -m 'test: prepare isolated integration snapshot'
git -C $ciSnapshot push "https://github.com/$ciRepo.git" HEAD:refs/heads/integration-only
gh repo edit $ciRepo --default-branch integration-only
gh variable set DOCUMIND_EPHEMERAL_CI --body true --repo $ciRepo
gh workflow run integration-tests.yml --ref integration-only --repo $ciRepo
gh run list --workflow integration-tests.yml --repo $ciRepo --limit 1
gh run watch RUN_ID --exit-status --repo $ciRepo
gh run download RUN_ID --name integration-evidence --repo $ciRepo
```

GitHub dispatch requires the workflow on the destination's default branch. Inspect `outcomes.json`, `replay.log` and `scan.json` together. Missing and skipped checks remain unverified. A candidate scan identifies the built image, and production must independently match that artifact. [Manual dispatch](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow)

2 December 2026. **Gate A · NO-GO for Phase 3 development. Gate B · NO-GO for public production deployment.** The local regressions passed. Real Qdrant Server and Supabase service evidence is still required. The production fix, exact backend image scan, hosted accounting and billing checks remain open. Additional infrastructure and subscription cost for this work was **₹0**.

## Evidence baseline

The Phase 2.6 report and [recorded results](../apps/api/benchmarks/results/phase_2_6_remediation.json) agree on 132 backend tests, 64% statement coverage, six browser groups, four worker exits with 15.5–21.0 second recovery, 100 stale vectors removed and 101 valid vectors retained, and 429/503 quota outcomes. The harness source confirms that PostgreSQL and worker processes were real, Qdrant ran in its embedded mode, and the Data API adapter, Storage and Gemini were fixture-backed. The browser used fixture endpoints. The historical coverage and resource measurements apply to that run. The traceability totals remain **9/12, 17/27 and 14/31**. [Phase 2.6 report](PHASE_2_6_REMEDIATION_REPORT.md) · [Traceability](REQUIREMENTS_TRACEABILITY_MATRIX.md)

## Qdrant Server and Supabase

| Path in requested order | Observed availability |
|---|---|
| Docker Desktop | Docker and Podman commands were absent, the Docker Desktop executable was absent at its usual install path, and Windows reported no Docker service. |
| Authorized Linux or WSL2 | `wsl --list --verbose` reported WSL was not installed. No authorized Linux host was available in the session. |
| GitHub Actions | The connector confirmed the repository is public. Standard runners on public repos are free. The available workflow is a read-only cloud health check. The CLI credential was invalid and shell network access to GitHub was denied. The integration snapshot includes uncommitted authorization changes and there is no published verification workflow for it. No branch or workflow was published to the public repository. [Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions) |
| Qdrant Cloud Free | No confirmed isolated cluster, collection or free account billing status was accessible. The app uses a fixed `document_chunks` collection name, so a disposable cluster or a test-specific collection override is needed to guarantee isolation. [Free cluster limits](https://qdrant.tech/documentation/cloud/create-cluster/) |

Phase 2.6 recorded Windows Application Control error 4551 when starting the official Qdrant executable. The managed policy was left intact. No real Qdrant server configuration, daemon resource consumption, hosted throughput or service-restart behavior was measured. [Recovery harness](../apps/api/benchmarks/verify_runtime_recovery.py) · [Qdrant adapter](../apps/api/app/ai/qdrant_service.py)

The Supabase connector identified two inactive projects in a Free organization. Neither was established as an active isolated DocuMind test target. Account usage and the billing state of the actual deployment remain unconfirmed. The supported Supabase CLI container path needs a container engine. Its experimental native mode does not support Windows. No hosted project was provisioned, resumed or mutated. [Supabase runtime requirements](https://supabase.com/docs/guides/local-development/docker-and-native-runtimes) · [Supabase changelog](https://supabase.com/changelog.md)

| Required boundary | Phase 2.7 evidence | Actual service status |
|---|---|---|
| JWT, two tenants and privileged role | FastAPI JWT and owner-scope tests, browser session fixtures, and PostgreSQL role/RLS suites | Supabase Auth issuance, JWKS and actual authenticated/service-role Data API behavior pending. Verify the isolated project issues ES256 or RS256 `authenticated` JWTs accepted by `get_current_user`. |
| Signed upload/download and lifecycle | Browser fixture and local runtime replay with synthetic Storage, real parser and real worker | Private bucket and signed URL expiry, download, delete and post-delete behavior pending in real Storage. |
| Queue publication, status and claims | Four native SQL suites plus migration compatibility and native concurrency | Supabase Data API grants, RPC serialization, JWT integration and schema-cache behavior pending. |
| Qdrant schema and reuse | Source specifies 768-dimensional cosine, persistent client per process, 100-point batches and owner/document/generation/page indexes. Local tests passed for collection mismatch and filter behavior. | Server client-pool reuse, first initialization race, live payload indexes, batch acknowledgement, concurrent indexing/search and reconnect pending. |
| Crash, duplicate prevention and cleanup | Local real-worker process and Qdrant Local evidence in the regression section | Repeat against the daemon. Drop and restore the server connection during retrieval and during a partial batch, then verify the failed generation is never visible and cleanup preserves the published generation. |
| Full replay and provider smoke | Native and fixture replay. Public Vercel login and signed-out redirect smoke passed. | End-to-end service replay, authenticated deployed smoke and real provider smoke pending. |

Qdrant Local runs vector operations inside Python and can store vectors in memory or in a local directory. Qdrant Server runs independently. The API and worker use a network client and share a remote collection. Server-side payload indexes, concurrent writes from independent clients, HTTP failures, and reconnect behavior require the independent process. The native PostgreSQL test likewise executes the actual engine, while GoTrue/Auth, PostgREST and Storage enforce their own wire-level contracts.

### Isolated replay acceptance

Use a disposable Linux runner with loopback services, a versioned Qdrant image or daemon, and the supported Supabase CLI stack in a throwaway checkout. Initialize Supabase locally and apply only the checkout migrations to the isolated instance. Avoid linking a hosted project. Start the API and `python -m app.ingestion_worker` separately. Match the database/API JWT issuer, use disposable credentials, and send Gemini and Groq traffic to deterministic local providers. Keep HTTP access logs off for signed URLs and omit raw bodies, claims and embeddings from artifacts.

1. Create two synthetic users through Auth, sign them in and verify the API accepts their issued JWTs. Compare owner visibility using authenticated Data API clients and RPC behavior using the server-only service role. Confirm the PostgREST embed using `conversations_document_id_fkey` still resolves after the new composite FK and schema refresh.
2. Upload a small multi-page PDF through the signed upload flow for each user. Verify private download, atomic registration and job publication, worker stages, ready generation, page-qualified retrieval, SSE and citations. Repeat the owner-denial regressions for the other tenant, including filename, history, citation, Storage, vector result and a warmed query-cache key.
3. Run a second worker and issue retrieval during indexing. Terminate a worker before parsing, during embedding, after a 100-point batch and before finish. Restore it, check fences and count physical points and visible chunks. Stop and restart the disposable Qdrant server independently and compare health, errors, recovery time and generation visibility. Delete only the two synthetic documents and verify signed Storage behavior, queue state and zero orphaned vectors.
4. Record executable/image versions, immutable digests where available, UTC timestamps, process RSS/CPU, disk and peak vector count, the exact commands and sanitized pass/fail summaries. Record provider smoke only after both limits and account eligibility are verified. A cloud collection can supply transport and filtering evidence but cannot provide controlled host restart or daemon resource measurements.

## Page-aware index and citation migration

Before Phase 2.6, the chunker could retain text across a page boundary and stamp the entire chunk with the first page number. Existing PDF chunks can therefore carry an incorrect page in both SQL and the Qdrant payload. Search and historical citations may repeat it. This is a code-level implication. No production vectors, documents or citation rows were read, so affected counts are unknown. [Chunker](../apps/api/app/ai/chunker.py) · [Payload mapping](../apps/api/app/ai/qdrant_service.py) · [Retrieval](../apps/api/app/services/retrieval_service.py)

- The current `ingestion_generation` identifies a worker attempt and governs visibility. A missing value distinguishes legacy publication from the job-based path. An existing generation does not identify the parser or chunker version. Use known worker release history as a candidate filter and treat unknown provenance as potentially affected. A page number within range alone cannot prove that the text came from that page.
- For an approved future rollout, attach explicit parser/chunker version, source-content fingerprint and embedding model/dimension/metric to immutable per-generation metadata. Mark untagged generations as unknown. Re-parse a reviewed sample of the original multi-page objects inside the tenant boundary and compare page evidence. Reports should contain counts and mismatch categories. Reindex confirmed failures and previously indexed multi-page documents whose provenance cannot be established. Prioritize documents that already have citations.
- Build the replacement generation beside the current one with the same 768-dimensional embedding contract for a page-only fix. A changed embedding identity requires a compatible separate collection and model-specific query routing. Validate page boundaries, text/bounding boxes, point counts and scoped search for the shadow generation before atomically changing the authorized pointer. The current retry API is for failed jobs. A shadow rebuild of ready documents needs a separately reviewed workflow that leaves the active generation visible until cutover.
- Existing caching stores query embeddings keyed by tenant, model and query. Visibility is read afresh and result payloads are queried every time. A page-only rebuild needs no result-cache purge in this implementation. If the embedding model or semantics change, change the embedding namespace. Any future cache of results should include generation/version and invalidate on cutover and delete.
- Historical citations reference `document_chunks` with `ON DELETE CASCADE`. Keep the referenced SQL rows and mark unverified old provenance in a future citation policy until history has been reviewed. Never reuse an old chunk ID for different text. Retain the prior vector generation for a bounded rollback window and avoid automatic cleanup until citation and rollback checks pass. Switch back only to a verified compatible generation. Withhold questionable page citations if no verified fallback exists. [Generation publication](../supabase/migrations/20261201164249_durable_document_ingestion.sql) · [Citation schema](../supabase/migrations/20260815000000_initial_schema.sql)

## Exact backend image and dependency triage

The workspace Dockerfile uses mutable `python:3.12-slim`, installs `libgl1` and `libglib2.0-0`, and resolves Python minimum versions at build time. Its optional `INSTALL_VALKEY_CLIENT` adds `redis==6.4.0`. The frontend has an npm lockfile and a separate Vercel deployment. The backend has no committed fully resolved production Python lock. The local Dockerfile omits `USER` and should be assessed for runtime UID and filesystem permissions in the real deployment. The `.dockerignore` allows the dependency manifests and application tree and excludes local env and common Python bytecode. These are source observations. Docker and Trivy were unavailable, so the image build, digest, scanner version, installed OS/Python CVEs, secret scan, provenance and deployed image match are **unverified**. [Dockerfile](../apps/api/Dockerfile) · [Build context](../apps/api/.dockerignore)

Scan the approved release from a clean pinned SHA in isolated Linux CI. Confirm the host's build context, platform, base digest, build args, image ID and deployed registry manifest digest. Use `trivy config apps/api` and `trivy image --scanners vuln,secret,misconfig --image-config-scanners misconfig,secret <image>` with a reviewed Trivy version. Record its version and database timestamp. Keep raw secret findings restricted and retain only redacted severity/package/fix summaries. Capture installed Python and OS inventories and the immutable manifest digest. A local image ID is not a registry manifest digest. Build once and deploy by the scanned digest where the platform supports that. Rebuilding the current Dockerfile later can change installed components. [Trivy image scanning](https://trivy.dev/docs/latest/target/container_image/)

The fresh `npm audit --json` returned **0 critical, 0 high, 9 moderate** dependency entries. Three advisories account for the nine affected nodes. Typography's selector parser is reachable during CSS compilation using repository-owned CSS. The `minimatch` advisories reach seven nodes through TypeScript ESLint's glob handling during tooling execution. No application request path to either was identified in source review. Track compatible patch paths and retest builds and lint. The proposed typography downgrade was left out and the lockfile was preserved. The Phase 2.6 Python workstation findings remain separate from the unresolved image findings. [Detailed triage](SECURITY_AUDIT_REPORT.md#phase-27--dependency-and-release-triage)

## Hosted quota and billing

| Check | Local evidence and implementation | Hosted status |
|---|---|---|
| Active backend and limits | With `QUOTA_ENABLED`, `admit_request` reserves per-user and global operation windows through PostgreSQL `reserve_resources`. Providers have explicit per-model request/token budgets, with provider-wide windows when wildcard budgets exist. Source defaults leave admission disabled. | Runtime flag, ledger and budgets unverified. |
| Reservation and exhaustion | Four native contenders for one allowance admitted exactly one. Runtime replay checks 429 with a retry hint and 503 before provider work during ledger outage. | Pending isolated hosted accounts and bounded requests. |
| Reset and fail closed | An isolated window reset allows a new request. Missing configured model budget and RPC failure are tested locally. | Pending comparison of UTC-aligned app windows with provider-specific reset windows and hosted outage alerts. |
| Actual tokens, failures and cancellation | The ledger reserves estimates before calls, so a failure or cancellation can leave the reservation counted. Stream lease release and fallback reservation have local regression coverage. Provider usage observation is not written back as an atomic adjustment. | Actual accounting and hosted fallback/cancellation evidence pending. Accurate reconciliation is a confirmed implementation gap. |

Before approved hosted validation, match the backend, database and provider accounts. Review the flag and limits without recording environment values that contain credentials. In an isolated hosted configuration, use two synthetic accounts with small app-side limits. Observe acceptance, bounded app-side rejection and per-provider reservations, and compare completed, failed and cancelled stream usage with provider counters when available. A reconciliation design should adjust each uniquely identified reservation at most once and preserve estimates for ambiguous provider outcomes. Use an isolated ledger outage, leave production-wide limits intact and never exhaust a real provider allowance. [Quota implementation](../apps/api/app/services/quota_service.py) · [Billing and allowance checklist](FREE_TIER_AUDIT.md#phase-27-account-verification)

## Production remediation plan

The Vercel project reported READY for frontend production commit `a2e9d40bc04e2470051c48c43649a454e8ae3e0a`. The production alias returned `200` on `/login` and `307` to `/login` from the signed-out `/dashboard`. Source at that SHA still has the old privileged conversation relationship. The corrected FastAPI and migration are workspace changes. The actual backend SHA, active routes and database migration state could not be established. No production tenant isolation probes or confidential reads were performed. **Restrict affected conversation endpoints if the backend is running the prior implementation or its revision cannot be confirmed.** A UI-only hide leaves API access available. [Public login](https://documind-ai-alpha-six.vercel.app/login)

1. Under separate production approval, identify the backend release SHA/image and actual database project. Rehearse the release against an isolated service stack. Confirm same-owner writes, null links, document deletion, Data API embedding and legacy mismatches. Inspect migration history, Postgres compatibility, lock duration, API/worker version compatibility and backup/restore readiness.
2. Keep the risky endpoints restricted until the patched backend and constraint are verified. Establish the preceding queue/quota schema required by the candidate and apply the necessary additive migrations in order with a reviewed lock timeout. Keep the original named document FK used by the PostgREST embed. Scope protection comes from the patched API and independently from the composite constraint. The prepared migration enforces future writes while deferring validation of older rows. Reload the Data API schema cache through the supported operational path and verify both roles before reopening traffic.
3. Use a privileged, read-only count of `conversations` with non-null `document_id` left-joined to `documents` on ID **and** owner, where the joined row is absent. Check for related affected messages/citations with aggregate counts inside the same boundary. Historical production counts are unknown. Preserve a restricted backup and quarantine affected threads if they contain titles, generated text or citations derived from the wrong document. Clearing a link by itself can make a previously hidden thread visible. Detach only independently reviewed safe rows, using a transaction with a compare-and-update ownership predicate and expected row-count assertion. Recount and validate the constraint after approval. No production repair was executed.
4. Deploy the scanned backend candidate and matched worker where required, then the compatible frontend. With test-only accounts verify owned allow and foreign deny across chat create/list/detail/stream, document/citation access, signed previews and deletion, queue recovery, quotas and health. Preserve redacted release identifiers and timestamps. Confirm disabled billing and approved test scope before provider calls.
5. On release failure, keep the authorization guard and restrict affected routes. Pause new intake and worker claims if versions disagree. Restore a previously verified **patched** compatible backend or keep the routes unavailable while fixing forward. Retain the additive owner constraint and quarantine. Restore data only from the reviewed backup and validate integrity before resuming. Never return traffic to the earlier authorization behavior.

## Regression results and reproducibility

| Check | Result |
|---|---|
| Backend `python -m pytest -q -p no:cacheprovider` | **133 passed**, three warnings. Test settings used loopback origins and dummy credentials, with the existing Pillow overlay. Current coverage was not remeasured. |
| PDF page provenance | A generated three-page PDF with a blank middle page yields chunks stamped page 1 and page 3. The real adapter, chunker, payload writing and retrieval page filter return only page 3 when requested and no result for page 2. Embeddings and published SQL scope are deterministic fixtures, with Qdrant Local for vector operations. |
| PostgreSQL 19.0 `node apps/api/benchmarks/benchmark_ingestion_queue.cjs` | Four native suites passed. The added compatibility case applied the actual migration with a synthetic historical mismatched link, confirmed validation fails, cleared that fixture link, verified conversation row preservation and validated. Its transaction rolled back, then the clean schema migration was applied normally. The earlier baseline run also passed four concurrent enqueues and claims, and exactly one of four quota reservations was admitted. |
| Same harness with `DOCUMIND_RUNTIME_AUDIT=1` and `DOCUMIND_AUDIT_VECTOR_MODE=local-engine` | Four real process kills recovered in 21.937, 24.019, 22.355 and 22.920 seconds in the before-parse, embedding, indexing and before-finish cases, respectively. Each completed on attempt 2 and rejected the old finish. Partial indexing left 100 points at crash, 201 before cleanup and 101 after cleanup, matching 101 SQL chunks. The longer local times relative to Phase 2.6 are a single replay, with no performance conclusion. |
| Deletion and quota in local replay | Storage failure returned 503, blocked new preview with 404 and deletion then succeeded with 204. Deletion during indexing and vector cleanup retry passed. Exhaustion returned 429, reset returned 200 and an injected ledger outage returned 503 with zero provider calls. Storage, Data API transport and Gemini were fixture-backed. |
| Frontend `npm.cmd run lint`, `tsc.cmd --noEmit`, `npm.cmd run build` | All passed. Next.js still warns about the existing `middleware` file convention. |
| `node apps/web/tests/phase_2_6_browser.mjs` | Six groups passed with actual Next.js and loopback synthetic API/Auth/Storage. Coverage includes login, upload and processing lifecycle, retry, PDF preview, SSE and citations, thread separation, tenant denial, delete and logout. |
| Public production `curl.exe -sS --max-time 12 -o NUL -w ...` | Public login returned 200. Signed-out dashboard returned 307 to the matching login route. No authenticated or backend smoke evidence. |
| Registry `npm.cmd audit --json` | Completed with exit code 1 for nine moderate findings. No critical or high findings. |

The [test report](TEST_REPORT.md) has the existing setup commands for the browser, `DOCUMIND_PG_TEST_DIR` and the local recovery replay. Phase 2.7 reused the Python venv, the Psycopg overlay matching its Python 3.14 ABI and the installed Chromium selected through `DOCUMIND_BROWSER_EXE`. The embedded PostgreSQL helper stalled during Windows shutdown. The disposable clusters from this run were stopped explicitly with `pg_ctl stop -D <fixture-directory> -m fast -w -t 12`. Other read-only commands included `git rev-parse HEAD`, `git show HEAD:<path>`, `git diff --check`, `Get-Command`, `Get-Service`, `wsl --list --verbose`, and `gh auth status`. The Vercel, Supabase and GitHub connectors supplied metadata. See the final [gate decisions](PHASE_3_READINESS_REPORT.md) and [learning notes](LEARNING_LOG.md#phase-27--infrastructure-and-release-evidence).

Phase 2.7 changed the [PDF provenance test](../apps/api/tests/services/test_ingestion_vector_visibility.py), the [native database harness](../apps/api/benchmarks/benchmark_ingestion_queue.cjs), this report, and the readiness, traceability, security, billing, test, debt and learning documents. Application behavior and production systems were not changed.
