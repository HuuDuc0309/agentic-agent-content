from httpx import AsyncClient


async def test_health_endpoint_and_request_id(client: AsyncClient) -> None:
    resp = await client.get("/health", headers={"X-Request-Id": "req_custom_123"})
    assert resp.status_code == 200
    assert resp.headers["X-Request-Id"] == "req_custom_123"
    body = resp.json()
    assert body["status"] == "ok"
    assert body["service"] == "core-api"
    assert body["details"]["database"] == "ok"


async def test_not_found_returns_standard_error_response(client: AsyncClient) -> None:
    resp = await client.get("/api/projects/prj_missing", headers={"X-Request-Id": "req_404"})
    assert resp.status_code == 404
    assert resp.headers["X-Request-Id"] == "req_404"
    body = resp.json()
    assert body["error"]["code"] == "NOT_FOUND"
    assert body["error"]["service"] == "core-api"
    assert body["error"]["request_id"] == "req_404"


async def test_validation_error_returns_standard_error_response(client: AsyncClient) -> None:
    resp = await client.post(
        "/api/topics",
        json={"name": "A", "config": {"writing_skill": ""}},
    )
    assert resp.status_code == 422
    assert resp.headers["X-Request-Id"].startswith("req_")
    body = resp.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert body["error"]["service"] == "core-api"
    assert len(body["error"]["details"]) >= 1
