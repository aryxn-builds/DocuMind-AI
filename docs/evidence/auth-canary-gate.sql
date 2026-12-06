-- Review and install only for the controlled external-email acceptance window.
-- Installation alone leaves the gate empty and denies all registrations if attached.
begin;
set local lock_timeout = '3s';

create schema documind_auth_canary;
revoke all on schema documind_auth_canary from public, anon, authenticated;

create table documind_auth_canary.allowed_email (
    email_sha256 bytea primary key check (pg_catalog.octet_length(email_sha256) = 32),
    issued_at timestamptz not null default pg_catalog.statement_timestamp(),
    expires_at timestamptz not null,
    check (expires_at > issued_at and expires_at <= issued_at + interval '30 minutes')
);
revoke all on documind_auth_canary.allowed_email from public, anon, authenticated;
grant usage on schema documind_auth_canary to supabase_auth_admin;
grant select on documind_auth_canary.allowed_email to supabase_auth_admin;

create function documind_auth_canary.before_user_created(event jsonb)
returns jsonb
language sql
stable
security invoker
set search_path = ''
as $$
    select case when
        event #>> '{user,app_metadata,provider}' = 'email'
        and event #>> '{user,is_anonymous}' is distinct from 'true'
        and exists (
            select 1 from documind_auth_canary.allowed_email as allow
            where allow.email_sha256 = pg_catalog.sha256(pg_catalog.convert_to(
                    pg_catalog.lower(pg_catalog.btrim(event #>> '{user,email}')), 'UTF8'))
              and allow.issued_at <= pg_catalog.statement_timestamp()
              and allow.expires_at > pg_catalog.statement_timestamp()
        )
    then '{}'::jsonb
    else '{"error":{"http_code":403,"message":"Signups are currently restricted."}}'::jsonb
    end;
$$;
revoke all on function documind_auth_canary.before_user_created(jsonb) from public, anon, authenticated;
grant execute on function documind_auth_canary.before_user_created(jsonb) to supabase_auth_admin;
commit;
