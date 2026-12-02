from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    service_name: str = "agent-service"
    app_env: str = "development"
    log_level: str = "INFO"

    agent_service_port: int = 8001
    internal_service_token: str = "dev-internal-service-token-change-me"

    database_url: str = "postgresql+asyncpg://postgres:postgres@postgres:5432/ai_content"
    core_api_url: str = "http://core-api:8000"
    core_api_timeout_s: float = 10.0

    anthropic_api_key: str = ""
    claude_model: str = "claude-opus-5-5"
    agent_workspaces_root: Path = Path("/data/workspaces")
    agent_max_turns: int = 12


@lru_cache
def get_settings() -> Settings:
    return Settings()
