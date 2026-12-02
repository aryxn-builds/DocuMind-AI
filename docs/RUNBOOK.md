# DocuMind AI runbook

## Ingestion operations

The current `/health` responds with process status. `/ready` returns a static response. Inspect actual dependency health independently before interpreting it as ready. The queue-aware API leaves jobs intact on restart. Worker leases recover an interrupted job. Preserve logs and job IDs without collecting document content or credentials. [Health routes](../apps/api/app/main.py) · [Worker recovery](INGESTION_ARCHITECTURE.md#failure-and-recovery)

| Signal | First action | Recovery after the corresponding phase ships |
| --- | --- | --- |
| Queue age rising or worker unavailable | Compare queue age, phase distribution, worker heartbeat, capacity and quota availability. Pause new intake if the backlog is unbounded. | Restore a worker with a compatible schema and validated profile. Expired leases become eligible for a new owner. Reconcile published revisions and inspect sanitized terminal failures before authorized replay. |
| Quota exhaustion or provider outage | Consult the configured window, cooldown and actual account entitlements. Use the demo's prepared fixture path or surface feature unavailable. | Wait for the verified reset, keep budgets enforced, then re-enable only approved model paths. Use the local profile for private content. |
| Index and SQL disagree | Restrict affected content to the last known ready generation or mark it unavailable. Collect counts and generation IDs. | Reconcile idempotently. Rebuild synthetic datasets from versioned fixtures. Restore retained private artifacts only through a reviewed local procedure. |
| Suspected data exposure | Restrict affected operations and access, preserve redacted incident evidence, and identify the trust boundary. | Review affected scopes, rotate confirmed exposed credentials through the provider console, and verify isolation and artifact packaging before reopening. |
| Hosted dependency paused | Check provider status and reactivation controls. Use local or fixture demo behavior. | Reactivate only through the normal console workflow when needed. Rebuild the demo index when the provider has deleted it. |
| Release regression | Identify last verified commit/images, schema compatibility, and affected in-flight work. | Pause claims and new intake if needed, switch app/routing and generation flags to the last compatible release, then verify tenant isolation, SSE and queue recovery before resuming. |

Document transition times, affected operations, recovery action and verified outcome. Keep deployment and destructive database approvals explicit. [Deployment](DEPLOYMENT.md) · [Roadmap](UPGRADE_ROADMAP.md)
