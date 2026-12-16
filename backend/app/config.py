"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic_settings import BaseSettings, SettingsConfigDict


_HERE = Path(__file__).resolve()
_PROJECT_ROOT = (
    _HERE.parents[2]
    if len(_HERE.parents) > 2 and (_HERE.parents[2] / "backend").exists()
    else _HERE.parents[1]
)
_ROOT_ENV = _PROJECT_ROOT / ".env"


class Settings(BaseSettings):
    """Typed runtime settings for Practice Desk API and background worker."""

    app_env: str = "development"
    app_name: str = "Practice Desk"
    log_level: str = "INFO"

    database_url: str = "postgresql+psycopg2://postgres:postgres@localhost:5432/practicedesk"
    redis_url: str = "redis://localhost:6379/0"

    jwt_secret_key: str = "dev-only-change-me-32-character-minimum-secret"
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = 720

    storage_backend: str = "local"  # local | s3
    local_storage_path: str = "./storage"
    s3_bucket: str = ""
    s3_region: str = "us-east-1"
    s3_endpoint_url: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""

    max_upload_size_mb: int = 25
    max_pdfs_per_workspace: int = 50
    worker_max_retries: int = 3
    worker_retry_base_seconds: int = 2
    worker_per_tenant_concurrency: int = 2
    embedded_worker: bool = False
    low_memory_mode: bool = False
    embedding_model: str = ""
    ocr_confidence_threshold: float = 0.62

    retrieval_config_version: str = "hybrid-bm25-bge-small-v1"
    cache_ttl_seconds: int = 300
    cache_max_entries: int = 500

    llm_provider: str = "none"  # none | gemini | openai
    llm_api_key: str = ""
    llm_model: str = ""

    cors_origins: str = "http://localhost:3000"

    model_config = SettingsConfigDict(
        env_file=str(_ROOT_ENV) if _ROOT_ENV.exists() else ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    @property
    def storage_root(self) -> Path:
        p = Path(self.local_storage_path)
        if not p.is_absolute():
            p = _PROJECT_ROOT / p
        return p.resolve()

    @property
    def cors_origin_list(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings singleton."""
    return Settings()
