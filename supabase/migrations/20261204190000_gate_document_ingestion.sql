begin;

-- The worker runs on the operator's machine and only announces after preparing
-- its dependencies. Render never receives keepalive traffic from the worker.
create table public.ingestion_worker_presence (
    singleton boolean primary key default true check (singleton),
    expires_at timestamptz not null
);
alter table public.ingestion_worker_presence enable row level security;
revoke all on table public.ingestion_worker_presence from public, anon, authenticated;
grant select, insert, update on table public.ingestion_worker_presence to service_role;

create function public.ingestion_advertise_worker() returns void
language sql volatile security invoker set search_path = ''
as $$
    insert into public.ingestion_worker_presence(singleton, expires_at)
    values (true, clock_timestamp() + interval '45 seconds')
    on conflict (singleton) do update set expires_at = excluded.expires_at;
$$;

create function public.ingestion_worker_available() returns boolean
language sql volatile security invoker set search_path = ''
as $$
    select exists (
        select 1 from public.ingestion_worker_presence
        where singleton and expires_at > clock_timestamp()
    );
$$;

revoke execute on function public.ingestion_advertise_worker() from public, anon, authenticated;
revoke execute on function public.ingestion_worker_available() from public, anon, authenticated;
grant execute on function public.ingestion_advertise_worker() to service_role;
grant execute on function public.ingestion_worker_available() to service_role;

-- Persist streamed answers with their validated citation rows as one transaction.
create function public.persist_verified_answer(
    p_user uuid, p_conversation uuid, p_content text, p_metadata jsonb, p_citations jsonb
) returns void
language plpgsql volatile security invoker set search_path = ''
as $$
declare
    scope uuid;
    assistant_id uuid;
    source_count integer;
    citation record;
begin
    select c.document_id into scope
    from public.conversations c
    where c.id = p_conversation and c.user_id = p_user
    for share;
    if not found then raise exception 'Conversation unavailable'; end if;

    source_count := jsonb_array_length(p_citations);
    if source_count > 30 or char_length(p_content) > 24000 then
        raise exception 'Answer exceeds the configured limit';
    end if;

    for citation in
        select s.document_id, s.chunk_id, s.page_number, s.excerpt, s.relevance_score
        from jsonb_to_recordset(p_citations) as s(
            document_id uuid, chunk_id uuid, page_number integer, excerpt text, relevance_score double precision
        )
        order by s.document_id, s.chunk_id
    loop
        perform 1
        from public.document_chunks chunk
        join public.documents doc on doc.id = chunk.document_id
        where chunk.id = citation.chunk_id
          and doc.id = citation.document_id
          and doc.user_id = p_user and chunk.user_id = p_user
          and doc.status = 'ready'
          and doc.ingestion_generation is not distinct from chunk.ingestion_generation
          and chunk.page_number is not distinct from citation.page_number
          and left(chunk.content_preview, 200) = citation.excerpt
          and (scope is null or doc.id = scope)
        for share of doc, chunk;
        if not found then raise exception 'Verified evidence unavailable'; end if;
    end loop;

    insert into public.messages (conversation_id,user_id,role,content,metadata)
    values (p_conversation,p_user,'assistant',p_content,p_metadata)
    returning id into assistant_id;

    insert into public.citations (user_id,message_id,document_id,document_chunk_id,page_number,excerpt,relevance_score)
    select p_user,assistant_id,s.document_id,s.chunk_id,s.page_number,s.excerpt,s.relevance_score
    from jsonb_to_recordset(p_citations) as s(
        document_id uuid,chunk_id uuid,page_number integer,excerpt text,relevance_score double precision
    );
end;
$$;
revoke execute on function public.persist_verified_answer(uuid,uuid,text,jsonb,jsonb) from public, anon, authenticated;
grant execute on function public.persist_verified_answer(uuid,uuid,text,jsonb,jsonb) to service_role;

commit;
