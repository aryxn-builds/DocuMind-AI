# DocuMind AI

DocuMind AI is a portfolio project for asking questions about text-based documents and verifying answers against the source pages.

**[Open DocuMind AI](https://documind-ai-alpha-six.vercel.app)**

## Hosted workspace

- **Accounts and documents.** Supabase Auth uses Cloudflare Turnstile and requires email confirmation. Verified accounts have a private document library. An operator-managed allowlist grants live uploads and AI access to eligible accounts.
- **Uploads.** Eligible accounts can upload text-based PDFs and DOCX files while the processing worker is online. The dashboard offers direct upload and reports processing status; the server checks worker availability automatically. Scanned PDFs that need OCR and standalone image uploads are outside the hosted ingestion scope.
- **Chat and citations.** The workspace streams answers about a ready document, links evidence back to source pages, and restores saved conversations. Live generation requires explicit authorization to send the question, relevant prior questions, and selected excerpts with filenames and page references to Groq. Revoking authorization stops future inference and preserves saved answers.
- **Account isolation.** Supabase row-level security, API ownership checks, private Storage, expiring signed URLs, and Qdrant tenant filters restrict access to an account's own data.

## Deployed architecture

| Layer | Deployment |
| --- | --- |
| Web | Next.js App Router on Vercel |
| API | FastAPI on Render, serving authenticated HTTP requests and server-sent events |
| Identity, data, and files | Supabase Auth, PostgreSQL, and private Storage. Confirmation email uses configured SMTP. |
| Ingestion | An operator-run Python worker claims durable PostgreSQL jobs, extracts native document text, and computes BGE embeddings. |
| Retrieval and generation | Qdrant Cloud stores tenant-scoped vectors. FastAPI retrieves page-aware evidence and calls Groq for authorized live answers. |

## Free-tier limits

Render may take time to start after inactivity. Uploads pause when the worker is offline. Upload volume, stored documents, concurrent streams, and inference are capped. The inference budget is shared, with a separate per-account limit. Email delivery is also rate limited.

[Free-tier notes](docs/FREE_TIER_LIMITS.md) · [API routes](docs/API_SPEC.md#implemented-routes) · [Ingestion design](docs/INGESTION_ARCHITECTURE.md)

## Local development

The frontend is in `apps/web`, FastAPI and the ingestion worker are in `apps/api`, and database migrations are in `supabase/migrations`. Use [the environment template](.env.example) and your own isolated development services. Run `npm ci` and `npm run dev` in `apps/web`. The frontend build uses `npm run build`. API and worker configuration are described in the [architecture notes](docs/ARCHITECTURE.md).
