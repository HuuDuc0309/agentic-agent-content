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

    # --- MVP 2 Inference & Embedding Gateway ---
    inference_service_url: str = "http://inference-service:8003"
    embedding_model: str = "gemini/gemini-embedding-001"
    embedding_dim: int = 1024

    # --- MVP 2 Footage Search Engine ---
    engine_impl: str = "hybrid"  # hybrid | v0
    template_variant: str = "natural"  # natural | labeled
    rerank_model: str = ""

    # --- MVP 2 LLM (Normalizer, canonicalize, Rerank B) ---
    anthropic_base_url: str = ""
    anthropic_api_key: str = ""
    llm_fast_model: str = "high"
    llm_strong_model: str = "high"

    # --- MVP 2 feature flags ---
    enable_multi_query: bool = False
    enable_rerank_a: bool = False
    enable_rerank_b: bool = False
    enable_visual_verify: bool = False
    enable_vlm_suggest: bool = False
    enable_image_channel: bool = False

    # --- MVP 2 fusion weights & ranking params ---
    w_dense_main: float = 1.0
    w_dense_alt: float = 0.6
    w_sparse_en: float = 0.5
    w_sparse_orig: float = 0.3
    rrf_k: int = 60
    rerank_a_alpha: float = 0.7

    # --- MVP 2 timeouts & budget ---
    normalize_timeout_ms: int = 1500
    probe_timeout_ms: int = 1500
    rerank_b_timeout_ms: int = 6000
    visual_verify_timeout_ms: int = 10000
    visual_verify_auto_limit: int = 10
    llm_cost_cap_per_search_usd: float = 0.05


@lru_cache
def get_settings() -> Settings:
    return Settings()
