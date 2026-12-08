# T1-EVAL-01 — QA / Eval: Eval Harness (`A0..A7`, Smoke CI & Report Generator)

- **ID:** `T1-EVAL-01`
- **Wave:** `Wave 1`
- **Owner:** `QA / Eval Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T0-03`, `T0-04`, `T1-INF-02`
- **Blocks:** `T4-EVAL-01`, `T4-EVAL-02`

## Dependency Gate
Kiểm tra `T0-03`, `T0-04` và `T1-INF-02` đã `Status: done`.

## Context
Xây dựng hệ thống đánh giá chất lượng search trước khi có kho clip thật (`TDD §12.3, §12.8`). Lưu ý: vì MVP 2 bỏ Visual Verify (Tầng 9) và Rerank A để ở cờ tắt, cấu hình ablation chạy từ `A0` (`SearchV0Adapter`) đến `A7` (`Rerank B`). Phải có chế độ `smoke` chạy bằng fake embedding deterministic để chạy nhanh trong CI.

Tham chiếu: `docs/tdd/MVP-2-footage-engine.md` §12.1, §12.3, §12.4, §12.8.

## Scope & Ownership
- **Tạo mới:**
  - `tests/eval/__init__.py`
  - `tests/eval/metrics.py`
  - `tests/eval/run_eval.py`
  - `tests/eval/smoke_golden.jsonl` *(10 query cố định + mini catalog fixture cho CI)*
  - `eval/configs/A0.yaml` .. `A7.yaml`
  - `reports/footage/.gitkeep`

## Implementation Checklist
1. `metrics.py`: cài đặt chuẩn xác các hàm pure Python:
   - `hit_at_k(ranked_ids, labels, k)` (bỏ qua mẫu `missing`)
   - `mrr_at_5(ranked_ids, labels)`
   - `ndcg_at_5(ranked_ids, labels)` (gain = `0, 1, 2`)
   - `missing_recall_precision(preds, expected)`
   - `coverage_confusion_matrix(preds, expected)` (3×3: `good`, `weak`, `missing`)
   - `percentile(latencies_ms, p)` (p50, p95)
2. `eval/configs/A0.yaml` .. `A7.yaml`: mỗi file mô tả `engine_impl`, feature flags (`ENABLE_MULTI_QUERY`, `ENABLE_RERANK_A`, `ENABLE_RERANK_B`), fusion weights (`W_DENSE_ALT`, `W_SPARSE_EN`, `W_SPARSE_ORIG`, `RRF_K`), `template_variant`.
3. `run_eval.py`:
   - CLI hỗ trợ `--config`, `--split (dev|test|all)`, `--golden`, `--snapshot`, `--smoke`.
   - Hỗ trợ `restrict_to_footage_ids` trong `SearchFilters` từ snapshot JSON.
   - Đọc `llm_cost_usd` & `latency_ms` từ kết quả search.
   - Sinh báo cáo JSON + Markdown vào `reports/footage/{timestamp}_{git_sha}.{json,md}` (gồm bảng metric, ma trận coverage, thống kê lỗi M/Q/R/F/X nếu có nhãn, danh sách query trượt kèm top-3).
4. Viết unit test cho `metrics.py` & smoke run `make eval-footage-smoke`.

## Acceptance Criteria
- `make eval-footage-smoke` pass và xuất ra báo cáo `.json` + `.md` hợp lệ.
- `uv run pytest tests/eval` & `uv run ruff check tests/eval` pass 100%.

## Execution Log
- **Assigned Agent:** QA / Eval Agent
- **Started At:** 2026-12-08T00:00:00Z
- **Completed At:** 2026-12-08T10:57:33Z
- **Verification Output:**
  - `uv run --no-sync pytest tests/eval` → `16 passed`.
  - `uv run --no-sync ruff check tests/eval` → `All checks passed!`.
  - `uv run --no-sync python tests/eval/run_eval.py --smoke` → `config=A0 split=all queries=10`, `hit@3=1.0000 mrr@5=1.0000 ndcg@5=0.9825`; wrote `reports/footage/{timestamp}_{git_sha}.{json,md}`.
  - `python tests/eval/run_eval.py --smoke --config A0..A7` → all 8 configs run; later stages rank no worse (A0 hit@3 1.0 / A7 1.0 on the fixture, MRR/nDCG rise with rerank).
  - `--split dev` selects 5/10 samples; a non-smoke run without `tests/eval/footage_golden.jsonl` fails cleanly with exit 1.
  - `make` is not installed on this Windows shell, so the exact command verified is the direct CLI (`uv run python tests/eval/run_eval.py --smoke`), which is what `eval-footage-smoke` invokes.
- **Notes / Blockers:**
  - Deliverables: `tests/eval/{__init__,metrics,run_eval,test_eval_metrics}.py`, `tests/eval/smoke_golden.jsonl` + `tests/eval/smoke_golden.catalog.json` (mini catalog), `eval/configs/A0..A7.yaml`, `reports/footage/.gitkeep`.
  - `--smoke` runs fully in memory: deterministic feature-hash embeddings (no model/DB/network) over the bundled 16-clip catalog; A0 emulates `SearchV0Adapter` (FTS only) and A1–A7 exercise dense/sparse/RRF/multi-query/rerank as rank-shaping passes.
  - Non-smoke mode POSTs `SearchBatchV2Request` to `{FOOTAGE_SERVICE_URL}/internal/footage/search` with `SearchFilters.restrict_to_footage_ids` from `--snapshot`; report carries config flags, `embedding_model`, `rerank_model`, `prompt_version`, `template_variant`, `calibration_id` and snapshot ids for reproducibility.
  - `tests/eval/test_eval_metrics.py` is a unit test for `metrics.py` and the smoke runner. Not written (no implementation in repo yet): `harvest.py` (`eval-harvest`), `benchmark.py` (`bench-footage`); `footage_golden.jsonl` is a real-data artifact for Phase 0 and is loaded only in non-smoke mode. Assumed endpoint contract for real mode: `/internal/footage/search` returns `SearchBatchV2Response` with per-result `latency_ms`; `llm_cost_usd` read from result/`search_events` when present.
