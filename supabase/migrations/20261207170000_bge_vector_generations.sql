begin;

alter table public.documents add column bge_generation uuid;

create table public.bge_migration_jobs (
    id uuid primary key default gen_random_uuid(),
    document_id uuid not null unique references public.documents(id) on delete cascade,
    user_id uuid not null,
    source_generation uuid,
    status text not null default 'queued' check (status in ('queued','running','complete','failed')),
    attempts integer not null default 0 check (attempts between 0 and 4),
    attempt_id uuid,
    available_at timestamptz not null default clock_timestamp(),
    lease_until timestamptz,
    check (status <> 'running' or (attempt_id is not null and lease_until is not null))
);
alter table public.bge_migration_jobs enable row level security;
revoke all on public.bge_migration_jobs from public, anon, authenticated;
grant select, insert, update, delete on public.bge_migration_jobs to service_role;
create index bge_migration_due on public.bge_migration_jobs (available_at, id)
    where status in ('queued', 'running');

create table public.bge_worker_presence (
    singleton boolean primary key default true check (singleton),
    expires_at timestamptz not null
);
alter table public.bge_worker_presence enable row level security;
revoke all on public.bge_worker_presence from public, anon, authenticated;
grant select, insert, update on public.bge_worker_presence to service_role;

create function public.ingestion_advertise_bge_worker() returns void
language sql volatile security invoker set search_path = '' as $$
    insert into public.bge_worker_presence(singleton, expires_at)
    values (true, clock_timestamp() + interval '45 seconds')
    on conflict (singleton) do update set expires_at = excluded.expires_at;
$$;

create function public.ingestion_bge_worker_available() returns boolean
language sql volatile security invoker set search_path = '' as $$
    select exists (select 1 from public.bge_worker_presence where expires_at > clock_timestamp());
$$;

create function public.ingestion_finish_bge(
    p_job uuid, p_attempt uuid, p_chunks jsonb, p_page_count integer, p_metadata jsonb
) returns boolean language plpgsql security invoker set search_path = '' as $$
begin
    if not public.ingestion_finish(p_job,p_attempt,p_chunks,p_page_count,p_metadata,null,null) then
        return false;
    end if;
    update public.documents d set bge_generation = p_attempt
    from public.processing_jobs j
    where j.id = p_job and d.id = j.document_id and d.user_id = j.user_id
      and d.ingestion_generation = p_attempt and d.status = 'ready';
    if not found then raise exception 'BGE publication missing its ingestion generation'; end if;
    return true;
end;
$$;

create function public.ingestion_enqueue_bge_migration(p_document uuid, p_user uuid)
returns boolean language plpgsql security invoker set search_path = '' as $$
declare d public.documents%rowtype;
begin
    select * into d from public.documents where id = p_document and user_id = p_user
      and status = 'ready' for update;
    if not found then return false; end if;
    if d.bge_generation is not null then return true; end if;
    insert into public.bge_migration_jobs(document_id,user_id,source_generation)
    values (d.id,d.user_id,d.ingestion_generation)
    on conflict (document_id) do update set source_generation = excluded.source_generation,
        status = 'queued', attempts = 0, attempt_id = null, lease_until = null, available_at = clock_timestamp()
    where bge_migration_jobs.status in ('complete','failed');
    return true;
end;
$$;

create function public.ingestion_claim_bge_migration(p_lease_seconds integer, p_user_limit integer)
returns jsonb language plpgsql security invoker set search_path = '' as $$
declare
    d public.documents%rowtype;
    j public.bge_migration_jobs%rowtype;
    now_at_db timestamptz := clock_timestamp();
begin
    select doc.* into d from public.bge_migration_jobs q join public.documents doc
      on doc.id = q.document_id and doc.user_id = q.user_id
    where q.status in ('queued','running') and q.available_at <= now_at_db
      and doc.status = 'ready' and doc.bge_generation is null
      and q.source_generation is not distinct from doc.ingestion_generation
      and (select count(*) from public.bge_migration_jobs busy where busy.user_id = q.user_id
           and busy.status = 'running' and busy.lease_until > now_at_db) < p_user_limit
    order by q.available_at,q.id limit 1 for update of doc skip locked;
    if not found or not pg_try_advisory_xact_lock(hashtextextended('documind.bge:' || d.user_id::text,0)) then
        return null;
    end if;
    if (select count(*) from public.bge_migration_jobs where user_id = d.user_id
        and status = 'running' and lease_until > clock_timestamp()) >= p_user_limit then
        return null;
    end if;
    select * into j from public.bge_migration_jobs where document_id = d.id and user_id = d.user_id
      and status in ('queued','running') and available_at <= now_at_db for update;
    if not found then return null; end if;
    if j.attempt_id is not null then
        insert into public.ingestion_vector_cleanup(id,document_id,user_id,available_at)
        values (j.attempt_id,d.id,d.user_id,now_at_db + interval '2 minutes') on conflict do nothing;
    end if;
    if j.attempts >= 4 then
        update public.bge_migration_jobs set status = 'failed', lease_until = null where id = j.id;
        return null;
    end if;
    update public.bge_migration_jobs set status = 'running', attempts = attempts + 1,
      attempt_id = gen_random_uuid(), lease_until = now_at_db + make_interval(secs => p_lease_seconds),
      available_at = now_at_db + make_interval(secs => p_lease_seconds)
    where id = j.id returning * into j;
    return jsonb_build_object('job_id',j.id,'document_id',d.id,'user_id',d.user_id,
        'attempt_id',j.attempt_id,'attempts',j.attempts,'source_generation',j.source_generation,
        'file_path',d.file_path,'embedding_migration',true);
end;
$$;

create function public.ingestion_heartbeat_bge_migration(p_job uuid, p_attempt uuid, p_lease_seconds integer)
returns boolean language plpgsql security invoker set search_path = '' as $$
declare expiry timestamptz := clock_timestamp() + make_interval(secs => p_lease_seconds);
begin
    update public.bge_migration_jobs j set lease_until = expiry, available_at = expiry
    from public.documents d where j.id = p_job and j.attempt_id = p_attempt and j.status = 'running'
      and j.lease_until > clock_timestamp() and d.id = j.document_id and d.user_id = j.user_id
      and d.status = 'ready' and d.bge_generation is null
      and d.ingestion_generation is not distinct from j.source_generation;
    return found;
end;
$$;

create function public.ingestion_finish_bge_migration(
    p_job uuid, p_attempt uuid, p_chunk_ids uuid[], p_delay_seconds integer
) returns boolean language plpgsql security invoker set search_path = '' as $$
declare
    d public.documents%rowtype;
    j public.bge_migration_jobs%rowtype;
    source_ids uuid[];
begin
    select doc.* into d from public.documents doc join public.bge_migration_jobs q
      on doc.id = q.document_id and doc.user_id = q.user_id
    where q.id = p_job and doc.status = 'ready' and doc.bge_generation is null for update of doc;
    if not found then return false; end if;
    select * into j from public.bge_migration_jobs where id = p_job and attempt_id = p_attempt
      and status = 'running' and lease_until > clock_timestamp()
      and source_generation is not distinct from d.ingestion_generation for update;
    if not found then return false; end if;
    if p_chunk_ids is null then
        insert into public.ingestion_vector_cleanup(id,document_id,user_id,available_at)
        values (p_attempt,d.id,d.user_id,clock_timestamp() + interval '2 minutes') on conflict do nothing;
        update public.bge_migration_jobs set status = case when p_delay_seconds is null or attempts = 4
            then 'failed' else 'queued' end, attempt_id = null, lease_until = null,
            available_at = clock_timestamp() + make_interval(secs => coalesce(p_delay_seconds,0))
        where id = j.id;
        return true;
    end if;
    select array_agg(c.id order by c.id) into source_ids from public.document_chunks c
    where c.document_id = d.id and c.user_id = d.user_id
      and c.ingestion_generation is not distinct from j.source_generation;
    if source_ids is null or source_ids is distinct from (select array_agg(x order by x) from unnest(p_chunk_ids) x) then
        raise exception 'BGE migration chunk set is incomplete or changed';
    end if;
    update public.documents set bge_generation = p_attempt where id = d.id and user_id = d.user_id;
    update public.bge_migration_jobs set status = 'complete', lease_until = null where id = j.id;
    return true;
end;
$$;

-- Roll back an individual migrated document by compare-and-swap. The original
-- chunks and vector space remain available. Re-enqueue is a separate operation.
create function public.ingestion_unpublish_bge_migration(p_document uuid, p_user uuid, p_generation uuid)
returns boolean language plpgsql security invoker set search_path = '' as $$
begin
    update public.documents d set bge_generation = null where d.id = p_document and d.user_id = p_user
      and d.status = 'ready' and d.bge_generation = p_generation and exists (
        select 1 from public.bge_migration_jobs j where j.document_id = d.id and j.user_id = d.user_id
          and j.status = 'complete' and j.attempt_id = p_generation
      );
    if not found then return false; end if;
    insert into public.ingestion_vector_cleanup(id,document_id,user_id,available_at)
    values (p_generation,p_document,p_user,clock_timestamp() + interval '2 minutes') on conflict do nothing;
    return true;
end;
$$;

revoke execute on function public.ingestion_advertise_bge_worker(), public.ingestion_bge_worker_available(),
    public.ingestion_finish_bge(uuid,uuid,jsonb,integer,jsonb), public.ingestion_enqueue_bge_migration(uuid,uuid),
    public.ingestion_claim_bge_migration(integer,integer), public.ingestion_heartbeat_bge_migration(uuid,uuid,integer),
    public.ingestion_finish_bge_migration(uuid,uuid,uuid[],integer), public.ingestion_unpublish_bge_migration(uuid,uuid,uuid)
    from public, anon, authenticated;
grant execute on function public.ingestion_advertise_bge_worker(), public.ingestion_bge_worker_available(),
    public.ingestion_finish_bge(uuid,uuid,jsonb,integer,jsonb), public.ingestion_enqueue_bge_migration(uuid,uuid),
    public.ingestion_claim_bge_migration(integer,integer), public.ingestion_heartbeat_bge_migration(uuid,uuid,integer),
    public.ingestion_finish_bge_migration(uuid,uuid,uuid[],integer), public.ingestion_unpublish_bge_migration(uuid,uuid,uuid)
    to service_role;

commit;
