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
    # Short timeout for ``probe_footage`` so a slow footage search never hangs
    # the chat turn (TDD MVP-2 §10.2).
    probe_timeout_s: float = 5.0

    anthropic_api_key: str = ""
    anthropic_base_url: str = "http://160.187.229.104:20128/v1"
    claude_model: str = "VIP"
    # Single shared agent workspace. The user owns and edits its contents
    # (CLAUDE.md, .claude/skills/, scratch/); the service only refreshes
    # context/ from the current project. See agent_service.workspace.
    agent_workspace_dir: Path = Path("/data/agent_content_workspace")
    agent_max_turns: int = 12


@lru_cache
def get_settings() -> Settings:
    return Settings()
