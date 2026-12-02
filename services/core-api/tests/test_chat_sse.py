import json

from httpx import AsyncClient

from tests.conftest import FakeAgentClient


def _parse_sse(raw_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = ""
        data_str = "{}"
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_str = line[len("data:") :].strip()
        events.append((event_name, json.loads(data_str)))
    return events


async def test_chat_persists_user_and_assistant_messages_and_injects_message_id(
    client: AsyncClient,
    fake_agent_client: FakeAgentClient,
) -> None:
    topic_id = (
        await client.post(
            "/api/topics",
            json={"name": "Stories", "config": {"writing_skill": "Keep it engaging"}},
        )
    ).json()["id"]
    project_id = (
        await client.post(
            "/api/projects",
            json={"name": "Story 1", "topic_id": topic_id, "params": {}},
        )
    ).json()["project"]["id"]

    fake_agent_client.events_to_emit = [
        ("agent.text_delta", {"delta": "Drafting "}),
        ("agent.tool_start", {"tool_name": "set_outline", "tool_use_id": "tu_1"}),
        (
            "agent.tool_result",
            {
                "tool_name": "set_outline",
                "tool_use_id": "tu_1",
                "ok": True,
                "summary": "Created 3 scenes",
            },
        ),
        ("agent.script_updated", {"script_version": 2, "reason": "set_outline"}),
        ("agent.text_delta", {"delta": "your script now!"}),
        ("agent.done", {"message_id": "", "script_version": 2, "sdk_session_id": "sdk_abc"}),
    ]

    resp = await client.post(
        f"/api/projects/{project_id}/chat",
        json={"message": "Create a 3-scene video about iced coffee"},
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")

    parsed_events = _parse_sse(resp.text)
    assert [name for name, _ in parsed_events] == [
        "agent.text_delta",
        "agent.tool_start",
        "agent.tool_result",
        "agent.script_updated",
        "agent.text_delta",
        "agent.done",
    ]

    done_payload = parsed_events[-1][1]
    assert done_payload["message_id"].startswith("msg_")
    assert done_payload["script_version"] == 2
    assert done_payload["sdk_session_id"] == "sdk_abc"

    # Verify AgentServiceClient received context
    assert len(fake_agent_client.received_requests) == 1
    req_proj_id, agent_req, _rid = fake_agent_client.received_requests[0]
    assert req_proj_id == project_id
    assert agent_req.user_message == "Create a 3-scene video about iced coffee"

    # Verify core.messages persisted both user and assistant messages
    msgs_resp = await client.get(f"/api/projects/{project_id}/messages")
    assert msgs_resp.status_code == 200
    messages = msgs_resp.json()
    assert len(messages) == 2

    user_msg, assistant_msg = messages
    assert user_msg["role"] == "user"
    assert user_msg["content"] == "Create a 3-scene video about iced coffee"

    assert assistant_msg["id"] == done_payload["message_id"]
    assert assistant_msg["role"] == "assistant"
    assert assistant_msg["content"] == "Drafting your script now!"
    assert assistant_msg["script_version_after"] == 2
    assert len(assistant_msg["tool_calls"]) == 1
    assert assistant_msg["tool_calls"][0]["tool_name"] == "set_outline"
    assert assistant_msg["tool_calls"][0]["ok"] is True
    assert assistant_msg["tool_calls"][0]["summary"] == "Created 3 scenes"
