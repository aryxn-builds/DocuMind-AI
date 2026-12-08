"""Current, server-owned permission to send document evidence to Groq."""

from datetime import UTC, datetime

from app.core.backend_io import backend_client
from app.core.config import settings
from app.repositories import job_repository

POLICY_VERSION = "groq-document-inference-v1"
POLICY_NOTICE = (
    "When you ask for an answer, DocuMind sends your question, relevant questions from the "
    "conversation, and selected document excerpts with filenames and page references to Groq "
    "for external inference. Authorize only documents you may share for this purpose. You can "
    "revoke authorization at any time. Revocation stops future Groq requests and does not "
    "recall data already sent or remove saved answers."
)
TABLE = "external_inference_authorizations"


def eligible(user_id: str) -> bool:
    return (settings.embedding_provider == "bge" and settings.bge_allow_chat
            and settings.quota_enabled and settings.groq_document_scope == "authorized_documents"
            and job_repository.bge_member(user_id))


def authorization_state(user_id: str) -> tuple[bool, bool]:
    records = (backend_client().table(TABLE).select("policy_version,authorized")
               .eq("user_id", user_id).limit(1).execute().data)
    if not records or not records[0]["authorized"]:
        return False, False
    return records[0]["policy_version"] == POLICY_VERSION, True


def permits_inference(user_id: str | None) -> bool:
    return bool(user_id and eligible(user_id) and authorization_state(user_id)[0])


def save_authorization(user_id: str, authorized: bool) -> None:
    backend_client().table(TABLE).upsert({
        "user_id": user_id,
        "policy_version": POLICY_VERSION,
        "authorized": authorized,
        "changed_at": datetime.now(UTC).isoformat(),
    }, on_conflict="user_id").execute()
