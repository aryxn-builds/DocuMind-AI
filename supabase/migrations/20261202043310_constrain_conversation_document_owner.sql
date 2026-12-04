-- A new conversation must reference a document belonging to the same user.
-- NOT VALID protects new links and permits a separately reviewed legacy repair.
CREATE UNIQUE INDEX documents_id_user_id_key ON public.documents (id, user_id);

ALTER TABLE public.conversations
  ADD CONSTRAINT conversations_document_owner_fkey
  FOREIGN KEY (document_id, user_id) REFERENCES public.documents (id, user_id)
  ON DELETE SET NULL (document_id)
  NOT VALID;
