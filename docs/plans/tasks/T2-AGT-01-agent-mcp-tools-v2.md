# T2-AGT-01 — Agent Service: Thêm `footage_vocabulary` & `probe_footage`, Cập nhật `upsert_scene`

- **ID:** `T2-AGT-01`
- **Wave:** `Wave 2`
- **Owner:** `Agent Service Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T2-API-01`, `T2-API-02`
- **Blocks:** `T2-AGT-02`, `T3-QA-02`

## Dependency Gate
Kiểm tra `T2-API-01` và `T2-API-02` đều đã `Status: done`.

## Context
Content Agent cần đọc từ vựng thực của kho trước khi viết `footage_query`, và kiểm tra độ phủ cả kịch bản bằng `probe_footage` trước khi user approve (`TDD §10.1, §10.2, §10.4`). Theo quyết định Q5, **mọi** tool của `agent-service` đều gọi qua `core-api` (không gọi thẳng `footage-service`).

Tham chiếu: `services/agent-service/src/agent_service/mcp_tools.py`, `config.py`, `docs/tdd/MVP-2-footage-engine.md` §10.1–§10.2.

## Scope & Ownership
- **Cập nhật:**
  - `services/agent-service/src/agent_service/mcp_tools.py`
  - `services/agent-service/src/agent_service/config.py`
  - `services/agent-service/tests/test_mcp_tools.py`

## Implementation Checklist
1. `config.py`: thêm `probe_timeout_s: float = 5.0` (timeout ngắn hơn mặc định `10s` để không làm treo chat).
2. `mcp_tools.py`:
   - Tool `footage_vocabulary(limit_per_group: int = 30)` (`readOnlyHint=True`): gọi `GET /internal/footage/vocabulary` trên `core-api`, cache in-memory theo `vocab_version` (nếu lần sau gọi với `refresh=True` hoặc `vocab_version` đổi thì làm mới).
   - Tool `probe_footage(items: list[{scene_id, footage_query?}])` (`readOnlyHint=True`):
     - Nếu item thiếu `footage_query`, đọc scene tương ứng từ `tracker.latest_script`.
     - Kiểm tra `validate_footage_query` trước hoặc nhận lỗi từ server; scene invalid ghi vào `ProbeSceneResult.query_errors`.
     - Gọi `POST /internal/footage/search_batch` trên `core-api` với `profile="probe"`, `assign=True`, timeout `probe_timeout_s`.
     - Chuyển `SearchResult` thành `ProbeSceneResult` (`scene_id`, `coverage`, `top_score`, `top_titles` max 2, `why_weak` tiếng Việt dựa trên `missing_terms`, `missing_terms`, `query_errors`).
   - Cập nhật schema tool `upsert_scene`: nhận cả `FootageQueryV0` lẫn `SceneVisualQueryV2` (`schema_version: "0.2"`, `alt_visuals`, `subjects`, `actions`, `setting`, `keywords`, `shot_type`, `mood`, `must_have`, `avoid`, `min_duration_s`, `orientation`), truyền lỗi `422` chi tiết từ `core-api` cho Agent tự sửa.
   - Đăng ký 2 tool mới vào `tools_list` của `content_tools` MCP server.
3. Cập nhật `test_mcp_tools.py` test cả `footage_vocabulary`, `probe_footage` (kèm query error) và `upsert_scene` v0.2.

## Acceptance Criteria
- `uv run pytest services/agent-service/tests/test_mcp_tools.py` pass 100%.
- `uv run ruff check services/agent-service` sạch lỗi.

## Execution Log
- **Assigned Agent:** Agent Service Agent
- **Started At:** 2026-12-08T00:00:00Z
- **Completed At:** 2026-12-08T00:30:00Z
- **Verification Output:**
  - `uv run --directory services/agent-service --no-project python -m pytest tests -q` → `30 passed in 1.59s`
  - `uv run --directory services/agent-service --no-project python -m pytest tests/test_mcp_tools.py -q` → `9 passed in 0.91s`
  - `uv run --no-project ruff check services/agent-service` → `All checks passed!`
- **Notes / Blockers:**
  - Dependency gate passed (`T2-API-01`, `T2-API-02` both `done`).
  - `footage_vocabulary` caches by `vocab_version`; added a 60 s TTL (`vocab_cache_ttl_s`) so a server-side version bump is observed without an explicit `refresh=true`.
  - `probe_footage` upgrades v0.1 script queries to v0.2 locally (`upgrade_query_v0_to_v2`), validates with `validate_footage_query`, and records local Pydantic/report errors into `ProbeSceneResult.query_errors` while skipping the network call for invalid scenes.
  - `upsert_scene` tool schema now advertises v0.2 fields; `_format_http_error` forwards `422` `details` to the Agent.
  - Also wired `probe_timeout_s` through `agent_runner.py` and documented both tools/env var in the service README.
