# T1-FT-06 — Footage Service: Data Migration Script (`v0.1` → `v0.2`)

- **ID:** `T1-FT-06`
- **Wave:** `Wave 1`
- **Owner:** `Footage Service Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T1-FT-01`, `T1-FT-03`
- **Blocks:** `T4-DATA-01`

## Dependency Gate
Kiểm tra `T1-FT-01` và `T1-FT-03` đã `Status: done`.

## Context
Nếu DB đã có clip nhập ở MVP 1 (`metadata` v0.1, `descriptor IS NULL`), script này chuyển đổi toàn bộ sang `FootageDescriptorV2` và đẩy vào hàng đợi/index một cách idempotent (`TDD §4.12`).

## Scope & Ownership
- **Tạo mới:**
  - `services/footage-service/src/footage_service/scripts/__init__.py`
  - `services/footage-service/src/footage_service/scripts/migrate_v1_to_v2.py`
  - `services/footage-service/tests/test_migrate_v1_to_v2.py`

## Implementation Checklist
1. Chọn các `footage.items` có `descriptor IS NULL`.
2. Dùng `upgrade_metadata_v0_to_descriptor_v2` chuyển `metadata` → `OriginalText`.
3. Gọi `canonicalize_descriptor` ở chế độ batch: tối đa **4 request song song** (`asyncio.Semaphore(4)`), rate-limit rõ ràng, log tiến độ.
4. Gán `canonical_source="auto_translated"`, `canonical_reviewed=False`, `shot_type="unknown"`, `mood="unknown"`, `needs_review=True`, tính `completeness` & `descriptor_hash`, giữ nguyên `metadata` & `search_tsv` cũ, sau đó gọi `IndexingService.maybe_index`.
5. Test idempotency: chạy 2 lần trên cùng tập clip cũ, lần 2 bỏ qua hoàn toàn không gọi LLM hay ghi lại DB.

## Acceptance Criteria
- `uv run pytest services/footage-service/tests/test_migrate_v1_to_v2.py` pass 100%.

## Execution Log
- **Assigned Agent:** Footage Service Agent
- **Started At:** 2026-12-08
- **Completed At:** 2026-12-08
- **Verification Output:**
  - `uv run --directory services/footage-service --no-project python -m pytest tests/test_migrate_v1_to_v2.py -q --noconftest` → `9 passed in 4.60s`.
  - `uv run --directory services/footage-service --no-project python -m ruff check src/footage_service/scripts tests/test_migrate_v1_to_v2.py` → `All checks passed!`.
  - Plain (conftest-loaded) pytest is temporarily blocked by the parallel `T1-FT-04` work: `tests/conftest.py` imports `footage_service.main`, which imports `search/boost.py` → `from contracts.models import Candidate, SearchProfileV1` (not yet added to contracts). Not caused by this task; re-run without `--noconftest` once `T1-FT-04` lands.
  - CLI smoke: `python -m footage_service.scripts.migrate_v1_to_v2 --help` prints all options.
- **Notes / Blockers:**
  - New files only: `scripts/__init__.py`, `scripts/migrate_v1_to_v2.py`, `tests/test_migrate_v1_to_v2.py`. No edits to `search/**`, `search.py`, `routers/footage.py`, `tests/conftest.py`, `packages/contracts/`, or root `pyproject.toml`/`uv.lock`.
  - Selects `FootageItem.descriptor IS NULL`, upgrades via `upgrade_metadata_v0_to_descriptor_v2`, canonicalizes with `asyncio.Semaphore(4)` + optional rate limiter + progress logs; `shot_type`/`mood` = `unknown`, `canonical_reviewed=False`, `needs_review=True`, `completeness`/`descriptor_hash` computed; legacy `metadata` and `search_tsv` untouched.
  - Per-clip `LLMUnavailableError` (or any canonicalizer failure) keeps the provisional canonical text, saves the descriptor with `index_status='pending'` and publishes `FootageIndexJob`; the batch never aborts.
  - Idempotent by `footage_id`: second run selects 0 rows → 0 LLM calls, 0 commits, 0 index rows.
  - `session_factory` is optional; the CLI passes one so each concurrent canonicalizer writes the LLM cache in its own session.
