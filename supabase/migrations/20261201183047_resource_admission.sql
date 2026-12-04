BEGIN;
CREATE TABLE public.resource_windows (
    resource_key text NOT NULL,
    period_seconds integer NOT NULL CHECK (period_seconds IN (60,86400)),
    window_start bigint NOT NULL,
    used bigint NOT NULL CHECK (used >= 0),
    PRIMARY KEY (resource_key,period_seconds)
);
ALTER TABLE public.resource_windows ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.resource_windows FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE ON public.resource_windows TO service_role;

CREATE FUNCTION public.reserve_resources(p_items jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY INVOKER SET search_path = '' AS $$
DECLARE
    item record;
    epoch_seconds bigint;
    window_start_at bigint;
    current_used bigint;
    retry_seconds integer := 0;
    near_limit boolean := false;
BEGIN
    IF jsonb_typeof(p_items) IS DISTINCT FROM 'array' OR jsonb_array_length(p_items) NOT BETWEEN 1 AND 12 THEN
        RAISE EXCEPTION 'Invalid reservation';
    END IF;
    IF (SELECT count(DISTINCT (x.key,x.period)) FROM jsonb_to_recordset(p_items) AS x(key text, period integer))
        <> jsonb_array_length(p_items) THEN
        RAISE EXCEPTION 'Duplicate reservation item';
    END IF;
    FOR item IN SELECT * FROM jsonb_to_recordset(p_items)
        AS x(key text, period integer, units bigint, ceiling bigint) ORDER BY key,period LOOP
        IF item.key IS NULL OR length(item.key) > 180 OR item.period IS NULL OR item.period NOT IN (60,86400)
           OR item.units IS NULL OR item.units NOT BETWEEN 1 AND 1000000000000
           OR item.ceiling IS NULL OR item.ceiling NOT BETWEEN 1 AND 1000000000000 THEN
            RAISE EXCEPTION 'Invalid reservation item';
        END IF;
        INSERT INTO public.resource_windows VALUES (item.key,item.period,0,0)
        ON CONFLICT DO NOTHING;
        PERFORM 1 FROM public.resource_windows w WHERE w.resource_key = item.key
            AND w.period_seconds = item.period FOR UPDATE;
    END LOOP;
    epoch_seconds := floor(extract(epoch from clock_timestamp()));
    FOR item IN SELECT * FROM jsonb_to_recordset(p_items)
        AS x(key text, period integer, units bigint, ceiling bigint) LOOP
        window_start_at := epoch_seconds / item.period * item.period;
        SELECT CASE WHEN w.window_start = window_start_at THEN w.used ELSE 0 END INTO current_used
        FROM public.resource_windows w WHERE w.resource_key = item.key AND w.period_seconds = item.period;
        IF current_used + item.units > item.ceiling THEN
            retry_seconds := greatest(retry_seconds,(window_start_at + item.period - epoch_seconds)::integer);
        END IF;
        near_limit := near_limit OR current_used + item.units >= item.ceiling * 0.8;
    END LOOP;
    IF retry_seconds > 0 THEN
        RETURN jsonb_build_object('allowed',false,'retry_after',retry_seconds);
    END IF;
    FOR item IN SELECT * FROM jsonb_to_recordset(p_items)
        AS x(key text, period integer, units bigint, ceiling bigint) LOOP
        window_start_at := epoch_seconds / item.period * item.period;
        UPDATE public.resource_windows w SET window_start = window_start_at,
            used = CASE WHEN w.window_start = window_start_at THEN w.used ELSE 0 END + item.units
        WHERE w.resource_key = item.key AND w.period_seconds = item.period;
    END LOOP;
    RETURN jsonb_build_object('allowed',true,'near_limit',near_limit);
END;
$$;
REVOKE EXECUTE ON FUNCTION public.reserve_resources(jsonb) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.reserve_resources(jsonb) TO service_role;

CREATE TABLE public.resource_streams (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL,
    expires_at timestamptz NOT NULL
);
ALTER TABLE public.resource_streams ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.resource_streams FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, DELETE ON public.resource_streams TO service_role;

CREATE FUNCTION public.acquire_resource_stream(p_user uuid, p_id uuid, p_seconds integer,
    p_user_limit integer, p_global_limit integer) RETURNS boolean
LANGUAGE plpgsql SECURITY INVOKER SET search_path = '' AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('documind.streams',0));
    DELETE FROM public.resource_streams WHERE expires_at <= clock_timestamp();
    IF (SELECT count(*) FROM public.resource_streams WHERE user_id = p_user) >= p_user_limit
       OR (SELECT count(*) FROM public.resource_streams) >= p_global_limit THEN
        RETURN false;
    END IF;
    INSERT INTO public.resource_streams VALUES (p_id,p_user,clock_timestamp() + make_interval(secs => p_seconds));
    RETURN true;
END;
$$;
REVOKE EXECUTE ON FUNCTION public.acquire_resource_stream(uuid,uuid,integer,integer,integer)
    FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.acquire_resource_stream(uuid,uuid,integer,integer,integer) TO service_role;

CREATE FUNCTION public.create_budgeted_upload(p_document jsonb,p_user_limit integer,p_bytes_limit bigint)
RETURNS boolean LANGUAGE plpgsql SECURITY INVOKER SET search_path = '' AS $$
DECLARE
    tenant uuid := (p_document->>'user_id')::uuid;
    file_bytes bigint := (p_document->>'file_size_bytes')::bigint;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('documind.storage',0));
    IF (SELECT count(*) FROM public.documents WHERE user_id = tenant) >= p_user_limit OR
       (SELECT coalesce(sum(file_size_bytes),0) FROM public.documents) + file_bytes > p_bytes_limit THEN
        RETURN false;
    END IF;
    INSERT INTO public.documents (id,user_id,title,original_filename,file_path,file_type,file_size_bytes)
    VALUES ((p_document->>'id')::uuid,tenant,p_document->>'title',p_document->>'original_filename',
        p_document->>'file_path',p_document->>'file_type',file_bytes);
    RETURN true;
END;
$$;
REVOKE EXECUTE ON FUNCTION public.create_budgeted_upload(jsonb,integer,bigint) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.create_budgeted_upload(jsonb,integer,bigint) TO service_role;
COMMIT;
