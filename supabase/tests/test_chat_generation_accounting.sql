begin;

do $$
declare
    items jsonb := '[
      {"key":"ai:groq:fixture:requests","period":60,"units":1,"ceiling":24},
      {"key":"ai:groq:fixture:requests","period":86400,"units":1,"ceiling":20},
      {"key":"ai:groq:fixture:tokens","period":60,"units":4771,"ceiling":6400},
      {"key":"ai:groq:fixture:tokens","period":86400,"units":4771,"ceiling":32000}
    ]';
    first uuid := gen_random_uuid();
    next_id uuid := gen_random_uuid();
    outcome jsonb;
    owner uuid := gen_random_uuid();
    other_owner uuid := gen_random_uuid();
    conversation uuid := gen_random_uuid();
    question_id uuid := gen_random_uuid();
begin
    assert not has_function_privilege('authenticated', 'public.reserve_generation_resources(uuid,jsonb)', 'execute');
    assert not has_function_privilege('anon', 'public.settle_generation_resources(uuid,integer,boolean,boolean)', 'execute');
    assert not has_function_privilege('authenticated', 'public.persist_verified_chat_turn(uuid,uuid,uuid,text,text,jsonb,jsonb)', 'execute');
    assert (public.reserve_generation_resources(first, items)->>'allowed')::boolean;
    outcome := public.reserve_generation_resources(next_id, items);
    assert not (outcome->>'allowed')::boolean and not (outcome->>'daily')::boolean;
    assert not exists (select 1 from public.generation_reservations where id = next_id);

    perform public.settle_generation_resources(first, 0, true, true);
    perform public.settle_generation_resources(first, 0, true, true);
    assert (select sum(used) from public.resource_windows where resource_key = 'ai:groq:fixture:tokens') = 0;
    assert (select sum(used) from public.resource_windows where resource_key = 'ai:groq:fixture:requests') = 2;

    assert (public.reserve_generation_resources(next_id, items)->>'allowed')::boolean;
    perform public.settle_generation_resources(next_id, 500, false, true);
    assert (select used from public.resource_windows where resource_key = 'ai:groq:fixture:tokens' and period_seconds = 60) = 4771;
    assert (select used from public.resource_windows where resource_key = 'ai:groq:fixture:tokens' and period_seconds = 86400) = 500;
    outcome := public.reserve_generation_resources(gen_random_uuid(), jsonb_set(items, '{1,ceiling}', '2'));
    assert not (outcome->>'allowed')::boolean and (outcome->>'daily')::boolean;

    assert (public.reserve_generation_resources(first, replace(items::text, 'fixture', 'revoked')::jsonb)->>'allowed')::boolean;
    perform public.settle_generation_resources(first, 0, false, false);
    assert (select sum(used) from public.resource_windows where resource_key like 'ai:groq:revoked:%') = 0;

    assert (public.reserve_generation_resources(first, replace(items::text, 'fixture', 'expired')::jsonb)->>'allowed')::boolean;
    update public.resource_windows set window_start = window_start + 60, used = 120
    where resource_key = 'ai:groq:expired:tokens' and period_seconds = 60;
    perform public.settle_generation_resources(first, 0, true, true);
    assert (select used from public.resource_windows where resource_key = 'ai:groq:expired:tokens' and period_seconds = 60) = 120;

    insert into auth.users(id, email) values (owner, 'chat-quota-a@example.invalid'), (other_owner, 'chat-quota-b@example.invalid');
    insert into public.conversations(id, user_id, title) values (conversation, owner, 'Fixture');
    begin
        perform public.persist_verified_chat_turn(other_owner, conversation, question_id, 'Foreign question',
            'Foreign answer', '{}', '[]');
        raise exception 'foreign turn accepted';
    exception when raise_exception then
        if sqlerrm <> 'Conversation unavailable' then raise; end if;
    end;
    begin
        perform public.persist_verified_chat_turn(owner, conversation, question_id, 'Question',
            'An answer with stale evidence', '{}', jsonb_build_array(jsonb_build_object(
                'document_id', gen_random_uuid(), 'chunk_id', gen_random_uuid(), 'page_number', 2,
                'excerpt', 'Stale snippet', 'relevance_score', 0.9)));
        raise exception 'stale citation accepted';
    exception when raise_exception then
        if sqlerrm <> 'Verified evidence unavailable' then raise; end if;
    end;
    assert not exists (select 1 from public.messages where conversation_id = conversation);
    perform public.persist_verified_chat_turn(owner, conversation, question_id, 'Question',
        'No evidence found.', '{}', '[]');
    assert (select array_agg(role::text order by created_at) from public.messages where conversation_id = conversation)
        = array['user','assistant'];
end;
$$;

rollback;
