BEGIN;
DO $$
DECLARE
    scope text := gen_random_uuid()::text;
    owner_id uuid := gen_random_uuid();
    items jsonb;
    result jsonb;
    lease uuid := gen_random_uuid();
BEGIN
    IF has_function_privilege('authenticated','public.reserve_resources(jsonb)','execute')
       OR has_table_privilege('anon','public.resource_windows','select') THEN
        RAISE EXCEPTION 'Quota state must be backend-only';
    END IF;
    items := jsonb_build_array(jsonb_build_object('key',scope,'period',60,'units',1,'ceiling',1));
    result := public.reserve_resources(items);
    IF NOT (result->>'allowed')::boolean THEN RAISE EXCEPTION 'Initial reservation rejected'; END IF;
    result := public.reserve_resources(items || jsonb_build_array(
        jsonb_build_object('key',scope || ':second','period',60,'units',1,'ceiling',1)));
    IF (result->>'allowed')::boolean OR (result->>'retry_after')::integer NOT BETWEEN 1 AND 60
       OR EXISTS (SELECT FROM public.resource_windows WHERE resource_key = scope || ':second' AND used > 0) THEN
        RAISE EXCEPTION 'Atomic rejection or retry timing failed';
    END IF;
    IF NOT public.acquire_resource_stream(owner_id,lease,60,1,2) THEN
        RAISE EXCEPTION 'First stream should receive a lease';
    END IF;
    IF public.acquire_resource_stream(owner_id,gen_random_uuid(),60,1,2) THEN
        RAISE EXCEPTION 'Per-user active limit was exceeded';
    END IF;
    UPDATE public.resource_streams SET expires_at = now() - interval '1 second' WHERE id = lease;
    IF NOT public.acquire_resource_stream(owner_id,gen_random_uuid(),60,1,2) THEN
        RAISE EXCEPTION 'Expired lease was not reclaimed';
    END IF;
    RAISE NOTICE 'Resource admission transaction assertions passed';
END;
$$;
ROLLBACK;
