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
    service_name: str = "inference-service"

    inference_service_port: int = 8003
    internal_service_token: str = "dev-internal-service-token-change-me"

    embedding_provider_base_url: str = "http://160.187.229.104:20128/v1"
    embedding_api_key: str = ""
    embedding_model: str = "gemini/gemini-embedding-001"
    embedding_dim: int = 1024
    embedding_timeout_s: float = 15.0
    embedding_batch_size: int = 32

    rerank_model: str = ""

    def embeddings_url(self) -> str:
        """Build the OpenAI-compatible embeddings URL without doubling `/v1`.

        `EMBEDDING_PROVIDER_BASE_URL` may or may not already include `/v1`
        (the documented default does include it).
        """
        base = self.embedding_provider_base_url.rstrip("/")
        if base.endswith("/v1"):
            return f"{base}/embeddings"
        return f"{base}/v1/embeddings"


@lru_cache
def get_settings() -> Settings:
    return Settings()