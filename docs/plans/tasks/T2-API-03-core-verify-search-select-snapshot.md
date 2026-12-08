# T2-API-03 — Core API: Verify Search, Prefetch, Candidates, Feedback & Selection Snapshot

- **ID:** `T2-API-03`
- **Wave:** `Wave 2`
- **Owner:** `Core API Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T1-API-01`, `T2-FT-02`, `T2-FT-03`, `T2-API-02`
- **Blocks:** `T3-FE-01`, `T3-FE-02`, `T3-QA-01`

## Dependency Gate
Kiểm tra `T1-API-01`, `T2-FT-02`, `T2-FT-03`, `T2-API-02` đều đã `Status: done`.

## Context
Cung cấp đầy đủ BFF endpoints cho tìm tay trên `/footage` & `/projects/:id/footage`, kiểm tra độ phủ `probe` từ Script Editor, polling kết quả prefetch `candidates`, lưu `search_snapshot` + `selected_rank` + `selection_via` khi chọn clip, ghi `SearchFeedback`, và tăng `usage_count` khi `approve_footage`.

Tham chiếu: `docs/contracts/MVP-2-CONTRACT.md` §2.1, `docs/tdd/MVP-2-footage-engine.md` §10.5, §10.6.

## Scope & Ownership
- **Cập nhật:**
  - `services/core-api/src/core_api/clients.py`
  - `services/core-api/src/core_api/routers/footage_library.py`
  - `services/core-api/src/core_api/routers/verify.py`
  - `services/core-api/src/core_api/services/footage.py`
  - `services/core-api/tests/test_verify_and_manifest.py`

## Implementation Checklist
1. `footage_library.py`:
   - `POST /api/footage/search`: nhận `SearchRequest` (hỗ trợ `fast_raw`, `smart`, `free_text`, `more_like_this`, `structured`, `browse`, giữ nhận `SceneSingleSearchRequest` v0.1 nếu gọi kiểu cũ).
   - `GET /api/footage/vocabulary` → `FootageVocabulary`.
   - `POST /api/footage/feedback` → chuyển tiếp `footage-service`.
2. `verify.py` & `services/footage.py`:
   - `POST /api/projects/{id}/scenes/{sid}/footage/search`: lấy `SearchContext` (`project_id`, `scene_id`, `topic_id`, `narration`, `est_duration_s`, `aspect_ratio`) + `SearchProfileV1` từ topic của project, gọi `footage-service /internal/footage/search` (`profile="verify"`).
   - `POST /api/projects/{id}/footage/prefetch`: nhận `{"profile": "probe" | "verify"}`. Nếu `probe` → gọi đồng bộ trả `SearchBatchV2Response` (`200`). Nếu `verify` → gọi `async_prefetch=True` trả `202`.
   - `GET /api/projects/{id}/footage/candidates`: lấy `PrefetchStatusResponse` từ `footage-service`.
   - `POST /api/projects/{id}/scenes/{sid}/footage/select` *(và giữ `PUT .../selection` làm alias)*: lưu `selected_rank`, `selection_via`, `search_request_id`, `search_snapshot` vào `core.scene_footage`; nếu có `search_request_id`, gọi ghi `SearchFeedback` (`top1_pick` nếu `selected_rank==1`, `non_top1_pick` nếu `>1`, hoặc `manual_pick` khi `selection_via in ('free_text', 'more_like_this')`).
   - Trong `approve_footage`: gom các `footage_id` (`selection_source == 'library'`) và gọi `POST /internal/footage/usage-increment`.

## Acceptance Criteria
- `uv run pytest services/core-api/tests` và `uv run ruff check services/core-api` pass 100%.

## Execution Log
- **Assigned Agent:** Core API Agent
- **Started At:** 2026-12-08
- **Completed At:** 2026-12-08
- **Verification Output:**
  - `uv run --directory services/core-api --extra dev pytest tests -q` → `47 passed in 6.21s`
  - `uv run ruff check services/core-api` → `All checks passed!`
- **Notes / Blockers:**
  - `POST /api/footage/search` discriminates v0.2 `SearchRequest` (by `schema_version`/`mode`/`context`/`filters`) from legacy v0.1 `SceneSingleSearchRequest`; v0.2 is proxied verbatim to `/internal/footage/search`, v0.1 keeps the MVP 1 batch proxy shape.
  - Added `FootageServiceClient.search_v2`, `submit_feedback`, `usage_increment`, `get_prefetch_status`.
  - `POST /api/projects/{id}/scenes/{sid}/footage/search` builds `SearchContext` + topic `SearchProfileV1` and forces `profile="verify"`.
  - `POST .../footage/prefetch`: `probe` → sync `200` (no state change), `verify` → async `202` (enters `footage_review` and reuses `build_prefetch_request`).
  - Selection persists `selected_rank`/`selection_via`/`search_request_id`/`search_snapshot`; `SearchFeedback` is best-effort (`top1_pick`/`non_top1_pick`/`manual_pick`). `PUT .../selection` remains an alias.
  - `approve_footage` calls `usage-increment` for `selection_source == "library"` clips; failures are logged and non-fatal.
  - Tests use `httpx.MockTransport`; no real network. Touched files limited to the task scope plus `tests/conftest.py` (fake client extensions).
