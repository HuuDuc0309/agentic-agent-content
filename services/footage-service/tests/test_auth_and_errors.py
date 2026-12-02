import httpx
import pytest


@pytest.mark.asyncio
async def test_health_no_auth_required(client: httpx.AsyncClient) -> None:
    resp = await client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["service"] == "footage-service"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/internal/footage"),
        ("GET", "/internal/footage/ft_missing"),
        ("PATCH", "/internal/footage/ft_missing"),
        ("POST", "/internal/footage/search"),
        ("POST", "/internal/footage/presign"),
        ("PATCH", "/internal/footage/ft_missing/ingest-result"),
        ("POST", "/internal/footage"),
    ],
)
async def test_internal_endpoints_require_token(
    client: httpx.AsyncClient, method: str, path: str
) -> None:
    resp = await client.request(method, path)
    assert resp.status_code == 401
    body = resp.json()
    assert body["error"]["code"] == "UNAUTHORIZED_INTERNAL"
    assert body["error"]["service"] == "footage-service"


@pytest.mark.asyncio
async def test_internal_endpoint_rejects_wrong_token(client: httpx.AsyncClient) -> None:
    resp = await client.get(
        "/internal/footage",
        headers={"X-Internal-Service-Token": "wrong-token"},
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "UNAUTHORIZED_INTERNAL"


@pytest.mark.asyncio
async def test_not_found_returns_standard_error_envelope(
    client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> None:
    resp = await client.get(
        "/internal/footage/ft_does_not_exist",
        headers={**auth_headers, "X-Request-Id": "req_test_404"},
    )
    assert resp.status_code == 404
    body = resp.json()
    assert body["error"]["code"] == "NOT_FOUND"
    assert body["error"]["service"] == "footage-service"
    assert body["error"]["request_id"] == "req_test_404"


@pytest.mark.asyncio
async def test_validation_error_returns_standard_error_envelope(
    client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> None:
    resp = await client.post(
        "/internal/footage/presign",
        headers=auth_headers,
        json={"s3_uris": []},
    )
    assert resp.status_code == 422
    body = resp.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert body["error"]["service"] == "footage-service"
    assert len(body["error"]["details"]) >= 1
