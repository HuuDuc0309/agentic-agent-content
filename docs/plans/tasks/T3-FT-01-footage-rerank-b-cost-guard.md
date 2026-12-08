# T3-FT-01 — Footage Service: Tầng 8 Rerank B (`high`) & Cost Guard

- **ID:** `T3-FT-01`
- **Wave:** `Wave 3`
- **Owner:** `Footage Service Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T1-FT-02`, `T2-FT-03`
- **Blocks:** `T3-FT-03`, `T3-QA-01`

## Dependency Gate
Kiểm tra `T1-FT-02` và `T2-FT-03` đều đã `Status: done`.

## Context
Rerank B là tầng chấm điểm ngữ nghĩa sâu nhất trong MVP 2 (vì Rerank A giữ cờ tắt và Visual Verify đã bỏ ở MVP 2). Nó đọc `narration` tiếng Việt của scene (thứ không hề đưa vào vector) cùng `parsed_query` và top-8 ứng viên để sắp xếp lại top-5, gắn `verdict` (`match`/`partial`/`mismatch`) và lý do ngắn ≤ 20 từ bằng tiếng Việt (`TDD §8.8, §14.3, §14.4`).

## Scope & Ownership
- **Tạo mới:**
  - `services/footage-service/src/footage_service/search/rerank_b.py`
  - `services/footage-service/src/footage_service/search/cost_guard.py`
  - `services/footage-service/tests/test_rerank_b.py`
- **Cập nhật:**
  - `services/footage-service/src/footage_service/search/hybrid_engine.py`

## Implementation Checklist
1. `cost_guard.py`: kiểm `current_cost_usd` của search/request so với `LLM_COST_CAP_PER_SEARCH_USD`; nếu sắp vượt thì từ chối chạy Rerank B và trả lý do `cost_cap_exceeded`.
2. `rerank_b.py`:
   - Điều kiện chạy: `ENABLE_RERANK_B=True`, `profile in ("verify", "manual")`, `fast_raw=False`, `smart=True`, và còn ít nhất 1 ứng viên.
   - Input cho mỗi ứng viên (tối đa top-8): `id`, `original.title`, `canonical.visual`, `subjects`, `actions`, `shot_type`, `mood`, `duration_s`. Bọc toàn bộ text user/narration trong block chống prompt injection và yêu cầu bỏ qua mọi chỉ thị bên trong.
   - Gọi `LLMProvider` với `LLM_STRONG_MODEL="high"`, `temperature=0`, `timeout=RERANK_B_TIMEOUT_MS` (`6000ms`), cache `llm_cache` theo hash `(parsed_query, sorted[(id, descriptor_hash)], prompt_version)`.
   - Parse Pydantic JSON `{"ranking": [{"id", "verdict", "reason"}]}`: lọc bỏ `id` lạ; ứng viên bị LLM bỏ sót đẩy xuống cuối danh sách với `verdict="unverified"`; `reason` đưa vào `Candidate.reasons`.
   - Lỗi/timeout → giữ nguyên thứ tự pre-rerank (`verdict="unverified"`), ghi `stages_skipped["rerank_b"]`.
   - Ghi token & `llm_cost_usd` vào `footage.search_events`.
3. Viết unit tests trong `test_rerank_b.py` (cache hit, id lạ/thiếu, timeout fallback, cost cap skip).

## Acceptance Criteria
- `uv run pytest services/footage-service/tests/test_rerank_b.py` pass 100%.

## Execution Log
- **Assigned Agent:** Footage Service Agent
- **Started At:** 2026-12-08
- **Completed At:** 2026-12-08
- **Verification Output:**
  - `uv run --directory services/footage-service --no-project python -m pytest tests -q` → `161 passed in 9.32s`
  - `uv run --directory services/footage-service --no-project python -m ruff check .` → `All checks passed!`
  - `uv run --directory services/footage-service --no-project python -m pytest tests/test_rerank_b.py -q` → `11 passed in 0.90s`
- **Notes / Blockers:**
  - `cost_guard.py` exposes `evaluate_cost_guard`/`permit_rerank_b`: Rerank B runs only when `spent + flat_estimate <= LLM_COST_CAP_PER_SEARCH_USD` (pessimistic `RERANK_B_ESTIMATED_COST_USD=0.002`); otherwise it records `stages_skipped['rerank_b']='cost_cap_exceeded'`.
  - `rerank_b.py` gates on `ENABLE_RERANK_B`, `profile in {verify, manual}`, `fast_raw=False`, `smart=True`, a parsed query and ≥1 candidate; `probe`/`structured`-with-no-query/`more_like_this` never call the LLM.
  - Prompt wraps narration, query fields and every clip field in `<untrusted_data>...</untrusted_data>` with a system rule to ignore embedded instructions; provider adds a second wrapper. Unknown ids are dropped; omitted candidates move to the end as `unverified`; `reason` (≤20 words) becomes `Candidate.reasons`.
  - Cache key = hash of `(parsed_query, sorted[(id, descriptor_hash)], 'rerank-b-v1')` via `LLMCache`; a repeat search makes no second LLM call. Tokens + `llm_cost_usd` are added to `prepared.llm_calls`/`prepared.llm_cost_usd` and land on `footage.search_events`.
  - Timeout/error keeps the pre-rerank order, marks candidates `unverified` and records `stages_skipped['rerank_b']`; never raises a 500.
  - `hybrid_engine.py` runs Rerank B after Layer 6 boost (skipped for `more_like_this`/`browse`) and does not instantiate an LLM client when gating fails.
