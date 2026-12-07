"""
DocuMind AI — FastAPI Configuration.

All settings are loaded from environment variables (via .env file in development).
Never hardcode secrets here.
"""

from typing import Literal
from uuid import UUID
from urllib.parse import urlsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


MAX_BGE_BETA_USERS = 5


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --------------------------------------------------
    # Application
    # --------------------------------------------------
    app_name: str = "DocuMind AI"
    app_version: str = "0.1.0"
    debug: bool = False

    # --------------------------------------------------
    # CORS
    # --------------------------------------------------
    backend_cors_origins: list[str] = Field(
        default=["http://localhost:3000"],
        description="JSON list of exact browser origins.",
    )

    @field_validator("backend_cors_origins")
    @classmethod
    def validate_browser_origins(cls, origins: list[str]) -> list[str]:
        for value in origins:
            origin = urlsplit(value)
            if (
                origin.scheme not in {"http", "https"}
                or not origin.hostname
                or origin.username is not None
                or origin.path
                or origin.query
                or origin.fragment
                or "*" in value
                or any(character.isspace() for character in value)
                or value != f"{origin.scheme}://{origin.netloc}"
            ):
                raise ValueError("CORS origins must be exact HTTP or HTTPS origins.")
            _ = origin.port  # Parsing rejects invalid or out-of-range ports.
        return origins

    # --------------------------------------------------
    # Supabase
    # --------------------------------------------------
    supabase_url: str = Field(default="", description="Supabase project URL.")
    supabase_jwt_issuer: str | None = Field(default=None, description="Explicit issuer for split local networking.")
    backend_pool_size: int = Field(default=12, ge=1, le=64)
    request_io_slots: int = Field(default=12, ge=1, le=64)
    chat_stream_slots: int = Field(default=12, ge=1, le=64)
    query_cache_entries: int = Field(default=128, ge=0, le=1024)
    query_cache_ttl_seconds: int = Field(default=180, ge=1, le=900)
    query_cache_valkey_url: str = ""
    provider_slots: int = Field(default=4, ge=1, le=32)
    embedding_slots: int = Field(default=4, ge=1, le=32)
    quota_enabled: bool = False
    request_limits: dict[str, tuple[int, int]] = Field(default_factory=lambda: {
        "chat": (12, 60), "search": (30, 120), "upload": (6, 30),
        "register": (12, 60), "retry": (6, 30),
    })
    daily_upload_bytes_per_user: int = Field(default=100 * 1024**2, ge=1)
    stored_documents_per_user: int = Field(default=50, ge=1)
    declared_storage_global_bytes: int = Field(default=500 * 1024**2, ge=1)
    global_active_streams: int = Field(default=12, ge=1, le=64)
    user_active_streams: int = Field(default=2, ge=1, le=32)
    provider_free_budgets: dict[str, dict[str, int]] = Field(default_factory=dict)
    chat_deadline_seconds: int = Field(default=45, ge=1, le=180)
    generation_route_timeout_seconds: float = Field(default=12, gt=0, le=60)
    generation_repair_timeout_seconds: float = Field(default=6, gt=0, le=15)
    generation_output_tokens: int = Field(default=2500, ge=128, le=8192)
    generation_input_bytes: int = Field(default=48000, ge=8000, le=200000)
    supabase_anon_key: str = Field(default="", description="Supabase anon/public key.")
    supabase_service_role_key: str = Field(
        default="",
        description="Supabase service role key (server-side only).",
    )
    database_url: str = Field(default="", description="PostgreSQL connection string.")

    # --------------------------------------------------
    # Qdrant
    # --------------------------------------------------
    qdrant_url: str = Field(default="http://localhost:6333", description="Qdrant server URL.")
    qdrant_api_key: str = Field(default="", description="Qdrant API key (optional for local dev).")

    # --------------------------------------------------
    # LLM Providers
    # --------------------------------------------------
    groq_api_key: str = Field(default="", description="Groq API key.")
    gemini_api_key: str = Field(default="", description="Google Gemini API key.")
    ollama_base_url: str = Field(
        default="http://localhost:11434",
        description="Ollama server base URL.",
    )

    # --------------------------------------------------
    # AI Configuration
    # --------------------------------------------------
    default_llm_provider: str = Field(
        default="groq",
        description="Approved chat provider: groq | gemini.",
    )
    default_embedding_model: str = Field(
        default="BAAI/bge-small-en-v1.5",
        description="Sentence Transformers model for embeddings.",
    )
    default_vision_provider: str = Field(
        default="gemini",
        description="Vision provider: gemini | ollama.",
    )
    gemini_vision_model: str = Field(
        default="gemini-3.8-flash",
        description="Gemini model for vision enrichment.",
    )
    groq_model: str = Field(
        default="qwen/qwen3.8-27b",
        description="Groq model ID for chat completions.",
    )
    groq_fallback_model: str = Field(
        default="",
        description="Secondary Groq model ID if primary is unavailable.",
    )
    gemini_chat_model: str = Field(
        default="gemini-3.8-flash",
        description="Gemini model ID for chat completions (fallback LLM).",
    )
    gemini_fallback_model: str = Field(
        default="",
        description="Secondary Gemini model ID if primary is unavailable.",
    )
    max_pages: int = Field(default=500, description="Document page limit.")
    max_vision_calls_per_doc: int = Field(default=20, description="Gemini budget per document.")
    processing_timeout_seconds: int = Field(default=300, ge=1)
    legacy_ingestion_enabled: bool = False
    ingestion_execution_mode: Literal["dedicated_worker", "disabled"] = "disabled"
    allow_legacy_model_pipeline: bool = False
    embedding_provider: Literal["gemini", "bge"] = "gemini"
    bge_artifact_dir: str = "/opt/bge"
    bge_allow_uploads: bool = False
    bge_allow_chat: bool = False
    bge_canary_users: set[UUID] = Field(default_factory=set)
    groq_document_scope: Literal["disabled", "synthetic_canary", "authorized_documents"] = "disabled"

    concurrent_processing_limit: int = Field(default=1, ge=1, le=4)
    ingestion_user_concurrency: int = Field(default=1, ge=1, le=4)
    ingestion_max_retries: int = Field(default=3, ge=0, le=10)
    ingestion_retry_initial_seconds: int = Field(default=10, ge=1, le=86400)
    ingestion_retry_max_seconds: int = Field(default=300, ge=1, le=86400)
    ingestion_lease_seconds: int = Field(default=60, ge=15, le=600)
    ingestion_poll_seconds: float = Field(default=2, gt=0, le=60)
    ingestion_idle_poll_seconds: float = Field(default=30, ge=2, le=300)
    ingestion_shutdown_seconds: int = Field(default=20, ge=0, le=120)
    min_image_size_px: int = Field(default=100, description="Skip images smaller than this.")
    embedding_batch_size: int = Field(default=100, ge=1, le=100)

    # --------------------------------------------------
    # Langfuse (Observability)
    # --------------------------------------------------
    langfuse_public_key: str = Field(default="", description="Langfuse public key.")
    langfuse_secret_key: str = Field(default="", description="Langfuse secret key.")
    langfuse_host: str = Field(
        default="https://cloud.langfuse.com",
        description="Langfuse host URL.",
    )

    # --------------------------------------------------
    # Upload Limits
    # --------------------------------------------------
    max_file_size_mb: int = Field(default=25, ge=1)
    allowed_file_types: str = Field(
        default="application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document,image/png,image/jpeg",
        description="Comma-separated list of allowed MIME types.",
    )

    def bge_beta_includes(self, user_id: str | None) -> bool:
        return (0 < len(self.bge_canary_users) <= MAX_BGE_BETA_USERS
                and user_id is not None and UUID(user_id) in self.bge_canary_users)


# Singleton settings instance — import this everywhere.
settings = Settings()
