begin;
set local lock_timeout = '3s';

create schema ocr_canary;
revoke all on schema ocr_canary from public, anon, authenticated, service_role;

-- An empty policy table is disabled. A run is provisioned exactly once by an operator.
create table ocr_canary.policy (
    singleton boolean primary key default true check (singleton),
    tenant uuid not null references auth.users(id),
    worker uuid not null references auth.users(id),
    enabled boolean not null default false,
    opens_at timestamptz not null,
    closes_at timestamptz not null,
    document_limit integer not null default 8 check (document_limit between 1 and 8),
    attempt_limit integer not null default 12 check (attempt_limit between 1 and 12),
    chat_limit integer not null default 8 check (chat_limit between 1 and 8),
    wake_limit integer not null default 24 check (wake_limit between 1 and 24),
    wake_count integer not null default 0 check (wake_count between 0 and 24),
    last_wake timestamptz not null default '-infinity',
    endpoint_secret uuid,
    signing_secret uuid,
    protection_secret uuid,
    timeout_document uuid,
    check (tenant <> worker and closes_at > opens_at and closes_at <= opens_at + interval '40 minutes')
);

create table ocr_canary.documents (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null,
    title text not null check (char_length(title) between 1 and 100),
    mime text not null check (mime in ('application/pdf','application/vnd.openxmlformats-officedocument.wordprocessingml.document')),
    size_bytes integer not null check (size_bytes between 1 and 2097152),
    sha256 text not null check (sha256 ~ '^[0-9a-f]{64}$'),
    status text not null default 'uploading' check (status in
        ('uploading','queued','processing','ready','failed','cancelled','deleting','deleted')),
    stage text,
    due_at timestamptz not null default clock_timestamp(),
    active_attempt uuid,
    lease_until timestamptz,
    tries integer not null default 0,
    cleanup_tries integer not null default 0,
    fault_used boolean not null default false,
    generation uuid,
    pages integer,
    chunks jsonb,
    last_answer jsonb,
    created_at timestamptz not null default clock_timestamp(),
    object_path text generated always as (owner_id::text || '/' || id::text ||
        case when mime = 'application/pdf' then '/document.pdf' else '/document.docx' end) stored unique
);

create table ocr_canary.attempts (
    id uuid primary key default gen_random_uuid(),
    document_id uuid not null references ocr_canary.documents(id),
    cleanup boolean not null,
    slot_until timestamptz not null
);

create table ocr_canary.questions (
    id uuid primary key default gen_random_uuid(),
    document_id uuid not null references ocr_canary.documents(id),
    generation uuid not null,
    created_at timestamptz not null default clock_timestamp(),
    sent boolean not null default false,
    answered boolean not null default false
);

create table ocr_canary.fixtures (
    sha256 text primary key check (sha256 ~ '^[0-9a-f]{64}$'),
    mime text not null check (mime in ('application/pdf','application/vnd.openxmlformats-officedocument.wordprocessingml.document')),
    size_bytes integer not null check (size_bytes between 1 and 2097152)
);

alter table ocr_canary.policy enable row level security;
alter table ocr_canary.documents enable row level security;
alter table ocr_canary.attempts enable row level security;
alter table ocr_canary.questions enable row level security;
alter table ocr_canary.fixtures enable row level security;
revoke all on all tables in schema ocr_canary from public, anon, authenticated, service_role;

create function ocr_canary.active() returns ocr_canary.policy
language sql volatile set search_path = '' as $$
    select p from ocr_canary.policy p
    where p.enabled and clock_timestamp() >= p.opens_at and clock_timestamp() < p.closes_at
$$;

create function public.ocr_canary_session() returns boolean
language sql volatile security definer set search_path = '' as $$
    select coalesce(auth.uid() = (ocr_canary.active()).tenant, false)
$$;

create function public.ocr_canary_reserved_principal() returns boolean
language sql stable security definer set search_path = '' as $$
    select exists (select 1 from ocr_canary.policy where auth.uid() in (tenant,worker))
$$;

create policy ocr_canary_exclude_existing_documents on public.documents as restrictive for all to authenticated
    using (not (select public.ocr_canary_reserved_principal()))
    with check (not (select public.ocr_canary_reserved_principal()));
create policy ocr_canary_exclude_existing_jobs on public.processing_jobs as restrictive for all to authenticated
    using (not (select public.ocr_canary_reserved_principal()))
    with check (not (select public.ocr_canary_reserved_principal()));
create policy ocr_canary_exclude_existing_chunks on public.document_chunks as restrictive for all to authenticated
    using (not (select public.ocr_canary_reserved_principal()))
    with check (not (select public.ocr_canary_reserved_principal()));

create function public.ocr_canary_object_access(p_bucket text, p_path text, p_action text) returns boolean
language sql volatile security definer set search_path = '' as $$
    select p_bucket = 'documind-ocr-canary' and exists (
        select 1 from ocr_canary.active() p
        join ocr_canary.documents d on d.owner_id = p.tenant and d.object_path = p_path
        where (auth.uid() = p.tenant and ((p_action = 'insert' and d.status = 'uploading')
                or (p_action = 'read' and d.status = 'ready')))
           or (auth.uid() = p.worker and (
                (p_action = 'read' and d.status = 'processing' and d.lease_until > clock_timestamp())
                or (p_action in ('read','delete') and d.status = 'deleting' and exists (
                    select 1 from ocr_canary.attempts a where a.id = d.active_attempt and a.cleanup
                      and a.slot_until > clock_timestamp()))))
    )
$$;

create policy ocr_canary_bucket_read on storage.objects for select to authenticated
    using (public.ocr_canary_object_access(bucket_id, name, 'read'));
create policy ocr_canary_bucket_insert on storage.objects for insert to authenticated
    with check (public.ocr_canary_object_access(bucket_id, name, 'insert'));
create policy ocr_canary_bucket_delete on storage.objects for delete to authenticated
    using (public.ocr_canary_object_access(bucket_id, name, 'delete'));

-- Restrictive policies also protect the namespace from any broader existing allow policy.
create policy ocr_canary_boundary_read on storage.objects as restrictive for select to anon, authenticated
    using (case when bucket_id = 'documind-ocr-canary' then public.ocr_canary_object_access(bucket_id, name, 'read')
                else not (select public.ocr_canary_reserved_principal()) end);
create policy ocr_canary_boundary_insert on storage.objects as restrictive for insert to anon, authenticated
    with check (case when bucket_id = 'documind-ocr-canary' then public.ocr_canary_object_access(bucket_id, name, 'insert')
                     else not (select public.ocr_canary_reserved_principal()) end);
create policy ocr_canary_boundary_delete on storage.objects as restrictive for delete to anon, authenticated
    using (case when bucket_id = 'documind-ocr-canary' then public.ocr_canary_object_access(bucket_id, name, 'delete')
                else not (select public.ocr_canary_reserved_principal()) end);
create policy ocr_canary_boundary_update on storage.objects as restrictive for update to anon, authenticated
    using (bucket_id <> 'documind-ocr-canary' and not (select public.ocr_canary_reserved_principal()))
    with check (bucket_id <> 'documind-ocr-canary' and not (select public.ocr_canary_reserved_principal()));

create function public.ocr_canary_browser(p_action text, p_document uuid default null, p_data jsonb default '{}')
returns jsonb language plpgsql volatile security definer set search_path = '' as $$
declare
    p ocr_canary.policy;
    d ocr_canary.documents;
    question_id uuid;
begin
    if not public.ocr_canary_session() then raise insufficient_privilege; end if;
    select * into p from ocr_canary.policy where singleton for update;
    if auth.uid() is distinct from p.tenant or not public.ocr_canary_session() then raise insufficient_privilege; end if;

    if p_action = 'list' then
        return (select coalesce(jsonb_agg(jsonb_build_object('id',id,'title',title,'mime',mime,
            'status',status,'stage',stage,'pages',pages,'answer',last_answer) order by created_at desc),'[]')
            from ocr_canary.documents where owner_id = p.tenant and status not in ('deleting','deleted'));
    elsif p_action = 'reserve' then
        if (select count(*) from ocr_canary.documents where owner_id = p.tenant) >= p.document_limit
            or not exists (select 1 from ocr_canary.fixtures f where f.sha256=p_data->>'sha256'
                and f.mime=p_data->>'mime' and f.size_bytes=(p_data->>'bytes')::integer) then
            return null;
        end if;
        insert into ocr_canary.documents (owner_id,title,mime,size_bytes,sha256)
        values (p.tenant,p_data->>'title',p_data->>'mime',(p_data->>'bytes')::integer,p_data->>'sha256') returning * into d;
        return jsonb_build_object('id',d.id,'path',d.object_path);
    end if;

    select * into d from ocr_canary.documents where id = p_document and owner_id = p.tenant for update;
    if not found then return null; end if;
    case p_action
        when 'enqueue' then
            if d.status = 'uploading' and exists (select 1 from storage.objects
                where bucket_id = 'documind-ocr-canary' and name = d.object_path and owner_id = p.tenant::text
                  and metadata->>'size' = d.size_bytes::text and metadata->>'mimetype' = d.mime) then
                update ocr_canary.documents set status = 'queued' where id = d.id;
                return 'true';
            end if;
        when 'cancel' then
            if d.status in ('uploading','queued','processing') then
                update ocr_canary.documents set status='cancelled',stage=null,lease_until=null where id=d.id;
                return 'true';
            end if;
        when 'delete' then
            if d.status not in ('deleting','deleted') then
                update ocr_canary.documents set status='deleting',stage=null,lease_until=null,
                    generation=null,chunks=null,last_answer=null,due_at=clock_timestamp() where id=d.id;
            end if;
            return 'true';
        when 'preview' then
            if d.status = 'ready' and d.mime = 'application/pdf' then
                return jsonb_build_object('path',d.object_path);
            end if;
        when 'chat' then
            if d.status = 'ready' and (select count(*) from ocr_canary.questions) < p.chat_limit
                and not exists (select 1 from ocr_canary.questions where created_at > clock_timestamp() - interval '65 seconds') then
                insert into ocr_canary.questions(document_id,generation) values (d.id,d.generation) returning id into question_id;
                return jsonb_build_object('id',question_id);
            end if;
        else raise invalid_parameter_value;
    end case;
    return null;
end
$$;

create function public.ocr_canary_worker(p_action text, p_document uuid default null,
    p_attempt uuid default null, p_data jsonb default '{}')
returns jsonb language plpgsql volatile security definer set search_path = '' as $$
declare
    p ocr_canary.policy := ocr_canary.active();
    d ocr_canary.documents;
    a ocr_canary.attempts;
    q ocr_canary.questions;
    at_time timestamptz;
    is_cleanup boolean;
begin
    if p.worker is null or auth.uid() is distinct from p.worker then raise insufficient_privilege; end if;
    if p_action = 'claim' then
        select * into p from ocr_canary.policy where singleton for update skip locked;
        if not found or auth.uid() is distinct from (ocr_canary.active()).worker then return null; end if;
        at_time := clock_timestamp();
        if p.closes_at <= at_time + interval '155 seconds'
            or exists(select 1 from ocr_canary.attempts where slot_until > at_time) then return null; end if;

        select * into d from ocr_canary.documents where owner_id=p.tenant and status='deleting'
            and due_at <= at_time and cleanup_tries < 3 order by created_at limit 1 for update skip locked;
        is_cleanup := found;
        if not is_cleanup then
            update ocr_canary.documents set status='failed',stage=null,lease_until=null
                where owner_id=p.tenant and status='processing' and lease_until <= at_time and tries >= 3;
            if (select count(*) from ocr_canary.attempts where not cleanup) >= p.attempt_limit then return null; end if;
            select * into d from ocr_canary.documents where owner_id=p.tenant and due_at <= at_time and tries < 3
                and (status='queued' or (status='processing' and lease_until <= at_time))
                order by created_at limit 1 for update skip locked;
            if not found then return null; end if;
        end if;
        insert into ocr_canary.attempts(document_id,cleanup,slot_until)
            values(d.id,is_cleanup,at_time+interval '155 seconds') returning * into a;
        update ocr_canary.documents set active_attempt=a.id,lease_until=at_time+interval '45 seconds',
            status=case when is_cleanup then 'deleting' else 'processing' end,
            stage=case when is_cleanup then null else 'starting' end,
            tries=tries+case when is_cleanup then 0 else 1 end,
            cleanup_tries=cleanup_tries+case when is_cleanup then 1 else 0 end,
            due_at=case when is_cleanup then at_time+interval '3 minutes' else due_at end,
            fault_used=fault_used or coalesce(not is_cleanup and p.timeout_document=d.id,false) where id=d.id;
        return jsonb_build_object('document_id',d.id,'job_id',d.id,'user_id',d.owner_id,'file_type',d.mime,
            'file_path',d.object_path,'file_size_bytes',d.size_bytes,'sha256',d.sha256,'attempt_id',a.id,
            'title',d.title,'cleanup',is_cleanup,'timeout',coalesce(not is_cleanup and not d.fault_used
                and p.timeout_document=d.id,false));
    end if;

    select * into p from ocr_canary.policy where singleton for share;
    if auth.uid() is distinct from (ocr_canary.active()).worker then raise insufficient_privilege; end if;
    select * into d from ocr_canary.documents where id=p_document and owner_id=p.tenant for update;
    if not found then return null; end if;
    if p_action in ('chat_read','chat_save') then
        select * into q from ocr_canary.questions where id=p_attempt and document_id=d.id and generation=d.generation
            and created_at > clock_timestamp()-interval '2 minutes' for update;
        if not found or d.status <> 'ready' or q.answered then return null; end if;
        if p_action = 'chat_read' and not q.sent then
            update ocr_canary.questions set sent=true where id=q.id;
            return jsonb_build_object('user_id',d.owner_id,'generation',d.generation,'chunks',d.chunks);
        elsif p_action = 'chat_save' and q.sent and octet_length(p_data::text) <= 8192 then
            update ocr_canary.questions set answered=true where id=q.id;
            update ocr_canary.documents set last_answer=p_data where id=d.id;
            return 'true';
        end if;
        return null;
    end if;

    if p_attempt is null or d.active_attempt is distinct from p_attempt then return null; end if;
    select * into a from ocr_canary.attempts where id=p_attempt and document_id=d.id and slot_until > clock_timestamp();
    if not found then return null; end if;
    if p_action = 'release' then
        update ocr_canary.attempts set slot_until=clock_timestamp() where id=a.id;
        return 'true';
    elsif a.cleanup and d.status='deleting' and p_action='removed' then
        if exists (select 1 from storage.objects where bucket_id='documind-ocr-canary' and name=d.object_path) then
            return null;
        end if;
        update ocr_canary.documents set status='deleted',lease_until=null,stage=null where id=d.id;
        return 'true';
    end if;
    if a.cleanup or d.status <> 'processing' or d.lease_until <= clock_timestamp() then return null; end if;
    case p_action
        when 'heartbeat' then
            update ocr_canary.documents set lease_until=least(a.slot_until,clock_timestamp()+interval '45 seconds') where id=d.id;
        when 'progress' then
            if p_data->>'stage' not in ('downloading','parsing','enriching','chunking','summarizing','embedding','indexing','persisting')
                or p_data->>'stage' is null then return null; end if;
            update ocr_canary.documents set stage=p_data->>'stage' where id=d.id;
        when 'finish' then
            if not coalesce((p_data->>'pages')::integer between 1 and 10, false)
                or jsonb_typeof(p_data->'chunks') is distinct from 'array'
                or octet_length((p_data->'chunks')::text) > 524288 then return null; end if;
            if jsonb_array_length(p_data->'chunks') not between 1 and 256 or exists (
                select 1 from jsonb_array_elements(p_data->'chunks') as c
                where not coalesce(char_length(c->>'content_preview') between 1 and 1200,false)
                   or (d.mime='application/pdf' and not coalesce((c->>'page_number')::integer between 1 and (p_data->>'pages')::integer,false))
            ) then return null; end if;
            update ocr_canary.documents set status='ready',stage=null,lease_until=null,generation=a.id,
                pages=(p_data->>'pages')::integer,chunks=p_data->'chunks' where id=d.id;
        when 'failure' then
            update ocr_canary.documents set status=case when p_data->>'retry'='true' and d.tries<3 then 'queued' else 'failed' end,
                stage=null,lease_until=null,due_at=clock_timestamp()+make_interval(secs=>60*d.tries) where id=d.id;
        else raise invalid_parameter_value;
    end case;
    return 'true';
end
$$;

revoke execute on function public.ocr_canary_session(),public.ocr_canary_object_access(text,text,text),
    public.ocr_canary_reserved_principal(),
    public.ocr_canary_browser(text,uuid,jsonb),public.ocr_canary_worker(text,uuid,uuid,jsonb) from public,anon,service_role;
grant execute on function public.ocr_canary_session(),public.ocr_canary_browser(text,uuid,jsonb),
    public.ocr_canary_worker(text,uuid,uuid,jsonb) to authenticated;
-- Anonymous Storage policies must be able to evaluate their restrictive predicate.
grant execute on function public.ocr_canary_object_access(text,text,text),public.ocr_canary_reserved_principal()
    to anon,authenticated;

commit;
