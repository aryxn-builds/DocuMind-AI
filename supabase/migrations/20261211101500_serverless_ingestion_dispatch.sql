begin;

alter table public.ingestion_serverless_policy
    add column endpoint_secret uuid,
    add column signing_secret uuid,
    add column last_dispatch_at timestamptz not null default '-infinity';

create table public.ingestion_serverless_dispatch_log (
    request_id bigint primary key,
    dispatched_at timestamptz not null
);
create index ingestion_serverless_dispatch_time on public.ingestion_serverless_dispatch_log (dispatched_at);
alter table public.ingestion_serverless_dispatch_log enable row level security;
revoke all on public.ingestion_serverless_dispatch_log from public, anon, authenticated;

-- Enable pg_net and Supabase Cron explicitly in the environment before configuring
-- Vault references. The default disabled mode requires neither extension.
create function public.ingestion_serverless_dispatch() returns bigint
language plpgsql volatile security definer set search_path = '' as $$
declare
    policy public.ingestion_serverless_policy%rowtype;
    endpoint text;
    signing_key text;
    request_id bigint;
    timestamp_text text;
    signed_message text;
    at_time timestamptz := clock_timestamp();
begin
    select * into policy from public.ingestion_serverless_policy
    where singleton and enabled and endpoint_secret is not null and signing_secret is not null
      and last_dispatch_at <= at_time - interval '1 minute'
    for update skip locked;
    if not found then return null; end if;
    if exists (select 1 from public.ingestion_serverless_attempts where slot_until > at_time) then return null; end if;
    if (select count(*) from public.ingestion_serverless_dispatch_log where dispatched_at > at_time - interval '30 days') >= 240
       or (select count(*) from public.ingestion_serverless_dispatch_log where dispatched_at > at_time - interval '1 hour') >= 12
    then return null; end if;

    -- A quiet system only needs a periodic readiness check. Jobs and deferred
    -- deletion can wake it earlier. The job ledger survives lost pg_net requests.
    if policy.ready_until > at_time + interval '30 minutes'
       and not exists (select 1 from public.ingestion_vector_cleanup c where c.available_at <= at_time and c.attempts < 6)
       and ((select count(*) from public.ingestion_serverless_attempts a
             where a.claimed_at > at_time - interval '30 days') >= policy.rolling_attempt_limit
            or not exists (
                select 1 from public.processing_jobs job
                join public.bge_admitted_users member on member.user_id = job.user_id
                where job.job_type = 'ingestion' and job.status in ('queued', 'retrying', 'processing')
                  and job.available_at <= at_time and public.ingestion_bge_verified_user(member.user_id)
                  and (select count(*) from public.ingestion_serverless_attempts a
                       where a.user_id = member.user_id and a.claimed_at > at_time - interval '1 day') < policy.daily_user_limit
            )) then return null; end if;

    select decrypted_secret into endpoint from vault.decrypted_secrets where id = policy.endpoint_secret;
    select decrypted_secret into signing_key from vault.decrypted_secrets where id = policy.signing_secret;
    if endpoint is null or endpoint !~ '^https://[A-Za-z0-9.-]+/api/ingest$'
        or signing_key is null or length(signing_key) < 32 then return null; end if;
    timestamp_text := floor(extract(epoch from at_time))::bigint::text;
    signed_message := timestamp_text || ':documind-ingestion';
    select net.http_post(
        url := endpoint, timeout_milliseconds := 155000,
        headers := jsonb_build_object('X-DocuMind-Timestamp', timestamp_text, 'X-DocuMind-Signature',
            encode(extensions.hmac(convert_to(signed_message, 'UTF8'), convert_to(signing_key, 'UTF8'), 'sha256'), 'hex'))
    ) into request_id;
    insert into public.ingestion_serverless_dispatch_log values (request_id, at_time);
    update public.ingestion_serverless_policy set last_dispatch_at = at_time where singleton;
    return request_id;
end;
$$;

create function public.ingestion_serverless_enqueue_wake() returns trigger
language plpgsql volatile security definer set search_path = '' as $$
begin
    perform public.ingestion_serverless_dispatch();
    return null;
exception when others then
    -- Registering durable work still succeeds during dispatcher outages.
    raise warning 'ingestion.serverless_dispatch_unavailable %', SQLSTATE;
    return null;
end;
$$;

create trigger ingestion_serverless_enqueue_wake
after insert or update of status on public.processing_jobs
for each row when (new.job_type = 'ingestion' and new.status = 'queued')
execute function public.ingestion_serverless_enqueue_wake();

revoke execute on function public.ingestion_serverless_dispatch(), public.ingestion_serverless_enqueue_wake()
    from public, anon, authenticated;
grant execute on function public.ingestion_serverless_dispatch() to service_role;

commit;
