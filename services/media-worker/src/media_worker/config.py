from pathlib import Path

from contracts.events import INDEX_RETRY_BACKOFFS_S, MAX_INGEST_RETRIES
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration for media-worker loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    log_level: str = "INFO"

    internal_service_token: str = "dev-internal-service-token-change-me"

    rabbitmq_url: str = "amqp://guest:guest@rabbitmq:5672/"
    rabbitmq_connect_retry_delay_s: float = Field(default=3.0, gt=0.0)
    rabbitmq_connect_max_attempts: int = Field(default=30, ge=1)

    minio_endpoint: str = "http://minio:9000"
    minio_access_key: str = "minioadmin"
    minio_secret_key: str = "minioadmin"
    minio_region: str = "us-east-1"
    minio_bucket_raw: str = "footage-raw"
    minio_bucket_proxy: str = "footage-proxy"
    minio_bucket_thumb: str = "footage-thumb"

    media_worker_prefetch: int = Field(default=2, ge=1)
    media_worker_max_retries: int = Field(default=MAX_INGEST_RETRIES, ge=0)
    # One initial attempt plus one retry per configured backoff (default 10s/60s/300s).
    media_worker_index_retry_backoffs_s: list[float] = Field(
        default_factory=lambda: list(INDEX_RETRY_BACKOFFS_S)
    )
    temp_work_dir: Path = Path("/tmp/media-worker")

    footage_service_url: str = "http://footage-service:8002"
    callback_timeout_s: float = Field(default=10.0, gt=0.0)
    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"
