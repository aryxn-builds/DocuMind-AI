-- Run against a disposable database. Every fixture is discarded by rollback.
begin;

do $$
declare
    owners uuid[] := array[gen_random_uuid(), gen_random_uuid()];
    documents uuid[] := array[gen_random_uuid(), gen_random_uuid()];
    first_job jsonb;
    replacement jsonb;
    other_job jsonb;
    path text;
begin
    if public.ingestion_serverless_advertise() or public.ingestion_serverless_claim() is not null then
        raise exception 'Serverless mode was enabled by default';
    end if;
    if has_function_privilege('anon', 'public.ingestion_serverless_claim()', 'execute')
       or has_function_privilege('authenticated', 'public.ingestion_serverless_dispatch()', 'execute') then
        raise exception 'Client roles obtained worker privileges';
    end if;

    insert into auth.users(id,email,email_confirmed_at,raw_user_meta_data)
    select owner, owner::text || '@example.invalid', now(), '{}'::jsonb from unnest(owners) owner;
    update public.ingestion_serverless_policy set enabled = true, daily_user_limit = 2, rolling_attempt_limit = 3;
    if not public.ingestion_serverless_advertise() then raise exception 'Serverless readiness unavailable'; end if;
    for i in 1..2 loop
        if not public.ingestion_bge_admission(owners[i], true) then raise exception 'User admission failed'; end if;
        path := owners[i] || '/' || documents[i] || '/synthetic.pdf';
        insert into public.documents(id,user_id,title,original_filename,file_path,file_type,file_size_bytes)
        values (documents[i],owners[i],'sample','synthetic.pdf',path,'application/pdf',10);
        perform public.ingestion_enqueue(documents[i],owners[i],path,null,3);
    end loop;
    update public.processing_jobs set available_at = clock_timestamp() - interval '2 minutes'
    where document_id = documents[1];

    if public.ingestion_claim_admitted_bge(60,1) is not null then raise exception 'Legacy worker claimed during cutover'; end if;
    first_job := public.ingestion_serverless_claim();
    if (first_job->>'document_id')::uuid is distinct from documents[1] then raise exception 'Expected first document'; end if;
    if not public.ingestion_heartbeat((first_job->>'job_id')::uuid,(first_job->>'attempt_id')::uuid,45) then
        raise exception 'Serverless heartbeat was rejected';
    end if;
    if public.ingestion_serverless_claim() is not null then raise exception 'Global slot admitted a second tenant'; end if;
    update public.processing_jobs set available_at = clock_timestamp() - interval '1 minute',
        lease_until = clock_timestamp() - interval '1 minute' where id = (first_job->>'job_id')::uuid;
    if public.ingestion_serverless_claim() is not null then raise exception 'The compute slot expired before its hard deadline'; end if;
    update public.ingestion_serverless_attempts set slot_until = clock_timestamp() - interval '1 second';

    replacement := public.ingestion_serverless_claim();
    if replacement->>'job_id' is distinct from first_job->>'job_id'
       or replacement->>'attempt_id' is not distinct from first_job->>'attempt_id' then
        raise exception 'Expired job was not recovered with a fresh fence';
    end if;
    if public.ingestion_finish_bge((first_job->>'job_id')::uuid,(first_job->>'attempt_id')::uuid,'[]'::jsonb,1,'{}'::jsonb)
       or public.ingestion_heartbeat((first_job->>'job_id')::uuid,(first_job->>'attempt_id')::uuid,45) then
        raise exception 'Expired attempt retained authority';
    end if;
    perform public.ingestion_finish((replacement->>'job_id')::uuid,(replacement->>'attempt_id')::uuid,null,null,null,'worker_interrupted',0);
    perform public.ingestion_serverless_release((replacement->>'attempt_id')::uuid);

    other_job := public.ingestion_serverless_claim();
    if (other_job->>'user_id')::uuid is distinct from owners[2] then raise exception 'Per-user budget failed'; end if;
    if public.ingestion_bge_worker_available('{}'::uuid[]) then raise exception 'Global rolling budget failed'; end if;
end;
$$;

rollback;
