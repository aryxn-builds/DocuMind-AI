-- Apply only in the approved environment with the nine emergency policies present.
-- Service-role, non-upsert signed uploads bypass direct client INSERT policies.
-- Leave the nine restrictions in place so Supabase clients cannot bypass admission.
begin;
set local lock_timeout = '3s';

do $$
begin
    if (select count(*) from pg_policies
        where permissive = 'RESTRICTIVE'
        and policyname in (
            'documind_demo_hold_document_uploads','documind_demo_hold_document_updates',
            'documind_emergency_hold_document_inserts','documind_emergency_hold_document_updates',
            'documind_emergency_hold_job_inserts','documind_emergency_hold_conversation_inserts',
            'documind_emergency_hold_conversation_updates','documind_emergency_hold_message_inserts',
            'documind_emergency_hold_citation_inserts'
        )) <> 9 then
        raise exception 'The approved emergency policy set is incomplete.';
    end if;
end;
$$;

create policy documind_api_only_storage_delete
    on storage.objects as restrictive for delete to anon, authenticated
    using (bucket_id <> 'documents');
create policy documind_api_only_document_delete
    on public.documents as restrictive for delete to anon, authenticated using (false);
create policy documind_api_only_job_update
    on public.processing_jobs as restrictive for update to anon, authenticated
    using (false) with check (false);
create policy documind_api_only_job_delete
    on public.processing_jobs as restrictive for delete to anon, authenticated using (false);

commit;
