begin;

create table public.bge_worker_scopes (
    canary_users uuid[] primary key,
    expires_at timestamptz not null
);
alter table public.bge_worker_scopes enable row level security;
revoke all on public.bge_worker_scopes from public, anon, authenticated;
grant select, insert, update, delete on public.bge_worker_scopes to service_role;

create function public.ingestion_advertise_bge_worker(p_canary_users uuid[]) returns void
language sql volatile security invoker set search_path = '' as $$
    insert into public.bge_worker_scopes(canary_users, expires_at)
    values (p_canary_users, clock_timestamp() + interval '45 seconds')
    on conflict (canary_users) do update set expires_at = excluded.expires_at;
$$;

create function public.ingestion_bge_worker_available(p_canary_users uuid[]) returns boolean
language sql volatile security invoker set search_path = '' as $$
    select exists(select 1 from public.bge_worker_scopes where canary_users = p_canary_users
                  and expires_at > clock_timestamp());
$$;

-- Preserve the existing worker's signature and lifecycle. An optional session
-- scope is set only by the server-side synthetic worker entry point.
create or replace function public.ingestion_claim(p_lease_seconds integer, p_user_limit integer)
returns jsonb language plpgsql security invoker set search_path = '' as $$
declare
    d public.documents%rowtype;
    j public.processing_jobs%rowtype;
    current_time_at_db timestamptz := clock_timestamp();
    expiry timestamptz := current_time_at_db + make_interval(secs => p_lease_seconds);
    canary_users uuid[] := nullif(current_setting('documind.ingestion_canary_users', true), '')::uuid[];
begin
    select doc.* into d from public.processing_jobs q
    join public.documents doc on doc.id = q.document_id and doc.user_id = q.user_id
    where q.job_type = 'ingestion' and q.status in ('queued','retrying','processing')
      and q.available_at <= current_time_at_db
      and doc.status in ('queued','retrying','processing')
      and (canary_users is null or q.user_id = any(canary_users))
      and (select count(*) from public.processing_jobs busy where busy.user_id = q.user_id
           and busy.job_type = 'ingestion' and busy.status = 'processing'
           and busy.lease_until > current_time_at_db) < p_user_limit
    order by q.available_at, q.id limit 1 for update of doc skip locked;
    if not found then return null; end if;
    if not pg_try_advisory_xact_lock(hashtextextended('documind.ingestion:' || d.user_id::text,0)) then
        return null;
    end if;
    if (select count(*) from public.processing_jobs where user_id = d.user_id
        and job_type = 'ingestion' and status = 'processing'
        and lease_until > clock_timestamp()) >= p_user_limit then
        return null;
    end if;
    select * into j from public.processing_jobs
    where document_id = d.id and user_id = d.user_id and job_type = 'ingestion'
      and status in ('queued','retrying','processing') and available_at <= current_time_at_db
    for update;
    if not found then return null; end if;
    if j.attempt_id is not null then
        insert into public.ingestion_vector_cleanup (id,document_id,user_id,available_at)
        values (j.attempt_id,d.id,d.user_id,current_time_at_db + interval '2 minutes')
        on conflict do nothing;
    end if;
    if j.attempts >= j.max_attempts then
        update public.processing_jobs set status = 'failed', lease_until = null,
            completed_at = current_time_at_db, updated_at = current_time_at_db,
            error_details = jsonb_build_object('code','worker_interrupted')
        where id = j.id;
        update public.documents set status = 'failed' where id = d.id;
        return jsonb_build_object('recovered', true);
    end if;
    update public.processing_jobs set status = 'processing', stage = 'downloading',
        progress = null, attempts = attempts + 1, attempt_id = gen_random_uuid(),
        lease_until = expiry, available_at = expiry, updated_at = current_time_at_db,
        started_at = coalesce(started_at,current_time_at_db), error_details = null
    where id = j.id returning * into j;
    update public.documents set status = 'processing' where id = d.id;
    return jsonb_build_object('job_id',j.id,'attempt_id',j.attempt_id,'attempts',j.attempts,
        'document_id',d.id,'user_id',d.user_id,'file_path',d.file_path,
        'title',d.title,'file_type',d.file_type,'file_size_bytes',d.file_size_bytes,
        'object_version',d.ingestion_object_version);
end;
$$;

create function public.ingestion_claim_canary(p_lease_seconds integer, p_user_limit integer, p_canary_users uuid[])
returns jsonb language plpgsql security invoker set search_path = '' as $$
declare
    earlier_scope text := coalesce(current_setting('documind.ingestion_canary_users', true), '');
    job jsonb;
begin
    if cardinality(p_canary_users) is null or cardinality(p_canary_users) = 0 then return null; end if;
    perform set_config('documind.ingestion_canary_users', p_canary_users::text, true);
    job := public.ingestion_claim(p_lease_seconds, p_user_limit);
    perform set_config('documind.ingestion_canary_users', earlier_scope, true);
    return job;
end;
$$;

create function public.ingestion_claim_cleanup_canary(p_canary_users uuid[]) returns jsonb
language plpgsql security invoker set search_path = '' as $$
declare task public.ingestion_vector_cleanup%rowtype;
begin
    select * into task from public.ingestion_vector_cleanup
    where user_id = any(p_canary_users) and attempts < 6 and available_at <= clock_timestamp()
    order by available_at,id limit 1 for update skip locked;
    if not found then return null; end if;
    update public.ingestion_vector_cleanup set attempts = attempts + 1,
        available_at = clock_timestamp() + make_interval(secs => 30 * (1 << attempts))
    where id = task.id returning * into task;
    return to_jsonb(task);
end;
$$;

revoke execute on function public.ingestion_advertise_bge_worker(uuid[]), public.ingestion_bge_worker_available(uuid[]),
    public.ingestion_claim_canary(integer,integer,uuid[]), public.ingestion_claim_cleanup_canary(uuid[])
    from public, anon, authenticated;
grant execute on function public.ingestion_advertise_bge_worker(uuid[]), public.ingestion_bge_worker_available(uuid[]),
    public.ingestion_claim_canary(integer,integer,uuid[]), public.ingestion_claim_cleanup_canary(uuid[])
    to service_role;

commit;
