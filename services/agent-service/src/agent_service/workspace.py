import json
import re
from pathlib import Path

from contracts.enums import ErrorCode
from contracts.models import ProjectParams, ScriptDocument, TopicConfig

from agent_service.errors import AppError

_PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def validate_project_id(project_id: str) -> str:
    if not project_id or ".." in project_id or "/" in project_id or "\\" in project_id:
        raise AppError(
            code=ErrorCode.FORBIDDEN_PATH,
            status_code=403,
            message="Invalid project_id: path traversal characters are forbidden.",
        )
    if not _PROJECT_ID_RE.match(project_id):
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message="Invalid project_id format.",
        )
    return project_id


def resolve_workspace_dir(workspaces_root: Path, project_id: str) -> Path:
    """Legacy per-project resolver. Kept for compatibility with existing callers
    and tests; the running service uses the single shared workspace instead
    (see ``sync_workspace``). Still validates ``project_id`` so a traversal
    attempt is rejected before any path is built."""
    validate_project_id(project_id)
    root_resolved = workspaces_root.resolve()
    workspace_dir = (root_resolved / project_id).resolve()
    if workspace_dir.parent != root_resolved or not workspace_dir.is_relative_to(root_resolved):
        raise AppError(
            code=ErrorCode.FORBIDDEN_PATH,
            status_code=403,
            message="Workspace path escapes workspaces root.",
        )
    return workspace_dir


def render_claude_md(project_id: str, topic_id: str, topic_version: int) -> str:
    return f"""# Content Production Agent Workspace

Project ID: `{project_id}`
Topic: `{topic_id}` (version `{topic_version}`)

## Role
You are the Content Script Agent for a short-form video production pipeline.
Help the user brainstorm, structure, draft, and refine the video script for this project.

## Read-Only Context Files
- `context/project_params.json`: Project parameters (`ProjectParams`: `target_duration_s`,
  `output_language`, `aspect_ratio`, `tone`, `audience`, `extra`).
- `context/current_script.json`: Read-only mirror of the latest persisted script
  (`ScriptDocument` + `script_version`).
- `.claude/skills/topic-guide/SKILL.md`: Topic writing skill, structure hints, and
  scene validation rules.

## Database Tools (`content_tools` MCP Server)
All persistent script changes MUST go through the `content_tools` MCP tools:
1. `get_script`: Fetch the latest script from `core-api`.
2. `set_outline`: Set `hook`, `caption`, `cta`, and the ordered scene outline.
3. `upsert_scene`: Create or update a single `SceneItem` (including `footage_query`).
4. `delete_scene`: Delete a scene by `scene_id`.
5. `reorder_scenes`: Reorder existing scenes by `scene_id` list.
6. `validate_script`: Validate scene count, durations, and total duration against
   `TopicConfig.scene_rules`.

## Hard Rules
- Never fabricate project parameters, durations, or footage asset IDs.
- Never modify `CLAUDE.md`, `.claude/`, or `context/` files directly.
- If you need temporary notes or scratchpads during the session, write only under `scratch/`.
- Always obey `output_language`, `target_duration_s`, `aspect_ratio`, and
  `TopicConfig.scene_rules`.
- If a user message begins with `[USER_SCRIPT_DIFF]`, treat those manual edits as the
  authoritative latest state before making further changes.
"""


def render_topic_skill_md(topic_id: str, topic_version: int, topic_config: TopicConfig) -> str:
    structure_lines = (
        "\n".join(f"{idx}. {step}" for idx, step in enumerate(topic_config.structure_hint, start=1))
        if topic_config.structure_hint
        else "- No fixed structure steps specified."
    )
    lo, hi = topic_config.scene_rules.scene_duration_range_s
    lines = [
        "---",
        "name: topic-guide",
        f"description: Writing skill and scene rules for topic {topic_id} v{topic_version}.",
        "---",
        "",
        f"# Topic Guide: {topic_id} (v{topic_version})",
        "",
        "## Writing Skill",
        topic_config.writing_skill.strip(),
        "",
        "## Structure Hint",
        structure_lines,
        "",
        "## Scene Rules",
        f"- `min_scenes`: {topic_config.scene_rules.min_scenes}",
        f"- `max_scenes`: {topic_config.scene_rules.max_scenes}",
        f"- `scene_duration_range_s`: [{lo}, {hi}]",
    ]

    if topic_config.extra_fields:
        lines.extend(["", "## Extra Fields"])
        for field_def in topic_config.extra_fields:
            req = "required" if field_def.required else "optional"
            opts = f" options={field_def.options}" if field_def.options else ""
            lines.append(f"- `{field_def.key}` ({field_def.label}, {field_def.type}, {req}){opts}")

    if topic_config.footage_hints:
        lines.extend(
            [
                "",
                "## Footage Hints",
                "```json",
                json.dumps(topic_config.footage_hints, ensure_ascii=False, indent=2),
                "```",
            ]
        )

    if topic_config.kb_scope:
        lines.extend(
            [
                "",
                "## KB Scope",
                "```json",
                json.dumps(topic_config.kb_scope, ensure_ascii=False, indent=2),
                "```",
            ]
        )

    lines.append("")
    return "\n".join(lines)


def build_current_script_payload(script_version: int, script: ScriptDocument) -> dict:
    return {
        "script_version": script_version,
        **script.model_dump(mode="json"),
    }


def update_current_script_mirror(
    workspace_dir: Path,
    script_version: int,
    script: ScriptDocument,
) -> None:
    context_dir = workspace_dir / "context"
    context_dir.mkdir(parents=True, exist_ok=True)
    payload = build_current_script_payload(script_version, script)
    (context_dir / "current_script.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def sync_workspace(
    *,
    workspace_dir: Path,
    project_id: str,
    topic_id: str,
    topic_version: int,
    topic_config: TopicConfig,
    params: ProjectParams,
    current_script_version: int,
    current_script: ScriptDocument,
) -> Path:
    """Prepare the single shared workspace for one project turn.

    The user owns this directory and edits it directly, so this function is
    deliberately non-destructive:

    - ``CLAUDE.md`` and ``.claude/skills/topic-guide/SKILL.md`` are written
      **only when they do not already exist**, as a first-run bootstrap. Once
      present they are never touched again — the user's edits persist.
    - ``context/`` is refreshed every call (it is a read-only mirror of the
      project currently being worked on, not user content).
    - ``scratch/`` is created if missing but never cleared.
    """
    validate_project_id(project_id)
    workspace_dir.mkdir(parents=True, exist_ok=True)

    skill_dir = workspace_dir / ".claude" / "skills" / "topic-guide"
    context_dir = workspace_dir / "context"
    scratch_dir = workspace_dir / "scratch"

    skill_dir.mkdir(parents=True, exist_ok=True)
    context_dir.mkdir(parents=True, exist_ok=True)
    scratch_dir.mkdir(parents=True, exist_ok=True)

    claude_md = workspace_dir / "CLAUDE.md"
    if not claude_md.exists():
        claude_md.write_text(
            render_claude_md(project_id, topic_id, topic_version),
            encoding="utf-8",
        )

    skill_md = skill_dir / "SKILL.md"
    if not skill_md.exists():
        skill_md.write_text(
            render_topic_skill_md(topic_id, topic_version, topic_config),
            encoding="utf-8",
        )

    (context_dir / "project_params.json").write_text(
        json.dumps(params.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    update_current_script_mirror(workspace_dir, current_script_version, current_script)

    return workspace_dir
