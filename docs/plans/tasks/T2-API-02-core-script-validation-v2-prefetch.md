# T2-API-02 — Core API: Script Validation v0.2 & Auto-Prefetch khi Approve Script

- **ID:** `T2-API-02`
- **Wave:** `Wave 2`
- **Owner:** `Core API Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T0-03`, `T1-API-02`
- **Blocks:** `T2-AGT-01`, `T2-API-03`

## Dependency Gate
Kiểm tra `T0-03` và `T1-API-02` đã `Status: done`.

## Context
Khi Agent viết hoặc cập nhật từng scene qua `upsert_scene` hoặc chạy `validate_script`, `core-api` phải kiểm tra `SceneVisualQueryV2` bằng `validate_footage_query` và trả lỗi `422` máy đọc được để Agent tự sửa (`TDD §10.4`). Ngoài ra, khi kịch bản được approve (`approve_script`), kích hoạt prefetch nền (`profile="verify"`) để lúc người dùng mở màn Verify đã có sẵn kết quả (`TDD §10.6`).

## Scope & Ownership
- **Cập nhật:**
  - `services/core-api/src/core_api/services/scripts.py`
  - `services/core-api/src/core_api/routers/scripts.py`
  - `services/core-api/tests/test_scripts_and_validation.py`

## Implementation Checklist
1. Trong `upsert_scene`:
   - Nếu `scene.footage_query` là `SceneVisualQueryV2` (hoặc `schema_version == "0.2"`), chạy `validate_footage_query(scene.footage_query)`.
   - Nếu `not report.valid`: raise `AppError(ErrorCode.VALIDATION_ERROR, 422, details=[ErrorDetail(field=e.path, reason=e.code, extra={...})])` đúng chuẩn `MVP-2-CONTRACT.md` §4.
2. Trong `validate_script_document`:
   - Với mỗi scene có `footage_query` v0.2, chạy `validate_footage_query` và đưa lỗi/warning vào `ScriptValidationResult.issues` (errors đánh dấu `has_hard_error=True`).
3. Trong `update_outline`: giữ tương thích tạo scene mới với `FootageQueryV0` hoặc `SceneVisualQueryV2`.
4. Trong `approve_script` (`routers/scripts.py` / `services/scripts.py`):
   - Sau khi commit `SCRIPT_APPROVED`, gọi nền `trigger_project_prefetch(project, script_doc, topic_dto.config, profile="verify", async_prefetch=True)` tới `footage-service` (bọc `try/except` để sự cố `footage-service` không làm fail thao tác approve script).
5. Cập nhật `test_scripts_and_validation.py` kiểm tra lỗi `ENUM`, `NOT_ENGLISH`, `VISUAL_LEN` trong `upsert_scene` & `validate_script`.

## Acceptance Criteria
- `uv run pytest services/core-api/tests/test_scripts_and_validation.py` pass 100%.

## Execution Log
- **Assigned Agent:** `Core API Agent`
- **Started At:** `2026-12-08 18:02 +07:00`
- **Completed At:** `2026-12-08`
- **Verification Output:** `uv run --directory services/core-api --extra dev pytest tests` (23 passed in 12.25s); `uv run ruff check services/core-api` (All checks passed!).
- **Notes / Blockers:** `core-api` script validation & auto-prefetch on approve implemented; backward-compat coercion fixed via Team Lead `T0-03`.
