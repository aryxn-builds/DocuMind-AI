-- Apply the previously rehearsed API write boundary on clean installs.
-- Distinct names allow existing deployment-specific restrictions to coexist.
-- The service role bypasses RLS for checked API writes and non-upsert signed uploads.
begin;
set local lock_timeout = '3s';

create policy documind_api_boundary_storage_insert
    on storage.objects as restrictive for insert to anon, authenticated
    with check (bucket_id <> 'documents');

create policy documind_api_boundary_storage_update
    on storage.objects as restrictive for update to anon, authenticated
    using (bucket_id <> 'documents')
    with check (bucket_id <> 'documents');

create policy documind_api_boundary_storage_delete
    on storage.objects as restrictive for delete to anon, authenticated
    using (bucket_id <> 'documents');

create policy documind_api_boundary_documents_insert
    on public.documents as restrictive for insert to anon, authenticated
    with check (false);

create policy documind_api_boundary_documents_update
    on public.documents as restrictive for update to anon, authenticated
    using (false)
    with check (false);

create policy documind_api_boundary_documents_delete
    on public.documents as restrictive for delete to anon, authenticated
    using (false);

create policy documind_api_boundary_processing_jobs_insert
    on public.processing_jobs as restrictive for insert to anon, authenticated
    with check (false);

create policy documind_api_boundary_processing_jobs_update
    on public.processing_jobs as restrictive for update to anon, authenticated
    using (false)
    with check (false);

create policy documind_api_boundary_processing_jobs_delete
    on public.processing_jobs as restrictive for delete to anon, authenticated
    using (false);

create policy documind_api_boundary_conversations_insert
    on public.conversations as restrictive for insert to anon, authenticated
    with check (false);

create policy documind_api_boundary_conversations_update
    on public.conversations as restrictive for update to anon, authenticated
    using (false)
    with check (false);

create policy documind_api_boundary_messages_insert
    on public.messages as restrictive for insert to anon, authenticated
    with check (false);

create policy documind_api_boundary_citations_insert
    on public.citations as restrictive for insert to anon, authenticated
    with check (false);

commit;
