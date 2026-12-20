"""Application settings, loaded from environment variables (see .env.example)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_JWT_SECRET = "change-me-in-env"  # noqa: S105 - placeholder, rejected in production
BACKEND_DIR = Path(__file__).resolve().parents[2]

# The chunks.embedding column is vector(512); every embedder must produce this many dimensions.
EMBEDDING_DIM = 512


class Settings(BaseSettings):
    # Empty values (e.g. "ANTHROPIC_API_KEY=" copied from .env.example) mean "not set".
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", env_ignore_empty=True
    )

    app_env: Literal["development", "test", "production"] = "development"
    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/ragkb"
    test_database_url: str | None = None

    jwt_secret: SecretStr = SecretStr(DEFAULT_JWT_SECRET)
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = Field(default=30, ge=1, le=24 * 60)
    cors_origins: list[str] = ["http://localhost:5173"]
    login_rate_limit_per_minute: int = Field(default=5, ge=1, le=1000)
    # Proxies in front of the API that append to X-Forwarded-For (see app/core/client_ip.py).
    # 0 ignores the header. Set it only to the number of proxies the deployment really has.
    trusted_proxy_hops: int = Field(default=0, ge=0, le=5)

    # Read-only guest access for a public demo (off by default). The guest signs in as an
    # existing least-privilege member and can only read, plus ask questions that are not stored.
    guest_demo_enabled: bool = False
    guest_demo_email: str = "reader@demo.local"
    guest_rate_limit_per_minute: int = Field(default=20, ge=1, le=1000)

    # Storage: content-addressed, write-once, outside any web root.
    storage_dir: Path = BACKEND_DIR / "data" / "files"

    # Upload and parsing limits
    max_upload_mb: int = Field(default=20, ge=1, le=200)
    max_pages_per_document: int = Field(default=500, ge=1)
    max_chunks_per_document: int = Field(default=5000, ge=1)
    max_docx_zip_entries: int = Field(default=2000, ge=10)
    max_docx_uncompressed_mb: int = Field(default=100, ge=1)
    parse_timeout_seconds: int = Field(default=120, ge=5)
    uploads_per_hour: int = Field(default=60, ge=1)
    malware_scanner: Literal["none", "clamd"] = "none"
    clamd_host: str = "localhost"
    clamd_port: int = 3310
    ocr_provider: Literal["none"] = "none"

    # Chunking defaults for a new workspace's first index configuration
    default_chunk_size_chars: int = Field(default=800, ge=100, le=8000)
    default_chunk_overlap_chars: int = Field(default=120, ge=0, le=4000)

    # Retrieval
    embedding_provider: Literal["hash", "voyage"] = "hash"
    voyage_api_key: SecretStr | None = None
    voyage_embedding_model: str = "voyage-3.5-lite"
    rerank_provider: Literal["none", "voyage"] = "none"
    voyage_rerank_model: str = "rerank-2.5-lite"
    default_top_k: int = Field(default=5, ge=1, le=20)
    min_retrieval_score: float = Field(default=0.12, ge=0.0, le=1.0)

    # Answering
    answer_provider: Literal["extractive", "anthropic"] = "extractive"
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-opus-5-5"
    anthropic_max_tokens: int = Field(default=2048, ge=256, le=16000)
    max_question_chars: int = Field(default=1000, ge=10, le=10000)
    chat_per_minute: int = Field(default=20, ge=1)
    daily_token_budget: int = Field(default=200_000, ge=0)
    llm_input_usd_per_mtok: float | None = None
    llm_output_usd_per_mtok: float | None = None
    log_content: bool = False  # log questions and passages; off by default

    # Ingestion worker
    worker_poll_seconds: float = Field(default=1.0, gt=0, le=60)
    worker_lease_seconds: int = Field(default=300, ge=10, le=3600)
    worker_max_attempts: int = Field(default=3, ge=1, le=10)

    retention_days: int | None = None
    demo_password: SecretStr | None = None
    log_level: str = "INFO"

    @field_validator("database_url", "test_database_url")
    @classmethod
    def _psycopg_driver(cls, url: str | None) -> str | None:
        """Hosted Postgres (e.g. Neon) hands out postgres:// URLs; use the psycopg 3 driver."""
        if url is None:
            return None
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url[len(prefix) :]
        return url

    @model_validator(mode="after")
    def _production_guard(self) -> "Settings":
        """Refuse to start a production instance with development-grade settings."""
        if self.app_env == "production":
            value = self.jwt_secret.get_secret_value()
            if value == DEFAULT_JWT_SECRET or len(value) < 32:
                raise ValueError("JWT_SECRET must be a random value of at least 32 characters")
            if "*" in self.cors_origins:
                raise ValueError("CORS_ORIGINS must list explicit origins in production")
        if self.default_chunk_overlap_chars >= self.default_chunk_size_chars:
            raise ValueError("DEFAULT_CHUNK_OVERLAP_CHARS must be smaller than the chunk size")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
