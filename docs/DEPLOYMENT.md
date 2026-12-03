# Deployment profiles

## Phase 2 configuration and rollback

- Keep `QUERY_CACHE_ENTRIES=128` and `QUERY_CACHE_TTL_SECONDS=180` for the process-local cache, or set entries to 0 to bypass it. For isolated development only, set `DOCUMIND_INSTALL_VALKEY_CLIENT=true`, start Compose with `--profile ingestion --profile performance-cache`, and set `QUERY_CACHE_VALKEY_URL=redis://valkey:6379/0` in the development API environment. The service has no published port and limits cached values to its 32 MB eviction budget. Omit the URL to return to local memory.
- Size `BACKEND_POOL_SIZE`, `REQUEST_IO_SLOTS`, `CHAT_STREAM_SLOTS`, `EMBEDDING_SLOTS`, and `PROVIDER_SLOTS` across all process replicas. Defaults are 12, 12, 12, 4 and 4 respectively. Requests rejected before a stream open receive a retry hint. Additive database changes can stay installed during an application rollback.
- Apply the quota migration to the approved environment before enabling `QUOTA_ENABLED=true`. Use the opt-in setting to keep an existing deployment compatible during cutover. Independently verify no-billing status and account limits. `PROVIDER_FREE_BUDGETS` uses keys in the form `provider/model` and requires positive `requests_per_minute`, `requests_per_day`, `tokens_per_minute`, and `tokens_per_day` per allowed model. Incomplete policy blocks that model. Configure HTTP operation pairs with `REQUEST_LIMITS`, stream caps with `USER_ACTIVE_STREAMS` and `GLOBAL_ACTIVE_STREAMS`, and declared storage through `STORED_DOCUMENTS_PER_USER`, `DAILY_UPLOAD_BYTES_PER_USER` and `DECLARED_STORAGE_GLOBAL_BYTES`.
- For rollback, keep the previous application's supported deployment mode and the Phase 1 schema. Disable the optional cache and stop external inference if the admission policy cannot be enforced during rollback. Review lease expiry and provider budget windows before restoring traffic. The storage estimate includes pending registrations and may require operational cleanup of abandoned uploads.

Add a `provider/*` budget if multiple model IDs share an account-wide cap. It is reserved atomically alongside the model-specific limits. Remove model entries from the policy when their free entitlement cannot be confirmed. Hosted Valkey and Upstash remain outside this rollout.

The [Compose stack](../docker-compose.yml) runs local Qdrant by default and can also run the API and worker through its `ingestion` profile. Both processes use the same [backend image](../apps/api/Dockerfile). The cloud configuration below describes an eligible demo and requires an approved rollout.

| Profile | Services | Supported work |
| --- | --- | --- |
| Local development | Next.js, FastAPI, local Supabase (DB/Auth/Storage), Qdrant, one worker and approved local model adapters when available | All engineering against synthetic fixtures, and user-supplied data within local privacy and hardware limits |
| Local benchmark | Local development services in pinned container versions, optionally Valkey, Nginx, Prometheus and Grafana, plus a deterministic model stub | Matched one- and two-replica tests, fault recovery, resource tuning, and quality tests on frozen fixtures |
| Cloud portfolio demo | Vercel Hobby for eligible Next.js usage, one Render Free FastAPI web service, Supabase Free, and optional Qdrant and hosted inference with approved free entitlements | A small synthetic corpus, page-aware evidence and SSE under an explicit budget. A prepared fixture path or clear feature-unavailable state covers cold starts, quota exhaustion, and paused dependencies. |

## Release flow for review

1. Pin runtime, dependencies, model snapshots and container images, verify the effective Docker build context and run secret-free CI. Use an open-source Linux container engine with Compose support, for example Docker Engine in a suitable existing Linux or WSL environment. Docker Desktop is optional and its license depends on usage. [Docker licensing](https://docs.docker.com/subscription-billing/desktop-license/)
2. Keep browser variables limited to API origin and Supabase public credentials. Set service credentials only in the intended backend deployment or the local worker's secret configuration. Separate fixture and private projects, buckets and collections. Review migrations and test them on disposable infrastructure before any hosted migration.
3. For an approved cloud demo, keep billing disabled, verify plan caps, preload or rebuild synthetic data in an intentionally run local job, and exercise login, stored citations, stream termination and reduced demo behavior from an external client. Record the tested commit and image. [Free-tier limits](FREE_TIER_LIMITS.md)
4. Use the previous verified app artifact and configure only compatible rollback flags. Preserve files, database rows and collection generations through the recovery window. Follow the [runbook](RUNBOOK.md).

For portfolio sign-in, validate the path using approved synthetic accounts. Hosted Supabase's built-in email is limited to organization team addresses and two sends per hour, so test general signup confirmation and password reset through the local mail capture. Review PyMuPDF's open-source AGPL terms for the intended distribution and hosting setup before publishing a backend artifact. An incompatible use case requires an open-source parser alternative within this budget. [Supabase Auth testing](https://supabase.com/docs/guides/auth/testing-auth-flows) · [PyMuPDF licensing](https://pymupdf.readthedocs.io/en/latest/about.html#license-and-copyright)

The free setup has one API instance, cold starts, limited CPU/RAM, and dependency inactivity behavior. The demo uses external persisted data with bounded access. A local worker can be offline, leaving durable work queued. A static export would require changing the current server-authenticated App Router flows, so the existing Next.js runtime remains the frontend candidate.

## Local ingestion profile

1. Use a disposable local Supabase stack or an explicitly selected development project. For a fresh local setup, use the pinned Supabase CLI's `init` and `start` commands, and check that every migration has been applied. Do not run a reset against shared data. The worker does not apply migrations.
2. Create an ignored `.env.ingestion.local` at repository root with the development Supabase URL, anon key, service-role key, and approved AI settings. Compose injects that file and routes Qdrant to the local container. Local Supabase containers can be reached at `http://host.docker.internal:54321` from Compose where available. For split networking, set `SUPABASE_JWT_ISSUER` to the local Auth token's exact canonical issuer, commonly `http://127.0.0.1:54321/auth/v1`. Use the browser-reachable URL and public credentials in the Next.js configuration.
3. Run `docker compose --profile ingestion up --build`. Run `docker compose --profile ingestion up --scale worker=2` or `--scale worker=4` only for isolated synthetic tests. The worker also runs directly from `apps/api` with `python -m app.ingestion_worker` against a migrated development stack.
4. Verify a synthetic upload in the dashboard. Start with the queue idle, stop the worker during an attempt, then start it again and observe claim, retry and completion. Verify that ready chat and citations still respond. Automated tests use stubs. A real run still sends text to Gemini for embedding even when the worker runs locally. Use synthetic content with verified free model access and quota for that run. [Provider limits](FREE_TIER_LIMITS.md)

| Setting | Default and scope |
| --- | --- |
| `CONCURRENT_PROCESSING_LIMIT` | 1 active child per worker instance. Four maximum per instance. |
| `INGESTION_USER_CONCURRENCY` | 1 live processing lease per user across workers. Queued uploads are still accepted. |
| `INGESTION_MAX_RETRIES` | 3 retries in addition to the initial attempt. |
| `INGESTION_RETRY_INITIAL_SECONDS`, `INGESTION_RETRY_MAX_SECONDS` | 10 s initial backoff ceiling, 300 s normal cap. Usable provider retry hints can extend a delay. |
| `INGESTION_POLL_SECONDS`, `INGESTION_IDLE_POLL_SECONDS` | 2 s base interval, doubling toward 30 s on an idle queue or database outage. |
| `INGESTION_LEASE_SECONDS`, `PROCESSING_TIMEOUT_SECONDS`, `INGESTION_SHUTDOWN_SECONDS` | 60 s lease, 300 s child deadline, 20 s shutdown grace. |
| `DOCUMIND_WORKER_MEMORY_LIMIT` | Local Compose memory limit of 1 GiB per worker container, including its children. Bare Python workers use the host's process limits. |
| `MAX_FILE_SIZE_MB`, `MAX_PAGES`, `EMBEDDING_BATCH_SIZE` | 25 MiB, 500 pages, 100 existing Gemini inputs per batch. Coordinate file-size changes with the Storage bucket limit. |

## Free cloud worker

Render Free web services can sleep after 15 idle minutes, have 512 MB of RAM, and lack a free dedicated background-worker service. Run the independent worker on existing hardware against a separate migrated synthetic environment. Keep one worker with one active child for the local demo. The Qdrant workflow is manually dispatched for diagnosis. [Provider limits](FREE_TIER_LIMITS.md) · [Render Free](https://render.com/docs/free)

| `INGESTION_EXECUTION_MODE` | API and worker behavior |
| --- | --- |
| `dedicated_worker` (default) | The API accepts authenticated upload, registration and retry under the existing quota policy. Start a separate worker against the same migrated environment. The dashboard describes queued work as waiting for a worker. Leases, fencing and retry budgets cover interruption. |
| `disabled` | Use for the hosted API when no qualified consumer is available. Upload signing, registration and retry return a generic 503 before using quota, Storage or the queue. Document list responses advertise intake availability to the dashboard. The worker entry point exits before claiming work. Owner-scoped reads and existing cancel/delete behavior remain available. |

On-demand processing stays out of the hosted profile. A local run sampled 324.4 MiB for one worker process tree under one synthetic workload. The free API shares its full 512 MB limit with anything run beside it. Lease recovery also requires a live consumer after an interruption. Existing queued rows survive an intake pause. To resume, verify queue compatibility and start the dedicated worker under the approved profile before reopening intake.

### Hosted demo upload hold

Preload a small synthetic corpus using the isolated local worker before the hosted demo opens. Run the hosted API with intake disabled and no worker process. Supabase's existing document-bucket policies also permit direct user-owned writes. A full upload hold needs the following restrictive policies in the exact approved demo project, after recording current policies and rehearsing their effect against an isolated copy. The transaction needs Checkpoint C approval in a hosted environment.

```sql
begin;
create policy documind_demo_hold_document_uploads
  on storage.objects as restrictive for insert to anon, authenticated
  with check (bucket_id <> 'documents');
create policy documind_demo_hold_document_updates
  on storage.objects as restrictive for update to anon, authenticated
  using (bucket_id <> 'documents')
  with check (bucket_id <> 'documents');
commit;
```

Allow previously issued service-role upload grants to expire before opening the demo. Supabase documents a two-hour signed-upload lifetime. Check direct upload and overwrite denial with a synthetic authenticated user, owner-scoped read and citation navigation, other bucket behavior where applicable, and zero new queue entries. Hosting controls and that verification are required for the demo gate. For an approved rollback to dedicated ingestion, drop only these two named policies after the operator verifies worker health and deployment compatibility. [Supabase Storage access control](https://supabase.com/docs/guides/storage/security/access-control) · [Signed upload lifetime](https://supabase.com/docs/reference/javascript/storage-from-createsigneduploadurl)

## Cutover, rollback and recovery

1. Back up the approved deployment's database and Qdrant data using its available export/snapshot process. Confirm effective service-role grants in a disposable copy. Quiesce new uploads and stop old API callback writers before applying the additive migration. Its legacy backfill keeps ready rows/citations and moves interrupted owned jobs back to the queue.
2. Start the new API and one worker against the same migrated project. Verify registration, publication, cancellation, cross-tenant isolation and retrieval with synthetic data. Resume intake only after these checks.
3. If there is a faulty worker or dependency, pause new claims by stopping workers and keep the compatible API and schema while investigating. Allow leases to expire or drain the workers. Bounce the worker once the issue is fixed. Queue rows retain their state and attempt budget.
4. Roll forward with a corrected worker or redeploy the last compatible queue-aware release. Returning to the pre-queue implementation requires a reviewed schema and data restore or forward-compatibility migration because that API writes stage names into `status` and fails queued rows on startup. Preserve post-cutover uploads and citations in the plan. Production migrations, destructive recovery steps and deployments require approval.
