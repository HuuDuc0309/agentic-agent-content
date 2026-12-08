# T2-AGT-02 — Agent Service: Skill `footage-query-guide` & Workspace Rules

- **ID:** `T2-AGT-02`
- **Wave:** `Wave 2`
- **Owner:** `Agent Service Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T2-AGT-01`
- **Blocks:** `T3-QA-02`

## Dependency Gate
Kiểm tra `T2-AGT-01` đã `Status: done`.

## Context
Agent cần skill hướng dẫn viết `SceneVisualQueryV2` tiếng Anh, chuyển lời thoại trừu tượng sang cảnh nhìn thấy, nạp `preferred_terms` / `avoid_default` từ `SearchProfileV1` của topic, và tuân thủ kỷ luật gọi `probe_footage` (không gọi sau từng lượt nhỏ; tối đa 1 vòng sửa cho mỗi scene `weak`/`missing`). Khác với `topic-guide/SKILL.md` (chỉ tạo lần đầu để user tự sửa), `.claude/skills/footage-query-guide/SKILL.md` phải được **sinh lại mỗi lượt** từ `TopicConfig` để đổi `SearchProfile` có hiệu lực ngay (`TDD §10.3, §10.4`).

## Scope & Ownership
- **Cập nhật:**
  - `services/agent-service/src/agent_service/workspace.py`
  - `services/agent-service/src/agent_service/agent_runner.py`
  - `services/agent-service/tests/test_workspace.py`
  - `services/agent-service/tests/test_agent_runner.py`

## Implementation Checklist
1. `workspace.py`:
   - Tạo `render_footage_query_guide_md(topic_id: str, topic_version: int, topic_config: TopicConfig, params: ProjectParams) -> str`:
     - Đọc `SearchProfileV1` qua `parse_search_profile(topic_config)`.
     - Ghi rõ: quy tắc `visual` (tiếng Anh, 8–40 từ, tả cái nhìn thấy), 3 bước chuyển narration trừu tượng → `visual` + `alt_visuals`, dùng `footage_vocabulary` cho `subjects`/`keywords` nhưng không bóp méo nội dung, chỉ điền `shot_type`/`mood` khi cần, nạp `preferred_terms`, `avoid_default`, `default_shot_types`, hướng dẫn `aspect_ratio`, quy tắc probe (3 thời điểm được phép gọi, tối đa 1 vòng viết lại).
   - Trong `sync_workspace`: luôn ghi mới/cập nhật `.claude/skills/footage-query-guide/SKILL.md` mỗi lần sync (trong khi vẫn giữ nguyên không ghi đè `CLAUDE.md` và `topic-guide/SKILL.md` nếu đã tồn tại).
   - Cập nhật `render_claude_md`: liệt kê 2 tool mới (`footage_vocabulary`, `probe_footage`) và skill `footage-query-guide`.
2. `agent_runner.py`:
   - Cập nhật `build_fallback_prompt` nhắc tới `.claude/skills/footage-query-guide/SKILL.md` và `probe_footage`.
   - Đảm bảo `allowed_tools` tự động bao gồm cả 2 tool mới từ `tools_list`.
3. Viết unit tests trong `test_workspace.py` & `test_agent_runner.py` xác nhận `footage-query-guide/SKILL.md` được refresh khi `TopicConfig` đổi trong khi `topic-guide/SKILL.md` không bị ghi đè.

## Acceptance Criteria
- `uv run pytest services/agent-service/tests` pass 100%.
- `uv run ruff check services/agent-service` sạch lỗi.

## Execution Log
- **Assigned Agent:** Agent Service Agent
- **Started At:** 2026-12-08
- **Completed At:** 2026-12-08
- **Verification Output:**
  - `uv run --directory services/agent-service --no-project python -m pytest tests -q` → `34 passed in 1.26s`
  - `uv run --no-project ruff check services/agent-service` → `All checks passed!`
- **Notes / Blockers:**
  - `render_footage_query_guide_md` parses `SearchProfileV1` via `parse_search_profile(topic_config)` and injects `preferred_terms`, `avoid_default`, `boost_topic_tags`, `default_shot_types`, `facet_keys`, `orientation_mode`, plus `aspect_ratio`→orientation mapping.
  - `sync_workspace` now always rewrites `.claude/skills/footage-query-guide/SKILL.md`; `CLAUDE.md` and `topic-guide/SKILL.md` remain first-run-only.
  - `build_fallback_prompt` references the new skill and `probe_footage` discipline; `allowed_tools` already derives from `tools_list`, so both new tools are auto-included (asserted in tests).
  - Fixed a latent bug: `render_topic_skill_md` raised `TypeError` when `footage_hints` was a typed `SearchProfileV1` (JSON-dumped directly); now normalized via `_as_jsonable`.
