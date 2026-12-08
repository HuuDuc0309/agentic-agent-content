# T1-FT-05 — Footage Service: Unit & Service Tests (Phase 1)

- **ID:** `T1-FT-05`
- **Wave:** `Wave 1`
- **Owner:** `Footage Service Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T1-FT-03`, `T1-FT-04`, `T1-INF-02`
- **Blocks:** `T2-FT-01`

## Dependency Gate
Kiểm tra `T1-FT-03`, `T1-FT-04`, `T1-INF-02` đều đã `Status: done`.

## Context
Xác nhận toàn bộ logic ingest/canonicalize/index/hybrid-search Phase 1 chạy đúng quy tắc TDD §13 trước khi mở sang Wave 2.

## Scope & Ownership
- **Tạo mới:**
  - `services/footage-service/tests/test_canonicalize_and_index.py`
  - `services/footage-service/tests/test_hybrid_search.py`

## Implementation Checklist
1. `test_canonicalize_and_index.py`:
   - `original.lang='en'` không gọi LLM, `canonical_reviewed=True`.
   - `original.lang='vi'` gọi LLM, giữ `motorbike (xe máy)`, lần 2 trúng `llm_cache`.
   - `EmbeddingProvider` lỗi → `index_status='pending'`, giữ nguyên dòng index cũ, enqueue `FootageIndexJob`.
   - `index` 2 lần không tạo dòng thừa; `index_epoch` chỉ tăng khi `descriptor_hash` đổi.
   - Callback `index-status` đặt `failed`.
2. `test_hybrid_search.py`:
   - Hard filter `0.75 * est_duration_s` loại clip 3s khi `est=6s` (dù cosine=0.99); `allow_short=True` thì giữ lại.
   - `orientation` prefer vs strict; `exclude_footage_ids`; `restrict_to_footage_ids`.
   - RRF tính đúng giá trị công thức với 2 danh sách cố định.
   - Boost: thiếu `must_have` nhân `0.85` có sàn `0.6`; `avoid` nhân `0.5`.
   - Tắt/lỗi `inference-service` → chạy sparse-only và ghi `stages_skipped['dense']`.
   - `ENGINE_IMPL=v0` chuyển về `SearchV0Adapter`.

## Acceptance Criteria
- `uv run pytest services/footage-service/tests` pass 100%.
- `uv run ruff check services/footage-service` pass 100%.

## Execution Log
- **Assigned Agent:** Footage Service Agent
- **Started At:** 2026-12-08
- **Completed At:** 2026-12-08
- **Verification Output:**
  - `uv run --directory services/footage-service --no-project python -m pytest tests -q` → `100 passed in 6.31s` (exit 0)
  - `uv run --directory services/footage-service --no-project python -m ruff check .` → `All checks passed!` (exit 0)
- **Notes / Blockers:**
  - Added `tests/test_canonicalize_and_index.py` (5 tests): English skips LLM and is reviewed; Vietnamese is translated once, keeps `motorbike (xe máy)`, and the second canonicalizer reuses `footage.llm_cache`; embedding outage keeps the old `index_rows` row intact, sets `index_status='pending'` and enqueues one `FootageIndexJob`; `index` is idempotent and `index_epoch`/`vocab_version` only bump when `descriptor_hash` changes; `PATCH /internal/footage/{id}/index-status` persists `failed`.
  - Added `tests/test_hybrid_search.py` (11 tests): engine-level hard filters (`0.75 * est_duration_s`, orientation prefer/strict, exclude/restrict), exact weighted RRF over two fixed lists, `must_have` 0.85/floor 0.6 and `avoid` 0.5 multipliers, sparse-only degradation with `stages_skipped['dense']`, `smart=false` skip path, and `ENGINE_IMPL=v0` → `SearchV0Adapter`.
  - Tests drive the real `HybridFootageEngine` through a small in-memory `AsyncSession` fake that emulates the compiled duration/orientation/exclude/restrict clauses; no contract or root workspace files were modified.
