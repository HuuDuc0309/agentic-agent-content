"""Rerank provider (Rerank A). MVP 2 keeps rerank behind ``ENABLE_RERANK_A``."""

from typing import Protocol

import httpx
from contracts.api import RerankRequest, RerankResponse

from footage_service.config import Settings
from footage_service.providers.embedding import INTERNAL_TOKEN_HEADER


class RerankUnavailableError(RuntimeError):
    """Raised when reranking cannot run (flag off, 501, timeout, bad payload)."""


class RerankProvider(Protocol):
    async def rerank(self, query: str, documents: list[str]) -> list[float]: ...


class NoopRerankProvider:
    """Default provider: no reranker configured, so the search pipeline skips Rerank A."""

    async def rerank(self, query: str, documents: list[str]) -> list[float]:
        raise RerankUnavailableError("Rerank A is disabled (ENABLE_RERANK_A=false)")


class HttpRerankProvider:
    """Calls ``POST {inference_service_url}/rerank``.

    ``inference-service`` returns ``501`` while no reranker model is configured;
    that is reported as ``RerankUnavailableError`` so the caller degrades softly.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        timeout_s: float = 6.0,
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

    async def rerank(self, query: str, documents: list[str]) -> list[float]:
        if not documents:
            return []

        payload = RerankRequest(
            query=query,
            documents=documents,
            model=self._settings.rerank_model or None,
        )
        headers = {INTERNAL_TOKEN_HEADER: self._settings.internal_service_token}
        url = f"{self._base_url}/rerank"

        try:
            response = await self._http_client().post(
                url, json=payload.model_dump(mode="json"), headers=headers
            )
        except httpx.TimeoutException as exc:
            raise RerankUnavailableError("inference-service rerank timed out") from exc
        except httpx.HTTPError as exc:
            raise RerankUnavailableError(
                f"inference-service rerank request failed: {exc}"
            ) from exc

        if response.status_code == 501:
            raise RerankUnavailableError("inference-service rerank is not configured (501)")
        if response.status_code >= 400:
            raise RerankUnavailableError(
                f"inference-service rerank returned HTTP {response.status_code}"
            )

        try:
            parsed = RerankResponse.model_validate(response.json())
        except ValueError as exc:
            raise RerankUnavailableError(
                "inference-service rerank returned an invalid payload"
            ) from exc

        if len(parsed.scores) != len(documents):
            raise RerankUnavailableError(
                "inference-service rerank returned an unexpected number of scores: "
                f"expected {len(documents)}, got {len(parsed.scores)}"
            )
        return parsed.scores