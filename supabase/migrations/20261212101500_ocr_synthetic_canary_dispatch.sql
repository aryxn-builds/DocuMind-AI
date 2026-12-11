begin;

-- The migration creates no schedule and the policy has no enabled row.
create function ocr_canary.dispatch() returns bigint
language plpgsql volatile security definer set search_path = '' as $$
declare
    p ocr_canary.policy;
    at_time timestamptz := clock_timestamp();
    endpoint text;
    signing_key text;
    protection_key text;
    stamp text;
    request_id bigint;
begin
    select * into p from ocr_canary.policy where singleton and enabled and opens_at <= at_time
        and closes_at > at_time + interval '155 seconds' and wake_count < wake_limit
        and last_wake <= at_time - interval '1 minute' for update skip locked;
    if not found or exists (select 1 from ocr_canary.attempts where slot_until > at_time) then return null; end if;
    if not exists (select 1 from ocr_canary.documents where owner_id=p.tenant and due_at <= at_time
        and ((status='deleting' and cleanup_tries < 3) or ((status='queued' or
            (status='processing' and lease_until <= at_time)) and tries < 3 and
            (select count(*) from ocr_canary.attempts where not cleanup) < p.attempt_limit))) then return null; end if;

    select decrypted_secret into endpoint from vault.decrypted_secrets where id=p.endpoint_secret;
    select decrypted_secret into signing_key from vault.decrypted_secrets where id=p.signing_secret;
    select decrypted_secret into protection_key from vault.decrypted_secrets where id=p.protection_secret;
    if endpoint is null or endpoint !~ '^https://documind-ocr-fluid-qualification-[a-z0-9-]+\.vercel\.app/api/canary[?]action=wake$'
        or signing_key is null or length(signing_key) < 32
        or protection_key is null or length(protection_key) < 16 then return null; end if;
    stamp := floor(extract(epoch from at_time))::bigint::text;
    select net.http_post(url := endpoint, timeout_milliseconds := 155000, headers := jsonb_build_object(
        'Content-Type','application/json',
        'X-Vercel-Protection-Bypass', protection_key,
        'X-DocuMind-Timestamp',stamp,'X-DocuMind-Signature',encode(extensions.hmac(
            convert_to(stamp || ':documind-ocr-canary','UTF8'),convert_to(signing_key,'UTF8'),'sha256'),'hex')
    )) into request_id;
    update ocr_canary.policy set wake_count=wake_count+1,last_wake=at_time where singleton;
    return request_id;
end
$$;

revoke execute on function ocr_canary.dispatch() from public,anon,authenticated,service_role;

commit;
