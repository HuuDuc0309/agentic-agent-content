import json
from pathlib import Path

import pytest
from contracts.enums import ErrorCode, ShotType
from contracts.models import SearchProfileV1, TopicConfig

from agent_service.errors import AppError
from agent_service.workspace import (
    render_claude_md,
    render_footage_query_guide_md,
    resolve_workspace_dir,
    sync_workspace,
    update_current_script_mirror,
    validate_project_id,
)

from .conftest import make_project_params, make_script, make_topic_config


def test_sync_workspace_creates_expected_structure(tmp_path: Path):
    workspace_dir = tmp_path / "agent_content_workspace"
    script = make_script()
    params = make_project_params()
    topic_config = make_topic_config()

    ws = sync_workspace(
        workspace_dir=workspace_dir,
        project_id="proj_abc-1",
        topic_id="top_tech",
        topic_version=3,
        topic_config=topic_config,
        params=params,
        current_script_version=2,
        current_script=script,
    )

    assert ws == workspace_dir.resolve()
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


def test_sync_workspace_preserves_user_edits(tmp_path: Path):
    """User owns CLAUDE.md and SKILL.md; sync must never overwrite them."""
    workspace_dir = tmp_path / "agent_content_workspace"
    script = make_script()
    params = make_project_params()
    topic_config = make_topic_config()

    ws = sync_workspace(
        workspace_dir=workspace_dir,
        project_id="proj_1",
        topic_id="top_tech",
        topic_version=1,
        topic_config=topic_config,
        params=params,
        current_script_version=1,
        current_script=script,
    )
    (ws / "CLAUDE.md").write_text("# MY CUSTOM AGENT INSTRUCTIONS\n", encoding="utf-8")
    skill_md = ws / ".claude" / "skills" / "topic-guide" / "SKILL.md"
    skill_md.write_text("---\nname: my-custom\n---\n", encoding="utf-8")

    sync_workspace(
        workspace_dir=workspace_dir,
        project_id="proj_2",
        topic_id="top_other",
        topic_version=9,
        topic_config=topic_config,
        params=params,
        current_script_version=2,
        current_script=make_script(hook="hook 2"),
    )

    assert "MY CUSTOM AGENT INSTRUCTIONS" in (ws / "CLAUDE.md").read_text(encoding="utf-8")
    assert "my-custom" in skill_md.read_text(encoding="utf-8")
    # context/ is still refreshed to the currently-worked project
    mirror = json.loads((ws / "context" / "current_script.json").read_text(encoding="utf-8"))
    assert mirror["hook"] == "hook 2"


def test_update_current_script_mirror(tmp_path: Path):
    ws = tmp_path / "agent_content_workspace"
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


def _topic_with_profile(**profile_kwargs) -> TopicConfig:
    return TopicConfig(
        writing_skill="Viết súc tích.",
        structure_hint=["Hook", "Giải pháp"],
        footage_hints=SearchProfileV1(**profile_kwargs),
    )


def test_render_footage_query_guide_injects_profile_values():
    topic_config = _topic_with_profile(
        preferred_terms=["barista", "pourover"],
        avoid_default=["corporate office"],
        boost_topic_tags=["coffee"],
        default_shot_types=[ShotType.CLOSE_UP],
        facet_keys=["time_of_day"],
        orientation_mode="strict",
    )
    params = make_project_params()  # aspect_ratio "9:16"

    text = render_footage_query_guide_md("top_coffee", 4, topic_config, params)

    assert "name: footage-query-guide" in text
    assert "top_coffee" in text
    assert "`barista`" in text
    assert "`pourover`" in text
    assert "`corporate office`" in text
    assert "`coffee`" in text
    assert "`close_up`" in text
    assert "`time_of_day`" in text
    assert "orientation_mode: strict" in text
    assert "orientation: vertical" in text
    # Core rules from TDD §10.3
    assert "8–40 words" in text
    assert "alt_visuals" in text
    assert "footage_vocabulary" in text
    assert "probe_footage" in text
    assert "at most once" in text


def test_render_footage_query_guide_handles_empty_profile():
    text = render_footage_query_guide_md(
        "top_empty", 1, make_topic_config(), make_project_params()
    )
    assert "No `preferred_terms` configured" in text
    assert "No `default_shot_types`" in text
    assert "orientation_mode: prefer" in text


def test_sync_workspace_refreshes_footage_guide_but_preserves_editable_files(
    tmp_path: Path,
):
    workspace_dir = tmp_path / "agent_content_workspace"
    base_kwargs = dict(
        workspace_dir=workspace_dir,
        project_id="proj_1",
        topic_id="top_tech",
        topic_version=1,
        params=make_project_params(),
        current_script_version=1,
        current_script=make_script(),
    )

    sync_workspace(topic_config=_topic_with_profile(preferred_terms=["aaaa"]), **base_kwargs)
    footage_skill = workspace_dir / ".claude" / "skills" / "footage-query-guide" / "SKILL.md"
    assert "`aaaa`" in footage_skill.read_text(encoding="utf-8")

    # Simulate user edits to the bootstrap files.
    claude_md = workspace_dir / "CLAUDE.md"
    claude_md.write_text("# MY CUSTOM AGENT INSTRUCTIONS\n", encoding="utf-8")
    topic_skill = workspace_dir / ".claude" / "skills" / "topic-guide" / "SKILL.md"
    topic_skill.write_text("---\nname: my-custom\n---\n", encoding="utf-8")

    # Second sync with a changed profile.
    sync_workspace(
        topic_config=_topic_with_profile(preferred_terms=["bbbb"]),
        **base_kwargs,
    )

    refreshed = footage_skill.read_text(encoding="utf-8")
    assert "`bbbb`" in refreshed
    assert "`aaaa`" not in refreshed
    # User-owned files are untouched.
    assert "MY CUSTOM AGENT INSTRUCTIONS" in claude_md.read_text(encoding="utf-8")
    assert "my-custom" in topic_skill.read_text(encoding="utf-8")


def test_render_claude_md_lists_new_tools_and_skill():
    text = render_claude_md("proj_1", "top_tech", 2)
    assert "footage_vocabulary" in text
    assert "probe_footage" in text
    assert ".claude/skills/footage-query-guide/SKILL.md" in text
