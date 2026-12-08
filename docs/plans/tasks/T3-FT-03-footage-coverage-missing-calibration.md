# T3-FT-03 — Footage Service: Tầng 11 Coverage, `missing_terms`, `why_weak` & Calibration CLI

- **ID:** `T3-FT-03`
- **Wave:** `Wave 3`
- **Owner:** `Footage Service Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T3-FT-01`, `T3-FT-02`
- **Blocks:** `T3-QA-01`, `T4-EVAL-02`

## Dependency Gate
Kiểm tra `T3-FT-01` và `T3-FT-02` đều đã `Status: done`.

## Context
Engine phải tự biết lúc nào kho đủ dùng (`good`), hơi lệch (`weak`), hay thật sự thiếu (`missing`) để tránh gán bừa hoặc tốn tiền AI Gen oan ở MVP 4 (`TDD §8.11, §12.5`). Ngưỡng `T_low`, `T_high` không hardcode cảm tính mà đọc từ bảng `footage.calibration` (có fallback mặc định trước khi chạy calibration). Ngoài ra `missing_terms` đếm bằng SQL thuần (0 LLM) để sinh `why_weak` tiếng Việt cho Agent.

## Scope & Ownership
- **Tạo mới:**
  - `services/footage-service/src/footage_service/search/coverage.py`
  - `services/footage-service/src/footage_service/calibration.py`
  - `services/footage-service/src/footage_service/scripts/calibrate.py`
  - `services/footage-service/tests/test_coverage_and_calibration.py`
- **Cập nhật:**
  - `services/footage-service/src/footage_service/search/hybrid_engine.py`

## Implementation Checklist
1. `coverage.py`:
   - `classify_coverage(candidates, t_low, t_high)` đúng bảng TDD §8.11:
     - Đã có verdict (Tầng 8 chạy): top-1 `match` → `good`; tất cả top-5 `mismatch` & `top1.score < t_high` → `missing`; còn lại → `weak`.
     - Chưa có verdict (`probe` hoặc `ENABLE_RERANK_B=false`): `top1.score >= t_high` → `good`; `top1.score < t_low` → `missing`; còn lại → `weak` (nếu rỗng candidates → `missing`).
   - `compute_missing_terms(session, parsed_query, restrict_to_footage_ids=None) -> list[str]`: 1 câu SQL kiểm tra từng thuật ngữ (`subjects + must_have + keywords`) trên `tsv_en` của các dòng `is_active=True`, trả về danh sách thuật ngữ có 0 clip khớp.
   - `format_why_weak_vi(missing_terms, parsed_query, coverage) -> str`: sinh câu giải thích tiếng Việt ngắn gọn, rõ thuật ngữ nào có / thuật ngữ nào thiếu.
2. `hybrid_engine.py`: đọc `calibration` đang `is_active=True` (nếu chưa có bản active thì dùng default `T_low=0.30, T_high=0.65`), ghi `calibration_id` vào `footage.search_events`.
3. `calibration.py` & `scripts/calibrate.py` (chạy qua `make calibrate-footage`):
   - Nhận file kết quả/dev split của golden set (`score` top-1 + nhãn thật).
   - Tìm `T_low` lớn nhất sao cho `Missing Precision(dev) >= 0.85`.
   - Tìm `T_high` nhỏ nhất sao cho tỉ lệ clip nhãn `2` ở top-1 trong nhóm `good` `>= 0.85`.
   - Ghi vào `footage.calibration` và chuyển `is_active=True` (tắt bản cũ) trong 1 transaction.
4. Viết unit tests cho boundary `T_low`/`T_high`, `missing_terms`, và solver tìm ngưỡng.

## Acceptance Criteria
- `uv run pytest services/footage-service/tests` pass 100%.
- `uv run ruff check services/footage-service` sạch lỗi.

## Execution Log
- **Assigned Agent:** Footage Service Agent
- **Started At:** 2026-12-08
- **Completed At:** 2026-12-08
- **Verification Output:**
  - Dependency gate: `T3-FT-01` and `T3-FT-02` both `Status: done`.
  - `uv run --directory services/footage-service --no-project python -m pytest tests -q` → `205 passed in 6.40s`
  - `uv run --directory services/footage-service --no-project python -m ruff check .` → `All checks passed!`
  - `uv run --directory services/footage-service --no-project python -m footage_service.scripts.calibrate --report /tmp/cal_report.json --dry-run` → `calibration: samples=2 t_low=0.9 t_high=0.9 missing_precision=1.0 good_label2_ratio=1.0` (plus the dev report JSON; no DB write in dry-run).
  - `tests/test_coverage_and_calibration.py` → 44 tests: `classify_coverage` score/verdict branches incl. exact `T_low`/`T_high` equality and empty candidates, `missing_terms` (all present / some missing / restricted snapshot / no-term short-circuit / single-statement SQL shape), Vietnamese `why_weak`, `T_low`/`T_high` solver boundaries, `parse_calibration_sample` (+`top3` fallback), one-transaction `write_calibration`, engine wiring (`calibration_id` on `search_events`, `missing_terms` on `SearchResult`, defaults when uncalibrated), and the CLI (`--report`, `--dev-split`, `--dry-run`).
- **Notes / Blockers:**
  - `search/coverage.py`: `classify_coverage` implements the TDD §8.11 table exactly (verdict branch first when any top-5 verdict is non-`unverified`). `compute_missing_terms` runs ONE parameterized SQL statement over `footage.index_rows` (`is_active`, `kind='primary'`, `tsv_en @@ plainto_tsquery('english', term)`, optional `restrict_to_footage_ids` snapshot scope via `jsonb_array_elements_text`); terms come from `subjects + must_have + keywords`. `format_why_weak_vi` names present vs missing terms (capped at 5) and falls back to coverage-only sentences.
  - `calibration.py` holds `DEFAULT_T_LOW=0.30`/`DEFAULT_T_HIGH=0.65` (re-exported by `search.coverage`), the solver (`_threshold_grid` = observed top-1 scores, so `T_low`/`T_high` are anchored on real data), `missing_precision`, `good_label2_ratio`, `CalibrationStore`/`read_active_thresholds`, and `write_calibration` (deactivate old active rows + insert new active row, single `commit()`).
  - `scripts/calibrate.py` reads either `tests/eval/run_eval.py` report JSON (`per_query`) or a golden JSONL, filters `--dev-split dev` by default, prints the solved thresholds, and writes `footage.calibration` unless `--dry-run`; `make calibrate-footage ARGS=...` already targets this module.
  - `hybrid_engine.py` reads `footage.calibration` once per engine (pipeline-preferred, cross-pipeline fallback), classifies coverage over `max(top_k, 20)` candidates so the verdict branch always sees top-5, populates `missing_terms` only for non-`good` results, and writes `calibration_id` into `footage.search_events`. Retrieval/ranking semantics and `top_k` slicing are unchanged.
  - `SearchResult` has no `why_weak` field by contract, so the Vietnamese sentence is exposed as the helper `format_why_weak_vi(...)` for `probe_footage`/UI consumers; `SearchResult.missing_terms` is what crosses the service boundary.
  - No changes to `packages/contracts`, root `pyproject.toml`/`uv.lock`, or other services. `GOOD_COVERAGE_THRESHOLD` (0.5) was removed from `hybrid_engine.py`; the v0 adapter keeps its own constant.
