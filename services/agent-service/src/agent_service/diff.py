from typing import Any

from contracts.models import FootageQueryV0, SceneItem, ScriptDocument

_TOP_LEVEL_FIELDS = ("hook", "caption", "cta")
_SCENE_SCALAR_FIELDS = ("order", "role", "narration", "on_screen_text", "est_duration_s", "notes")


def _diff_footage_query(prev_q: FootageQueryV0, curr_q: FootageQueryV0) -> list[str]:
    changes: list[str] = []
    for field in ("visual", "keywords", "min_duration_s", "orientation", "ext"):
        old_val = getattr(prev_q, field)
        new_val = getattr(curr_q, field)
        if old_val != new_val:
            changes.append(f"    - footage_query.{field}: {old_val!r} -> {new_val!r}")
    return changes


def _diff_scene(prev_s: SceneItem, curr_s: SceneItem) -> list[str]:
    changes: list[str] = []
    for field in _SCENE_SCALAR_FIELDS:
        old_val: Any = getattr(prev_s, field)
        new_val: Any = getattr(curr_s, field)
        if old_val != new_val:
            changes.append(f"    - {field}: {old_val!r} -> {new_val!r}")
    changes.extend(_diff_footage_query(prev_s.footage_query, curr_s.footage_query))
    return changes


def compute_script_diff(
    prev_script: ScriptDocument,
    curr_script: ScriptDocument,
    *,
    prev_version: int,
    curr_version: int,
) -> str | None:
    if curr_version <= prev_version and prev_script == curr_script:
        return None

    if prev_script == curr_script:
        return (
            f"[USER_SCRIPT_DIFF]\n"
            f"Script version bumped v{prev_version} -> v{curr_version} (no field changes).\n"
            f"[/USER_SCRIPT_DIFF]"
        )

    lines: list[str] = [
        f"[USER_SCRIPT_DIFF] Script changed manually (v{prev_version} -> v{curr_version}):"
    ]

    for field in _TOP_LEVEL_FIELDS:
        old_val = getattr(prev_script, field)
        new_val = getattr(curr_script, field)
        if old_val != new_val:
            lines.append(f"- {field}: {old_val!r} -> {new_val!r}")

    prev_by_id = {s.scene_id: s for s in prev_script.scenes}
    curr_by_id = {s.scene_id: s for s in curr_script.scenes}

    prev_order = [
        s.scene_id for s in sorted(prev_script.scenes, key=lambda s: (s.order, s.scene_id))
    ]
    curr_order = [
        s.scene_id for s in sorted(curr_script.scenes, key=lambda s: (s.order, s.scene_id))
    ]

    common_prev_order = [sid for sid in prev_order if sid in curr_by_id]
    common_curr_order = [sid for sid in curr_order if sid in prev_by_id]
    if common_prev_order != common_curr_order:
        lines.append(f"- scene_order: {prev_order} -> {curr_order}")

    removed_ids = sorted(
        (sid for sid in prev_by_id if sid not in curr_by_id),
        key=lambda sid: (prev_by_id[sid].order, sid),
    )
    for sid in removed_ids:
        prev_s = prev_by_id[sid]
        lines.append(f"- removed scene {sid} (order={prev_s.order}, role={prev_s.role!r})")

    added_ids = sorted(
        (sid for sid in curr_by_id if sid not in prev_by_id),
        key=lambda sid: (curr_by_id[sid].order, sid),
    )
    for sid in added_ids:
        curr_s = curr_by_id[sid]
        lines.append(
            f"+ added scene {sid} (order={curr_s.order}, role={curr_s.role!r}, "
            f"est_duration_s={curr_s.est_duration_s}, narration={curr_s.narration!r})"
        )

    common_ids = sorted(
        (sid for sid in curr_by_id if sid in prev_by_id),
        key=lambda sid: (curr_by_id[sid].order, sid),
    )
    for sid in common_ids:
        scene_changes = _diff_scene(prev_by_id[sid], curr_by_id[sid])
        if scene_changes:
            lines.append(f"* modified scene {sid}:")
            lines.extend(scene_changes)

    lines.append("[/USER_SCRIPT_DIFF]")
    return "\n".join(lines)
