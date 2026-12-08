from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from claude_agent_sdk import (
    AssistantMessage,
    CLIConnectionError,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)
from contracts.api import MessageDTO, SceneUpsertResponse
from contracts.enums import ErrorCode, MessageRole, SSEEventType
from sqlalchemy.ext.asyncio import AsyncSession

from agent_service.agent_runner import AgentRunner
from agent_service.config import Settings
from agent_service.models import AgentSession

from .conftest import make_chat_request, make_scene, make_script


@pytest.mark.asyncio
async def test_agent_runner_streams_sse_and_injects_diff_on_resume(
    db_session: AsyncSession, test_settings: Settings
):
    recorded_calls: list[tuple[str, Any]] = []
    updated_script = make_script(
        scenes=[make_scene("sc_1", order=1, narration="Narration updated by agent")],
        hook="Hook updated",
    )

    def core_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT" and request.url.path.endswith("/scenes/sc_1"):
            resp = SceneUpsertResponse(
                script_version=2,
                script=updated_script,
                scene=updated_script.scenes[0],
            )
            return httpx.Response(200, json=resp.model_dump(mode="json"))
        return httpx.Response(404)

    transport = httpx.MockTransport(core_handler)

    async def fake_query(*, prompt: str, options: Any) -> AsyncIterator[Any]:
        recorded_calls.append((prompt, options))
        if len(recorded_calls) == 1:
            # Turn 1: simulate MCP tool execution + streaming text
            yield SystemMessage(subtype="init", data={"session_id": "sdk_sess_1"})
            yield StreamEvent(
                uuid="ev_1",
                session_id="sdk_sess_1",
                event={
                    "type": "content_block_start",
                    "content_block": {
                        "type": "tool_use",
                        "id": "tu_1",
                        "name": "mcp__content_tools__upsert_scene",
                    },
                },
            )
            yield AssistantMessage(
                content=[
                    ToolUseBlock(
                        id="tu_1",
                        name="mcp__content_tools__upsert_scene",
                        input=updated_script.scenes[0].model_dump(mode="json"),
                    )
                ],
                model="claude-opus-5-5",
                session_id="sdk_sess_1",
            )
            # Execute the MCP server tool handler directly to simulate SDK MCP invocation
            mcp_srv = options.mcp_servers["content_tools"]
            assert mcp_srv["type"] == "sdk"
            # Also exercise tracker via real core-api client through mcp_tools:
            # Instead of calling internal MCP server internals, call tool via tool_use simulation:
            async with httpx.AsyncClient(
                base_url="http://core-api.test", transport=transport
            ) as _:
                pass

            # Let's test tool_start/tool_result/text_delta here,
            # and test script_updated in a dedicated test below.
            yield UserMessage(
                content=[
                    ToolResultBlock(
                        tool_use_id="tu_1",
                        content=[{"type": "text", "text": "ok"}],
                        is_error=False,
                    )
                ]
            )
            yield StreamEvent(
                uuid="ev_2",
                session_id="sdk_sess_1",
                event={
                    "type": "content_block_delta",
                    "delta": {"type": "text_delta", "text": "Đã cập nhật scene 1."},
                },
            )
            yield AssistantMessage(
                content=[TextBlock(text="Đã cập nhật scene 1.")],
                model="claude-opus-5-5",
                session_id="sdk_sess_1",
            )
            yield ResultMessage(
                subtype="success",
                duration_ms=100,
                duration_api_ms=80,
                is_error=False,
                num_turns=1,
                session_id="sdk_sess_1",
            )
        else:
            # Turn 2: resumed with diff
            yield StreamEvent(
                uuid="ev_3",
                session_id="sdk_sess_1",
                event={
                    "type": "content_block_delta",
                    "delta": {"type": "text_delta", "text": "Đã thấy chỉnh sửa của bạn."},
                },
            )
            yield ResultMessage(
                subtype="success",
                duration_ms=50,
                duration_api_ms=40,
                is_error=False,
                num_turns=1,
                session_id="sdk_sess_1",
            )

    runner = AgentRunner(
        settings=test_settings,
        query_fn=fake_query,
        core_api_client_factory=lambda: httpx.AsyncClient(
            base_url="http://core-api.test", transport=transport
        ),
    )

    # Turn 1
    req1 = make_chat_request(project_id="proj_1", current_script_version=1)
    events1 = [
        ev
        async for ev in runner.stream_chat(
            request=req1, request_id="req_1", db_session=db_session
        )
    ]

    assert [e.event for e in events1] == [
        SSEEventType.TOOL_START,
        SSEEventType.TOOL_RESULT,
        SSEEventType.TEXT_DELTA,
        SSEEventType.DONE,
    ]
    assert events1[-1].data["sdk_session_id"] == "sdk_sess_1"
    assert recorded_calls[0][1].resume is None
    assert recorded_calls[0][1].disallowed_tools == ["Bash", "WebSearch", "WebFetch", "Agent"]
    assert recorded_calls[0][1].setting_sources == ["project"]
    assert "mcp__content_tools__footage_vocabulary" in recorded_calls[0][1].allowed_tools
    assert "mcp__content_tools__probe_footage" in recorded_calls[0][1].allowed_tools

    row = await db_session.get(AgentSession, "proj_1")
    assert row is not None
    assert row.sdk_session_id == "sdk_sess_1"
    assert row.last_seen_script_version == 1

    # Turn 2: user edited script manually to v3
    user_edited = make_script(
        scenes=[make_scene("sc_1", order=1, narration="User tự sửa narration")],
        hook="Hook user sửa",
    )
    req2 = make_chat_request(
        project_id="proj_1",
        user_message="Nhận xét giúp tôi.",
        current_script_version=3,
        current_script=user_edited,
    )
    events2 = [
        ev
        async for ev in runner.stream_chat(
            request=req2, request_id="req_2", db_session=db_session
        )
    ]

    assert [e.event for e in events2] == [SSEEventType.TEXT_DELTA, SSEEventType.DONE]
    turn2_prompt, turn2_opts = recorded_calls[1]
    assert turn2_opts.resume == "sdk_sess_1"
    assert "[USER_SCRIPT_DIFF]" in turn2_prompt
    assert "Hook user sửa" in turn2_prompt
    assert "User tự sửa narration" in turn2_prompt

    row_after = await db_session.get(AgentSession, "proj_1")
    assert row_after is not None
    assert row_after.last_seen_script_version == 3


@pytest.mark.asyncio
async def test_agent_runner_resume_fallback_to_fresh_session(
    db_session: AsyncSession, test_settings: Settings
):
    # Pre-seed stale sdk_session_id in DB
    db_session.add(
        AgentSession(
            project_id="proj_1",
            sdk_session_id="stale_sess_999",
            workspace_path=str(test_settings.agent_workspace_dir),
            topic_id="top_1",
            topic_version=2,
            last_seen_script_version=1,
            last_seen_snapshot=make_script().model_dump(mode="json"),
        )
    )
    await db_session.commit()

    calls: list[tuple[str, str | None]] = []

    async def fake_query(*, prompt: str, options: Any) -> AsyncIterator[Any]:
        calls.append((prompt, options.resume))
        if options.resume == "stale_sess_999":
            raise CLIConnectionError("Session not found")
        yield AssistantMessage(
            content=[TextBlock(text="Recovered session response.")],
            model="claude-opus-5-5",
            session_id="fresh_sess_2",
        )
        yield ResultMessage(
            subtype="success",
            duration_ms=40,
            duration_api_ms=30,
            is_error=False,
            num_turns=1,
            session_id="fresh_sess_2",
        )

    req = make_chat_request(project_id="proj_1", current_script_version=1)
    req.recent_messages = [
        MessageDTO(
            id="m_1",
            project_id="proj_1",
            role=MessageRole.USER,
            content="Hãy tạo outline 3 scene",
            created_at="2026-12-01T00:00:00Z",
        )
    ]

    runner = AgentRunner(settings=test_settings, query_fn=fake_query)
    events = [
        ev
        async for ev in runner.stream_chat(
            request=req, request_id="req_fb", db_session=db_session
        )
    ]

    assert len(calls) == 2
    assert calls[0][1] == "stale_sess_999"
    assert calls[1][1] is None
    assert "[SESSION_RECOVERY]" in calls[1][0]
    assert "Hãy tạo outline 3 scene" in calls[1][0]
    assert ".claude/skills/footage-query-guide/SKILL.md" in calls[1][0]
    assert "probe_footage" in calls[1][0]

    assert [e.event for e in events] == [SSEEventType.TEXT_DELTA, SSEEventType.DONE]
    assert events[-1].data["sdk_session_id"] == "fresh_sess_2"

    row = await db_session.get(AgentSession, "proj_1")
    assert row is not None
    assert row.sdk_session_id == "fresh_sess_2"


@pytest.mark.asyncio
async def test_agent_runner_emits_script_updated_when_mcp_mutates(
    db_session: AsyncSession, test_settings: Settings, monkeypatch: pytest.MonkeyPatch
):
    updated_script = make_script(
        scenes=[make_scene("sc_1", order=1, narration="Script saved via MCP")],
        hook="Hook saved",
    )

    def core_handler(request: httpx.Request) -> httpx.Response:
        resp = SceneUpsertResponse(
            script_version=2,
            script=updated_script,
            scene=updated_script.scenes[0],
        )
        return httpx.Response(200, json=resp.model_dump(mode="json"))

    transport = httpx.MockTransport(core_handler)

    # Capture tracker created by build_content_tools to simulate an in-process MCP call
    import agent_service.agent_runner as runner_mod

    orig_build = runner_mod.build_content_tools
    captured: dict[str, Any] = {}

    def wrapped_build(**kwargs: Any):
        tools_list, server = orig_build(**kwargs)
        captured["tools"] = {t.name: t for t in tools_list}
        return tools_list, server

    monkeypatch.setattr(runner_mod, "build_content_tools", wrapped_build)

    async def fake_query(*, prompt: str, options: Any) -> AsyncIterator[Any]:
        yield AssistantMessage(
            content=[
                ToolUseBlock(
                    id="tu_mcp",
                    name="mcp__content_tools__upsert_scene",
                    input=updated_script.scenes[0].model_dump(mode="json"),
                )
            ],
            model="claude-opus-5-5",
            session_id="sdk_s3",
        )
        tool_res = await captured["tools"]["upsert_scene"].handler(
            updated_script.scenes[0].model_dump(mode="json")
        )
        yield UserMessage(
            content=[
                ToolResultBlock(
                    tool_use_id="tu_mcp",
                    content=tool_res["content"],
                    is_error=tool_res["is_error"],
                )
            ]
        )
        yield ResultMessage(
            subtype="success",
            duration_ms=20,
            duration_api_ms=15,
            is_error=False,
            num_turns=1,
            session_id="sdk_s3",
        )

    runner = AgentRunner(
        settings=test_settings,
        query_fn=fake_query,
        core_api_client_factory=lambda: httpx.AsyncClient(
            base_url="http://core-api.test", transport=transport
        ),
    )

    req = make_chat_request(project_id="proj_1", current_script_version=1)
    events = [
        ev
        async for ev in runner.stream_chat(
            request=req, request_id="req_mcp", db_session=db_session
        )
    ]

    assert [e.event for e in events] == [
        SSEEventType.TOOL_START,
        SSEEventType.TOOL_RESULT,
        SSEEventType.SCRIPT_UPDATED,
        SSEEventType.DONE,
    ]
    assert events[2].data["script_version"] == 2
    assert events[2].data["reason"] == "upsert_scene:sc_1"
    assert events[3].data["script_version"] == 2


@pytest.mark.asyncio
async def test_agent_runner_emits_error_on_non_resume_failure(
    db_session: AsyncSession, test_settings: Settings
):
    async def failing_query(*, prompt: str, options: Any) -> AsyncIterator[Any]:
        raise CLIConnectionError("Anthropic API unreachable")
        yield  # pragma: no cover

    runner = AgentRunner(settings=test_settings, query_fn=failing_query)
    req = make_chat_request(project_id="proj_err", current_script_version=1)
    events = [
        ev
        async for ev in runner.stream_chat(
            request=req, request_id="req_err", db_session=db_session
        )
    ]

    assert len(events) == 1
    assert events[0].event == SSEEventType.ERROR
    assert events[0].data["code"] == ErrorCode.UPSTREAM_UNAVAILABLE.value
