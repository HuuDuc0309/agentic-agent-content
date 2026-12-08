import logging
from typing import Any

import httpx
from contracts.api import EmbedRequest, EmbedResponse
from contracts.enums import ErrorCode

from inference_service.config import Settings

logger = logging.getLogger(__name__)


class InferenceError(Exception):
    """Domain error translated into a contracts.errors.ErrorResponse by main.py."""

    def __init__(
        self,
        *,
        code: ErrorCode,
        status_code: int,
        message: str,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.message = message


class EmbeddingClient:
    """Async client for an OpenAI-compatible `POST /v1/embeddings` endpoint."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    def _http_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self._settings.embedding_timeout_s),
                transport=self._transport,
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def embed(self, request: EmbedRequest) -> EmbedResponse:
        model = request.model or self._settings.embedding_model
        dimensions = request.dimensions or self._settings.embedding_dim
        batch_size = max(1, self._settings.embedding_batch_size)

        vectors: list[list[float]] = []
        usage_tokens = 0
        response_model = model

        for start in range(0, len(request.texts), batch_size):
            chunk = request.texts[start : start + batch_size]
            payload = {
                "model": model,
                "input": chunk,
                "dimensions": dimensions,
            }
            data = await self._post_embeddings(payload)
            vectors.extend(
                self._extract_vectors(
                    data,
                    expected_count=len(chunk),
                    dimensions=dimensions,
                )
            )

            usage = data.get("usage") or {}
            usage_tokens += int(usage.get("total_tokens") or usage.get("prompt_tokens") or 0)
            response_model = str(data.get("model") or response_model)

        return EmbedResponse(
            vectors=vectors,
            model=response_model,
            dim=dimensions,
            usage_tokens=usage_tokens,
        )

    async def _post_embeddings(self, payload: dict[str, Any]) -> dict[str, Any]:
        headers: dict[str, str] = {}
        if self._settings.embedding_api_key:
            headers["Authorization"] = f"Bearer {self._settings.embedding_api_key}"

        url = self._settings.embeddings_url()
        try:
            response = await self._http_client().post(url, json=payload, headers=headers)
        except httpx.TimeoutException as exc:
            raise InferenceError(
                code=ErrorCode.DEPENDENCY_TIMEOUT,
                status_code=504,
                message="Embedding provider timed out",
            ) from exc
        except httpx.HTTPError as exc:
            raise InferenceError(
                code=ErrorCode.UPSTREAM_UNAVAILABLE,
                status_code=503,
                message=f"Embedding provider request failed: {exc}",
            ) from exc

        if response.status_code >= 400:
            raise InferenceError(
                code=ErrorCode.UPSTREAM_UNAVAILABLE,
                status_code=503,
                message=f"Embedding provider returned HTTP {response.status_code}",
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise InferenceError(
                code=ErrorCode.UPSTREAM_UNAVAILABLE,
                status_code=503,
                message="Embedding provider returned invalid JSON",
            ) from exc

        if not isinstance(data, dict):
            raise InferenceError(
                code=ErrorCode.UPSTREAM_UNAVAILABLE,
                status_code=503,
                message="Embedding provider returned an unexpected payload",
            )
        return data

    @staticmethod
    def _extract_vectors(
        data: dict[str, Any],
        *,
        expected_count: int,
        dimensions: int,
    ) -> list[list[float]]:
        items = data.get("data")
        if not isinstance(items, list) or len(items) != expected_count:
            actual = len(items) if isinstance(items, list) else "non-list"
            raise InferenceError(
                code=ErrorCode.UPSTREAM_UNAVAILABLE,
                status_code=503,
                message=(
                    "Embedding provider returned an unexpected number of vectors: "
                    f"expected {expected_count}, got {actual}"
                ),
            )

        indices = [item.get("index") for item in items if isinstance(item, dict)]
        if sorted(indices) != list(range(expected_count)):
            raise InferenceError(
                code=ErrorCode.UPSTREAM_UNAVAILABLE,
                status_code=503,
                message="Embedding provider returned invalid vector indices",
            )

        ordered = sorted(items, key=lambda item: item["index"])
        vectors: list[list[float]] = []
        for item in ordered:
            vector = item.get("embedding")
            if not isinstance(vector, list) or len(vector) != dimensions:
                actual = len(vector) if isinstance(vector, list) else "non-list"
                raise InferenceError(
                    code=ErrorCode.UPSTREAM_UNAVAILABLE,
                    status_code=503,
                    message=(
                        "Embedding dimension mismatch: "
                        f"expected {dimensions}, got {actual}"
                    ),
                )
            vectors.append([float(value) for value in vector])
        return vectors