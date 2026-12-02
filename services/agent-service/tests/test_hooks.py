from pathlib import Path
from typing import Any

import pytest

from agent_service.hooks import build_path_guard_hook


def _hook_input(tool_name: str, tool_input: dict[str, Any], cwd: str) -> dict[str, Any]:
    return {
        "hook_event_name": "PreToolUse",
        "session_id": "sess_1",
        "transcript_path": "/tmp/transcript.jsonl",
        "cwd": cwd,
        "tool_name": tool_name,
        "tool_input": tool_input,
        "tool_use_id": "tu_1",
    }


@pytest.mark.asyncio
async def test_path_guard_blocks_outside_workspace_reads(tmp_path: Path):
    ws = tmp_path / "workspaces" / "proj_1"
    (ws / "context").mkdir(parents=True)
    (ws / "scratch").mkdir(parents=True)
    hook = build_path_guard_hook(ws)

    for tool_name, tool_input in [
        ("Read", {"file_path": "../../etc/passwd"}),
        ("Read", {"file_path": "/etc/passwd"}),
        ("Read", {"path": "../proj_2/context/current_script.json"}),
        ("Read", {"target_file": "~/secret.txt"}),
        ("Read", {"file_path": "context/current_script.json", "cwd": str(tmp_path)}),
        ("Glob", {"pattern": "../../etc/*"}),
        ("Glob", {"pattern": "/etc/*"}),
        ("Grep", {"pattern": "root", "path": "../../etc"}),
    ]:
        res = await hook(_hook_input(tool_name, tool_input, str(ws)), "tu_1", {"signal": None})
        specific = res.get("hookSpecificOutput", {})
        assert specific.get("permissionDecision") == "deny", (tool_name, tool_input, res)
        assert "FORBIDDEN_PATH" in specific.get("permissionDecisionReason", "")


@pytest.mark.asyncio
async def test_path_guard_allows_workspace_reads_and_scratch_writes(tmp_path: Path):
    ws = tmp_path / "workspaces" / "proj_1"
    (ws / "context").mkdir(parents=True)
    (ws / "scratch").mkdir(parents=True)
    hook = build_path_guard_hook(ws)

    for tool_name, tool_input in [
        ("Read", {"file_path": "context/current_script.json"}),
        ("Read", {"file_path": str(ws / "CLAUDE.md")}),
        ("Glob", {"pattern": "context/*.json"}),
        ("Grep", {"pattern": "hook|narration", "path": "context"}),
        ("Write", {"file_path": "scratch/notes.md", "content": "draft notes"}),
        (
            "Edit",
            {
                "file_path": str(ws / "scratch" / "ideas.md"),
                "old_string": "a",
                "new_string": "b",
            },
        ),
        ("mcp__content_tools__upsert_scene", {"scene_id": "sc_1"}),
        ("Skill", {"skill": "topic-guide"}),
    ]:
        res = await hook(_hook_input(tool_name, tool_input, str(ws)), "tu_1", {"signal": None})
        assert res == {}, (tool_name, tool_input, res)


@pytest.mark.asyncio
async def test_path_guard_blocks_writes_outside_scratch(tmp_path: Path):
    ws = tmp_path / "workspaces" / "proj_1"
    (ws / "context").mkdir(parents=True)
    (ws / "scratch").mkdir(parents=True)
    hook = build_path_guard_hook(ws)

    for tool_name, tool_input in [
        ("Write", {"file_path": "CLAUDE.md", "content": "hacked"}),
        ("Write", {"file_path": "context/current_script.json", "content": "{}"}),
        ("Edit", {"file_path": ".claude/skills/topic-guide/SKILL.md"}),
        ("Write", {"file_path": "scratch", "content": "x"}),
        ("Write", {"file_path": "../../evil.txt", "content": "x"}),
        ("Bash", {"command": "ls /"}),
    ]:
        res = await hook(_hook_input(tool_name, tool_input, str(ws)), "tu_1", {"signal": None})
        specific = res.get("hookSpecificOutput", {})
        assert specific.get("permissionDecision") == "deny", (tool_name, tool_input, res)
        assert "FORBIDDEN_PATH" in specific.get("permissionDecisionReason", "")
