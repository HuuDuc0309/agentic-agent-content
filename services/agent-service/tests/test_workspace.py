import json
from pathlib import Path

import pytest
from contracts.enums import ErrorCode

from agent_service.errors import AppError
from agent_service.workspace import (
    resolve_workspace_dir,
    sync_workspace,
    update_current_script_mirror,
    validate_project_id,
)

from .conftest import make_project_params, make_script, make_topic_config


def test_sync_workspace_creates_expected_structure(tmp_path: Path):
    workspaces_root = tmp_path / "workspaces"
    script = make_script()
    params = make_project_params()
    topic_config = make_topic_config()

    ws = sync_workspace(
        workspaces_root=workspaces_root,
        project_id="proj_abc-1",
        topic_id="top_tech",
        topic_version=3,
        topic_config=topic_config,
        params=params,
        current_script_version=2,
        current_script=script,
    )

    assert ws == (workspaces_root / "proj_abc-1").resolve()
    assert (ws / "CLAUDE.md").is_file()
    assert (ws / "scratch").is_dir()

    skill_file = ws / ".claude" / "skills" / "topic-guide" / "SKILL.md"
    assert skill_file.is_file()
    skill_text = skill_file.read_text(encoding="utf-8")
    assert "name: topic-guide" in skill_text
    assert topic_config.writing_skill in skill_text
    assert "Hook gây chú ý" in skill_text
    assert "min_scenes" in skill_text

    params_data = json.loads((ws / "context" / "project_params.json").read_text(encoding="utf-8"))
    assert params_data["output_language"] == "vi"
    assert params_data["target_duration_s"] == 45

    script_data = json.loads((ws / "context" / "current_script.json").read_text(encoding="utf-8"))
    assert script_data["script_version"] == 2
    assert script_data["hook"] == "Hook ban đầu"
    assert len(script_data["scenes"]) == 1


def test_update_current_script_mirror(tmp_path: Path):
    ws = tmp_path / "workspaces" / "proj_1"
    updated = make_script(hook="Hook mới")
    update_current_script_mirror(ws, 5, updated)

    data = json.loads((ws / "context" / "current_script.json").read_text(encoding="utf-8"))
    assert data["script_version"] == 5
    assert data["hook"] == "Hook mới"


@pytest.mark.parametrize("bad_id", ["../etc", "a/b", "a\\b", "..", ""])
def test_validate_project_id_rejects_traversal(bad_id: str, tmp_path: Path):
    with pytest.raises(AppError) as exc_info:
        validate_project_id(bad_id)
    assert exc_info.value.code == ErrorCode.FORBIDDEN_PATH
    assert exc_info.value.status_code == 403

    with pytest.raises(AppError):
        resolve_workspace_dir(tmp_path, bad_id)
