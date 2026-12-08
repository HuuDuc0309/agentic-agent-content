# T3-FT-02 — Footage Service: Tầng 10 Hungarian Assignment (`scipy`)

- **ID:** `T3-FT-02`
- **Wave:** `Wave 3`
- **Owner:** `Footage Service Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T2-FT-03`
- **Blocks:** `T3-FT-03`, `T3-QA-01`

## Dependency Gate
Kiểm tra `T2-FT-03` đã `Status: done`.

## Context
Khi `probe_footage` hoặc prefetch kiểm tra cả kịch bản gồm nhiều scene, không được để 5 scene đều đề xuất cùng 1 clip làm top-1 nếu kho có các clip khác đủ tốt (`TDD §8.10`). Dùng `scipy.optimize.linear_sum_assignment` giải bài toán phân công tối ưu trên top-5 ứng viên của từng scene.

## Scope & Ownership
- **Cập nhật:**
  - `services/footage-service/pyproject.toml` *(thêm `scipy>=1.14.0`)*
  - `services/footage-service/src/footage_service/search/hybrid_engine.py`
- **Tạo mới:**
  - `services/footage-service/src/footage_service/search/assignment.py`
  - `services/footage-service/tests/test_assignment.py`

## Implementation Checklist
1. `assignment.py`:
   - Xây dựng ma trận chi phí `-score` giữa `N` scene và tập hợp `M` ứng viên duy nhất nằm trong top-5 các scene (nếu `M < N` hoặc một số scene chỉ có chung 1 clip tốt duy nhất, mở rộng cột cho phép lặp với penalty `score * 0.7` cho bản sao thứ 2 trở đi).
   - Chạy `scipy.optimize.linear_sum_assignment(cost_matrix)`.
   - Với mỗi scene: nếu clip được gán là bản lặp lại của clip đã gán cho scene khác trước đó → nhân điểm `0.7` và thêm `"reused_in_script"` vào `Candidate.flags`.
   - Đưa clip được gán lên vị trí đầu (`index 0`) của danh sách candidates của scene đó; giữ nguyên thứ tự các candidates còn lại.
2. Tích hợp vào `HybridFootageEngine.search_batch(..., assign=True)`.
3. Unit tests (`TDD §13`):
   - 3 scene cùng query trên kho ≥ 3 clip tốt → 3 top-1 khác nhau hoàn toàn.
   - 3 scene nhưng kho chỉ có 1 clip tốt → clip đó lặp với penalty `0.7` và flag `reused_in_script`.

## Acceptance Criteria
- `uv run pytest services/footage-service/tests/test_assignment.py` pass 100%.

## Execution Log
- **Assigned Agent:** Footage Service Agent
- **Started At:** 2026-12-08
- **Completed At:** 2026-12-08
- **Verification Output:**
  - Dependency gate: `T2-FT-03` is `Status: done`.
  - `uv run --directory services/footage-service --no-project python -m pytest tests -q` → `161 passed in 9.70s`
  - `uv run --directory services/footage-service --no-project python -m ruff check .` → `All checks passed!`
  - `tests/test_assignment.py` → `5 passed in 0.40s` (3 distinct top-1 with ≥3 good clips; single-clip repeat with `0.7` penalty + `reused_in_script`; `assign=False` ordering untouched; pure `assign_results` duplicate/order cases).
- **Notes / Blockers:**
  - `services/footage-service/src/footage_service/search/assignment.py` builds a `-score` cost matrix over the union of each scene's top-5 clips, duplicates every clip into `N` copies (2nd+ copy penalised `×0.7`) so the solver always has a feasible match, then runs `scipy.optimize.linear_sum_assignment`.
  - Repeats are detected in script order: the first scene keeps the full score, later scenes get `score × 0.7` and the `reused_in_script` flag. The assigned clip moves to index `0`; the remaining candidates keep their relative order. Input `SearchResult`s are not mutated (`model_copy`).
  - Wired into `HybridFootageEngine.assign_scenes(...)`; `search_batch(..., assign=False)` bypasses it unchanged. `hybrid_engine.py` was edited with narrow Edit calls only (T3-FT-01 rerank-b work in the same file was left untouched).
  - `scipy>=1.14.0` added to the service `pyproject.toml`; scipy 1.17.1 installed into the service venv only (`uv pip install --python services/footage-service/.venv/...`). Root `pyproject.toml`/`uv.lock` untouched; `packages/contracts` untouched.
  - Orientation note: at equal top-5 candidate sets across scenes the Hungarian solver may assign in a different (still optimal) permutation; tests assert distinct top-1 sets, not a fixed order.
