# Test and execution report

## Phase 2.7 · Integration verification

- **Backend** · 133 tests passed with three warnings. The new test runs a generated three-page PDF through the parser, chunker, Qdrant Local payload writes and retrieval page filter with fixture embeddings and document visibility.
- **PostgreSQL 19** · Four native suites passed. The same-owner migration applied with a synthetic historical mismatch, validation rejected it, and a fixture-only detach preserved the conversation and allowed validation. A native concurrency check admitted one of four contenders for the final quota slot.
- **Local worker replay** · Four workers were terminated and recovered in 21.9–24.0 seconds. The partial-batch test removed 100 stale points, leaving 101 valid points. Deletion, 429 exhaustion and 503 fail-closed behavior passed. The replay used native PostgreSQL, fixture HTTP services and Qdrant Local.
- **Frontend** · ESLint, TypeScript and production build passed. Six browser groups passed with fixture endpoints and installed Chromium. The Next.js middleware deprecation warning remains.
- **Public frontend smoke** · The production alias returned 200 for login and redirected signed-out dashboard requests to login with 307.
- **Release checks** · The npm audit found nine moderate entries and zero high or critical entries. Actual Qdrant Server, real Supabase, exact image scanning and authenticated deployed smoke remain open.

[Commands, evidence and limitations](PHASE_2_7_INTEGRATION_REPORT.md#regression-results-and-reproducibility)

## Phase 2.6 · Remediation verification

| Layer | Evidence |
|---|---|
| Authorization reproduction | One targeted pre-fix FastAPI test failed with 500 rather than 404. A guard stub terminated the write before database access. |
| Authorization after fix | Owner, foreign, missing, deleting, malformed, mixed scope and injected identity cases verified. Bound stream, metadata filtering and citation checks passed through isolated endpoint and repository fixtures. |
| SQL | Four regression suites passed against PostgreSQL 19.0. The added owner-scope FK suite covers service role, authenticated role and owner/delete behavior. Four concurrent quota admissions and four concurrent claims preserved single-winner semantics. |
| Coverage | Phase 2.5 had 120 tests and 63% statement coverage. Phase 2.6 passed 132 with 64% coverage and no failures or skips. The new page attribution test failed before the fix and passes afterward. |
| Worker execution | Native DB with actual workers and disk-backed Qdrant Local. Four process deaths, old token rejection and physical cleanup checked. The Phase 2.5 worker smoke also passed in 12.075 seconds. The daemon binary failed to start with WinError 4551. |
| Browser | Playwright 1.65.2 and headless Edge completed six flow groups on the production Next.js build against synthetic HTTP service fixtures. Frontend lint, types and build passed. |
| Deployment | Vercel read-only metadata shows READY at existing HEAD. Hosted auth, quota, ingress and database version are unverified. |

### Phase 2.6 commands

Use the offline pytest command below for the main suite or supply the relevant test file for pre-fix reproductions. It runs from temp with dummy configuration and an outbound guard. Coverage used the same wrapper and the existing temporary coverage install.

```powershell
$pgTest = Join-Path ([System.IO.Path]::GetTempPath()) 'documind-phase1-db'
$env:DOCUMIND_PG_TEST_DIR = $pgTest
node apps/api/benchmarks/benchmark_ingestion_queue.cjs
$env:DOCUMIND_RUNTIME_AUDIT = '1'
$env:DOCUMIND_AUDIT_PYTHON = (Resolve-Path apps/api/.venv/Scripts/python.exe).Path
$env:PYTHONPATH = Join-Path ([System.IO.Path]::GetTempPath()) 'documind-26-runtime-314'
$env:DOCUMIND_AUDIT_VECTOR_MODE = 'local-engine'
node apps/api/benchmarks/benchmark_ingestion_queue.cjs
node --check apps/web/tests/phase_2_6_browser.mjs
git diff --check
```

The driver prefix contains `psycopg[binary]` installed for the local Python interpreter. To test a real Qdrant daemon on an approved machine, omit `DOCUMIND_AUDIT_VECTOR_MODE` and point `DOCUMIND_AUDIT_QDRANT` to the verified official executable. The test harness never requires a hosted credential.

For the browser run, use the local production frontend built with `NEXT_PUBLIC_API_URL` and `NEXT_PUBLIC_SUPABASE_URL` both pointing to `http://127.0.0.1:48321`, `NEXT_PUBLIC_SUPABASE_ANON_KEY=synthetic-only`, and disabled Next telemetry. Supply `DOCUMIND_PLAYWRIGHT` as the temporary Playwright npm package directory, and `DOCUMIND_BROWSER_EXE` as an installed Chromium-family executable. The test starts its own Next server on port 48322 and its synthetic service on port 48321.

```powershell
# From apps/web
npm.cmd run lint
node node_modules/typescript/bin/tsc --noEmit --incremental false
npm.cmd run build
# From repository root
node apps/web/tests/phase_2_6_browser.mjs
# From apps/web. Do not apply forced upgrades.
npm.cmd install --save-exact next@16.4.6 --no-audit --no-fund
npm.cmd update cross-spawn --no-audit --no-fund
npm.cmd update brace-expansion js-yaml source-map-js zod minimatch --no-audit --no-fund
npm.cmd audit --json --ignore-scripts
```

The browser test includes password sign-in, auth redirect, upload, registration, progress on refresh, failure/retry, terminal polling, preview, chat, citation rendering, unauthorized rendering, deletion and logout. Dashboard multi-page navigation remains absent. The API pagination regression remains green separately. Storage federation, actual Supabase session invalidation, genuine hosted queue behavior, and refresh during a live database/provisioned worker pair remain outside the browser fixture.

The retained red tests distinguish application and fixture failures. Before remediation the authorization test failed at the unauthorized write guard. The page test failed because two source pages merged. During harness development the first PDF fixture had insufficient text, the Qdrant HTTP fixture needed typed nearest-query decoding, and browser refresh had to await the URL update. The final local runs completed. A separate clean-venv attempt failed during import because Windows blocked its newly resolved cryptography DLL.

## Historical Phase 2.5 test results

Environment on 2 December 2026 was Windows 11 build 26300, 12 logical CPUs, 12,161,040,384 bytes of RAM, Python 3.14.4, Node 24.14.1 and npm 11.11.0. API container configuration uses Python 3.12. Native PostgreSQL used the Embedded Postgres 19.0 test package in a temporary directory. Docker and `psql` were unavailable in this session. Git evidence and audit scope are in the [main report](PHASE_0_1_2_AUDIT.md).

## Evidence IDs

| ID | Execution | Result |
|---|---|---|
| S1 | Python compile, dependency consistency, Ruff, lockfile and frontend checks | Compile and `pip check` passed. Initial Ruff 222 findings. TypeScript and Next.js production build passed. ESLint returned 6 errors and 1 warning. |
| U1 | Backend full suite before fixes | 117 passed, 3 warnings, 3.30 s. Synthetic credentials and outbound socket guard. |
| U2 | Pagination test and full suite after fixes | 2 failed and 1 passed before the fix. All 3 passed afterward as part of **120 passed, 3 warnings, 3.24 s**. Coverage rerun passed 120 with **63%** statements (1,563 of 2,484). Ingestion worker 61%, retrieval 94%, query cache 84%, quota service 61%. No branch coverage claim. |
| D1 | Native PostgreSQL fixture with project migrations, three SQL suites and concurrent checks | Queue and admission passed initially. Existing collection SQL test failed to compile on initial inclusion. After repair all three suites passed, four concurrent enqueues and claims passed, and four concurrent last-unit quota reservations admitted exactly one winner. Stub Auth and Storage schemas only. |
| W1 | Actual `python -m app.ingestion_worker` running with real SDKs and two spawned attempt processes | In 18.598 s one valid synthetic one-page PDF indexed one point before finish, and one corrupted PDF finished with `invalid_file`, no scheduled retry, and no chunks. Loopback replies stand in for cloud services. Parent stopped after drain by the test harness. |
| B1 | Phase 0 local replay, ASGI mock workload, native queue and in-memory vector microbenchmark | Completed bounded workloads at 1/5/10/25 HTTP clients and 1/2/4 queue lanes and child processes. [Performance report](PERFORMANCE_VALIDATION_REPORT.md) |
| E1 | Full stack and browser | Unverified. This session had no disposable Supabase Auth/Storage, Docker runtime, executable browser test suite, live Qdrant daemon, or Valkey server. |
| F1 | Pricing, service terms and configuration evidence | Current public documentation checked. Existing billing or usage status inaccessible from isolated tests. [Free-tier audit](FREE_TIER_AUDIT.md) |
| A1 | Code and document review plus security/advisory review | P0 code-level metadata exposure path, 16 npm entries and 112 Python advisory entries. [Security report](SECURITY_AUDIT_REPORT.md) |

The worker trace showed `downloading → parsing → enriching → chunking → summarizing → embedding → indexing → persisting`. The progress callback reports indexing per batch as well as on stage entry. One SDK embedding request carried one input at 768 dimensions. The loopback fixture declines optional generation so processing exercises its degradation path. A successful finish is checked against IDs already recorded by the vector fixture. This smoke verifies the CLI can process work without an API request. It does not prove SQL and Qdrant recovery under actual process death.

The final check passed Ruff for the new pagination test and the two changed Python benchmark files, passed the Node harness syntax check, parsed Compose YAML, resolved the eight report files’ relative link targets, and validated the JSON result counts. The final request benchmark reran all 16 cache and concurrency cases successfully. Docker runtime validation remains open.

## Failure injection

A dash in the time or duplicate columns means the value was not measured. “Partial” means runnable SQL or Python tests covered part of the failure. A passed mock remains distinct from a native state transition.

| Initial state / failure | Expected recovery | Actual evidence | Time / duplicate count | Final document / job | Result |
|---|---|---|---|---|---|
| Registration committed, terminate API | Same stored job remains claimable | Native commit and independent worker demonstrated separately | — / — | Full-stack outcome unobserved | Partial |
| Job queued, terminate worker before parser starts | Replacement claims durable job | Native claim plus Python interrupted-child test | — / — | Full-stack outcome unobserved | Partial |
| Parsing active, kill worker | Reclaim after expiry and no stale publish | Parsing verified in CLI, hard kill at this stage not injected | — / — | Unobserved | Unverified |
| Embedding active, kill worker | Reclaim and bound new provider calls | Conditional SQL plus mocked error classification, no stage hard kill | — / — | Unobserved | Partial |
| Partial indexing, kill worker | Failed generation hidden, cleanup reclaims points | Published-generation tests exercise exclusion, no actual process hard kill | — / — | Full-stack outcome unobserved | Partial |
| Indexing done, kill worker before finish | Never expose uncommitted generation | Native fencing and Qdrant visibility fixture independently exercised | — / — | Full-stack outcome unobserved | Partial |
| Running attempt with forced expired lease | Reclaim and reject prior attempt | Native SQL reclaim and stale-finish assertions | — / — | New attempt can complete, stale attempt rejected | Pass · SQL |
| PostgreSQL unavailable during processing | Bounded heartbeat failure and safe reclaim | Worker mock coverage, no real DB cut | — / — | Unobserved | Partial |
| Qdrant unavailable during processing | Bound retries and hide partial vectors | Python classification/visibility tests, no live daemon cut | — / — | Unobserved | Partial |
| Worker restarts after interruption | Continue from persisted eligible jobs | Native lease and subprocess startup checked independently | — / — | Full-stack outcome unobserved | Partial |
| Corrupt PDF received | Permanent failure with no retry | Real worker CLI through local SDK fixture | Whole 2-job run 18.598 s / 0 points for corrupt job | Worker attempted terminal failure / `invalid_file` | Pass · wire fixture |

Pytest also checks retry delay, provider fallback and provider 503, throttling and estimated budgets, variant chunk/vector filtering, cancellation, no fallback after partial tokens, and shutdown coordination with mocks. SQL tests check exhaustion, control RPC, durable history, stale attempts and concurrent ledger semantics. Timeouts, object replacement, unsupported and missing files appear in isolated classifier/orchestrator cases. Real provider 429/503, JWT issuance/email, OAuth, password reset, two-user browser, signed URL expiration, PDF viewer, UI conversation switching, deployed grants, complete physical duplicate cleanup, and concurrent real ingest with chat remain open. Test doubles call individual components with synthetic inputs and do not exercise the real service’s availability or limits.

## Commands

From the repository root unless stated otherwise. Venv Python is `apps/api/.venv/Scripts/python.exe`. Use an isolated temporary working directory for Python tests and benchmarks so repository .env files are outside the lookup path. Supply synthetic Supabase and Groq configuration for the offline regression run, blank Gemini and Langfuse, and set `DEBUG=false`. the inbound auth/JWT fixtures create their own test values. Environment and network-guard procedure below describes the actual test harness.

```powershell
git branch --show-current
git rev-parse HEAD
git status --short
git diff --check
& apps/api/.venv/Scripts/python.exe -m compileall -q apps/api/app apps/api/tests
& apps/api/.venv/Scripts/python.exe -m pip check
# From apps/api
& .venv/Scripts/python.exe -m ruff check app tests --no-cache --statistics
# From apps/web
node node_modules/typescript/bin/tsc --noEmit --incremental false
npm.cmd run lint
npm.cmd run build
# From repository root
node --check apps/api/benchmarks/benchmark_ingestion_queue.cjs
$env:DOCUMIND_PG_TEST_DIR = Join-Path ([System.IO.Path]::GetTempPath()) 'documind-phase1-db'
node apps/api/benchmarks/benchmark_ingestion_queue.cjs
& apps/api/.venv/Scripts/python.exe apps/api/benchmarks/audit_worker_smoke.py
```

Next.js build used placeholder public Supabase and API URLs, a dummy public key, and disabled telemetry. The SQL prefix used `embedded-postgres@19.0.0-beta.20` and its `pg` client. The harness applies sorted migrations to native loopback PostgreSQL and creates synthetic Auth and Storage stand-ins. It closes server and client resources after the test.

The offline Python wrapper disables pytest plugin autoload, allowlists Windows' internal `socketpair`, blocks outbound connections and DNS, then runs the following pytest argument list. Paths were resolved against the repo root before entering the temporary working directory. The targeted red run replaces the tests directory with `apps/api/tests/api/test_document_pagination.py`.

```text
pytest -p pytest_asyncio.plugin -p no:cacheprovider -q --tb=short --disable-warnings --rootdir <repo>/apps/api <repo>/apps/api/tests
```

The coverage rerun used `coverage.Coverage(source=["app"], data_file=None)` with `start()`, the same `pytest.main` invocation, `stop()` and `report(show_missing=False)`. The coverage and advisory checker packages were installed only under a temporary prefix.

```powershell
$target = Join-Path ([System.IO.Path]::GetTempPath()) 'documind-audit-python-tools'
uv pip install --target $target --no-cache --default-index https://pypi.org/simple coverage pip-audit
$env:PYTHONPATH = $target
$env:PIP_INDEX_URL = 'https://pypi.org/simple'
$env:PIP_AUDIT_CACHE_DIR = Join-Path ([System.IO.Path]::GetTempPath()) 'documind-audit-pip-cache'
$repoPackages = (Resolve-Path apps/api/.venv/Lib/site-packages).Path
& apps/api/.venv/Scripts/python.exe -m pip_audit --path $repoPackages --format json --cache-dir $env:PIP_AUDIT_CACHE_DIR --timeout 8
# From apps/web
$npmCachePath = Join-Path ([System.IO.Path]::GetTempPath()) 'documind-audit-npm'
npm.cmd audit --json --ignore-scripts --registry https://registry.npmjs.org --cache $npmCachePath --fetch-retries=0 --fetch-timeout=12000
# From repository root. Print filenames only
git grep -Il -E --untracked -e '-----BEGIN ([A-Z]+ )?PRIVATE KEY-----|AIza[0-9A-Za-z_-]{35}|gsk_[0-9A-Za-z]{48,}|sb_secret_[0-9A-Za-z_-]{20,}' -- '*.py' '*.js' '*.ts' '*.md' '*.yml' '*.toml' '*.sql'
```

The registry commands were run as scans and parsed into redacted package names and advisory summaries. Dependency manifests and lockfiles were untouched. Initial registry access under the default sandbox failed. The public registry scans subsequently ran with network approval to public package services.

Benchmark commands resolve each script and API venv before entering temp. `PYTHONPATH` is the API root, `QUOTA_ENABLED=false` applies only to the synthetic workload, provider keys are blank, and `CHAT_STREAM_SLOTS`, `REQUEST_IO_SLOTS`, and `EMBEDDING_SLOTS` are 32. Run the request script once each with `QUERY_CACHE_ENTRIES=0` and `128`. The parse-only Phase 0 replay used the timed five-pass procedure and liveness workload documented in [PERFORMANCE.md](PERFORMANCE.md).

```powershell
& $apiPython $resolvedPathToBenchmarkRequestPathPy
& $apiPython $resolvedPathToBenchmarkIngestionPipelinePy
```

Saved metrics and literal failure summaries are in the [JSON artifact](../apps/api/benchmarks/results/phase_2_5_audit.json). Python static type checks, an image dependency scan, hosted end-to-end and coverage of browser branches were not run. This workspace had no configured Python type checker, Docker daemon or isolated hosted browser test profile.
