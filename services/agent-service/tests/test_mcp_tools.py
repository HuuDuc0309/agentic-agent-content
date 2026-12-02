import json
from pathlib import Path

import httpx
import pytest
from contracts.api import (
    SceneUpsertResponse,
    ScriptValidationResult,
    ScriptVersionDTO,
    ValidationIssue,
)

from agent_service.mcp_tools import ScriptTurnTracker, build_content_tools

from .conftest import make_scene, make_script


@pytest.mark.asyncio
async def test_mcp_tools_call_core_api_and_track_mutations(tmp_path: Path):
    ws = tmp_path / "workspaces" / "proj_1"
    (ws / "context").mkdir(parents=True)

    calls: list[tuple[str, str, dict | None]] = []
    initial_script = make_script()
    updated_script = make_script(
        scenes=[
            make_scene("sc_1", order=1, narration="Narration updated"),
            make_scene("sc_2", order=2, narration="Scene 2 narration"),
        ],
        hook="Updated hook",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["X-Internal-Service-Token"] == "secret-tok"
        assert request.headers["X-Request-Id"] == "req_test"
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        calls.append((request.method, request.url.path, body))

        if request.method == "GET" and request.url.path == "/internal/projects/proj_1/script":
            dto = ScriptVersionDTO(
                id="sv_1",
                project_id="proj_1",
                version=1,
                status="draft",
                data=initial_script,
                created_by="system",
                created_at="2026-12-01T00:00:00Z",
            )
            return httpx.Response(200, json=dto.model_dump(mode="json"))

        if (
            request.method == "PUT"
            and request.url.path == "/internal/projects/proj_1/script/outline"
        ):
            dto = ScriptVersionDTO(
                id="sv_2",
                project_id="proj_1",
                version=2,
                status="draft",
                data=updated_script,
                created_by="agent",
                created_at="2026-12-01T00:01:00Z",
            )
            return httpx.Response(200, json=dto.model_dump(mode="json"))

        if (
            request.method == "PUT"
            and request.url.path == "/internal/projects/proj_1/script/scenes/sc_2"
        ):
            scene = make_scene("sc_2", order=2, narration="Scene 2 narration")
            resp = SceneUpsertResponse(script_version=3, script=updated_script, scene=scene)
            return httpx.Response(200, json=resp.model_dump(mode="json"))

        if (
            request.method == "DELETE"
            and request.url.path == "/internal/projects/proj_1/script/scenes/sc_2"
        ):
            dto = ScriptVersionDTO(
                id="sv_4",
                project_id="proj_1",
                version=4,
                status="draft",
                data=initial_script,
                created_by="agent",
                created_at="2026-12-01T00:02:00Z",
            )
            return httpx.Response(200, json=dto.model_dump(mode="json"))

        if (
            request.method == "PUT"
            and request.url.path == "/internal/projects/proj_1/script/reorder"
        ):
            dto = ScriptVersionDTO(
                id="sv_5",
                project_id="proj_1",
                version=5,
                status="draft",
                data=updated_script,
                created_by="agent",
                created_at="2026-12-01T00:03:00Z",
            )
            return httpx.Response(200, json=dto.model_dump(mode="json"))

        if (
            request.method == "POST"
            and request.url.path == "/internal/projects/proj_1/script/validate"
        ):
            res = ScriptValidationResult(
                valid=False,
                total_est_duration_s=8.0,
                scene_count=2,
                issues=[ValidationIssue(path="scenes", code="MIN_SCENES", message="Need 3 scenes")],
            )
            return httpx.Response(200, json=res.model_dump(mode="json"))

        return httpx.Response(404, json={"detail": "Not found"})

    transport = httpx.MockTransport(handler)
    tracker = ScriptTurnTracker(latest_script_version=1, latest_script=initial_script)
    tools_list, server_cfg = build_content_tools(
        project_id="proj_1",
        core_api_url="http://core-api.test",
        internal_service_token="secret-tok",
        request_id="req_test",
        tracker=tracker,
        workspace_dir=ws,
        client_factory=lambda: httpx.AsyncClient(
            base_url="http://core-api.test", transport=transport
        ),
    )

    assert server_cfg["name"] == "content_tools"
    tools_by_name = {t.name: t for t in tools_list}
    assert set(tools_by_name.keys()) == {
        "get_script",
        "set_outline",
        "upsert_scene",
        "delete_scene",
        "reorder_scenes",
        "validate_script",
    }

    res_get = await tools_by_name["get_script"].handler({})
    assert not res_get["is_error"]
    assert not tracker.mutated

    res_outline = await tools_by_name["set_outline"].handler(
        {
            "hook": "Updated hook",
            "outline_items": [
                {
                    "scene_id": "sc_1",
                    "order": 1,
                    "role": "hook",
                    "key_point": "Mở đầu bằng câu hỏi",
                    "est_duration_s": 4.0,
                    "visual_hint": "Quán cà phê đông người buổi sáng",
                }
            ],
        }
    )
    assert not res_outline["is_error"]
    assert tracker.mutated
    assert tracker.latest_script_version == 2

    res_upsert = await tools_by_name["upsert_scene"].handler(
        make_scene("sc_2", order=2, narration="Scene 2 narration").model_dump(mode="json")
    )
    assert not res_upsert["is_error"]
    assert tracker.latest_script_version == 3

    res_del = await tools_by_name["delete_scene"].handler({"scene_id": "sc_2"})
    assert not res_del["is_error"]
    assert tracker.latest_script_version == 4

    res_reorder = await tools_by_name["reorder_scenes"].handler({"scene_ids": ["sc_2", "sc_1"]})
    assert not res_reorder["is_error"]
    assert tracker.latest_script_version == 5

    res_val = await tools_by_name["validate_script"].handler({})
    assert not res_val["is_error"]
    val_payload = json.loads(res_val["content"][0]["text"])
    assert val_payload["valid"] is False
    assert val_payload["issues"][0]["code"] == "MIN_SCENES"

    updates = tracker.drain_updates()
    assert updates == [
        (2, "set_outline"),
        (3, "upsert_scene:sc_2"),
        (4, "delete_scene:sc_2"),
        (5, "reorder_scenes"),
    ]

    mirror = json.loads((ws / "context" / "current_script.json").read_text(encoding="utf-8"))
    assert mirror["script_version"] == 5


@pytest.mark.asyncio
async def test_mcp_tool_validation_and_http_errors():
    initial_script = make_script()
    tracker = ScriptTurnTracker(latest_script_version=1, latest_script=initial_script)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            422,
            json={"error": {"code": "VALIDATION_ERROR", "message": "Invalid scene"}},
        )

    transport = httpx.MockTransport(handler)
    tools_list, _ = build_content_tools(
        project_id="proj_1",
        core_api_url="http://core-api.test",
        internal_service_token="secret-tok",
        request_id="req_test",
        tracker=tracker,
        client_factory=lambda: httpx.AsyncClient(
            base_url="http://core-api.test", transport=transport
        ),
    )
    tools_by_name = {t.name: t for t in tools_list}

    bad_local = await tools_by_name["upsert_scene"].handler({"scene_id": "sc_1"})
    assert bad_local["is_error"] is True

    http_err = await tools_by_name["delete_scene"].handler({"scene_id": "sc_999"})
    assert http_err["is_error"] is True
    assert "VALIDATION_ERROR" in http_err["content"][0]["text"]
    assert not tracker.mutated
