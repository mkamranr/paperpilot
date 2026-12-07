"""Application settings, loaded from environment variables (see .env.example)."""

from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    # --- Application ---
    app_name: str = "PaperPilot"
    app_env: Literal["development", "test", "production"] = "development"
    api_docs_enabled: bool | None = None  # Swagger UI + OpenAPI JSON; default: off in production
    app_debug: bool = False
    app_secret_key: SecretStr = SecretStr("change-me")
    app_base_url: str = "http://localhost:8080"
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:5173"]
    )

    # --- Data stores ---
    database_url: str = "postgresql+asyncpg://paperpilot:paperpilot@localhost:5432/paperpilot"
    redis_url: str = "redis://localhost:6379/0"
    qdrant_url: str = "http://localhost:6333"

    # --- Object storage: "local" (Docker volume) or "s3" (any S3-compatible store) ---
    storage_backend: Literal["local", "s3"] = "local"
    storage_local_path: str = "/data/documents"
    s3_endpoint_url: str | None = None  # e.g. http://minio:9000; None = AWS
    s3_region: str = "us-east-1"
    s3_access_key: SecretStr | None = None
    s3_secret_key: SecretStr | None = None
    s3_bucket: str = "paperpilot"

    # --- Auth ---
    access_token_ttl_minutes: int = 15
    refresh_token_ttl_days: int = 14
    jwt_algorithm: str = "HS256"
    jwt_issuer: str = "paperpilot"
    cookie_secure: bool = True
    require_email_verification: bool = False
    password_min_length: int = 10
    login_max_failures: int = 5
    login_lockout_minutes: int = 15
    email_token_ttl_hours: int = 24
    reset_token_ttl_minutes: int = 30

    # --- Rate limits (requests per window) ---
    rate_limit_enabled: bool = True
    rate_limit_auth_per_minute: int = 10
    rate_limit_upload_per_minute: int = 30  # upload requests per user
    rate_limit_ai_per_minute: int = 20  # chat questions + AI jobs (summary/compare/verify/extract)
    rate_limit_export_per_minute: int = 30  # report/extraction downloads per user

    # --- Usage quotas (workspace defaults; admins change them in the UI, per-user overrides) ---
    # 0 or empty = unlimited. Generous defaults for self-hosted installs.
    quota_storage_mb: int = 20480
    quota_documents: int = 10000
    quota_pages_per_month: int = 50000
    quota_ai_requests_per_day: int = 1000

    # --- Malware scanning (spec 11.2): off unless a scanner is configured ---
    malware_scanner: Literal["none", "clamav"] = "none"
    clamav_host: str = "clamav"
    clamav_port: int = 3310
    clamav_timeout_seconds: int = 60
    malware_scan_fail_closed: bool = True  # scanner unreachable -> reject the upload

    # --- Email (optional for self-hosted) ---
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_use_tls: bool = True
    smtp_from: str = "PaperPilot <no-reply@example.com>"

    # --- AI (never hardcoded; see docs/models.md) ---
    # AI_PROVIDER: ollama | vllm | openai_compatible (all spoken over the OpenAI-compatible API)
    #              external (a hosted API; requires ENABLE_EXTERNAL_AI=true)
    #              extractive_dev (model-free, quotes passages; development/tests only)
    ai_provider: str = "ollama"
    llm_base_url: str = "http://ollama:11434/v1"
    llm_api_key: SecretStr = SecretStr("local-development-key")
    llm_model: str = "qwen3:8b"
    llm_timeout_seconds: int = 600
    llm_max_retries: int = 2  # retried only before the first token arrives
    # Qwen3 and similar "thinking" models: ask for direct answers and strip any <think> block.
    llm_disable_thinking: bool = True
    max_context_tokens: int = 16000
    max_output_tokens: int = 3000
    default_temperature: float = 0.1

    # --- Retrieval for chat (RAG) ---
    reranker_enabled: bool = True
    # remote: inference service (default); lexical: model-free overlap scorer (tests only)
    reranker_provider: Literal["remote", "local", "lexical"] = "remote"
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    reranker_model_path: str | None = None  # defaults to {models_dir}/bge-reranker-v2-m3
    rag_candidates: int = 20  # hybrid-search hits sent to the reranker
    rag_top_k: int = 8  # passages given to the LLM
    rag_min_rerank_score: float = 0.05  # below this the evidence is "insufficient"
    rag_context_tokens: int = 6000  # budget for passages inside MAX_CONTEXT_TOKENS
    rag_history_turns: int = 4
    chat_messages_per_minute: int = 10
    # strict: sentences without a valid citation are flagged; no valid citation -> "not found"
    citation_mode: Literal["strict", "moderate"] = "strict"

    # --- Document comparison ---
    # contract (default) | conservative | lenient — see app/ai/comparison/severity.py
    comparison_severity_policy: Literal["contract", "conservative", "lenient"] = "contract"
    comparison_llm_enabled: bool = True
    comparison_llm_min_severity: Literal["low", "medium", "high", "critical"] = "medium"
    comparison_llm_max_items: int = 25  # cap on LLM-explained differences per comparison
    comparison_max_segments: int = 6000  # per document

    # --- Translation verification ---
    # Whether the embedding model maps Arabic and English into one space (BGE-M3 does). When
    # false, alignment relies on numbers, clause numbers and position only.
    embedding_cross_lingual: bool = True
    translation_llm_enabled: bool = True
    translation_llm_max_pairs: int = 40  # suspicious pairs + a sample of the least similar
    translation_suggestions: bool = True
    extraction_max_context_tokens: int = 6000  # document text sent to the model per extraction
    extraction_max_retries: int = 1  # re-asks when the JSON is invalid against the schema
    extraction_templates_dir: str | None = None  # extra/override JSON templates (admins)
    extraction_date_order: str = "DMY"  # how 03/04/2025 is read: DMY (UAE/UK) or MDY
    enable_external_ai: bool = False
    enable_telemetry: bool = False
    # Directory holding all model weights for offline installs (see scripts/download-models.sh).
    models_dir: str = "/models"

    # --- Embeddings ---
    # remote:  call the internal inference service (default in Docker Compose)
    # local:   load the model in-process (inference service itself, or single-process dev)
    # hashing: model-free lexical hashing — tests and CI only, refused in production
    embedding_provider: Literal["remote", "local", "hashing"] = "remote"
    embedding_model: str = "BAAI/bge-m3"
    embedding_model_path: str | None = None  # local directory; defaults to {models_dir}/bge-m3
    embedding_dimension: int = 1024
    embedding_device: str = "cpu"
    embedding_batch_size: int = 8
    embedding_max_length: int = 1024
    inference_url: str = "http://inference:8100"
    inference_api_key: SecretStr | None = None  # shared secret between API/workers and service
    inference_timeout_seconds: int = 120

    # --- Document parsing and OCR ---
    parser: Literal["auto", "docling", "basic"] = "auto"
    docling_artifacts_path: str | None = None  # defaults to {models_dir}/docling
    ocr_engine: Literal["auto", "paddleocr", "tesseract", "none"] = "auto"
    ocr_languages: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["ar", "en"])
    ocr_dpi: int = 300
    ocr_low_confidence: float = 0.70  # page/block confidence below this is flagged uncertain
    paddleocr_model_dir: str | None = None  # defaults to {models_dir}/paddleocr
    tesseract_cmd: str = "tesseract"

    # --- Chunking ---
    chunk_target_tokens: int = 800
    chunk_overlap_tokens: int = 120
    chunk_max_tokens: int = 1000

    # --- Vector index ---
    qdrant_api_key: SecretStr | None = None
    qdrant_collection: str = "paperpilot_documents"
    search_min_score: float = 0.0  # fused-score floor; tuned on the evaluation set

    # --- Limits ---
    max_upload_size_mb: int = 100
    max_pages_per_document: int = 500
    max_files_per_upload: int = 20
    max_concurrent_processing_per_user: int = 10

    # --- Background jobs ---
    # celery: jobs go to the worker containers (always in Docker/production).
    # inline: jobs run as background tasks inside the API process — single-process development
    #         without Redis/Celery only.
    job_dispatch: Literal["celery", "inline"] = "celery"
    job_max_attempts: int = 3
    job_stale_after_seconds: int = 600  # running job without heartbeat -> recovered
    job_queued_grace_seconds: int = 120  # queued job never picked up -> re-dispatched

    @field_validator("cors_origins", "ocr_languages", mode="before")
    @classmethod
    def _split_origins(cls, v: object) -> object:
        if isinstance(v, str) and not v.startswith("["):
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    def model_path(self, explicit: str | None, name: str) -> str:
        return explicit or f"{self.models_dir.rstrip('/')}/{name}"

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    def validate_for_production(self) -> None:
        """Refuse to start in production with insecure defaults."""
        if not self.is_production:
            return
        problems = []
        if (
            self.app_secret_key.get_secret_value() in {"change-me", ""}
            or len(self.app_secret_key.get_secret_value()) < 32
        ):
            problems.append("APP_SECRET_KEY must be set to a random value of 32+ characters")
        if self.app_debug:
            problems.append("APP_DEBUG must be false in production")
        if not self.cookie_secure:
            problems.append("COOKIE_SECURE must be true in production")
        if self.job_dispatch == "inline":
            problems.append("JOB_DISPATCH=inline is for single-process development only")
        if self.qdrant_url.startswith((":memory:", "path:")):
            problems.append("QDRANT_URL must point to a Qdrant server in production")
        if self.embedding_provider == "hashing":
            problems.append("EMBEDDING_PROVIDER=hashing is for tests only")
        if self.ai_provider == "extractive_dev":
            problems.append("AI_PROVIDER=extractive_dev is for development/tests only")
        if self.reranker_provider == "lexical":
            problems.append("RERANKER_PROVIDER=lexical is for tests only")
        if self.ai_provider == "external" and not self.enable_external_ai:
            problems.append("AI_PROVIDER=external requires ENABLE_EXTERNAL_AI=true")
        if problems:
            raise RuntimeError("Insecure production configuration: " + "; ".join(problems))


@lru_cache
def get_settings() -> Settings:
    return Settings()
