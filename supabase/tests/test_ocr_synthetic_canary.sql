-- Disposable SQL fixture. Keep the production ingestion policy disabled throughout.
begin;

do $$
declare
    tenant uuid := gen_random_uuid();
    worker uuid := gen_random_uuid();
    ordinary uuid := gen_random_uuid();
    normal_document uuid := gen_random_uuid();
    candidate jsonb;
    path text;
    document uuid;
    old_attempt uuid;
    new_attempt uuid;
    payload jsonb := jsonb_build_object('title','Synthetic fixture','mime','application/pdf','bytes',12,'sha256',repeat('a',64));
    chunks jsonb := jsonb_build_array(jsonb_build_object('page_number',2,'content_preview','A synthetic source excerpt.'));
    denied boolean;
begin
    if public.ocr_canary_session() or ocr_canary.dispatch() is not null then
        raise exception 'Canary was on by default';
    end if;
    if has_schema_privilege('authenticated','ocr_canary','USAGE') or
        has_function_privilege('anon','public.ocr_canary_worker(text,uuid,uuid,jsonb)','EXECUTE') then
        raise exception 'Direct access to private objects or anonymous worker access';
    end if;

    insert into auth.users(id,email,email_confirmed_at,raw_user_meta_data)
        select owner,owner::text||'@example.invalid',now(),'{}' from unnest(array[tenant,worker,ordinary]) owner;
    insert into ocr_canary.policy(tenant,worker,enabled,opens_at,closes_at,document_limit,attempt_limit)
        values(tenant,worker,true,now()-interval '1 minute',now()+interval '30 minutes',1,2);
    insert into ocr_canary.fixtures values(repeat('a',64),'application/pdf',12);
    insert into public.documents(id,user_id,title,original_filename,file_path,file_type,file_size_bytes)
        values(normal_document,ordinary,'Regular','normal.pdf',ordinary||'/'||normal_document||'/normal.pdf','application/pdf',12);
    insert into storage.objects(bucket_id,name,owner_id)
        values('documents',ordinary||'/'||normal_document||'/normal.pdf',ordinary::text);
    -- A deliberately broad allow proves the restrictive guard independently of ordinary RLS.
    create policy synthetic_test_broad_docs on public.documents for select to authenticated using (true);
    create policy synthetic_test_broad_objects on storage.objects for select to authenticated using (true);

    perform set_config('request.jwt.claim.sub',ordinary::text,true);
    set local role authenticated;
    if public.ocr_canary_session() or not exists(select 1 from public.documents where id=normal_document) then
        raise exception 'An ordinary user lost the normal route or entered canary';
    end if;
    denied := false;
    begin
        perform public.ocr_canary_worker('claim');
    exception when insufficient_privilege then denied := true;
    end;
    if not denied then raise exception 'Ordinary user claimed canary work'; end if;
    reset role;

    perform set_config('request.jwt.claim.sub',tenant::text,true);
    set local role authenticated;
    if not public.ocr_canary_session() then raise exception 'Tenant authentication denied'; end if;
    if public.ocr_canary_browser('reserve',null,payload||jsonb_build_object('sha256',repeat('b',64))) is not null then
        raise exception 'Unapproved fixture obtained an upload reservation';
    end if;
    candidate := public.ocr_canary_browser('reserve',null,payload);
    path := candidate->>'path'; document := (candidate->>'id')::uuid;
    if document is null or public.ocr_canary_browser('reserve',null,payload) is not null then
        raise exception 'Document limit failed';
    end if;
    if public.ocr_canary_browser('enqueue',document) is not null then raise exception 'Missing object enqueued'; end if;
    insert into storage.objects(bucket_id,name,owner_id,metadata)
        values('documind-ocr-canary',path,tenant::text,'{"size":12,"mimetype":"application/pdf"}');
    if public.ocr_canary_browser('enqueue',document) is distinct from 'true'::jsonb then
        raise exception 'Upload registration denied';
    end if;
    reset role;

    update ocr_canary.policy set timeout_document=document;
    perform set_config('request.jwt.claim.sub',worker::text,true);
    set local role authenticated;
    if public.ocr_canary_session() or exists(select 1 from public.documents where id=normal_document) or
        exists(select 1 from storage.objects where bucket_id='documents') then
        raise exception 'Worker could read regular content or impersonate browser';
    end if;
    candidate := public.ocr_canary_worker('claim');
    old_attempt := (candidate->>'attempt_id')::uuid;
    if old_attempt is null or candidate->>'timeout' is distinct from 'true' or
        public.ocr_canary_worker('claim') is not null or
        not exists(select 1 from storage.objects where bucket_id='documind-ocr-canary' and name=path) then
        raise exception 'Slot, private Storage, or fault fixture failed';
    end if;
    reset role;

    update ocr_canary.documents set lease_until=now()-interval '2 seconds' where id=document;
    set local role authenticated;
    if public.ocr_canary_worker('claim') is not null or
        public.ocr_canary_worker('heartbeat',document,old_attempt) is not null then
        raise exception 'Expired lease was renewed or the separate slot was ignored';
    end if;
    reset role;
    update ocr_canary.attempts set slot_until=now()-interval '1 second' where id=old_attempt;
    set local role authenticated;
    candidate := public.ocr_canary_worker('claim');
    new_attempt := (candidate->>'attempt_id')::uuid;
    if new_attempt is null or new_attempt=old_attempt or candidate->>'timeout' is distinct from 'false' or
        public.ocr_canary_worker('finish',document,old_attempt,jsonb_build_object('pages',2,'chunks',chunks)) is not null then
        raise exception 'Replay, one-shot fault or generation fence failed';
    end if;
    perform set_config('request.jwt.claim.sub',tenant::text,true);
    perform public.ocr_canary_browser('cancel',document);
    perform set_config('request.jwt.claim.sub',worker::text,true);
    if public.ocr_canary_worker('finish',document,new_attempt,jsonb_build_object('pages',2,'chunks',chunks)) is not null or
        public.ocr_canary_worker('claim') is not null then raise exception 'Cancelled attempt retained authority or lost its slot'; end if;
    perform public.ocr_canary_worker('release',document,new_attempt);

    perform set_config('request.jwt.claim.sub',tenant::text,true);
    perform public.ocr_canary_browser('delete',document);
    perform set_config('request.jwt.claim.sub',worker::text,true);
    candidate := public.ocr_canary_worker('claim');
    new_attempt := (candidate->>'attempt_id')::uuid;
    if candidate->>'cleanup' is distinct from 'true' or
        public.ocr_canary_worker('removed',document,new_attempt) is not null then
        raise exception 'Cleanup exceeded authority or acknowledged uncleared Storage';
    end if;
    delete from storage.objects where bucket_id='documind-ocr-canary' and name=path;
    if public.ocr_canary_worker('removed',document,new_attempt) is distinct from 'true'::jsonb then
        raise exception 'Delete acknowledgement failed';
    end if;
    reset role;

    update ocr_canary.policy set closes_at=now()-interval '1 second';
    perform set_config('request.jwt.claim.sub',tenant::text,true);
    if public.ocr_canary_session() or ocr_canary.dispatch() is not null then
        raise exception 'Expired window still admits activity';
    end if;
    if (select enabled from public.ingestion_serverless_policy) then
        raise exception 'Canary enabled regular OCR';
    end if;
end
$$;

rollback;
