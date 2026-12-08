-- Run on an isolated database with the release migrations applied.
begin;

do $$
declare
    applicants uuid[] := array(select gen_random_uuid() from generate_series(1, 6));
    unverified uuid := gen_random_uuid();
    admitted_doc uuid := gen_random_uuid();
    excluded_doc uuid := gen_random_uuid();
    path text;
    job jsonb;
begin
    insert into auth.users(id,email,email_confirmed_at,raw_user_meta_data)
    select id, id::text || '@example.invalid', now(), '{}'::jsonb from unnest(applicants) id;
    insert into auth.users(id,email,raw_user_meta_data) values
        (unverified,'unverified@example.invalid','{}');

    if has_table_privilege('authenticated','public.bge_admitted_users','insert')
        or has_function_privilege('authenticated','public.ingestion_bge_admission(uuid,boolean)','execute')
        or has_function_privilege('anon','public.ingestion_claim_admitted_bge(integer,integer)','execute') then
        raise exception 'Client roles can change admission or claim jobs';
    end if;
    perform public.ingestion_advertise_bge_worker(array[applicants[1]]);
    if public.ingestion_bge_admission(applicants[1], true) then
        raise exception 'Static canary heartbeat opened automatic enrollment';
    end if;

    perform public.ingestion_advertise_admitted_bge_worker();
    if not public.ingestion_bge_admission(applicants[1], false)
        or public.ingestion_bge_member(applicants[1])
        or public.ingestion_bge_admission(unverified, true) then
        raise exception 'Availability reserved a seat or allowed an unverified account';
    end if;
    for index in 1..5 loop
        if not public.ingestion_bge_admission(applicants[index], true) then
            raise exception 'A verified user could not reserve seat %', index;
        end if;
    end loop;
    if not public.ingestion_bge_admission(applicants[1], true)
        or public.ingestion_bge_admission(applicants[6], true) then
        raise exception 'Admission is not idempotent or exceeded capacity';
    end if;

    path := applicants[6] || '/' || excluded_doc || '/sample.pdf';
    insert into public.documents(id,user_id,title,original_filename,file_path,file_type,file_size_bytes)
    values (excluded_doc,applicants[6],'sample','sample.pdf',path,'application/pdf',10);
    perform public.ingestion_enqueue(excluded_doc,applicants[6],path,null,2);
    path := applicants[1] || '/' || admitted_doc || '/sample.pdf';
    insert into public.documents(id,user_id,title,original_filename,file_path,file_type,file_size_bytes)
    values (admitted_doc,applicants[1],'sample','sample.pdf',path,'application/pdf',10);
    perform public.ingestion_enqueue(admitted_doc,applicants[1],path,null,2);

    update public.bge_worker_scopes set expires_at = clock_timestamp() - interval '1 second'
    where canary_users = '{}'::uuid[];
    if public.ingestion_bge_admission(applicants[1], true)
        or public.ingestion_claim_admitted_bge(60,1) is not null then
        raise exception 'An expired worker accepted or claimed work';
    end if;
    perform public.ingestion_advertise_admitted_bge_worker();
    job := public.ingestion_claim_admitted_bge(60,1);
    if (job->>'document_id')::uuid is distinct from admitted_doc
        or public.ingestion_claim_admitted_bge(60,1) is not null then
        raise exception 'Worker claims diverged from admission';
    end if;
    update auth.users set banned_until = now() + interval '1 hour' where id = applicants[1];
    if public.ingestion_bge_member(applicants[1]) then
        raise exception 'Banned account was still eligible';
    end if;
end;
$$;

rollback;
