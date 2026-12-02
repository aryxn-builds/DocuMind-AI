# Phase 3 readiness

## Pre-push follow-up

The stable candidate passed local regressions and excludes the legacy PDF. **Pre-push, merge and public deployment remain NO-GO** while feature-branch deployment isolation is unverified. Full-service integration remains pending. [Pre-push verification](PRE_PUSH_VERIFICATION_REPORT.md)

## Isolated Linux follow-up

**Gate A · NO-GO.** A dedicated manual workflow defines the real-service replay and migration check. No isolated GitHub run has executed. Supabase, Qdrant Server, candidate scan and integrated browser evidence remain open.

**Gate B · NO-GO.** Production security rollout, database migration, artifact identity and scan, hosted quotas and usage reconciliation, account billing and authenticated production smoke remain outstanding. No deployment change was made. [Dispatch instructions and evidence](PHASE_2_7_INTEGRATION_REPORT.md#isolated-github-actions-workflow-follow-up)

## Phase 2.7 decision · 2 December 2026

| Gate | Decision | Evidence required to reopen |
|---|---|---|
| A · Phase 3 development | **NO-GO** | Local authorization, same-owner migration, page filtering, embedding shape and cache regressions pass. Complete the actual isolated Qdrant Server and Supabase replay, including durable queue, recovery, filtering, vector consistency, service outages and two-tenant Auth/Storage. |
| B · Public production deployment | **NO-GO** | Identify the running backend artifact and migration state. Deploy and verify the ownership fix under separate approval. Scan and match the release image, confirm hosted quota enforcement and reconciliation, verify billing and pass approved production smoke tests. |

Vercel reports the earlier frontend SHA in production. Restrict the affected conversation endpoints if the backend revision is unconfirmed or still has the prior implementation. The migration passes historical compatibility on native PostgreSQL. Production legacy counts remain unknown. Phase 3 implementation has not started. [Integration evidence and rollout plan](PHASE_2_7_INTEGRATION_REPORT.md)

## Phase 2.6 decision

**NO-GO on 2 December 2026.** The local P0 remediation passed. The production release is still the previous Git commit. The release requires the following evidence and separately approved rollout actions.

| Gate | Current disposition |
|---|---|
| Conversation ownership | Fixed in source and locally verified against two synthetic tenants and a native constraint. Approve the rollout and inspect legacy links before validating the constraint. |
| Recovery and idempotency | Actual worker process kills, durable queue and stale finish rejection verified with native PostgreSQL and Qdrant Local. Repeat the cases with an authorized local Qdrant daemon and actual isolated Supabase services. |
| Browser | Six Playwright groups passed against synthetic fixture endpoints. Run the same flows against real isolated Auth, Storage and the application API. The fixture cannot verify provider-side sessions or policies. |
| Page-aware RAG | Page boundary bug fixed for new chunks. Assess existing documents for an approved reindex where provenance was affected. |
| Dependency safety | Frontend lockfile has no critical/high npm findings. Run fresh scans against the exact production image, confirm signed build inputs, and resolve reachable release blockers before rollout. |
| Deployed quota and billing | Verify the release config and actual account caps. Confirm usage reconciliation against provider reporting and run approved bounded account smoke tests. Follow the [account checklist](FREE_TIER_AUDIT.md#operator-verification-checklist). |
| Local evidence and cost | No new subscriptions or provisioned hosted services. No production traffic, deployments or migrations were issued. |

Reported verification counts are Phase 0 **9/12 (75.0%)**, Phase 1 **17/27 (63.0%)**, and Phase 2 **14/31 (45.2%)**. The local verification does not authorize or start Phase 3. [Traceability](REQUIREMENTS_TRACEABILITY_MATRIX.md) · [Remediation report](PHASE_2_6_REMEDIATION_REPORT.md)

## Historical Phase 2.5 decision

**NO-GO as of 2 December 2026.** Phase 2.5 performed an audit and bounded remediation. Phase 3 implementation remains gated.

| Gate | Status | Evidence or condition |
|---|---|---|
| No open P0 | **Failed** | Privileged conversation metadata path lacks same-tenant document binding. A reviewed authorization change and two-tenant negative tests are required. |
| No relevant P1 | **Failed** | Full-stack recovery, configured quota enforcement, browser regressions and dependency risk remain unresolved. |
| Durable enqueue, lease and fencing | Verified locally | Native PostgreSQL transaction, claim, expiry and stale attempt checks passed. |
| Real worker recovery and physical cleanup | Open | Independent worker smoke passed. Run process-stage failure injection over the same database, worker and vector store. |
| Idempotency | Partial | Native publication and visibility pass. Measure physical stale and duplicate points after a real retry and cleanup. |
| Cache authorization and revocation | Verified for implemented embedding-only cache | Tenant/model isolation, expiry and fresh document scope checks passed. Real Valkey transport is optional and still unverified. |
| Rate limiting and quotas | Partial | Ledger tests passed when enabled. Review environment enforcement, verified per-model budgets and actual usage reconciliation. |
| Page-aware RAG and vector shape | Verified in local fixtures | Page-oriented tests and a loopback 768-dimensional SDK call passed. Run quality checks on an isolated real vector/index setup. |
| Full regression readiness | Failed | Build, type check, native SQL and 120 API tests passed. Lint remains red and browser E2E unavailable. Dependency scanners reported critical frontend findings and backend advisories. |
| Free-tier eligibility | Partial | Zero new subscriptions or configured infrastructure in the audit. Existing accounts, usage and plan eligibility require operator verification. |
| Performance | Partial | Synthetic cache effect is repeatable for search. No quality, real mixed-load or hosted saturation claim. |

## Conditions for reassessment

1. Approve and review the Q25-01 ownership remediation. Verify both API and database boundaries with two isolated users and close related relationship gaps that tests confirm.
2. Recreate the isolated integration profile and run the failure matrix. Capture final states, recovery times, visible and physical duplicates, and stale-write rejection.
3. Confirm free account eligibility and configure conservative quotas before any hosted expense-bearing request. Verify a missing or exhausted budget blocks remote calls in the deploy profile.
4. Triage runtime dependency advisories from the exact deployment image and lockfile. Review upgrades separately, then rerun auth, parser, browser and worker regressions.
5. Run authenticated browser and retrieval-quality regressions and decide which performance debts are accepted with evidence.

Stage-oriented rollback details are in the [issue register](BUG_AND_TECHNICAL_DEBT_REPORT.md). Counts are informational and the gate depends on the [requirements and concrete failures](REQUIREMENTS_TRACEABILITY_MATRIX.md).
