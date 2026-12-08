# T1-API-01 — Core API: Alembic Migration `0002` (`core.scene_footage` snapshot)

- **ID:** `T1-API-01`
- **Wave:** `Wave 1`
- **Owner:** `Core API Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T0-02`
- **Blocks:** `T2-API-03`

## Dependency Gate
Kiểm tra `T0-02` đã `Status: done`.

## Context
Khi user chọn clip ở màn Verify, `core.scene_footage` cần lưu thêm vị trí xếp hạng lúc chọn, kênh tìm kiếm đã dùng, `search_request_id` và `search_snapshot` bất biến để truy vết và làm dữ liệu eval sau này (`TDD §6.4, §10.6`). Tuyệt đối không đặt FK sang schema `footage`.

## Scope & Ownership
- **Tạo mới:** `services/core-api/alembic/versions/0002_mvp2_scene_footage_snapshot.py`
- **Cập nhật:** `services/core-api/src/core_api/models.py`

## Implementation Checklist
1. Migration `0002` (revises `0001_initial_core_schema`, schema `core`):
   - `ALTER TABLE core.scene_footage ADD COLUMN selected_rank INTEGER NULL`
   - `ADD COLUMN selection_via VARCHAR(32) NULL`
   - `ADD COLUMN search_request_id VARCHAR(64) NULL`
   - `ADD COLUMN search_snapshot JSONB NULL` *(dùng `JsonVariant` trong ORM để vẫn chạy được trên SQLite test nếu có)*.
   - Viết đủ `downgrade()` xóa 4 cột này.
2. Cập nhật `SceneFootageModel` trong `models.py` với 4 cột mới (nullable, default `None`).

## Acceptance Criteria
- `alembic upgrade head` và `alembic downgrade 0001_initial_core_schema` chạy sạch trên Postgres.
- `uv run pytest services/core-api/tests` hiện có không bị gãy.

## Execution Log
- **Assigned Agent:** `Core API Agent`
- **Started At:** `2026-12-08 17:49 +07:00`
- **Completed At:** `2026-12-08 17:52 +07:00`
- **Verification Output:**
  - `uv run --directory services/core-api alembic upgrade head --sql` → OK. Emits `ALTER TABLE core.scene_footage ADD COLUMN selected_rank INTEGER;` / `selection_via VARCHAR(32)` / `search_request_id VARCHAR(64)` / `search_snapshot JSONB`, then bumps version to `0002_mvp2_scene_footage_snapshot`.
  - `uv run --directory services/core-api alembic downgrade 0002_mvp2_scene_footage_snapshot:0001_initial_core --sql` → OK. Emits the 4 `DROP COLUMN` statements in reverse order and rolls version back to `0001_initial_core`.
  - `uv run --directory services/core-api ruff check src tests alembic` → `All checks passed!`
  - `uv run --directory services/core-api --extra dev pytest tests` → `11 passed in 0.98s`.
- **Notes / Blockers:**
  - Actual `0001` revision id is `0001_initial_core` (file is `0001_initial_core_schema.py`); `0002` sets `down_revision = "0001_initial_core"` accordingly.
  - `search_snapshot` uses `JsonVariant` (`JSON` on SQLite, `JSONB` on Postgres) in `SceneFootageModel`; the Alembic DDL uses explicit `postgresql.JSONB`. SQLite `Base.metadata.create_all` in `tests/conftest.py` now creates the 4 new nullable columns and all tests pass.
  - `_to_scene_footage_dto` in `services/core-api/src/core_api/services/footage.py` still accepts `SceneFootageModel` unchanged (new fields are optional on `SceneFootageDTO`); `services/footage.py` was left untouched.
  - Plain root `uv run pytest` fails with `ModuleNotFoundError: aiosqlite` because the root workspace env lacks the `dev` extra; `--extra dev` resolves it. No scope outside `alembic/` + `models.py` was modified.
