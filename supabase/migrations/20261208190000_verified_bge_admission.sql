begin;

create table public.bge_admitted_users (
    user_id uuid primary key references auth.users(id) on delete cascade
);
alter table public.bge_admitted_users enable row level security;
revoke all on public.bge_admitted_users from public, anon, authenticated;

create function public.ingestion_bge_verified_user(p_user uuid) returns boolean
language sql stable security definer set search_path = '' as $$
    select exists (select 1 from auth.users u where u.id = p_user
        and u.email is not null and u.email_confirmed_at is not null and not u.is_anonymous
        and u.deleted_at is null and (u.banned_until is null or u.banned_until <= now()));
$$;

-- Carry forward verified owners who already used the BGE pipeline or authorized it.
insert into public.bge_admitted_users(user_id)
select u.id from auth.users u
where public.ingestion_bge_verified_user(u.id) and (
    exists (select 1 from public.documents d where d.user_id = u.id and d.bge_generation is not null)
    or exists (select 1 from public.external_inference_authorizations a where a.user_id = u.id)
    or exists (select 1 from public.processing_jobs j where j.user_id = u.id
        and j.job_type = 'ingestion' and j.status in ('queued', 'retrying', 'processing')))
order by u.email_confirmed_at, u.id limit 5;

-- The empty scope is reserved for the worker that reads membership from PostgreSQL.
create function public.ingestion_advertise_admitted_bge_worker() returns void
language sql volatile security invoker set search_path = '' as $$
    select public.ingestion_advertise_bge_worker('{}'::uuid[]);
$$;

create function public.ingestion_bge_member(p_user uuid) returns boolean
language sql stable security definer set search_path = '' as $$
    select public.ingestion_bge_verified_user(p_user) and exists (
        select 1 from public.bge_admitted_users where user_id = p_user);
$$;

create function public.ingestion_bge_admission(p_user uuid, p_enroll boolean) returns boolean
language plpgsql volatile security definer set search_path = '' as $$
begin
    if not public.ingestion_bge_worker_available('{}'::uuid[])
        or not public.ingestion_bge_verified_user(p_user) then return false; end if;
    if public.ingestion_bge_member(p_user) then return true; end if;
    if p_enroll then
        perform pg_advisory_xact_lock(hashtext('documind.bge.admission'));
        if not public.ingestion_bge_worker_available('{}'::uuid[])
            or not public.ingestion_bge_verified_user(p_user) then return false; end if;
        if public.ingestion_bge_member(p_user) then return true; end if;
    end if;
    if (select count(*) from public.bge_admitted_users) >= 5 then return false; end if;
    if p_enroll then
        insert into public.bge_admitted_users(user_id) values (p_user);
    end if;
    return true;
end;
$$;

create function public.ingestion_claim_admitted_bge(p_lease_seconds integer, p_user_limit integer) returns jsonb
language sql volatile security definer set search_path = '' as $$
    select public.ingestion_claim_canary(p_lease_seconds, p_user_limit, array(
        select user_id from public.bge_admitted_users where public.ingestion_bge_verified_user(user_id)))
    where public.ingestion_bge_worker_available('{}'::uuid[]);
$$;

revoke execute on function public.ingestion_bge_verified_user(uuid), public.ingestion_advertise_admitted_bge_worker(),
    public.ingestion_bge_member(uuid), public.ingestion_bge_admission(uuid,boolean),
    public.ingestion_claim_admitted_bge(integer,integer) from public, anon, authenticated;
grant execute on function public.ingestion_advertise_admitted_bge_worker(), public.ingestion_bge_member(uuid),
    public.ingestion_bge_admission(uuid,boolean), public.ingestion_claim_admitted_bge(integer,integer) to service_role;

commit;
