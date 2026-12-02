# Security audit report

## Phase 2.7 · Dependency and release triage

The fresh registry audit returned 0 critical, 0 high and 9 moderate entries. No application request path to the affected code was identified. The build and lint passed. No lockfile change was made.

| Advisory paths | Exposure and disposition |
|---|---|
| `@tailwindcss/typography` → `postcss-selector-parser` | Two affected nodes, one CSS selector parsing CPU exhaustion advisory. The plugin compiles repository-owned styles. Evaluate a supported parser patch or upstream release and compare generated CSS. The registry's direct fix would downgrade typography to 0.5.4. [GHSA-rj75-hqrm-r3gf](https://github.com/advisories/GHSA-rj75-hqrm-r3gf) |
| `typescript-eslint` → plugin, parser, type utilities, utilities, TypeScript ESTree and `minimatch` | Seven affected nodes and two glob advisories. The path is lint/tooling. Evaluate compatible dependency refreshes, then run lint, types and build. [GHSA-g3hv-75wg-m249](https://github.com/advisories/GHSA-g3hv-75wg-m249) · [GHSA-c859-jr93-m5j4](https://github.com/advisories/GHSA-c859-jr93-m5j4) |

The local same-owner constraint passed with historical data on native PostgreSQL. The live backend artifact remains unidentified. Keep production remediation open and restrict affected routes until the patched backend is verified. The exact image scan remains a release blocker. Review the mutable base, unlocked Python tree and omitted `USER` against the real image and runtime. [Production remediation](PHASE_2_7_INTEGRATION_REPORT.md#production-remediation-plan)

## Phase 2.6 · Remediation

Q25-01 was fixed in the workspace. FastAPI now resolves document ownership before a conversation write, and the list and detail queries independently scope embedded metadata. Bound messages cannot override the stored document. Citation reads require a visible document and owned chunk. A prepared migration adds an owner-bound foreign key for new writes, including those under the service role.

The original regression failed at an instrumented write stub without persisting data. Corrected HTTP tests passed. Native PostgreSQL accepted same-owner and unbound rows, rejected mismatches under both roles and preserved the conversation when its document was deleted. Production rollout and historical reconciliation remain pending. Browser evidence covers denial rendering against synthetic HTTP services. [Full remediation evidence](PHASE_2_6_REMEDIATION_REPORT.md)

The final npm scan reported zero critical, zero high and nine moderate findings. Python JWT and trust-bundle updates passed local checks. The complete deployed image advisory scan remains open. The Phase 2.5 findings below are historical.

| Python dependency and workstation version | Release reachability | Candidate and disposition |
|---|---|---|
| PyJWT 2.13.0 | Direct, untrusted bearer tokens reach the JWT decoder. | Updated to 2.15.1. Both asymmetric JWT paths passed. |
| certifi 2026.7.22 | Runtime TLS trust bundle used by outbound HTTP clients. | Raised the published minimum and installed 2026.11.20. |
| Pillow 12.3.0 | Direct, accepts uploaded image bytes. | Staged 13.0.0 and verified images and the suite. Optional Docling packages in the old development venv still conflict. |
| multidict 6.7.1, pyasn1 0.6.4, urllib3 2.7.0 | Transitive packages in the runtime dependency graph. Advisory-specific request reachability is open. | Public fixes include 6.9.1, 0.6.5 and 2.8.0 respectively. The fresh lean resolve selected patched versions. Scan the built image and verify HTTP and provider SDK compatibility. |
| opentelemetry-api 1.44.0 | Runtime dependency through observability. Reachability depends on the tracing configuration and advisory. | Fixes include 1.45.1 and 1.45.2. Verify API/SDK pairing in the image. |
| docling 2.120.1 and docling-slim 2.120.1 | Installed developer tooling, outside the lean application and its adapter factory. | Review versions from 2.132.0 together with their core, image and model packages in an isolated optional environment. |
| accelerate 1.14.0, filelock 3.32.3, mail-parser 4.6.2, soupsieve 2.9.2 | Installed workstation packages, absent from the lean resolve. | Isolate optional tools. Review the listed advisories, direct callers and patched versions before use. |
| pip 26.0.1 and setuptools 84.0.0 | Packaging toolchain. No public request path established. | Verify current packaging inputs separately. Fix candidates include pip 26.2 and setuptools 84.1.0. |

The full public advisory evidence includes IDs, affected observed versions and fixes. Severity is recorded where supplied by the registry. Advisory-specific Python reachability and CVSS are unverified where they were not available in the consulted PyPI records. [Machine-readable advisory evidence](../apps/api/benchmarks/results/phase_2_6_remediation.json)

## P0 · Conversation document ownership gap

The service-role conversation creation path stores a client-supplied document reference without a corresponding owned-document lookup. The document foreign key checks existence. The conversation policy checks the conversation owner. The privileged sidebar list joins `documents(original_filename)` and the response maps that field to `document_filename`. This is a confirmed code-level authorization gap with a filename exposure path. The audit did not attempt cross-user access against any hosted account and did not observe a production disclosure. Changing this boundary requires approval. [Route](../apps/api/app/api/v1/endpoints/chat.py#L52) · [Conversation repository](../apps/api/app/repositories/conversation_repository.py#L22) · [Initial schema and RLS](../supabase/migrations/20260815000000_initial_schema.sql) · [Q25-01](BUG_AND_TECHNICAL_DEBT_REPORT.md#q25-01)

A same-tenant constraint and an authorization check serve different purposes. The constraint rejects inconsistent rows even when a caller bypasses RLS. An endpoint check gives callers predictable errors and keeps privileged reads scoped. A negative test should assert that both a foreign document relationship and its filename are rejected or absent, alongside the owner success case. Review message and citation references through the same parent ownership rule before release.

## Evidence by surface

| Surface | Evidence | Boundary |
|---|---|---|
| JWT | Missing, invalid, expired and signature-related fixtures in the auth and API tests. | No isolated hosted Auth/JWKS/user email cycle. Expiration is checked when present. Requiring the claim explicitly and validating subject shape warrant auth review. |
| Documents and signed URLs | API tests for unauthorized calls, wrong path and metadata. Worker SDK downloaded only a synthetic owned object. | Signed uploads, read URL expiry, Storage policies and cross-tenant file UI not verified against real Storage. |
| Queue and retry/cancel | PostgreSQL grant tests and stale-attempt rejection, API owner controls in fixtures. | Full deployed role grants and deleted-document cleanup across stores unverified. |
| RLS | Two synthetic users on native PostgreSQL. Corrected collection test allows own document and requires a policy rejection for a foreign document. | Fixture `auth.uid()` reads the local role’s claims. Dependency integrations and live Supabase grants were outside this check. |
| Cached references and vectors | Model and tenant key tests, and fresh ready-generation scope tests including revocation. | No remote cache, real hosted vector index, or browser revocation run. |
| Messages and citations | Ownership and citation binding fixtures in RAG and API suites. | Schema parent relationships and privileged joins require follow-up. Broad cross-tenant isolation is not verified. |
| Input and privacy | Invalid bodies, unsafe paths, oversize schemas and corrupt PDF checked in their respective tests. Worker logs are filtered to allowlisted record sources. | No hostile file corpus, dynamic dependency exposure test, or validated full-tree secrets scan. |

The prefix scan searched tracked and nonignored untracked source text, printed paths only, and found no regex matches. It did not inspect Git history, binaries, ignored environment files or remote settings. Two pre-existing tracked fixture artifacts have names containing “secret”. Their provenance was outside this check and their contents were not extracted. [Test commands](TEST_REPORT.md)

The public dependency scans returned 16 npm entries (2 critical, 5 high, 9 moderate) and 112 Python advisory entries across 15 installed packages. Counts can include alternate IDs or duplicate entries and say nothing by themselves about reachability. Prioritize the runtime Next.js package, JWT handling and enabled parsing/image paths. Evaluate the `cross-spawn` finding in its build and dev graph. The Python scan used the Windows venv. The exact production image must be assessed separately. [Machine-readable advisory results](../apps/api/benchmarks/results/phase_2_5_audit.json) · [Next.js maintainer advisories](https://github.com/vercel/next.js/security/advisories) · [cross-spawn maintainer advisories](https://github.com/moxystudio/node-cross-spawn/security/advisories)

Revocation in retrieval and RLS on application tables do not compensate for a privileged join. Likewise the application ledger only protects the hosted profile if enabled and supplied with account-verified budgets. [Quota findings](FREE_TIER_AUDIT.md)
