import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from contracts.api import EmbedResponse, HealthResponse

from inference_service.clients import EmbeddingClient
from inference_service.config import Settings, get_settings
from inference_service.main import create_app

TOKEN = "test-internal-token"
MODEL = "gemini/gemini-embedding-001"
DIM = 4


def make_vectors(count: int, *, dim: int = DIM) -> list[list[float]]:
    return [[float(i)] * dim for i in range(count)]


def make_upstream_body(
    vectors: list[list[float]],
    *,
    indices: list[int] | None = None,
    model: str = MODEL,
    prompt_tokens: int = 7,
) -> dict[str, Any]:
    order = indices if indices is not None else list(range(len(vectors)))
    return {
        "object": "list",
        "data": [
            {"object": "embedding", "index": order[position], "embedding": vector}
            for position, vector in enumerate(vectors)
        ],
        "model": model,
        "usage": {"prompt_tokens": prompt_tokens, "total_tokens": prompt_tokens},
    }


class UpstreamRecorder:
    """MockTransport handler that records request bodies and returns scripted responses."""

    def __init__(self, responder) -> None:
        self.calls: list[dict[str, Any]] = []
        self._responder = responder

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(
            {
                "url": str(request.url),
                "headers": dict(request.headers),
                "json": json.loads(request.content),
            }
        )
        return self._responder(request, len(self.calls) - 1)


def embedding_success(
    vectors: list[list[float]],
    *,
    indices: list[int] | None = None,
) -> UpstreamRecorder:
    return UpstreamRecorder(
        lambda request, _call: httpx.Response(
            200, json=make_upstream_body(vectors, indices=indices)
        )
    )


@pytest.fixture
def test_settings() -> Settings:
    return Settings(
        app_env="test",
        internal_service_token=TOKEN,
        embedding_provider_base_url="http://embedding-provider:20128/v1",
        embedding_api_key="test-api-key",
        embedding_model=MODEL,
        embedding_dim=DIM,
        embedding_batch_size=32,
        rerank_model="",
    )


@pytest.fixture
async def used_clients() -> AsyncIterator[list[httpx.AsyncClient]]:
    clients: list[httpx.AsyncClient] = []
    yield clients
    for client in clients:
        await client.aclose()


def make_app_client(
    settings: Settings,
    upstream: UpstreamRecorder | httpx.AsyncBaseTransport,
    used: list[httpx.AsyncClient],
) -> httpx.AsyncClient:
    app = create_app()
    app.state.settings = settings
    transport = (
        httpx.MockTransport(upstream) if isinstance(upstream, UpstreamRecorder) else upstream
    )

    app.state.embedding_client = EmbeddingClient(settings, transport=transport)
    app.dependency_overrides[get_settings] = lambda: settings

    transport = httpx.ASGITransport(app=app)
    client = httpx.AsyncClient(transport=transport, base_url="http://testserver")
    used.append(client)
    return client


async def test_health_returns_ok_with_embedding_details(
    test_settings: Settings,
    used_clients: list[httpx.AsyncClient],
) -> None:
    upstream = embedding_success([])
    async with make_app_client(test_settings, upstream, used_clients) as client:
        response = await client.get("/health")

    assert response.status_code == 200
    body = HealthResponse.model_validate(response.json())
    assert body.status == "ok"
    assert body.service == "inference-service"
    assert body.details["embedding_model"] == MODEL
    assert body.details["dim"] == DIM
    assert body.details["rerank_configured"] is False
    assert upstream.calls == []


async def test_embed_requires_internal_token(
    test_settings: Settings,
    used_clients: list[httpx.AsyncClient],
) -> None:
    upstream = embedding_success(make_vectors(1))
    async with make_app_client(test_settings, upstream, used_clients) as client:
        missing = await client.post("/embed", json={"texts": ["hello"], "kind": "query"})
        wrong = await client.post(
            "/embed",
            json={"texts": ["hello"], "kind": "query"},
            headers={"X-Internal-Service-Token": "wrong"},
        )

    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "UNAUTHORIZED_INTERNAL"
    assert wrong.status_code == 401
    assert wrong.json()["error"]["service"] == "inference-service"
    assert upstream.calls == []


async def test_embed_sends_openai_payload_and_bearer_auth(
    test_settings: Settings,
    used_clients: list[httpx.AsyncClient],
) -> None:
    upstream = embedding_success(make_vectors(2))
    async with make_app_client(test_settings, upstream, used_clients) as client:
        response = await client.post(
            "/embed",
            json={"texts": ["first clip", "second clip"], "kind": "passage"},
            headers={"X-Internal-Service-Token": TOKEN},
        )

    assert response.status_code == 200
    body = EmbedResponse.model_validate(response.json())
    assert body.vectors == make_vectors(2)
    assert body.model == MODEL
    assert body.dim == DIM
    assert body.usage_tokens == 7

    assert len(upstream.calls) == 1
    call = upstream.calls[0]
    assert call["url"] == "http://embedding-provider:20128/v1/embeddings"
    assert call["headers"]["authorization"] == "Bearer test-api-key"
    assert call["json"] == {
        "model": MODEL,
        "input": ["first clip", "second clip"],
        "dimensions": DIM,
    }


async def test_embed_does_not_double_v1_when_base_url_lacks_v1(
    test_settings: Settings,
    used_clients: list[httpx.AsyncClient],
) -> None:
    settings = test_settings.model_copy(
        update={"embedding_provider_base_url": "http://embedding-provider:20128"}
    )
    upstream = embedding_success(make_vectors(1))
    async with make_app_client(settings, upstream, used_clients) as client:
        response = await client.post(
            "/embed",
            json={"texts": ["hello"], "kind": "query"},
            headers={"X-Internal-Service-Token": TOKEN},
        )

    assert response.status_code == 200
    assert upstream.calls[0]["url"] == "http://embedding-provider:20128/v1/embeddings"


async def test_embed_respects_explicit_model_and_dimensions(
    test_settings: Settings,
    used_clients: list[httpx.AsyncClient],
) -> None:
    upstream = embedding_success(make_vectors(1, dim=8))
    async with make_app_client(test_settings, upstream, used_clients) as client:
        response = await client.post(
            "/embed",
            json={
                "texts": ["hello"],
                "kind": "query",
                "model": "other-model",
                "dimensions": 8,
            },
            headers={"X-Internal-Service-Token": TOKEN},
        )

    assert response.status_code == 200
    body = EmbedResponse.model_validate(response.json())
    assert body.dim == 8
    assert upstream.calls[0]["json"]["model"] == "other-model"
    assert upstream.calls[0]["json"]["dimensions"] == 8


async def test_embed_sorts_out_of_order_indices(
    test_settings: Settings,
    used_clients: list[httpx.AsyncClient],
) -> None:
    vectors = make_vectors(3)
    upstream = UpstreamRecorder(
        lambda request, _call: httpx.Response(
            200,
            json=make_upstream_body(
                [vectors[2], vectors[0], vectors[1]],
                indices=[2, 0, 1],
            ),
        )
    )
    async with make_app_client(test_settings, upstream, used_clients) as client:
        response = await client.post(
            "/embed",
            json={"texts": ["zero", "one", "two"], "kind": "query"},
            headers={"X-Internal-Service-Token": TOKEN},
        )

    assert response.status_code == 200
    body = EmbedResponse.model_validate(response.json())
    assert body.vectors == vectors


async def test_embed_chunks_batches_over_batch_size(
    test_settings: Settings,
    used_clients: list[httpx.AsyncClient],
) -> None:
    settings = test_settings.model_copy(update={"embedding_batch_size": 2})
    vectors = make_vectors(3)
    upstream = UpstreamRecorder(
        lambda request, call: httpx.Response(
            200,
            json=make_upstream_body(
                vectors[call * 2 : call * 2 + len(json.loads(request.content)["input"])]
            ),
        )
    )
    async with make_app_client(settings, upstream, used_clients) as client:
        response = await client.post(
            "/embed",
            json={"texts": ["one", "two", "three"], "kind": "query"},
            headers={"X-Internal-Service-Token": TOKEN},
        )

    assert response.status_code == 200
    body = EmbedResponse.model_validate(response.json())
    assert body.vectors == vectors
    assert [call["json"]["input"] for call in upstream.calls] == [
        ["one", "two"],
        ["three"],
    ]


@pytest.mark.parametrize("upstream_status", [429, 503])
async def test_embed_maps_upstream_failure_to_503(
    test_settings: Settings,
    used_clients: list[httpx.AsyncClient],
    upstream_status: int,
) -> None:
    upstream = UpstreamRecorder(
        lambda request, _call: httpx.Response(upstream_status, json={"error": "unavailable"})
    )
    async with make_app_client(test_settings, upstream, used_clients) as client:
        response = await client.post(
            "/embed",
            json={"texts": ["hello"], "kind": "query"},
            headers={"X-Internal-Service-Token": TOKEN},
        )

    assert response.status_code == 503
    body = response.json()
    assert body["error"]["code"] == "UPSTREAM_UNAVAILABLE"
    assert body["error"]["service"] == "inference-service"


async def test_embed_maps_timeout_to_504(
    test_settings: Settings,
    used_clients: list[httpx.AsyncClient],
) -> None:
    def raise_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("upstream timed out", request=request)

    async with make_app_client(
        test_settings, httpx.MockTransport(raise_timeout), used_clients
    ) as client:
        response = await client.post(
            "/embed",
            json={"texts": ["hello"], "kind": "query"},
            headers={"X-Internal-Service-Token": TOKEN},
        )

    assert response.status_code == 504
    body = response.json()
    assert body["error"]["code"] == "DEPENDENCY_TIMEOUT"


async def test_embed_rejects_dimension_mismatch(
    test_settings: Settings,
    used_clients: list[httpx.AsyncClient],
) -> None:
    upstream = embedding_success(make_vectors(1, dim=DIM + 1))
    async with make_app_client(test_settings, upstream, used_clients) as client:
        response = await client.post(
            "/embed",
            json={"texts": ["hello"], "kind": "query"},
            headers={"X-Internal-Service-Token": TOKEN},
        )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"


async def test_rerank_returns_501_error_response_when_not_configured(
    test_settings: Settings,
    used_clients: list[httpx.AsyncClient],
) -> None:
    upstream = embedding_success([])
    async with make_app_client(test_settings, upstream, used_clients) as client:
        response = await client.post(
            "/rerank",
            json={"query": "a dog running", "documents": ["clip a", "clip b"]},
            headers={"X-Internal-Service-Token": TOKEN},
        )

    assert response.status_code == 501
    body = response.json()
    assert body["error"]["code"] == "UPSTREAM_UNAVAILABLE"
    assert body["error"]["message"] == "Rerank model is not configured in MVP 2"
    assert body["error"]["service"] == "inference-service"
    assert body["error"]["request_id"].startswith("req_")
    assert upstream.calls == []