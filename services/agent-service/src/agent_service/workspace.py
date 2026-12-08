import json
import re
from pathlib import Path

from contracts.enums import ErrorCode
from contracts.footage_utils import parse_search_profile
from contracts.models import ProjectParams, ScriptDocument, SearchProfileV1, TopicConfig

from agent_service.errors import AppError

_PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

_ASPECT_ORIENTATION: dict[str, str] = {
    "9:16": "vertical",
    "16:9": "horizontal",
    "1:1": "square",
}

# Topic-neutral illustrations of the abstract-narration -> visual conversion.
# The skill tells the Agent to substitute the topic's own content.
_EXAMPLE_PAIRS: tuple[tuple[str, str], ...] = (
    (
        "Sáng nào tôi cũng mất hai mươi phút để thật sự bắt đầu làm việc.",
        "A young professional sits at a desk at sunrise, staring at a blank laptop screen.",
    ),
    (
        "Thông báo trên điện thoại không ngừng kéo tôi ra khỏi việc đang làm.",
        "A close-up of a smartphone buzzing on a wooden table, notification banners stacking up.",
    ),
    (
        "Tôi thử một danh sách ngắn ba việc và thấy dễ thở hơn.",
        "A hand writes three short lines in a paper notebook beside a steaming coffee cup.",
    ),
    (
        "Cuối ngày, mọi thứ gọn gàng và tôi về sớm.",
        "An office worker closes a laptop, stretches, and smiles at a tidy desk in evening light.",
    ),
)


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
- `.claude/skills/footage-query-guide/SKILL.md`: How to write English
  `SceneVisualQueryV2` footage queries for this topic and corpus, refreshed every
  turn from the current `TopicConfig` / `SearchProfileV1`.

## Database Tools (`content_tools` MCP Server)
All persistent script changes MUST go through the `content_tools` MCP tools:
1. `get_script`: Fetch the latest script from `core-api`.
2. `set_outline`: Set `hook`, `caption`, `cta`, and the ordered scene outline.
3. `upsert_scene`: Create or update a single `SceneItem` (including `footage_query`).
4. `delete_scene`: Delete a scene by `scene_id`.
5. `reorder_scenes`: Reorder existing scenes by `scene_id` list.
6. `validate_script`: Validate scene count, durations, and total duration against
   `TopicConfig.scene_rules`.
7. `footage_vocabulary`: Read the most common English `subjects`, `settings`, and
   `keywords` in the corpus plus `shot_type`/`mood` distributions, so queries use
   the vocabulary the library actually has.
8. `probe_footage`: Batch-search the corpus for finished scenes and report
   `good`/`weak`/`missing` coverage with `why_weak` and `missing_terms`.

## Footage Query Rules
- Follow `.claude/skills/footage-query-guide/SKILL.md` whenever you write or refine
  a `footage_query`.
- Call `footage_vocabulary` when you start writing scenes (and only again when the
  user says clips were added to the library).
- Do NOT probe after every small chat turn. Call `probe_footage` only after
  finishing a full draft, when the user asks to check coverage, or to re-check the
  single scene whose query you just rewrote. Rewrite a `weak`/`missing` scene's
  query at most once.

## Hard Rules
- Never fabricate project parameters, durations, or footage asset IDs.
- Never modify `CLAUDE.md`, `.claude/`, or `context/` files directly.
- If you need temporary notes or scratchpads during the session, write only under `scratch/`.
- Always obey `output_language`, `target_duration_s`, `aspect_ratio`, and
  `TopicConfig.scene_rules`.
- If a user message begins with `[USER_SCRIPT_DIFF]`, treat those manual edits as the
  authoritative latest state before making further changes.
"""


def _as_jsonable(value: object) -> object:
    """Return a JSON-serializable form for pydantic models or plain mappings."""

    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        return model_dump(mode="json")
    return value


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
                json.dumps(_as_jsonable(topic_config.footage_hints), ensure_ascii=False, indent=2),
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


def _render_term_list(items: list[str], empty: str) -> str:
    if not items:
        return empty
    return ", ".join(f"`{item}`" for item in items)


def render_footage_query_guide_md(
    topic_id: str,
    topic_version: int,
    topic_config: TopicConfig,
    params: ProjectParams,
) -> str:
    """Render ``.claude/skills/footage-query-guide/SKILL.md`` from a topic.

    Unlike ``topic-guide`` (a one-off bootstrap the user may freely edit), this
    file is regenerated on every ``sync_workspace`` so a changed
    ``SearchProfileV1`` takes effect on the next turn (TDD §10.3, §10.4).
    """

    profile: SearchProfileV1 = parse_search_profile(topic_config)

    preferred_terms = _render_term_list(
        profile.preferred_terms,
        "- No `preferred_terms` configured for this topic yet.",
    )
    avoid_default = _render_term_list(
        profile.avoid_default,
        "- No `avoid_default` configured for this topic yet.",
    )
    boost_tags = _render_term_list(
        profile.boost_topic_tags,
        "- No `boost_topic_tags` configured for this topic yet.",
    )
    default_shot_types = _render_term_list(
        [shot.value for shot in profile.default_shot_types],
        "- No `default_shot_types`; leave `shot_type` unset unless the scene needs it.",
    )

    orientation = _ASPECT_ORIENTATION.get(params.aspect_ratio, "vertical")
    orientation_mode = profile.orientation_mode
    if orientation_mode == "strict":
        orientation_rule = (
            f"- `orientation_mode: strict` — every query MUST set "
            f"`orientation: {orientation}` (project aspect ratio `{params.aspect_ratio}`). "
            "Results with other orientations are hard-rejected."
        )
    else:
        orientation_rule = (
            f"- `orientation_mode: prefer` — set `orientation: {orientation}` for project "
            f"aspect ratio `{params.aspect_ratio}`; mismatches are penalised, not rejected."
        )

    if topic_config.structure_hint:
        structure_hint = "; ".join(topic_config.structure_hint)
    else:
        structure_hint = "none"

    facet_keys = _render_term_list(
        profile.facet_keys,
        "- No `facet_keys` configured for this topic.",
    )

    example_lines: list[str] = []
    for idx, (narration, visual) in enumerate(_EXAMPLE_PAIRS, start=1):
        example_lines.extend(
            [
                f"{idx}. Narration: {narration}",
                f"   - `visual`: \"{visual}\"",
            ]
        )

    lines: list[str] = [
        "---",
        "name: footage-query-guide",
        f"description: Write English footage queries for topic {topic_id} v{topic_version}.",
        "---",
        "",
        f"# Footage Query Guide: {topic_id} (v{topic_version})",
        "",
        "This file is generated on every turn from the project's `TopicConfig` and",
        "`SearchProfileV1`. Do not rely on edits to it; change the topic's search profile",
        "instead.",
        "",
        "## 1. `visual` rules (hard requirements)",
        "- Write `visual` in **English**, **8–40 words**, describing only what a camera",
        "  can see: people, objects, actions, environment, light, framing.",
        "- Describe **one moment / one shot**. If the scene needs two beats, split it into",
        "  two scenes instead of chaining them with `then`, `next`, `after that`.",
        "- No spoken dialogue, no on-screen quotes, no calls to action (`buy now`,",
        "  `subscribe`, `mua ngay`, `đăng ký`, ...).",
        "- No feelings, opinions, or marketing adjectives (`beautiful`, `amazing`,",
        "  `sang trọng`, `tuyệt vời`, ...). Show the concrete thing instead.",
        "- Stay under 400 characters. Aim for one clear subject + one clear action.",
        "",
        "## 2. Turn abstract narration into a visual (3 steps)",
        "1. **Find the concrete thing** — read the narration and name a person, object,",
        "   or action that is actually present (or implied) in the scene.",
        "2. **If nothing concrete exists, show what people usually film** to illustrate",
        "   that idea (e.g. a clock, a cluttered desk, a phone screen lighting up).",
        "3. **Add 1–2 alternatives** to `alt_visuals` following the same rules so search",
        "   has fallbacks when the primary shot is unavailable.",
        "",
        "### Example conversions (adapt the topic, not the wording)",
        *example_lines,
        "",
        "## 3. Use the corpus vocabulary without distorting meaning",
        "- Call `footage_vocabulary` before writing queries so you know the corpus's",
        "  actual `subjects`, `settings`, and `keywords`.",
        "- Prefer vocabulary terms for `subjects`, `keywords`, and `setting` when they",
        "  honestly match the scene.",
        "- Never bend the scene's meaning just to match a vocabulary term. A truthful",
        "  query that doesn't match is better than a false one that does.",
        "",
        "## 4. Optional fields",
        "- `shot_type` and `mood` are **optional**. Fill them only when the narration or",
        "  the topic's structure hint calls for it.",
        "- `must_have` max 3 items; `avoid` max 5 items (already seeded from the topic's",
        "  `avoid_default`).",
        "- `keywords` max 8, `subjects`/`actions` max 5 each, `alt_visuals` max 2.",
        "",
        "## 5. This topic's search profile",
        f"Topic structure hint: {structure_hint}",
        "",
        "### Preferred terms (reuse when truthful)",
        preferred_terms,
        "",
        "### Avoid by default (merge into `avoid`)",
        avoid_default,
        "",
        "### Boost topic tags",
        boost_tags,
        "",
        "### Default shot types",
        default_shot_types,
        "",
        "### Facet keys",
        facet_keys,
        "",
        "### Orientation",
        orientation_rule,
        "",
        "## 6. Probe discipline",
        "`probe_footage` searches the corpus for finished scenes and returns coverage",
        "(`good` / `weak` / `missing`) with `why_weak` and `missing_terms`. It is slow,",
        "so call it only at these three moments:",
        "1. After finishing a full first draft of **all** scenes.",
        "2. When the user clicks *Kiểm tra độ phủ kho* (check corpus coverage).",
        "3. To re-check **only** the scene whose query you just rewrote.",
        "",
        "Rules:",
        "- Never probe after every small chat turn.",
        "- Rewrite a `weak`/`missing` scene's query **at most once**.",
        "- If a scene is still `missing` after that single rewrite, tell the user and",
        "  keep the best query. Do not invent footage that the corpus does not have.",
        "",
    ]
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
    - ``.claude/skills/footage-query-guide/SKILL.md`` is **regenerated on every
      call** from the current ``TopicConfig`` / ``SearchProfileV1`` so a profile
      change takes effect immediately (TDD §10.3).
    - ``context/`` is refreshed every call (it is a read-only mirror of the
      project currently being worked on, not user content).
    - ``scratch/`` is created if missing but never cleared.
    """
    validate_project_id(project_id)
    workspace_dir.mkdir(parents=True, exist_ok=True)

    skill_dir = workspace_dir / ".claude" / "skills" / "topic-guide"
    footage_skill_dir = workspace_dir / ".claude" / "skills" / "footage-query-guide"
    context_dir = workspace_dir / "context"
    scratch_dir = workspace_dir / "scratch"

    skill_dir.mkdir(parents=True, exist_ok=True)
    footage_skill_dir.mkdir(parents=True, exist_ok=True)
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

    # Always refresh the footage query guide: it must reflect the topic's current
    # SearchProfileV1 on every turn (TDD §10.3, §10.4).
    (footage_skill_dir / "SKILL.md").write_text(
        render_footage_query_guide_md(topic_id, topic_version, topic_config, params),
        encoding="utf-8",
    )

    (context_dir / "project_params.json").write_text(
        json.dumps(params.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    update_current_script_mirror(workspace_dir, current_script_version, current_script)

    return workspace_dir
