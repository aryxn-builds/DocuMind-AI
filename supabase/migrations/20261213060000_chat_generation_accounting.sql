begin;

create table public.generation_reservations (
    id uuid primary key,
    windows jsonb not null,
    expires_at timestamptz not null
);
create index generation_reservations_expiry on public.generation_reservations (expires_at);
alter table public.generation_reservations enable row level security;
revoke all on public.generation_reservations from public, anon, authenticated;
grant select, insert, delete on public.generation_reservations to service_role;

create function public.reserve_generation_resources(p_id uuid, p_items jsonb)
returns jsonb language plpgsql security invoker set search_path = '' as $$
declare
    outcome jsonb;
    reserved_windows jsonb;
    daily_denied boolean;
begin
    delete from public.generation_reservations where id in (
        select id from public.generation_reservations where expires_at < clock_timestamp()
        order by expires_at limit 24 for update skip locked
    );
    outcome := public.reserve_resources(p_items);
    if not (outcome->>'allowed')::boolean then
        -- The delegated call still holds the window locks in this transaction.
        select exists (
            select 1 from jsonb_to_recordset(p_items)
                as i(key text, period integer, units bigint, ceiling bigint)
            join public.resource_windows w on (w.resource_key, w.period_seconds) = (i.key, i.period)
            where i.period = 86400
              and (case when w.window_start = floor(extract(epoch from clock_timestamp()))::bigint / i.period * i.period
                   then w.used else 0 end) + i.units > i.ceiling
        ) into daily_denied;
        return outcome || jsonb_build_object('daily', daily_denied);
    end if;

    select jsonb_agg(jsonb_build_object('key', i.key, 'period', i.period,
                                       'start', w.window_start, 'units', i.units))
    into reserved_windows
    from jsonb_to_recordset(p_items) as i(key text, period integer, units bigint)
    join public.resource_windows w on (w.resource_key, w.period_seconds) = (i.key, i.period);
    insert into public.generation_reservations values (p_id, reserved_windows, clock_timestamp() + interval '10 minutes');
    return outcome;
end;
$$;

create function public.settle_generation_resources(p_id uuid, p_used integer, p_rejected boolean, p_dispatched boolean)
returns void language plpgsql security invoker set search_path = '' as $$
declare
    reserved_windows jsonb;
    item record;
begin
    if p_used is null or p_used not between 0 and 1000000 or p_rejected is null or p_dispatched is null
       or ((p_rejected or not p_dispatched) and p_used <> 0) then
        raise exception 'Invalid generation usage';
    end if;
    -- Deleting the receipt, adjusting the same window, and committing happen together.
    delete from public.generation_reservations where id = p_id and expires_at >= clock_timestamp()
    returning generation_reservations.windows into reserved_windows;
    if not found then return; end if;
    for item in select * from jsonb_to_recordset(reserved_windows)
        as i(key text, period integer, start bigint, units bigint)
        where not p_dispatched or i.key like 'ai:groq:%:tokens' order by key, period
    loop
        -- Groq charges prompt plus the completion allowance at admission against TPM.
        -- Keep that charge on accepted calls. Daily counters use observed usage.
        update public.resource_windows
        set used = used - item.units + case when item.period = 86400 or p_rejected or not p_dispatched then p_used
                                            else greatest(p_used, item.units) end
        where resource_key = item.key and period_seconds = item.period and window_start = item.start;
    end loop;
end;
$$;

create function public.persist_verified_chat_turn(
    p_user uuid, p_conversation uuid, p_turn uuid, p_question text,
    p_content text, p_metadata jsonb, p_citations jsonb
) returns void language plpgsql security invoker set search_path = '' as $$
declare
    first_question boolean;
begin
    perform 1 from public.conversations where id = p_conversation and user_id = p_user for update;
    if not found then raise exception 'Conversation unavailable'; end if;
    if p_question is null or char_length(p_question) not between 1 and 4000 then
        raise exception 'Invalid question';
    end if;
    select not exists (
        select 1 from public.messages where conversation_id = p_conversation and user_id = p_user and role = 'user'
    ) into first_question;
    insert into public.messages (id, conversation_id, user_id, role, content, created_at)
    values (p_turn, p_conversation, p_user, 'user', p_question, now() - interval '1 microsecond');
    perform public.persist_verified_answer(p_user, p_conversation, p_content, p_metadata, p_citations);
    update public.conversations set updated_at = greatest(updated_at, now()),
        title = case when not first_question then title when char_length(p_question) <= 40 then p_question
                     else left(p_question, 40) || '...' end
    where id = p_conversation and user_id = p_user;
end;
$$;

revoke execute on function public.reserve_generation_resources(uuid,jsonb),
    public.settle_generation_resources(uuid,integer,boolean,boolean),
    public.persist_verified_chat_turn(uuid,uuid,uuid,text,text,jsonb,jsonb) from public, anon, authenticated;
grant execute on function public.reserve_generation_resources(uuid,jsonb),
    public.settle_generation_resources(uuid,integer,boolean,boolean),
    public.persist_verified_chat_turn(uuid,uuid,uuid,text,text,jsonb,jsonb) to service_role;

commit;
