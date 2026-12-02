-- Run only on a disposable development database with all migrations applied.
BEGIN;

DO $$
DECLARE
    owner_id uuid := gen_random_uuid();
    other_id uuid := gen_random_uuid();
    doc uuid := gen_random_uuid();
    second_doc uuid := gen_random_uuid();
    object_path text := owner_id || '/' || doc || '/synthetic.pdf';
    other_path text := owner_id || '/' || second_doc || '/synthetic.pdf';
    first_job jsonb;
    claimed jsonb;
    job_id uuid;
    old_attempt uuid;
    current_attempt uuid;
    accepted boolean;
    new_chunk uuid := gen_random_uuid();
    stage_name text;
BEGIN
    INSERT INTO auth.users (id,email,raw_user_meta_data) VALUES
        (owner_id,'durable-owner@example.invalid','{}'), (other_id,'durable-other@example.invalid','{}');
    INSERT INTO public.documents (id,user_id,title,original_filename,file_path,file_type,file_size_bytes)
    VALUES (doc,owner_id,'synthetic.pdf','synthetic.pdf',object_path,'application/pdf',10),
           (second_doc,owner_id,'synthetic.pdf','synthetic.pdf',other_path,'application/pdf',10);

    IF has_function_privilege('anon','public.ingestion_claim(integer,integer)','execute')
       OR has_function_privilege('authenticated','public.ingestion_control(uuid,uuid,text,integer)','execute')
       OR has_table_privilege('authenticated','public.processing_jobs','insert')
       OR has_table_privilege('authenticated','public.documents','update') THEN
        RAISE EXCEPTION 'Public roles have queue or lifecycle write privileges';
    END IF;
    IF public.ingestion_enqueue(doc,other_id,object_path,NULL,2)->>'result' <> 'missing' THEN
        RAISE EXCEPTION 'Non-owner registered another document';
    END IF;
    IF public.ingestion_control(doc,other_id,'retry',2)->>'result' <> 'missing' THEN
        RAISE EXCEPTION 'Non-owner retried another document';
    END IF;
    first_job := public.ingestion_enqueue(doc,owner_id,object_path,NULL,2);
    job_id := (first_job->>'job_id')::uuid;
    IF job_id IS NULL OR first_job <> public.ingestion_enqueue(doc,owner_id,object_path,NULL,2) THEN
        RAISE EXCEPTION 'Repeated enqueue did not converge';
    END IF;
    claimed := public.ingestion_claim(60,1);
    old_attempt := (claimed->>'attempt_id')::uuid;
    IF (claimed->>'job_id')::uuid IS DISTINCT FROM job_id OR old_attempt IS NULL THEN
        RAISE EXCEPTION 'Queued job was not claimed';
    END IF;
    PERFORM public.ingestion_enqueue(second_doc,owner_id,other_path,NULL,1);
    IF public.ingestion_claim(60,1) IS NOT NULL THEN
        RAISE EXCEPTION 'Owner concurrency was not limited';
    END IF;
    IF public.ingestion_progress(job_id,old_attempt,'embedding')
       OR NOT public.ingestion_progress(job_id,old_attempt,'parsing')
       OR NOT public.ingestion_heartbeat(job_id,old_attempt,60) THEN
        RAISE EXCEPTION 'Progress transition or heartbeat failed';
    END IF;

    -- Simulate the first worker disappearing after it staged data.
    UPDATE public.processing_jobs SET available_at = clock_timestamp() - interval '2 minutes',
        lease_until = clock_timestamp() - interval '2 minutes' WHERE id = job_id;
    claimed := public.ingestion_claim(60,1);
    current_attempt := (claimed->>'attempt_id')::uuid;
    IF current_attempt = old_attempt OR (claimed->>'attempts')::integer <> 2
       OR public.ingestion_heartbeat(job_id,old_attempt,60)
       OR public.ingestion_finish(job_id,old_attempt,NULL,NULL,NULL,'timed_out',0)
       OR NOT EXISTS (SELECT FROM public.ingestion_vector_cleanup WHERE id = old_attempt) THEN
        RAISE EXCEPTION 'Reclaim or fencing failed';
    END IF;
    FOREACH stage_name IN ARRAY ARRAY['parsing','enriching','chunking','summarizing','embedding','indexing','persisting'] LOOP
        IF NOT public.ingestion_progress(job_id,current_attempt,stage_name) THEN
            RAISE EXCEPTION 'Expected stage rejected';
        END IF;
    END LOOP;
    accepted := public.ingestion_finish(job_id,current_attempt,
           jsonb_build_array(jsonb_build_object('id',new_chunk,'chunk_index',0,'chunk_type','text')),
           1,'{}',NULL,NULL);
    IF NOT accepted OR public.ingestion_finish(job_id,current_attempt,NULL,NULL,NULL,'timed_out',0)
       OR (SELECT status FROM public.documents WHERE id = doc) <> 'ready'
       OR (SELECT count(*) FROM public.document_chunks WHERE document_id = doc) <> 1 THEN
        RAISE EXCEPTION 'Atomic completion or duplicate acknowledgement failed';
    END IF;

    claimed := public.ingestion_claim(60,1);
    job_id := (claimed->>'job_id')::uuid;
    current_attempt := (claimed->>'attempt_id')::uuid;
    accepted := public.ingestion_finish(job_id,current_attempt,NULL,NULL,NULL,'provider_rate_limit',5);
    IF NOT accepted OR (SELECT status FROM public.documents WHERE id = second_doc) <> 'failed' THEN
        RAISE EXCEPTION 'Retry cap or dead letter failed';
    END IF;
    first_job := public.ingestion_control(second_doc,owner_id,'retry',2);
    IF first_job <> public.ingestion_control(second_doc,owner_id,'retry',2) THEN
        RAISE EXCEPTION 'Manual retry duplicated an active job';
    END IF;
    claimed := public.ingestion_claim(60,1);
    job_id := (claimed->>'job_id')::uuid;
    current_attempt := (claimed->>'attempt_id')::uuid;
    PERFORM public.ingestion_finish(job_id,current_attempt,NULL,NULL,NULL,'dependency_unavailable',120);
    IF public.ingestion_claim(60,1) IS NOT NULL
       OR (SELECT status FROM public.documents WHERE id = second_doc) <> 'retrying' THEN
        RAISE EXCEPTION 'Retry deadline was ignored';
    END IF;
    IF public.ingestion_control(second_doc,owner_id,'cancel',2)->>'status' <> 'cancelled' THEN
        RAISE EXCEPTION 'Cancellation did not persist';
    END IF;
    PERFORM public.ingestion_control(second_doc,owner_id,'retry',2);
    claimed := public.ingestion_claim(60,1);
    PERFORM public.ingestion_control(second_doc,owner_id,'delete',2);
    IF public.ingestion_heartbeat((claimed->>'job_id')::uuid,(claimed->>'attempt_id')::uuid,60) THEN
        RAISE EXCEPTION 'Deleting a document did not fence the worker';
    END IF;
    PERFORM public.ingestion_control(second_doc,owner_id,'finish_delete',2);
    IF EXISTS (SELECT FROM public.documents WHERE id = second_doc)
       OR NOT EXISTS (SELECT FROM public.ingestion_vector_cleanup WHERE document_id = second_doc AND whole_document) THEN
        RAISE EXCEPTION 'Deletion or retained cleanup intent failed';
    END IF;
    RAISE NOTICE 'Durable ingestion transaction assertions passed';
END;
$$;

ROLLBACK;
