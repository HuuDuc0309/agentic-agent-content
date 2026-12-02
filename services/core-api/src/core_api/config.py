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
    service_name: str = "core-api"
    core_api_port: int = 8000

    database_url: str = "postgresql+asyncpg://postgres:postgres@postgres:5432/ai_content"
    internal_service_token: str = "dev-internal-service-token-change-me"

    agent_service_url: str = "http://agent-service:8001"
    footage_service_url: str = "http://footage-service:8002"

    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    minio_bucket_proxy: str = "footage-proxy"
    mock_ai_asset_uri: str = "s3://footage-proxy/mock/placeholder.mp4"
    default_footage_language: str = "vi"

    internal_http_timeout_s: float = 10.0
    agent_sse_connect_timeout_s: float = 10.0
    agent_sse_read_timeout_s: float = 180.0
    recent_messages_limit: int = 20

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
