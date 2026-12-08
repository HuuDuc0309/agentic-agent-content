"""Embedding provider: HTTP client for ``inference-service`` ``POST /embed``."""

from typing import Protocol

import httpx
from contracts.api import EmbedRequest, EmbedResponse

from footage_service.config import Settings

INTERNAL_TOKEN_HEADER = "X-Internal-Service-Token"


class EmbeddingUnavailableError(RuntimeError):
    """Raised when ``inference-service`` is unreachable or returns a bad payload."""


class EmbeddingProvider(Protocol):
    async def embed_query(self, texts: list[str]) -> list[list[float]]: ...

    async def embed_passage(self, texts: list[str]) -> list[list[float]]: ...


class HttpEmbeddingProvider:
    """Calls ``POST {inference_service_url}/embed`` with the internal service token."""

    def __init__(
        self,
        settings: Settings,
        *,
        timeout_s: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._timeout_s = timeout_s
        self._base_url = settings.inference_service_url.rstrip("/")
        self._transport = transport
        self._client = client
        self._owns_client = client is None

    def _http_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout_s),
                transport=self._transport,
            )
        return self._client

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    async def embed_query(self, texts: list[str]) -> list[list[float]]:
        return await self._embed(texts, kind="query")

    async def embed_passage(self, texts: list[str]) -> list[list[float]]:
        return await self._embed(texts, kind="passage")

    async def _embed(self, texts: list[str], *, kind: str) -> list[list[float]]:
        if not texts:
            return []

        payload = EmbedRequest(
            texts=texts,
            kind=kind,
            model=self._settings.embedding_model,
            dimensions=self._settings.embedding_dim,
        )
        headers = {INTERNAL_TOKEN_HEADER: self._settings.internal_service_token}
        url = f"{self._base_url}/embed"

        try:
            response = await self._http_client().post(
                url, json=payload.model_dump(mode="json"), headers=headers
            )
        except httpx.TimeoutException as exc:
            raise EmbeddingUnavailableError("inference-service embedding timed out") from exc
        except httpx.HTTPError as exc:
            raise EmbeddingUnavailableError(
                f"inference-service embedding request failed: {exc}"
            ) from exc

        if response.status_code >= 400:
            raise EmbeddingUnavailableError(
                f"inference-service embedding returned HTTP {response.status_code}"
            )

        try:
            parsed = EmbedResponse.model_validate(response.json())
        except ValueError as exc:
            raise EmbeddingUnavailableError(
                "inference-service embedding returned an invalid payload"
            ) from exc

        if len(parsed.vectors) != len(texts):
            raise EmbeddingUnavailableError(
                "inference-service embedding returned an unexpected number of vectors: "
                f"expected {len(texts)}, got {len(parsed.vectors)}"
            )
        for vector in parsed.vectors:
            if len(vector) != self._settings.embedding_dim:
                raise EmbeddingUnavailableError(
                    "inference-service embedding dimension mismatch: "
                    f"expected {self._settings.embedding_dim}, got {len(vector)}"
                )
        return parsed.vectors