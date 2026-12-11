begin;

create table public.ingestion_serverless_policy (
    singleton boolean primary key default true check (singleton),
    enabled boolean not null default false,
    ready_until timestamptz not null default '-infinity',
    rolling_attempt_limit integer not null default 60 check (rolling_attempt_limit between 1 and 60),
    daily_user_limit integer not null default 3 check (daily_user_limit between 1 and 6)
);
insert into public.ingestion_serverless_policy default values;

create table public.ingestion_serverless_attempts (
    attempt_id uuid primary key,
    user_id uuid not null,
    claimed_at timestamptz not null,
    slot_until timestamptz not null
);
create index ingestion_serverless_attempts_time on public.ingestion_serverless_attempts (claimed_at);
create index ingestion_serverless_attempts_owner_time on public.ingestion_serverless_attempts (user_id, claimed_at);

alter table public.ingestion_serverless_policy enable row level security;
alter table public.ingestion_serverless_attempts enable row level security;
revoke all on public.ingestion_serverless_policy, public.ingestion_serverless_attempts from public, anon, authenticated;

-- This mode replaces the admitted BGE worker only while explicitly enabled.
create or replace function public.ingestion_bge_worker_available(p_canary_users uuid[]) returns boolean
language sql volatile security definer set search_path = '' as $$
    select case when p_canary_users = '{}'::uuid[] and policy.enabled
        then policy.ready_until > clock_timestamp()
            and (select count(*) from public.ingestion_serverless_attempts a
                 where a.claimed_at > clock_timestamp() - interval '30 days') < policy.rolling_attempt_limit
        else exists(select 1 from public.bge_worker_scopes where canary_users = p_canary_users
                    and expires_at > clock_timestamp())
    end from public.ingestion_serverless_policy policy;
$$;

create or replace function public.ingestion_claim_admitted_bge(p_lease_seconds integer, p_user_limit integer)
returns jsonb language plpgsql volatile security definer set search_path = '' as $$
begin
    if not pg_try_advisory_xact_lock(hashtextextended('documind.ingestion.serverless', 0)) then return null; end if;
    if (select enabled from public.ingestion_serverless_policy)
        or not public.ingestion_bge_worker_available('{}'::uuid[]) then return null; end if;
    return public.ingestion_claim_canary(p_lease_seconds, p_user_limit, array(
        select user_id from public.bge_admitted_users where public.ingestion_bge_verified_user(user_id)));
end;
$$;

create function public.ingestion_serverless_advertise() returns boolean
language sql volatile security definer set search_path = '' as $$
    with touched as (
        update public.ingestion_serverless_policy set ready_until = clock_timestamp() + interval '26 hours'
        where enabled returning singleton
    ) select exists (select 1 from touched);
$$;

create function public.ingestion_serverless_claim() returns jsonb
language plpgsql volatile security definer set search_path = '' as $$
declare
    policy public.ingestion_serverless_policy%rowtype;
    claimed jsonb;
    claim_time timestamptz;
begin
    if not pg_try_advisory_xact_lock(hashtextextended('documind.ingestion.serverless', 0)) then return null; end if;
    select * into policy from public.ingestion_serverless_policy where singleton;
    if not policy.enabled or policy.ready_until <= clock_timestamp() then return null; end if;
    claim_time := clock_timestamp();

    -- The independent slot outlasts the 150-second function even if a user cancels
    -- the database attempt before native OCR returns. Old worker leases also drain.
    if exists (select 1 from public.ingestion_serverless_attempts where slot_until > claim_time)
        or exists (select 1 from public.processing_jobs
                   where status = 'processing' and job_type = 'ingestion' and lease_until > claim_time)
        or (select count(*) from public.ingestion_serverless_attempts
            where claimed_at > claim_time - interval '30 days') >= policy.rolling_attempt_limit
    then return null; end if;

    claimed := public.ingestion_claim_canary(45, 1, array(
        select member.user_id from public.bge_admitted_users member
        where public.ingestion_bge_verified_user(member.user_id)
          and (select count(*) from public.ingestion_serverless_attempts a
               where a.user_id = member.user_id and a.claimed_at > claim_time - interval '1 day') < policy.daily_user_limit
    ));
    if claimed ? 'attempt_id' then
        insert into public.ingestion_serverless_attempts values (
            (claimed->>'attempt_id')::uuid, (claimed->>'user_id')::uuid,
            claim_time, claim_time + interval '155 seconds'
        );
    end if;
    return claimed;
end;
$$;

create function public.ingestion_serverless_release(p_attempt uuid) returns void
language sql volatile security definer set search_path = '' as $$
    update public.ingestion_serverless_attempts set slot_until = least(slot_until, clock_timestamp())
    where attempt_id = p_attempt;
$$;

revoke execute on function public.ingestion_serverless_advertise(), public.ingestion_serverless_claim(),
    public.ingestion_serverless_release(uuid) from public, anon, authenticated;
grant execute on function public.ingestion_serverless_advertise(), public.ingestion_serverless_claim(),
    public.ingestion_serverless_release(uuid) to service_role;

commit;
