# T2-FT-03 — Footage Service: `search_batch`, Prefetch Async, Feedback & Usage Increment

- **ID:** `T2-FT-03`
- **Wave:** `Wave 2`
- **Owner:** `Footage Service Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T2-FT-02`
- **Blocks:** `T2-API-01`, `T2-API-03`, `T3-FT-01`, `T3-FT-02`

## Dependency Gate
Kiểm tra `T2-FT-02` đã `Status: done`.

## Context
Cho phép `probe_footage` kiểm tra cả kịch bản (8 scene) với p95 ≤ 1.5s bằng cách gộp batch embedding và chạy song song tối đa 4 request; hỗ trợ prefetch nền bất đồng bộ khi approve kịch bản (`202` → ghi `footage.prefetch_results` kèm `index_epoch`); và ghi nhận phản hồi người dùng + tăng `usage_count`.

Tham chiếu: `docs/tdd/MVP-2-footage-engine.md` §8.12, §9.3, §10.5, §10.6; `docs/contracts/MVP-2-CONTRACT.md` §2.3.

## Scope & Ownership
- **Tạo mới:**
  - `services/footage-service/src/footage_service/prefetch.py`
  - `services/footage-service/src/footage_service/feedback.py`
  - `services/footage-service/tests/test_batch_prefetch_feedback.py`
- **Cập nhật:**
  - `services/footage-service/src/footage_service/search/hybrid_engine.py`
  - `services/footage-service/src/footage_service/routers/footage.py`

## Implementation Checklist
1. `HybridFootageEngine.search_batch(reqs, *, assign=True)`:
   - Tối ưu tốc độ cho `probe`: gộp toàn bộ chuỗi cần embed của mọi scene vào **1 lần** `embed_query` batch; sau đó chạy retrieval/fusion/boost song song bằng `asyncio.Semaphore(4)`.
   - Chừa hook gọi `assign_scenes(...)` (sẽ cài thuật toán Hungarian chi tiết ở `T3-FT-02`).
2. `prefetch.py`:
   - `POST /internal/footage/search_batch` nhận `SearchBatchV2Request`:
     - Nếu `async_prefetch=False`: chạy đồng bộ trả `SearchBatchV2Response(results=...)` (`200`).
     - Nếu `async_prefetch=True`: khởi chạy background task (`asyncio.create_task` có exception logging), trả `202` `SearchBatchV2Response(accepted=True, results=[])`; background task ghi từng scene vào `footage.prefetch_results` kèm `index_epoch` hiện hành.
   - `GET /internal/footage/prefetch/{project_id}?script_version=...`: đọc `prefetch_results` + `current_index_epoch` từ `footage.settings` → trả `PrefetchStatusResponse`.
3. `feedback.py`:
   - `POST /internal/footage/feedback`: xác thực `request_id` có trong `search_events` (không có → `404`), ghi `footage.search_feedback`.
   - `POST /internal/footage/usage-increment`: nhận `UsageIncrementRequest(footage_ids)`, tăng `footage.items.usage_count += 1`.

## Acceptance Criteria
- `uv run pytest services/footage-service/tests/test_batch_prefetch_feedback.py` pass 100%.
- `embed_query` chỉ bị gọi đúng 1 lần cho batch 8 scene.

## Execution Log
- **Assigned Agent:** Footage Service Agent
- **Started At:** 2026-12-08
- **Completed At:** 2026-12-08
- **Verification Output:**
  - `uv run --directory services/footage-service --no-project python -m pytest tests -q` → `145 passed in 7.78s`
  - `uv run --directory services/footage-service --no-project python -m ruff check .` → `All checks passed!`
  - `tests/test_batch_prefetch_feedback.py` → `11 passed` (one `embed_query` call for 8 scenes, concurrency peak ≤ 4, 200/202 paths, prefetch epochs/staleness, feedback 404/success, usage increment).
- **Notes / Blockers:**
  - `HybridFootageEngine.search_batch` batch-embeds all scenes' texts in exactly one `embed_query` call and fans out per-scene retrieval/fusion/boost behind `asyncio.Semaphore(4)`.
  - `assign_scenes(...)` is a passthrough hook for `T3-FT-02` (Hungarian not implemented here).
  - Detached prefetch tasks are tracked on `app.state.prefetch_tasks` and swallow/log exceptions.
  - `prefetch_results` row scene id comes from `SearchRequest.context.scene_id`; per-(project, script_version) total is stored in `footage.settings['prefetch_total:{project}:{version}']` for `ready`/`total_scenes`.
  - `/feedback` and `/usage-increment` return minimal `{"id"|"updated": ...}` envelopes (no dedicated DTO in `packages/contracts`); no contract edits made.
