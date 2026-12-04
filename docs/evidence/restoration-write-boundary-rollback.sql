-- Disable upload admission and stop the worker before removing these additions.
-- Keep the emergency policies. Application rollback uses the already verified
-- emergency deployment. Retain the additive ingestion schema and all new data.
begin;
set local lock_timeout = '3s';
drop policy documind_api_only_job_delete on public.processing_jobs;
drop policy documind_api_only_job_update on public.processing_jobs;
drop policy documind_api_only_document_delete on public.documents;
drop policy documind_api_only_storage_delete on storage.objects;
commit;
