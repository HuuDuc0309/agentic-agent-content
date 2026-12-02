from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from agent_service.hooks import build_path_guard_hook
from contracts.enums import ErrorCode, FootageStatus
from contracts.errors import ErrorResponse
from contracts.models import FootageMetadataV0
from footage_service.models import FootageItem

from .conftest import IntegrationHarness


@pytest.mark.asyncio
async def test_internal_endpoints_reject_missing_and_wrong_token_with_401_error_response(
    integration_harness: IntegrationHarness,
) -> None:
    h = integration_harness

    core_internal_cases = [
        ("GET", "/internal/projects/proj_1/agent-context", None),
        ("GET", "/internal/projects/proj_1/script", None),
        ("PUT", "/internal/projects/proj_1/script/outline", {"outline_items": []}),
        ("PUT", "/internal/projects/proj_1/script/scenes/sc_1", {}),
        ("DELETE", "/internal/projects/proj_1/script/scenes/sc_1", None),
        ("PUT", "/internal/projects/proj_1/script/reorder", {"scene_ids": ["sc_1"]}),
        ("POST", "/internal/projects/proj_1/script/validate", None),
    ]
    for method, path, body in core_internal_cases:
        for headers in ({}, {"X-Internal-Service-Token": "wrong-token"}):
            resp = await h.core_client.request(method, path, json=body, headers=headers)
            assert resp.status_code == 401, f"{method} {path}: {resp.text}"
            err = ErrorResponse.model_validate(resp.json())
            assert err.error.code == ErrorCode.UNAUTHORIZED_INTERNAL
            assert err.error.service == "core-api"

    agent_internal_cases = [
        ("POST", "/internal/agent/projects/proj_1/workspace/sync", {}),
        ("POST", "/internal/agent/projects/proj_1/chat", {}),
    ]
    for method, path, body in agent_internal_cases:
        for headers in ({}, {"X-Internal-Service-Token": "wrong-token"}):
            resp = await h.agent_client.request(method, path, json=body, headers=headers)
            assert resp.status_code == 401, f"{method} {path}: {resp.text}"
            err = ErrorResponse.model_validate(resp.json())
            assert err.error.code == ErrorCode.UNAUTHORIZED_INTERNAL
            assert err.error.service == "agent-service"

    footage_internal_cases = [
        ("GET", "/internal/footage", None),
        ("GET", "/internal/footage/ft_1", None),
        ("PATCH", "/internal/footage/ft_1", {}),
        ("POST", "/internal/footage/search", {"queries": []}),
        ("POST", "/internal/footage/presign", {"s3_uris": ["s3://footage-proxy/a.mp4"]}),
        (
            "PATCH",
            "/internal/footage/ft_1/ingest-result",
            {"job_id": "j1", "footage_id": "ft_1", "status": "failed", "error": "err"},
        ),
    ]
    for method, path, body in footage_internal_cases:
        for headers in ({}, {"X-Internal-Service-Token": "wrong-token"}):
            resp = await h.footage_client.request(method, path, json=body, headers=headers)
            assert resp.status_code == 401, f"{method} {path}: {resp.text}"
            err = ErrorResponse.model_validate(resp.json())
            assert err.error.code == ErrorCode.UNAUTHORIZED_INTERNAL
            assert err.error.service == "footage-service"


@pytest.mark.asyncio
async def test_invalid_state_transitions_return_409_error_response(
    integration_harness: IntegrationHarness,
) -> None:
    h = integration_harness
    client = h.core_client

    # Seed Topic (requires min_scenes=2) and Project (status=scripting)
    topic_resp = await client.post(
        "/api/topics",
        json={
            "name": "Topic State Gate",
            "config": {
                "schema_version": "0.1",
                "writing_skill": "# Skill\nValidate gates strictly.",
                "scene_rules": {
                    "min_scenes": 2,
                    "max_scenes": 6,
                    "scene_duration_range_s": [1.0, 10.0],
                },
            },
        },
    )
    assert topic_resp.status_code == 201
    topic_id = topic_resp.json()["id"]

    proj_resp = await client.post(
        "/api/projects",
        json={
            "name": "Project State Gate",
            "topic_id": topic_id,
            "params": {"schema_version": "0.1", "target_duration_s": 10},
        },
    )
    assert proj_resp.status_code == 201
    project_id = proj_resp.json()["project"]["id"]

    # 1. Approve empty script (0 < min_scenes=2) -> 409 CONFLICT_STATE_TRANSITION
    bad_approve = await client.post(f"/api/projects/{project_id}/script/approve")
    assert bad_approve.status_code == 409
    err1 = ErrorResponse.model_validate(bad_approve.json())
    assert err1.error.code == ErrorCode.CONFLICT_STATE_TRANSITION
    assert err1.error.service == "core-api"

    # 2. Batch search / footage approve while still in 'scripting' -> 409
    early_search = await client.post(f"/api/projects/{project_id}/footage/search-batch")
    assert early_search.status_code == 409
    assert ErrorResponse.model_validate(early_search.json()).error.code == (
        ErrorCode.CONFLICT_STATE_TRANSITION
    )

    early_ft_approve = await client.post(f"/api/projects/{project_id}/footage/approve")
    assert early_ft_approve.status_code == 409
    assert ErrorResponse.model_validate(early_ft_approve.json()).error.code == (
        ErrorCode.CONFLICT_STATE_TRANSITION
    )

    # Save valid 2-scene script and approve it
    valid_script = {
        "schema_version": "0.1",
        "hook": "Hook hợp lệ",
        "caption": "Caption",
        "cta": "CTA",
        "scenes": [
            {
                "scene_id": "sc_1",
                "order": 1,
                "role": "hook",
                "narration": "Scene 1 narration",
                "on_screen_text": "",
                "est_duration_s": 3.0,
                "footage_query": {
                    "schema_version": "0.1",
                    "visual": "Morning coffee pour shot",
                    "keywords": ["coffee"],
                    "orientation": "vertical",
                },
                "notes": "",
            },
            {
                "scene_id": "sc_2",
                "order": 2,
                "role": "body",
                "narration": "Scene 2 narration",
                "on_screen_text": "",
                "est_duration_s": 3.0,
                "footage_query": {
                    "schema_version": "0.1",
                    "visual": "Notebook desk workspace shot",
                    "keywords": ["desk"],
                    "orientation": "vertical",
                },
                "notes": "",
            },
        ],
    }
    save_resp = await client.put(f"/api/projects/{project_id}/script", json={"data": valid_script})
    assert save_resp.status_code == 200
    assert (await client.post(f"/api/projects/{project_id}/script/approve")).status_code == 200

    # 3. Approve footage before selecting clips -> 409 (status=script_approved)
    no_review_approve = await client.post(f"/api/projects/{project_id}/footage/approve")
    assert no_review_approve.status_code == 409
    assert ErrorResponse.model_validate(no_review_approve.json()).error.code == (
        ErrorCode.CONFLICT_STATE_TRANSITION
    )

    # 4. Seed a 'processing' footage clip and attempt to select it -> 409 FOOTAGE_NOT_READY
    h.footage_db.add(
        FootageItem(
            id="ft_still_processing",
            status=FootageStatus.PROCESSING.value,
            raw_key="ft_still_processing/raw.mp4",
            metadata_json=FootageMetadataV0(
                title="Processing video",
                description="Still transcoding in worker",
            ).model_dump(),
            is_active=True,
        )
    )
    select_processing = await client.put(
        f"/api/projects/{project_id}/scenes/sc_1/selection",
        json={
            "selection_source": "library",
            "footage_id": "ft_still_processing",
            "in_s": 0.0,
            "out_s": 2.0,
        },
    )
    assert select_processing.status_code == 409
    err_proc = ErrorResponse.model_validate(select_processing.json())
    assert err_proc.error.code == ErrorCode.CONFLICT_STATE_TRANSITION
    assert any(d.reason == "FOOTAGE_NOT_READY" for d in err_proc.error.details)

    # 5. Select sc_1 via mock, leave sc_2 unselected, try approve_footage -> 409
    assert (
        await client.post(f"/api/projects/{project_id}/scenes/sc_1/ai-gen-mock", json={})
    ).status_code == 200
    partial_approve = await client.post(f"/api/projects/{project_id}/footage/approve")
    assert partial_approve.status_code == 409
    err_partial = ErrorResponse.model_validate(partial_approve.json())
    assert err_partial.error.code == ErrorCode.CONFLICT_STATE_TRANSITION
    assert any(d.reason == "MISSING_FOOTAGE_SELECTION" for d in err_partial.error.details)

    # 6. Complete sc_2 and approve footage -> editing script or chatting now -> 409
    assert (
        await client.post(f"/api/projects/{project_id}/scenes/sc_2/ai-gen-mock", json={})
    ).status_code == 200
    assert (await client.post(f"/api/projects/{project_id}/footage/approve")).status_code == 200

    edit_after_done = await client.put(
        f"/api/projects/{project_id}/script", json={"data": valid_script}
    )
    assert edit_after_done.status_code == 409
    assert ErrorResponse.model_validate(edit_after_done.json()).error.code == (
        ErrorCode.CONFLICT_STATE_TRANSITION
    )

    chat_after_done = await client.post(
        f"/api/projects/{project_id}/chat", json={"message": "hello"}
    )
    assert chat_after_done.status_code == 409
    assert ErrorResponse.model_validate(chat_after_done.json()).error.code == (
        ErrorCode.CONFLICT_STATE_TRANSITION
    )


@pytest.mark.asyncio
async def test_pretooluse_hook_denies_path_traversal_and_disallowed_tools(
    integration_harness: IntegrationHarness,
    tmp_path: Path,
) -> None:
    workspace = (tmp_path / "workspaces" / "proj_sec").resolve()
    (workspace / "scratch").mkdir(parents=True)
    hook = build_path_guard_hook(workspace)

    # 1. ../ escape via Read, Write, Edit, Glob, and cwd
    traversal_cases: list[dict[str, Any]] = [
        {"tool_name": "Read", "tool_input": {"file_path": "../../etc/passwd"}},
        {"tool_name": "Read", "tool_input": {"file_path": "scratch/../../secret.txt"}},
        {"tool_name": "Write", "tool_input": {"file_path": "scratch/../../pwned.txt"}},
        {"tool_name": "Edit", "tool_input": {"file_path": "../other_project/CLAUDE.md"}},
        {"tool_name": "Glob", "tool_input": {"pattern": "../*.json"}},
        {"tool_name": "Read", "tool_input": {"cwd": "../outside", "file_path": "file.txt"}},
        # Write outside scratch/ inside workspace (e.g., trying to overwrite CLAUDE.md)
        {"tool_name": "Write", "tool_input": {"file_path": "CLAUDE.md"}},
        # Disallowed built-in tools
        {"tool_name": "Bash", "tool_input": {"command": "ls"}},
        {"tool_name": "WebSearch", "tool_input": {"query": "test"}},
        {"tool_name": "WebFetch", "tool_input": {"url": "http://example.com"}},
    ]

    for payload in traversal_cases:
        res = await hook(payload, "tu_test", None)  # type: ignore[arg-type]
        hook_out = res.get("hookSpecificOutput", {})
        assert hook_out.get("hookEventName") == "PreToolUse", payload
        assert hook_out.get("permissionDecision") == "deny", payload
        assert "FORBIDDEN_PATH" in str(hook_out.get("permissionDecisionReason", "")), payload

    # 2. Verify allowed reads inside workspace and writes inside scratch/
    ok_read = await hook(
        {"tool_name": "Read", "tool_input": {"file_path": "context/current_script.json"}},
        "tu_ok1",
        None,  # type: ignore[arg-type]
    )
    assert ok_read == {}

    ok_write = await hook(
        {"tool_name": "Write", "tool_input": {"file_path": "scratch/notes.md"}},
        "tu_ok2",
        None,  # type: ignore[arg-type]
    )
    assert ok_write == {}

    # 3. Also verify the hook wired into AgentRunner's ClaudeAgentOptions denies ../ escape
    h = integration_harness
    captured_hook_results: list[dict[str, Any]] = []

    async def hook_check_query(*, prompt: str, options: Any) -> Any:
        pre_hook = options.hooks["PreToolUse"][0].hooks[0]
        deny_res = await pre_hook(
            {"tool_name": "Read", "tool_input": {"file_path": "../../../etc/shadow"}},
            "tu_hook_live",
            None,
        )
        captured_hook_results.append(deny_res)
        from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock

        yield AssistantMessage(
            content=[TextBlock(text="checked")],
            model="claude-opus-5-5",
            session_id="sess_hook_check",
        )
        yield ResultMessage(
            subtype="success",
            duration_ms=10,
            duration_api_ms=8,
            is_error=False,
            num_turns=1,
            session_id="sess_hook_check",
        )

    h.set_sdk_query_handler(hook_check_query)

    # Create minimal topic & project to trigger AgentRunner via core-api chat
    t_resp = await h.core_client.post(
        "/api/topics",
        json={
            "name": "Hook Check Topic",
            "config": {"schema_version": "0.1", "writing_skill": "# Skill\nSafe."},
        },
    )
    p_resp = await h.core_client.post(
        "/api/projects",
        json={
            "name": "Hook Check Project",
            "topic_id": t_resp.json()["id"],
            "params": {"schema_version": "0.1"},
        },
    )
    pid = p_resp.json()["project"]["id"]
    chat_resp = await h.core_client.post(
        f"/api/projects/{pid}/chat",
        json={"message": "Check sandbox"},
    )
    assert chat_resp.status_code == 200
    assert len(captured_hook_results) == 1
    assert (
        captured_hook_results[0]["hookSpecificOutput"]["permissionDecision"] == "deny"
    )
    assert "FORBIDDEN_PATH" in (
        captured_hook_results[0]["hookSpecificOutput"]["permissionDecisionReason"]
    )
