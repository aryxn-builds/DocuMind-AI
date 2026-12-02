# DocuMind AI repository instructions

Follow [development rules](docs/AGENTS.md) across `apps/web`, `apps/api`, `supabase`, and infrastructure. Follow the nested [Next.js instructions](apps/web/AGENTS.md) for frontend changes. The repository paths here and the current code take precedence over directory sketches in older design documents.

DocuMind 2.0 proceeds one approved phase at a time. Read the [audit](docs/PRODUCTION_AUDIT.md), [roadmap](docs/UPGRADE_ROADMAP.md), and [provider limits](docs/FREE_TIER_LIMITS.md). Before introducing a component, explain its flow, alternatives, changes, trade-offs, failure behavior, and recovery. Afterward, record tests, measured comparisons, limitations, rollback, and interview questions in the phase documents and [learning log](docs/LEARNING_LOG.md).

Use existing hardware, open-source local tools, and verified free services. Keep billing disabled. Use synthetic fixtures and isolated local services for load, failure, and tenant-isolation tests. Keep credentials, document contents, and signed URLs out of logs and artifacts. Production deployments and destructive database operations require user approval. Phase 1 begins after the user reviews Phase 0.

## Completion reports

After each task, explain what changed, why it changed, and how it works. Close with the outcome, the verification results, and any remaining limitations or blockers. For short tasks, keep the report brief.
