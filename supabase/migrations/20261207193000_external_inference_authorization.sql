BEGIN;

CREATE TABLE public.external_inference_authorizations (
    user_id uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    policy_version text NOT NULL CHECK (char_length(policy_version) BETWEEN 1 AND 64),
    authorized boolean NOT NULL,
    changed_at timestamptz NOT NULL
);
ALTER TABLE public.external_inference_authorizations ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.external_inference_authorizations FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE ON public.external_inference_authorizations TO service_role;

COMMIT;
