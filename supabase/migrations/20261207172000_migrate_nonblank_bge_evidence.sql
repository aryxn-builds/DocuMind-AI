begin;

create or replace function public.ingestion_finish_bge_migration(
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
      and c.ingestion_generation is not distinct from j.source_generation
      and c.content_preview ~ '[^[:space:]]';
    if source_ids is null or source_ids is distinct from (select array_agg(x order by x) from unnest(p_chunk_ids) x) then
        raise exception 'BGE migration chunk set is incomplete or changed';
    end if;
    update public.documents set bge_generation = p_attempt where id = d.id and user_id = d.user_id;
    update public.bge_migration_jobs set status = 'complete', lease_until = null where id = j.id;
    return true;
end;
$$;

commit;
