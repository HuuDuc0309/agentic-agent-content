from httpx import AsyncClient


async def test_internal_routes_require_valid_service_token(client: AsyncClient) -> None:
    endpoints = [
        ("GET", "/internal/projects/prj_1/agent-context", None),
        ("GET", "/internal/projects/prj_1/script", None),
        ("PUT", "/internal/projects/prj_1/script/outline", {"outline_items": []}),
        ("PUT", "/internal/projects/prj_1/script/scenes/sc_1", {}),
        ("DELETE", "/internal/projects/prj_1/script/scenes/sc_1", None),
        ("PUT", "/internal/projects/prj_1/script/reorder", {"scene_ids": ["sc_1"]}),
        ("POST", "/internal/projects/prj_1/script/validate", None),
    ]

    for method, path, payload in endpoints:
        # Missing token
        resp_missing = await client.request(method, path, json=payload)
        assert resp_missing.status_code == 401
        assert resp_missing.json()["error"]["code"] == "UNAUTHORIZED_INTERNAL"
        assert resp_missing.json()["error"]["service"] == "core-api"

        # Wrong token
        resp_wrong = await client.request(
            method,
            path,
            json=payload,
            headers={"X-Internal-Service-Token": "wrong-token"},
        )
        assert resp_wrong.status_code == 401
        assert resp_wrong.json()["error"]["code"] == "UNAUTHORIZED_INTERNAL"
