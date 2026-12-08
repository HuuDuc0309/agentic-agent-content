import json
from collections.abc import Awaitable, Callable

import httpx
import pytest
from contracts.api import SearchBatchV2Request, SearchRequest
from httpx import ASGITransport, AsyncClient

from core_api.clients import FootageServiceClient, get_footage_client
from core_api.config import Settings, get_settings
from core_api.main import create_app
from tests.conftest import TEST_INTERNAL_TOKEN

SearchHandler = Callable[[httpx.Request], Awaitable[httpx.Response]]


def _settings() -> Settings:
    return Settings(
        database_url="sqlite+aiosqlite:///:memory:",
        internal_service_token=TEST_INTERNAL_TOKEN,
        footage_service_url="http://footage-service:8002",
    )


def _make_app_client(
    footage_client: FootageServiceClient, settings: Settings
) -> AsyncClient:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_footage_client] = lambda: footage_client
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")


def _mock_client(
    handler: SearchHandler,
    *,
    settings: Settings | None = None,
) -> tuple[FootageServiceClient, Settings]:
    settings = settings or _settings()
    transport = httpx.MockTransport(handler)
    client = FootageServiceClient(settings, transport=transport)
    return client, settings


def _search_batch_payload(**overrides: object) -> dict[str, object]:
    req = SearchBatchV2Request(
        requests=[
            SearchRequest(
                mode="free_text",
                text="a close up shot of coffee being poured",
                profile="probe",
            )
        ],
        **overrides,  # type: ignore[arg-type]
    )
    return req.model_dump(mode="json")


def _vocab_body() -> dict[str, object]:
    return {
        "vocab_version": "v1",
        "clip_count": 2,
        "subjects": [["coffee", 2]],
        "settings": [["kitchen", 1]],
        "keywords": [["morning", 1]],
        "shot_types": {"close_up": 2},
        "moods": {"warm": 1},
        "topic_tags": [["food", 1]],
    }


def _search_batch_body() -> dict[str, object]:
    return {
        "results": [
            {
                "schema_version": "0.2",
                "request_id": "req_1",
                "coverage": "good",
                "latency_ms": 12,
            }
        ],
        "accepted": False,
    }


async def test_internal_footage_requires_token() -> None:
    settings = _settings()
    footage_client = FootageServiceClient(settings)
    async with _make_app_client(footage_client, settings) as client:
        endpoints = [
            ("GET", "/internal/footage/vocabulary", None),
            ("POST", "/internal/footage/search_batch", _search_batch_payload()),
        ]
        for method, path, payload in endpoints:
            missing = await client.request(method, path, json=payload)
            assert missing.status_code == 401
            assert missing.json()["error"]["code"] == "UNAUTHORIZED_INTERNAL"
            assert missing.json()["error"]["service"] == "core-api"

            wrong = await client.request(
                method,
                path,
                json=payload,
                headers={"X-Internal-Service-Token": "wrong-token"},
            )
            assert wrong.status_code == 401
            assert wrong.json()["error"]["code"] == "UNAUTHORIZED_INTERNAL"


async def test_vocabulary_proxies_to_footage_service() -> None:
    seen: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_vocab_body())

    footage_client, settings = _mock_client(handler)
    async with _make_app_client(footage_client, settings) as client:
        resp = await client.get(
            "/internal/footage/vocabulary",
            params={"limit_per_group": 12},
            headers={"X-Internal-Service-Token": TEST_INTERNAL_TOKEN},
        )

    assert resp.status_code == 200
    assert resp.json()["vocab_version"] == "v1"
    assert resp.json()["clip_count"] == 2
    assert len(seen) == 1
    upstream = seen[0]
    assert upstream.url.path == "/internal/footage/vocabulary"
    assert upstream.url.params["limit_per_group"] == "12"
    assert upstream.headers["X-Internal-Service-Token"] == TEST_INTERNAL_TOKEN


async def test_search_batch_proxies_to_footage_service() -> None:
    seen: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_search_batch_body())

    footage_client, settings = _mock_client(handler)
    payload = _search_batch_payload()
    async with _make_app_client(footage_client, settings) as client:
        resp = await client.post(
            "/internal/footage/search_batch",
            json=payload,
            headers={"X-Internal-Service-Token": TEST_INTERNAL_TOKEN},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["accepted"] is False
    assert body["results"][0]["request_id"] == "req_1"
    assert len(seen) == 1
    upstream = seen[0]
    assert upstream.url.path == "/internal/footage/search_batch"
    assert upstream.headers["X-Internal-Service-Token"] == TEST_INTERNAL_TOKEN
    forwarded = json.loads(upstream.content)
    assert forwarded["requests"][0]["text"] == payload["requests"][0]["text"]


async def test_search_batch_async_prefetch_returns_202() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(202, json={"results": [], "accepted": True})

    footage_client, settings = _mock_client(handler)
    async with _make_app_client(footage_client, settings) as client:
        resp = await client.post(
            "/internal/footage/search_batch",
            json=_search_batch_payload(
                async_prefetch=True, project_id="prj_1", script_version=1
            ),
            headers={"X-Internal-Service-Token": TEST_INTERNAL_TOKEN},
        )

    assert resp.status_code == 202
    assert resp.json()["accepted"] is True


@pytest.mark.parametrize("upstream_status", [500, 503])
async def test_upstream_failure_maps_to_error_response(upstream_status: int) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(upstream_status, text="boom")

    footage_client, settings = _mock_client(handler)
    expected_status = 503 if upstream_status == 503 else 502
    async with _make_app_client(footage_client, settings) as client:
        resp = await client.get(
            "/internal/footage/vocabulary",
            headers={"X-Internal-Service-Token": TEST_INTERNAL_TOKEN},
        )

    assert resp.status_code == expected_status
    error = resp.json()["error"]
    assert error["code"] == "UPSTREAM_UNAVAILABLE"
    assert error["service"] == "core-api"
    assert error["message"]


async def test_upstream_timeout_maps_to_dependency_timeout() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    footage_client, settings = _mock_client(handler)
    async with _make_app_client(footage_client, settings) as client:
        resp = await client.post(
            "/internal/footage/search_batch",
            json=_search_batch_payload(),
            headers={"X-Internal-Service-Token": TEST_INTERNAL_TOKEN},
        )

    assert resp.status_code == 504
    error = resp.json()["error"]
    assert error["code"] == "DEPENDENCY_TIMEOUT"
    assert error["service"] == "core-api"