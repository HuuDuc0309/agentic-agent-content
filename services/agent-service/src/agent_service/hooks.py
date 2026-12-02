from pathlib import Path, PurePosixPath
from typing import Any

from claude_agent_sdk import HookCallback, HookContext, HookInput, HookJSONOutput

READ_TOOLS = frozenset({"Read", "Glob", "Grep"})
WRITE_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
DISALLOWED_TOOLS = frozenset({"Bash", "WebSearch", "WebFetch", "Agent"})
PATH_KEYS = ("file_path", "path", "target_file", "notebook_path")


def _deny(reason: str) -> HookJSONOutput:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": f"FORBIDDEN_PATH: {reason}",
        }
    }


def _resolve_candidate(raw_path: str, base_dir: Path) -> Path:
    expanded = Path(raw_path).expanduser()
    if not expanded.is_absolute():
        expanded = base_dir / expanded
    return expanded.resolve(strict=False)


def _glob_pattern_escapes(pattern: str, base_dir: Path, workspace_root: Path) -> bool:
    if not pattern:
        return False
    stripped = pattern.strip()
    if stripped.startswith(("~", "/", "\\")):
        return True
    if len(stripped) >= 2 and stripped[1] == ":" and stripped[0].isalpha():
        return True

    normalized = stripped.replace("\\", "/")
    try:
        rel_base = base_dir.resolve(strict=False).relative_to(workspace_root)
    except ValueError:
        return True

    depth = len(rel_base.parts)
    for part in PurePosixPath(normalized).parts:
        if part in ("", "."):
            continue
        if part == "..":
            depth -= 1
            if depth < 0:
                return True
        else:
            depth += 1
    return False


def build_path_guard_hook(workspace_dir: Path) -> HookCallback:
    workspace_root = workspace_dir.resolve(strict=False)
    scratch_root = (workspace_root / "scratch").resolve(strict=False)

    async def path_guard_hook(
        input_data: HookInput,
        tool_use_id: str | None,
        context: HookContext,
    ) -> HookJSONOutput:
        tool_name = str(input_data.get("tool_name", ""))
        tool_input_raw = input_data.get("tool_input")
        tool_input: dict[str, Any] = tool_input_raw if isinstance(tool_input_raw, dict) else {}

        if tool_name in DISALLOWED_TOOLS:
            return _deny(f"Tool '{tool_name}' is disabled in this sandbox.")

        if tool_name not in READ_TOOLS and tool_name not in WRITE_TOOLS:
            return {}

        base_dir = workspace_root
        raw_cwd = tool_input.get("cwd")
        if isinstance(raw_cwd, str) and raw_cwd.strip():
            resolved_cwd = _resolve_candidate(raw_cwd.strip(), workspace_root)
            if not resolved_cwd.is_relative_to(workspace_root):
                return _deny(
                    f"Tool cwd '{raw_cwd}' resolves outside workspace '{workspace_root}'."
                )
            base_dir = resolved_cwd

        if tool_name == "Glob":
            raw_pattern = tool_input.get("pattern")
            if isinstance(raw_pattern, str) and _glob_pattern_escapes(
                raw_pattern, base_dir, workspace_root
            ):
                return _deny(
                    f"Glob pattern '{raw_pattern}' escapes workspace '{workspace_root}'."
                )

        candidate_paths: list[tuple[str, str]] = []
        for key in PATH_KEYS:
            val = tool_input.get(key)
            if isinstance(val, str) and val.strip():
                candidate_paths.append((key, val.strip()))

        if tool_name in WRITE_TOOLS and not candidate_paths:
            return _deny(f"Write tool '{tool_name}' must specify a target path inside scratch/.")

        for key, raw_val in candidate_paths:
            resolved = _resolve_candidate(raw_val, base_dir)
            if not resolved.is_relative_to(workspace_root):
                return _deny(
                    f"Argument {key}='{raw_val}' resolves outside workspace '{workspace_root}'."
                )

            if tool_name in WRITE_TOOLS:
                if not resolved.is_relative_to(scratch_root) or resolved == scratch_root:
                    return _deny(
                        f"Writes are only allowed inside '{scratch_root}', not '{resolved}'."
                    )

        return {}

    return path_guard_hook
