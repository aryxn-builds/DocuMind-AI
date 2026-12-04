-- Requires the disposable restoration rehearsal database.
begin;
do $$
declare
    owner_id uuid := gen_random_uuid();
    other_id uuid := gen_random_uuid();
    doc uuid := gen_random_uuid();
    evidence uuid := gen_random_uuid();
    convo uuid := gen_random_uuid();
    source jsonb;
begin
    insert into auth.users(id,email,raw_user_meta_data)
    values (owner_id,'restoration-owner@example.invalid','{}'),
           (other_id,'restoration-other@example.invalid','{}');
    insert into public.documents(id,user_id,title,original_filename,file_path,file_type,file_size_bytes,status)
    values(doc,owner_id,'Synthetic','fixture.pdf',owner_id||'/'||doc||'/fixture.pdf','application/pdf',23,'ready');
    insert into public.document_chunks(id,user_id,document_id,chunk_index,content_preview,page_number,qdrant_point_id)
    values(evidence,owner_id,doc,0,'Synthetic excerpt',2,evidence::text);
    insert into public.conversations(id,user_id,document_id,title)
    values(convo,owner_id,doc,'Synthetic conversation');
    if has_function_privilege('authenticated','public.persist_verified_answer(uuid,uuid,text,jsonb,jsonb)','execute') then
        raise exception 'Unsafe answer RPC grants';
    end if;

    source := jsonb_build_array(jsonb_build_object(
        'document_id',doc,'chunk_id',evidence,'page_number',3,'excerpt','Synthetic excerpt','relevance_score',0.8));
    begin
        perform public.persist_verified_answer(owner_id,convo,'Invalid page','{}',source);
        raise sqlstate '22000' using message='Incorrect page was accepted';
    exception when raise_exception then
        if sqlerrm <> 'Verified evidence unavailable' then raise; end if;
    end;
    if exists(select from public.messages where conversation_id=convo) then
        raise exception 'Rejected citation left a partial assistant message';
    end if;

    source := jsonb_set(source,'{0,page_number}','2');
    perform public.persist_verified_answer(owner_id,convo,'Answer [Source: 1]','{}',source);
    if not exists (
        select from public.messages m join public.citations c on c.message_id=m.id
        where m.conversation_id=convo and c.document_chunk_id=evidence and c.page_number=2
    ) then raise exception 'Atomic answer did not store its correct citation'; end if;

    insert into storage.objects(bucket_id,name,owner_id)
    values ('documents',owner_id||'/'||doc||'/fixture.pdf',owner_id::text);
    perform set_config('request.jwt.claim.sub',owner_id::text,true);
end $$;

set local role authenticated;
do $$
begin
    if not exists (select from storage.objects where bucket_id='documents') then
        raise exception 'Existing owner Storage reads stopped working';
    end if;
    delete from storage.objects where bucket_id='documents';
    if found then raise exception 'Direct owner Storage delete bypassed the API'; end if;
    begin
        insert into storage.objects(bucket_id,name)
        values ('documents',auth.uid()||'/synthetic/rejected.pdf');
        raise sqlstate '22000' using message='Direct owner Storage insert bypassed admission';
    exception when insufficient_privilege then
        null;
    end;
end $$;
reset role;
rollback;
