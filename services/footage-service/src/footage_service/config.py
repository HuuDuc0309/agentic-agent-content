from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    log_level: str = "INFO"
    service_name: str = "footage-service"

    internal_service_token: str = "dev-internal-service-token-change-me"

    database_url: str = "postgresql+asyncpg://postgres:postgres@postgres:5432/ai_content"
    rabbitmq_url: str = "amqp://guest:guest@rabbitmq:5672/"

    minio_endpoint: str = "http://minio:9000"
    minio_public_endpoint: str = "http://localhost:9000"
    minio_access_key: str = "minioadmin"
    minio_secret_key: str = "minioadmin"
    minio_region: str = "us-east-1"
    minio_bucket_raw: str = "footage-raw"
    minio_bucket_proxy: str = "footage-proxy"
    minio_bucket_thumb: str = "footage-thumb"
    minio_bucket_exports: str = "exports"

    footage_service_url: str = "http://footage-service:8002"
    footage_service_port: int = 8002
    presign_expiry_seconds: int = 3600
    default_footage_language: str = "vi"


@lru_cache
def get_settings() -> Settings:
    return Settings()
