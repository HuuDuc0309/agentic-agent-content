# T2-FT-01 — Footage Service: `footage_vocabulary` & `similar` (More like this)

- **ID:** `T2-FT-01`
- **Wave:** `Wave 2`
- **Owner:** `Footage Service Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T1-FT-04`, `T1-FT-05`
- **Blocks:** `T2-API-01`, `T2-FT-02`

## Dependency Gate
Kiểm tra `T1-FT-04` và `T1-FT-05` đều đã `Status: done`.

## Context
Agent cần biết kho đang dùng từ vựng gì trước khi viết query (`footage_vocabulary`), và người dùng ở màn Verify cần bấm *More like this* từ một clip gần đúng để tìm các clip cùng cảnh (`similar`). Cả hai đều không dùng LLM (`TDD §9.1, §10.1`).

## Scope & Ownership
- **Tạo mới:** `services/footage-service/src/footage_service/vocabulary.py`
- **Cập nhật:**
  - `services/footage-service/src/footage_service/search/hybrid_engine.py`
  - `services/footage-service/src/footage_service/routers/footage.py`
  - `services/footage-service/tests/test_vocabulary_and_similar.py` *(mới)*

## Implementation Checklist
1. `vocabulary.py`:
   - Query tổng hợp trên các clip `is_active=True` và `index_status='indexed'`: đếm tần suất `canonical.subjects`, `canonical.setting`, `canonical.keywords`, phân bố `shot_type`, `mood`, `topic_tags`, cắt top `limit_per_group` (default 30), đọc `vocab_version` từ `footage.settings`, `clip_count`.
   - Expose `GET /internal/footage/vocabulary?limit_per_group=30`.
2. `HybridFootageEngine.similar(footage_id, filters, top_k=8)`:
   - Đọc `embedding` và `canonical.keywords` của `seed_footage_id` từ dòng `primary` trong `footage.index_rows` (không tồn tại → `404`).
   - Tự động đưa `seed_footage_id` vào `exclude_footage_ids`.
   - Chạy Hard filter + Dense (vector seed) + Sparse EN (keywords seed) → RRF → Boost (nếu có filter) → trả `SearchResult(mode='more_like_this')`. Không gọi LLM.
   - Hỗ trợ `mode="more_like_this"` trong `POST /internal/footage/search`.
3. Viết unit tests cho cả `vocabulary` và `similar`.

## Acceptance Criteria
- `uv run pytest services/footage-service/tests/test_vocabulary_and_similar.py` pass 100%.

## Execution Log
- **Assigned Agent:** Footage Service Agent
- **Started At:** 2026-12-08
- **Completed At:** `2026-12-08`
- **Verification Output:**
  - `uv run --directory services/footage-service --no-project python -m pytest tests -q` → `116 passed in 6.20s`
  - `uv run --directory services/footage-service --no-project python -m ruff check .` → `All checks passed!`
- **Notes / Blockers:** `vocabulary.py`, `HybridFootageEngine.similar`, `GET /internal/footage/vocabulary`, `mode="more_like_this"`, and `tests/test_vocabulary_and_similar.py` verified and committed.
