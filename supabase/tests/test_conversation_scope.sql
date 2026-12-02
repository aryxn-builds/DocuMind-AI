BEGIN;

DO $$
DECLARE
    owner_id uuid := gen_random_uuid();
    other_id uuid := gen_random_uuid();
    document uuid := gen_random_uuid();
    conversation uuid := gen_random_uuid();
BEGIN
    INSERT INTO auth.users (id, email, raw_user_meta_data) VALUES
        (owner_id, 'scope-owner@example.test', '{}'),
        (other_id, 'scope-other@example.test', '{}');
    INSERT INTO public.documents (id, user_id, title, original_filename, file_path, file_type, file_size_bytes)
    VALUES (document, owner_id, 'Synthetic document', 'fixture.pdf', 'fixture.pdf', 'application/pdf', 100);

    SET LOCAL ROLE service_role;
    INSERT INTO public.conversations (id, user_id, document_id)
    VALUES (conversation, owner_id, document);
    INSERT INTO public.conversations (user_id) VALUES (other_id);
    BEGIN
        INSERT INTO public.conversations (user_id, document_id) VALUES (other_id, document);
        RAISE EXCEPTION 'Service role accepted a mismatched document owner';
    EXCEPTION WHEN foreign_key_violation THEN
        NULL;
    END;
    RESET ROLE;

    PERFORM set_config('request.jwt.claims', json_build_object('sub', other_id)::text, true);
    SET LOCAL ROLE authenticated;
    BEGIN
        INSERT INTO public.conversations (user_id, document_id) VALUES (other_id, document);
        RAISE EXCEPTION 'Authenticated role accepted a mismatched document owner';
    EXCEPTION WHEN foreign_key_violation THEN
        NULL;
    END;
    RESET ROLE;

    DELETE FROM public.documents WHERE id = document;
    IF NOT EXISTS (
        SELECT 1 FROM public.conversations WHERE id = conversation AND user_id = owner_id AND document_id IS NULL
    ) THEN
        RAISE EXCEPTION 'Deleting a document must preserve the caller’s conversation';
    END IF;
END;
$$;

ROLLBACK;
