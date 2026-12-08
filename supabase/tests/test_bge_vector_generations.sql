-- Run only on an isolated database with the release migrations applied.
begin;

do $$
declare
    owner_id uuid := gen_random_uuid();
    other_id uuid := gen_random_uuid();
    doc uuid := gen_random_uuid();
    other_doc uuid := gen_random_uuid();
    owned_pending uuid := gen_random_uuid();
    chunk uuid := gen_random_uuid();
    convo uuid := gen_random_uuid();
    msg uuid := gen_random_uuid();
    job jsonb;
    job_id uuid;
    expired_id uuid;
    current_id uuid;
    name text;
begin
    insert into auth.users(id,email,raw_user_meta_data) values
        (owner_id,'bge-owner@example.invalid','{}'), (other_id,'bge-other@example.invalid','{}');
    insert into public.documents(id,user_id,title,original_filename,file_path,file_type,file_size_bytes,status,page_count)
    values (doc,owner_id,'synthetic.pdf','synthetic.pdf',owner_id || '/' || doc || '/synthetic.pdf',
            'application/pdf',10,'ready',10);
    insert into public.document_chunks(id,document_id,user_id,chunk_index,page_number,content_preview,qdrant_point_id)
    values (chunk,doc,owner_id,0,10,'Synthetic conclusion',chunk::text);
    insert into public.document_chunks(document_id,user_id,chunk_index,page_number,content_preview,qdrant_point_id)
    values (doc,owner_id,1,10,E' \n\t',gen_random_uuid()::text);
    insert into public.conversations(id,user_id,document_id) values(convo,owner_id,doc);
    insert into public.messages(id,user_id,conversation_id,role,content) values(msg,owner_id,convo,'assistant','Synthetic conclusion.');
    insert into public.citations(message_id,user_id,document_chunk_id,document_id,page_number)
    values (msg,owner_id,chunk,doc,10);

    if public.ingestion_enqueue_bge_migration(doc,other_id)
        or has_table_privilege('authenticated','public.bge_migration_jobs','select')
        or has_function_privilege('authenticated','public.ingestion_enqueue_bge_migration(uuid,uuid)','execute') then
        raise exception 'The migration queue bypassed authorization';
    end if;
    if not public.ingestion_enqueue_bge_migration(doc,owner_id) then raise exception 'Enqueue failed'; end if;
    if not public.ingestion_enqueue_bge_migration(doc,owner_id) then raise exception 'Re-enqueue failed'; end if;
    if (select count(*) from public.bge_migration_jobs where document_id=doc) <> 1 then
        raise exception 'Enqueue is not idempotent';
    end if;
    job := public.ingestion_claim_bge_migration(60,1);
    job_id := (job->>'job_id')::uuid;
    expired_id := (job->>'attempt_id')::uuid;
    if expired_id is null or not public.ingestion_heartbeat_bge_migration(job_id,expired_id,60) then
        raise exception 'BGE claim or heartbeat failed';
    end if;
    update public.bge_migration_jobs set lease_until=clock_timestamp()-interval '1 second',
        available_at=clock_timestamp()-interval '1 second' where id=job_id;
    job := public.ingestion_claim_bge_migration(60,1);
    current_id := (job->>'attempt_id')::uuid;
    if current_id is null or current_id=expired_id
        or public.ingestion_finish_bge_migration(job_id,expired_id,array[chunk],null)
        or not exists(select 1 from public.ingestion_vector_cleanup where id=expired_id and user_id=owner_id) then
        raise exception 'The expired attempt was not fenced or scheduled for cleanup';
    end if;
    begin
        perform public.ingestion_finish_bge_migration(job_id,current_id,array[gen_random_uuid()],null);
        raise exception using errcode = '22000', message = 'An incomplete generation published';
    exception when raise_exception then
        if SQLERRM <> 'BGE migration chunk set is incomplete or changed' then raise; end if;
    end;
    if not public.ingestion_finish_bge_migration(job_id,current_id,array[chunk],null) then
        raise exception 'Publication failed';
    end if;
    if not exists(select 1 from public.documents where id=doc and bge_generation=current_id
            and ingestion_generation is null and page_count=10)
        or not exists(select 1 from public.citations where document_chunk_id=chunk and page_number=10 and message_id=msg) then
        raise exception 'Publication changed citation or source identity';
    end if;
    if public.ingestion_unpublish_bge_migration(doc,other_id,current_id)
        or public.ingestion_unpublish_bge_migration(doc,owner_id,expired_id) then
        raise exception 'Unexpected rollback authorization';
    end if;
    if not public.ingestion_unpublish_bge_migration(doc,owner_id,current_id) then raise exception 'Unpublish failed'; end if;
    if not exists(select 1 from public.documents where id=doc and bge_generation is null and status='ready')
        or not exists(select 1 from public.ingestion_vector_cleanup where id=current_id and user_id=owner_id) then
        raise exception 'BGE rollback failed';
    end if;

    insert into public.documents(id,user_id,title,original_filename,file_path,file_type,file_size_bytes)
    values (other_doc,other_id,'foreign','foreign.pdf',other_id || '/' || other_doc || '/foreign.pdf','application/pdf',10),
           (owned_pending,owner_id,'owned','owned.pdf',owner_id || '/' || owned_pending || '/owned.pdf','application/pdf',10);
    perform public.ingestion_enqueue(other_doc,other_id,other_id || '/' || other_doc || '/foreign.pdf',null,2);
    perform public.ingestion_enqueue(owned_pending,owner_id,owner_id || '/' || owned_pending || '/owned.pdf',null,2);
    perform public.ingestion_advertise_bge_worker(array[owner_id]);
    if public.ingestion_bge_worker_available(array[other_id])
        or public.ingestion_bge_worker_available(array[]::uuid[])
        or not public.ingestion_bge_worker_available(array[owner_id]) then
        raise exception 'A canary heartbeat was advertised to another worker scope';
    end if;
    job := public.ingestion_claim_canary(60,1,array[owner_id]);
    if (job->>'document_id')::uuid is distinct from owned_pending
        or not exists(select 1 from public.documents where id=other_doc and status='queued') then
        raise exception 'Canary scope claimed a foreign queued document';
    end if;
    job_id := (job->>'job_id')::uuid;
    current_id := (job->>'attempt_id')::uuid;
    foreach name in array array['parsing','enriching','chunking','summarizing','embedding','indexing','persisting'] loop
        if not public.ingestion_progress(job_id,current_id,name) then raise exception 'Expected ingestion stage rejected'; end if;
    end loop;
    if not public.ingestion_finish_bge(job_id,current_id,
        jsonb_build_array(jsonb_build_object('id',gen_random_uuid(),'chunk_index',0,'chunk_type','text','page_number',1,
          'content_preview','Canonical synthetic excerpt')),1,'{}') then
        raise exception 'New BGE ingestion did not finalize';
    end if;
    if not exists(select 1 from public.documents where id=owned_pending and status='ready'
                  and bge_generation=current_id and ingestion_generation=current_id) then
        raise exception 'BGE ingestion published without a matching ready scope';
    end if;
end;
$$;

rollback;
