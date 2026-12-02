import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock
from sqlalchemy.ext.asyncio import AsyncSession

from agent_service.agent_runner import AgentRunner
from agent_service.config import Settings, get_settings
from agent_service.db import get_db
from agent_service.main import create_app
from agent_service.models import AgentSession
from agent_service.routers.agent import get_agent_runner

from .conftest import make_chat_request, make_sync_request


def _parse_sse_frames(raw_text: str) -> list[tuple[str, dict[str, Any]]]:
    frames: list[tuple[str, dict[str, Any]]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = ""
        data_json: dict[str, Any] = {}
        for line in block.splitlines():
            if line.startswith("event: "):
                event_name = line[len("event: ") :]
            elif line.startswith("data: "):
                data_json = json.loads(line[len("data: ") :])
        frames.append((event_name, data_json))
    return frames


@pytest.fixture
def test_app(db_session: AsyncSession, test_settings: Settings):
    app = create_app()

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    async def fake_query(*, prompt: str, options: Any) -> AsyncIterator[Any]:
        yield AssistantMessage(
            content=[TextBlock(text="Xin chào, tôi đã sẵn sàng viết kịch bản.")],
            model="claude-opus-5-5",
            session_id="sdk_http_1",
        )
        yield ResultMessage(
            subtype="success",
            duration_ms=25,
            duration_api_ms=20,
            is_error=False,
            num_turns=1,
            session_id="sdk_http_1",
        )

    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_agent_runner] = lambda: AgentRunner(
        settings=test_settings, query_fn=fake_query
    )
    return app


@pytest.mark.asyncio
async def test_health_endpoint(test_app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=test_app), base_url="http://test"
    ) as client:
        resp = await client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["service"] == "agent-service"
    assert body["details"]["database"] == "ok"


@pytest.mark.asyncio
async def test_internal_auth_and_error_response_format(test_app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=test_app), base_url="http://test"
    ) as client:
        resp = await client.post(
            "/internal/agent/projects/proj_1/workspace/sync",
            json=make_sync_request().model_dump(mode="json"),
        )
        assert resp.status_code == 401
        err = resp.json()["error"]
        assert err["code"] == "UNAUTHORIZED_INTERNAL"
        assert err["service"] == "agent-service"

        resp_bad = await client.post(
            "/internal/agent/projects/proj_1/workspace/sync",
            headers={"X-Internal-Service-Token": "wrong-token"},
            json=make_sync_request().model_dump(mode="json"),
        )
        assert resp_bad.status_code == 401


@pytest.mark.asyncio
async def test_workspace_sync_and_chat_sse_endpoints(
    test_app, test_settings: Settings, db_session: AsyncSession
):
    headers = {
        "X-Internal-Service-Token": test_settings.internal_service_token,
        "X-Request-Id": "req_e2e_1",
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=test_app), base_url="http://test"
    ) as client:
        sync_resp = await client.post(
            "/internal/agent/projects/proj_1/workspace/sync",
            headers=headers,
            json=make_sync_request(current_script_version=1).model_dump(mode="json"),
        )
        assert sync_resp.status_code == 200
        sync_body = sync_resp.json()
        assert sync_body["project_id"] == "proj_1"
        assert (test_settings.agent_workspaces_root / "proj_1" / "CLAUDE.md").is_file()

        # Verify workspace/sync did NOT advance last_seen_script_version
        sess_row = await db_session.get(AgentSession, "proj_1")
        assert sess_row is not None
        assert sess_row.last_seen_script_version == 0

        # Mismatched project_id -> 422 ErrorResponse
        bad_chat = await client.post(
            "/internal/agent/projects/proj_1/chat",
            headers=headers,
            json=make_chat_request(project_id="other_proj").model_dump(mode="json"),
        )
        assert bad_chat.status_code == 422
        assert bad_chat.json()["error"]["code"] == "VALIDATION_ERROR"

        # Valid SSE chat stream
        chat_resp = await client.post(
            "/internal/agent/projects/proj_1/chat",
            headers=headers,
            json=make_chat_request(project_id="proj_1").model_dump(mode="json"),
        )
        assert chat_resp.status_code == 200
        assert chat_resp.headers["content-type"].startswith("text/event-stream")
        frames = _parse_sse_frames(chat_resp.text)
        assert [name for name, _ in frames] == ["agent.text_delta", "agent.done"]
        assert frames[0][1]["delta"] == "Xin chào, tôi đã sẵn sàng viết kịch bản."
        assert frames[1][1]["sdk_session_id"] == "sdk_http_1"
        assert frames[1][1]["message_id"] == ""
