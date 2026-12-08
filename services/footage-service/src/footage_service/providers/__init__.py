"""Provider interfaces for model-backed dependencies.

``footage-service`` never talks to a model vendor directly outside these
adapters: embedding/rerank go through ``inference-service`` over HTTP and LLM
calls go through the Anthropic Messages API. Every provider raises a typed
``ProviderUnavailableError`` subclass so the search pipeline can degrade
gracefully (TDD §8.13).
"""

from footage_service.providers.embedding import (
    EmbeddingProvider,
    EmbeddingUnavailableError,
    HttpEmbeddingProvider,
)
from footage_service.providers.llm import (
    AnthropicLLMProvider,
    LLMJsonResult,
    LLMProvider,
    LLMUnavailableError,
)
from footage_service.providers.rerank import (
    HttpRerankProvider,
    NoopRerankProvider,
    RerankProvider,
    RerankUnavailableError,
)

__all__ = [
    "AnthropicLLMProvider",
    "EmbeddingProvider",
    "EmbeddingUnavailableError",
    "HttpEmbeddingProvider",
    "HttpRerankProvider",
    "LLMJsonResult",
    "LLMProvider",
    "LLMUnavailableError",
    "NoopRerankProvider",
    "RerankProvider",
    "RerankUnavailableError",
]