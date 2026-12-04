-- Apply after draining the previous API's in-process ingestion tasks.
BEGIN;

ALTER TABLE public.documents ADD COLUMN ingestion_generation uuid,
    ADD COLUMN ingestion_object_version text;
ALTER TABLE public.document_chunks ADD COLUMN ingestion_generation uuid;
ALTER TABLE public.processing_jobs
    ADD COLUMN stage text,
    ADD COLUMN attempts integer NOT NULL DEFAULT 0,
    ADD COLUMN max_attempts integer NOT NULL DEFAULT 4,
    ADD COLUMN available_at timestamptz NOT NULL DEFAULT now(),
    ADD COLUMN lease_until timestamptz,
    ADD COLUMN attempt_id uuid,
    ADD COLUMN updated_at timestamptz NOT NULL DEFAULT now();

-- Keep history and existing citations. Promote only the latest interrupted job
-- for each owned document. Untrustworthy legacy job errors are discarded.
WITH ranked AS (
    SELECT j.id, d.status AS document_status,
           row_number() OVER (PARTITION BY j.document_id ORDER BY
               (j.user_id = d.user_id) DESC, j.created_at DESC, j.id DESC) AS position,
           j.user_id = d.user_id AS owned
    FROM public.processing_jobs j JOIN public.documents d ON d.id = j.document_id
    WHERE j.job_type = 'ingestion'
)
UPDATE public.processing_jobs j
SET status = CASE
        WHEN NOT r.owned OR r.position <> 1 THEN 'cancelled'
        WHEN r.document_status = 'ready' THEN 'completed'
        WHEN r.document_status IN ('queued', 'processing') THEN 'queued'
        ELSE 'failed'
    END,
    error_details = NULL,
    progress = CASE WHEN r.owned AND r.position = 1 AND r.document_status = 'ready' THEN 1 END,
    completed_at = CASE WHEN r.document_status IN ('queued', 'processing')
                          AND r.owned AND r.position = 1 THEN NULL ELSE j.completed_at END
FROM ranked r WHERE j.id = r.id;

UPDATE public.documents SET status = 'queued' WHERE status = 'processing';
INSERT INTO public.processing_jobs (document_id, user_id, job_type, status)
SELECT d.id, d.user_id, 'ingestion', 'queued' FROM public.documents d
WHERE d.status = 'queued' AND NOT EXISTS (
    SELECT 1 FROM public.processing_jobs j WHERE j.document_id = d.id
    AND j.user_id = d.user_id AND j.status = 'queued' AND j.job_type = 'ingestion'
);

ALTER TABLE public.processing_jobs ADD CONSTRAINT ingestion_valid_state CHECK (
    job_type <> 'ingestion' OR (
        status IN ('queued', 'processing', 'retrying', 'completed', 'failed', 'cancelled')
        AND attempts BETWEEN 0 AND max_attempts AND max_attempts BETWEEN 1 AND 11
        AND (status <> 'processing' OR (attempt_id IS NOT NULL AND lease_until IS NOT NULL))
        AND (stage IS NULL OR stage IN
            ('downloading','parsing','enriching','chunking','summarizing','embedding','indexing','persisting'))
        AND (progress IS NULL OR progress BETWEEN 0 AND 1)
    )
);
CREATE UNIQUE INDEX ingestion_one_active_job_per_upload ON public.processing_jobs (document_id)
    WHERE job_type = 'ingestion' AND status IN ('queued','processing','retrying');
CREATE INDEX ingestion_available_jobs ON public.processing_jobs (available_at, id)
    WHERE job_type = 'ingestion' AND status IN ('queued','retrying','processing');
CREATE INDEX ingestion_document_history ON public.processing_jobs
    (document_id, user_id, created_at DESC, id DESC) WHERE job_type = 'ingestion';

-- The ledger has no document FK, so cleanup survives removal of the document.
CREATE TABLE public.ingestion_vector_cleanup (
    id uuid PRIMARY KEY,
    document_id uuid NOT NULL,
    user_id uuid NOT NULL,
    whole_document boolean NOT NULL DEFAULT false,
    available_at timestamptz NOT NULL,
    attempts integer NOT NULL DEFAULT 0
);
ALTER TABLE public.ingestion_vector_cleanup ENABLE ROW LEVEL SECURITY;
CREATE INDEX ingestion_vector_cleanup_due ON public.ingestion_vector_cleanup (available_at)
    WHERE attempts < 6;
REVOKE ALL ON public.ingestion_vector_cleanup FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.ingestion_vector_cleanup TO service_role;

-- Keep existing RLS policies. Lifecycle and object metadata writes now enter
-- through the server, so a client cannot alter state or an object pointer.
REVOKE INSERT, UPDATE, DELETE ON public.documents, public.processing_jobs
    FROM PUBLIC, anon, authenticated;

CREATE FUNCTION public.ingestion_enqueue(
    p_document uuid, p_user uuid, p_path text, p_title text, p_max_attempts integer,
    p_object_version text DEFAULT NULL
) RETURNS jsonb LANGUAGE plpgsql SECURITY INVOKER SET search_path = '' AS $$
DECLARE
    d public.documents%ROWTYPE;
    j public.processing_jobs%ROWTYPE;
BEGIN
    SELECT * INTO d FROM public.documents WHERE id = p_document AND user_id = p_user FOR UPDATE;
    IF NOT FOUND THEN RETURN jsonb_build_object('result','missing'); END IF;
    IF d.file_path <> p_path THEN RETURN jsonb_build_object('result','invalid'); END IF;
    SELECT * INTO j FROM public.processing_jobs
    WHERE document_id = d.id AND user_id = p_user AND job_type = 'ingestion'
    ORDER BY (status IN ('queued','processing','retrying')) DESC, created_at DESC, id DESC LIMIT 1;
    IF d.status <> 'pending' THEN
        IF j.id IS NOT NULL AND d.status <> 'deleting' THEN
            RETURN jsonb_build_object('result','ok','job_id',j.id,'status',d.status);
        END IF;
        RETURN jsonb_build_object('result','conflict');
    END IF;
    INSERT INTO public.processing_jobs (document_id,user_id,max_attempts,created_at)
    VALUES (d.id,p_user,p_max_attempts,clock_timestamp()) RETURNING * INTO j;
    UPDATE public.documents SET status = 'queued', title = COALESCE(p_title,title),
        ingestion_object_version = p_object_version WHERE id = d.id;
    RETURN jsonb_build_object('result','ok','job_id',j.id,'status','queued');
END;
$$;

CREATE FUNCTION public.ingestion_claim(p_lease_seconds integer, p_user_limit integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY INVOKER SET search_path = '' AS $$
DECLARE
    d public.documents%ROWTYPE;
    j public.processing_jobs%ROWTYPE;
    current_time_at_db timestamptz := clock_timestamp();
    expiry timestamptz := current_time_at_db + make_interval(secs => p_lease_seconds);
BEGIN
    -- Lock the document first. Finalize, retry and delete use the same order.
    SELECT doc.* INTO d FROM public.processing_jobs q
    JOIN public.documents doc ON doc.id = q.document_id AND doc.user_id = q.user_id
    WHERE q.job_type = 'ingestion' AND q.status IN ('queued','retrying','processing')
      AND q.available_at <= current_time_at_db
      AND doc.status IN ('queued','retrying','processing')
      AND (SELECT count(*) FROM public.processing_jobs busy WHERE busy.user_id = q.user_id
           AND busy.job_type = 'ingestion' AND busy.status = 'processing'
           AND busy.lease_until > current_time_at_db) < p_user_limit
    ORDER BY q.available_at, q.id LIMIT 1 FOR UPDATE OF doc SKIP LOCKED;
    IF NOT FOUND THEN RETURN NULL; END IF;
    IF NOT pg_try_advisory_xact_lock(hashtextextended('documind.ingestion:' || d.user_id::text,0)) THEN
        RETURN NULL;
    END IF;
    IF (SELECT count(*) FROM public.processing_jobs WHERE user_id = d.user_id
        AND job_type = 'ingestion' AND status = 'processing'
        AND lease_until > clock_timestamp()) >= p_user_limit THEN
        RETURN NULL;
    END IF;
    SELECT * INTO j FROM public.processing_jobs
    WHERE document_id = d.id AND user_id = d.user_id AND job_type = 'ingestion'
      AND status IN ('queued','retrying','processing') AND available_at <= current_time_at_db
    FOR UPDATE;
    IF NOT FOUND THEN RETURN NULL; END IF;
    IF j.attempt_id IS NOT NULL THEN
        INSERT INTO public.ingestion_vector_cleanup (id,document_id,user_id,available_at)
        VALUES (j.attempt_id,d.id,d.user_id,current_time_at_db + interval '2 minutes')
        ON CONFLICT DO NOTHING;
    END IF;
    IF j.attempts >= j.max_attempts THEN
        UPDATE public.processing_jobs SET status = 'failed', lease_until = NULL,
            completed_at = current_time_at_db, updated_at = current_time_at_db,
            error_details = jsonb_build_object('code','worker_interrupted')
        WHERE id = j.id;
        UPDATE public.documents SET status = 'failed' WHERE id = d.id;
        RETURN jsonb_build_object('recovered', true);
    END IF;
    UPDATE public.processing_jobs SET status = 'processing', stage = 'downloading',
        progress = NULL, attempts = attempts + 1, attempt_id = gen_random_uuid(),
        lease_until = expiry, available_at = expiry, updated_at = current_time_at_db,
        started_at = COALESCE(started_at,current_time_at_db), error_details = NULL
    WHERE id = j.id RETURNING * INTO j;
    UPDATE public.documents SET status = 'processing' WHERE id = d.id;
    RETURN jsonb_build_object('job_id',j.id,'attempt_id',j.attempt_id,'attempts',j.attempts,
        'document_id',d.id,'user_id',d.user_id,'file_path',d.file_path,
        'title',d.title,'file_type',d.file_type,'file_size_bytes',d.file_size_bytes,
        'object_version',d.ingestion_object_version);
END;
$$;

CREATE FUNCTION public.ingestion_heartbeat(p_job uuid, p_attempt uuid, p_lease_seconds integer)
RETURNS boolean LANGUAGE plpgsql SECURITY INVOKER SET search_path = '' AS $$
DECLARE
    expiry timestamptz := clock_timestamp() + make_interval(secs => p_lease_seconds);
BEGIN
    UPDATE public.processing_jobs SET lease_until = expiry, available_at = expiry, updated_at = clock_timestamp()
    WHERE id = p_job AND status = 'processing' AND attempt_id = p_attempt
      AND lease_until > clock_timestamp();
    RETURN FOUND;
END;
$$;

CREATE FUNCTION public.ingestion_progress(p_job uuid, p_attempt uuid, p_stage text)
RETURNS boolean LANGUAGE plpgsql SECURITY INVOKER SET search_path = '' AS $$
DECLARE
    stages text[] := ARRAY['downloading','parsing','enriching','chunking',
                           'summarizing','embedding','indexing','persisting'];
BEGIN
    UPDATE public.processing_jobs SET stage = p_stage, updated_at = clock_timestamp()
    WHERE id = p_job AND status = 'processing' AND attempt_id = p_attempt
      AND lease_until > clock_timestamp()
      AND array_position(stages,p_stage) BETWEEN array_position(stages,stage)
                                            AND array_position(stages,stage) + 1;
    RETURN FOUND;
END;
$$;

CREATE FUNCTION public.ingestion_finish(
    p_job uuid,p_attempt uuid,p_chunks jsonb,p_page_count integer,p_metadata jsonb,
    p_error text,p_delay_seconds integer
) RETURNS boolean LANGUAGE plpgsql SECURITY INVOKER SET search_path = '' AS $$
DECLARE
    d public.documents%ROWTYPE;
    j public.processing_jobs%ROWTYPE;
    retry boolean;
BEGIN
    SELECT doc.* INTO d FROM public.documents doc JOIN public.processing_jobs q
        ON q.document_id = doc.id AND q.user_id = doc.user_id
    WHERE q.id = p_job AND doc.status = 'processing' FOR UPDATE OF doc;
    IF NOT FOUND THEN RETURN false; END IF;
    SELECT * INTO j FROM public.processing_jobs WHERE id = p_job AND status = 'processing'
        AND attempt_id = p_attempt AND lease_until > clock_timestamp() FOR UPDATE;
    IF NOT FOUND THEN RETURN false; END IF;

    IF p_error IS NULL THEN
        IF j.stage <> 'persisting' OR jsonb_typeof(p_chunks) IS DISTINCT FROM 'array'
            OR jsonb_array_length(p_chunks) = 0 OR p_page_count IS NULL OR p_page_count < 1 THEN
            RAISE EXCEPTION 'Invalid ingestion result';
        END IF;
        INSERT INTO public.document_chunks (id,document_id,user_id,chunk_index,content_preview,
            chunk_type,page_number,position_metadata,qdrant_point_id,ingestion_generation)
        SELECT c.id,d.id,d.user_id,c.chunk_index,c.content_preview,c.chunk_type,c.page_number,
            c.position_metadata,c.id::text,p_attempt
        FROM jsonb_to_recordset(p_chunks) AS c(id uuid,chunk_index integer,content_preview text,
            chunk_type text,page_number integer,position_metadata jsonb);
        UPDATE public.documents SET status = 'ready', ingestion_generation = p_attempt,
            page_count = p_page_count, processing_metadata = p_metadata WHERE id = d.id;
        UPDATE public.processing_jobs SET status = 'completed', progress = 1, lease_until = NULL,
            completed_at = clock_timestamp(), updated_at = clock_timestamp() WHERE id = j.id;
    ELSE
        IF p_error NOT IN ('invalid_file','missing_file','invalid_config','dependency_unavailable',
            'provider_rate_limit','timed_out','worker_interrupted','processing_failed') THEN
            RAISE EXCEPTION 'Invalid ingestion error code';
        END IF;
        retry := p_delay_seconds IS NOT NULL AND j.attempts < j.max_attempts;
        INSERT INTO public.ingestion_vector_cleanup (id,document_id,user_id,available_at)
        VALUES (p_attempt,d.id,d.user_id,clock_timestamp() + interval '2 minutes') ON CONFLICT DO NOTHING;
        UPDATE public.processing_jobs SET status = CASE WHEN retry THEN 'retrying' ELSE 'failed' END,
            lease_until = NULL, attempt_id = NULL,
            available_at = clock_timestamp() + make_interval(secs => COALESCE(p_delay_seconds,0)),
            completed_at = CASE WHEN NOT retry THEN clock_timestamp() END,
            updated_at = clock_timestamp(), error_details = jsonb_build_object('code',p_error)
        WHERE id = j.id;
        UPDATE public.documents SET status = CASE WHEN retry THEN 'retrying' ELSE 'failed' END
        WHERE id = d.id;
    END IF;
    RETURN true;
END;
$$;

CREATE FUNCTION public.ingestion_control(p_document uuid,p_user uuid,p_action text,p_max_attempts integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY INVOKER SET search_path = '' AS $$
DECLARE
    d public.documents%ROWTYPE;
    j public.processing_jobs%ROWTYPE;
BEGIN
    SELECT * INTO d FROM public.documents WHERE id = p_document AND user_id = p_user FOR UPDATE;
    IF NOT FOUND THEN RETURN jsonb_build_object('result','missing'); END IF;
    SELECT * INTO j FROM public.processing_jobs
    WHERE document_id = d.id AND user_id = p_user AND job_type = 'ingestion'
    ORDER BY (status IN ('queued','processing','retrying')) DESC, created_at DESC, id DESC
    LIMIT 1 FOR UPDATE;
    IF p_action = 'retry' THEN
        IF d.status IN ('failed','cancelled') THEN
            INSERT INTO public.processing_jobs (document_id,user_id,max_attempts,created_at)
            VALUES (d.id,p_user,p_max_attempts,clock_timestamp()) RETURNING * INTO j;
            UPDATE public.documents SET status = 'queued' WHERE id = d.id;
            d.status := 'queued';
        ELSIF d.status NOT IN ('queued','retrying','processing') OR j.id IS NULL THEN
            RETURN jsonb_build_object('result','conflict');
        END IF;
    ELSIF p_action IN ('cancel','delete') THEN
        IF p_action = 'cancel' AND d.status NOT IN ('queued','retrying','processing','cancelled') THEN
            RETURN jsonb_build_object('result','conflict');
        END IF;
        IF j.status IN ('queued','retrying','processing') THEN
            IF j.attempt_id IS NOT NULL THEN
                INSERT INTO public.ingestion_vector_cleanup (id,document_id,user_id,available_at)
                VALUES (j.attempt_id,d.id,d.user_id,clock_timestamp() + interval '2 minutes')
                ON CONFLICT DO NOTHING;
            END IF;
            UPDATE public.processing_jobs SET status = 'cancelled', lease_until = NULL,
                completed_at = clock_timestamp(), updated_at = clock_timestamp() WHERE id = j.id;
        END IF;
        d.status := CASE WHEN p_action = 'delete' THEN 'deleting' ELSE 'cancelled' END;
        UPDATE public.documents SET status = d.status WHERE id = d.id;
    ELSIF p_action = 'finish_delete' AND d.status = 'deleting' THEN
        INSERT INTO public.ingestion_vector_cleanup (id,document_id,user_id,whole_document,available_at)
        VALUES (gen_random_uuid(),d.id,d.user_id,true,clock_timestamp() + interval '2 minutes');
        DELETE FROM public.documents WHERE id = d.id;
    ELSE
        RETURN jsonb_build_object('result','conflict');
    END IF;
    RETURN jsonb_build_object('result','ok','job_id',j.id,'status',d.status);
END;
$$;

CREATE FUNCTION public.ingestion_claim_cleanup() RETURNS jsonb
LANGUAGE plpgsql SECURITY INVOKER SET search_path = '' AS $$
DECLARE task public.ingestion_vector_cleanup%ROWTYPE;
BEGIN
    SELECT * INTO task FROM public.ingestion_vector_cleanup
    WHERE attempts < 6 AND available_at <= clock_timestamp()
    ORDER BY available_at,id LIMIT 1 FOR UPDATE SKIP LOCKED;
    IF NOT FOUND THEN RETURN NULL; END IF;
    UPDATE public.ingestion_vector_cleanup SET attempts = attempts + 1,
        available_at = clock_timestamp() + make_interval(secs => 30 * (1 << attempts))
    WHERE id = task.id RETURNING * INTO task;
    RETURN to_jsonb(task);
END;
$$;

CREATE FUNCTION public.ingestion_latest(p_user uuid, p_documents uuid[])
RETURNS TABLE (document_id uuid, stage text, error_code text)
LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $$
    SELECT DISTINCT ON (j.document_id) j.document_id, j.stage, j.error_details->>'code'
    FROM public.processing_jobs j JOIN public.documents d ON d.id = j.document_id
    WHERE j.user_id = p_user AND d.user_id = p_user AND j.job_type = 'ingestion'
      AND j.document_id = ANY(p_documents)
    ORDER BY j.document_id,(j.status IN ('queued','processing','retrying')) DESC,j.created_at DESC,j.id DESC;
$$;

REVOKE EXECUTE ON FUNCTION public.ingestion_enqueue(uuid,uuid,text,text,integer,text),
    public.ingestion_claim(integer,integer), public.ingestion_heartbeat(uuid,uuid,integer),
    public.ingestion_progress(uuid,uuid,text),
    public.ingestion_finish(uuid,uuid,jsonb,integer,jsonb,text,integer),
    public.ingestion_control(uuid,uuid,text,integer), public.ingestion_claim_cleanup(),
    public.ingestion_latest(uuid,uuid[])
FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.ingestion_enqueue(uuid,uuid,text,text,integer,text),
    public.ingestion_claim(integer,integer), public.ingestion_heartbeat(uuid,uuid,integer),
    public.ingestion_progress(uuid,uuid,text),
    public.ingestion_finish(uuid,uuid,jsonb,integer,jsonb,text,integer),
    public.ingestion_control(uuid,uuid,text,integer), public.ingestion_claim_cleanup(),
    public.ingestion_latest(uuid,uuid[])
TO service_role;

COMMIT;
