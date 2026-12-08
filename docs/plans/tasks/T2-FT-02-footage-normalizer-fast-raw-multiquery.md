# T2-FT-02 — Footage Service: Tầng 0 Normalizer (`fast_raw`), Tầng 1 Lint/Profile & Tầng 3 Multi-Query

- **ID:** `T2-FT-02`
- **Wave:** `Wave 2`
- **Owner:** `Footage Service Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T1-FT-02`, `T1-FT-04`, `T2-FT-01`
- **Blocks:** `T2-FT-03`, `T2-API-03`

## Dependency Gate
Kiểm tra `T1-FT-02`, `T1-FT-04` và `T2-FT-01` đều đã `Status: done`.

## Context
Hoàn thiện Tầng 0 (biến câu tìm tay tiếng Việt thành `SceneVisualQueryV2`), cơ chế `fast_raw` (để UI hiện kết quả thô trong ≤ 0.8s song song với Normalizer), chế độ `smart=false` (chỉ tìm từ khóa), Tầng 1 Validate/Lint + gộp `SearchProfileV1.avoid_default`, và Tầng 3 Multi-query (`visual` + tối đa 2 `alt_visuals`).

Tham chiếu: `docs/tdd/MVP-2-footage-engine.md` §8.1, §8.2, §8.4, §9.1; `docs/contracts/MVP-2-CONTRACT.md` §0(6), §1.3, §4.

## Scope & Ownership
- **Tạo mới:**
  - `services/footage-service/src/footage_service/search/normalizer.py`
  - `services/footage-service/tests/test_normalizer_and_multiquery.py`
- **Cập nhật:**
  - `services/footage-service/src/footage_service/search/hybrid_engine.py`

## Implementation Checklist
1. `normalizer.py` (Tầng 0 cho `mode="free_text"`):
   - Nhánh `smart=False`: không gọi vector hay LLM, chỉ chạy `tsv_en` + `tsv_orig` trên `text`.
   - Nhánh `fast_raw=True`: bỏ qua Normalizer & Rerank B; embed thẳng `text` (1 vector) + `tsv_orig` → trả nhanh ≤ 0.8s.
   - Nhánh đầy đủ (`fast_raw=False, smart=True`):
     - Nếu `word_count(text) <= 3`: prompt chỉ dịch sát nghĩa cụm từ thành `visual`, tách `keywords`, cấm tự điền `shot_type`/`mood`.
     - Nếu dài hơn: prompt sinh `SceneVisualQueryV2` đầy đủ kèm `preferred_terms` của topic và top-60 `footage_vocabulary`.
     - Dùng `LLM_FAST_MODEL="high"`, `timeout=NORMALIZE_TIMEOUT_MS` (`1500ms`), cache theo `(text, topic_id, vocab_version)`.
     - Chạy `validate_footage_query` lên output Normalizer; nếu lỗi tự sửa 1 lần; nếu vẫn lỗi/timeout → fallback raw path và ghi `stages_skipped['normalize']`.
2. Tầng 1 (`hybrid_engine.py`):
   - Với `mode="structured"`: chạy `validate_footage_query`; invalid → raise `422` theo chuẩn `MVP-2-CONTRACT.md` §4.
   - Gộp `SearchProfileV1.avoid_default` vào `avoid` (max 5, ưu tiên `avoid` của query), chuẩn hóa keywords; trả về `SearchResult.parsed_query`.
   - Hỗ trợ `mode="browse"`: chỉ áp `SearchFilters`, trả clip theo `created_at DESC`, không qua vector/RRF.
3. Tầng 3 (`ENABLE_MULTI_QUERY`):
   - Khi bật cờ và query có `alt_visuals`: render `[visual] + alt_visuals` (max 3), gọi **1 lần** `embed_query` batch, lấy dense top-30 từng vector, hợp nhất vào RRF với trọng số `1.0 / 0.6 / 0.6` (giữ điểm tốt nhất cho mỗi clip).

## Acceptance Criteria
- `uv run pytest services/footage-service/tests/test_normalizer_and_multiquery.py` pass 100%.
- Đủ test case §13: câu ≤ 3 từ không thêm chi tiết, timeout fallback không 500, multi-query không trùng clip, `422` format chuẩn.

## Execution Log
- **Assigned Agent:** Footage Service Agent
- **Started At:** 2026-12-08
- **Completed At:** 2026-12-08
- **Verification Output:**
  ```
  $ uv run --directory services/footage-service --no-project python -m pytest tests -q
  ........................................................................ [ 53%]
  ..............................................................           [100%]
  134 passed in 6.23s

  $ uv run --directory services/footage-service --no-project python -m ruff check .
  All checks passed!
  ```
  `tests/test_normalizer_and_multiquery.py` alone: `18 passed in 1.34s`.
- **Notes / Blockers:**
  - Layer 0 lives in `search/normalizer.py`: short (`<= 3` words) uses a
    translation-only schema (`ShortNormalizeOutput`) so `shot_type`/`mood`
    cannot be invented; long uses the full `SceneVisualQueryV2` schema with
    `preferred_terms` + top-60 merged `footage_vocabulary` terms. Cache key is
    `(text, topic_id, vocab_version, prompt_version)`; tag
    `normalize-short-v1` / `normalize-full-v1` keeps the two prompts apart.
  - Invalid output triggers exactly one repair call; timeout is enforced both
    inside `LLMProvider` (`timeout_s`) and with `asyncio.wait_for`. Any failure
    returns `parsed_query=None` + `stages_skipped['normalize']`, so the engine
    runs the raw path and never raises. Raw paths in the engine set
    `parsed_query=None` too, matching the contract's optional field.
  - Layer 1: `structured` invalid -> `AppError(422, VALIDATION_ERROR)` with
    `ErrorDetail(field=<lint path>, reason=<lint code>, extra={message, allowed?})`,
    matching MVP-2-CONTRACT §4. `avoid_default` merges query-first up to 5;
    keywords are lowercased / `#`-stripped / de-duplicated.
  - Layer 3: one `embed_query` batch for `[visual] + alt_visuals` (max 3),
    dense top-30 per vector, RRF weights `1.0 / 0.6 / 0.6`; `fuse` already
    merges by `footage_id`, so clips are not duplicated.
  - Raw free-text path feeds one token per term to `tsv_en` (OR semantics) plus
    `tsv_orig`; `fast_raw` performs exactly one `embed_query` call.
  - `browse` applies `SearchFilters` (including index-row chips via sub-select),
    orders by `created_at DESC`, skips the index-existence check and does no
    vector/RRF/boost.
  - Engine owns any lazily built `AnthropicLLMProvider` and the `/search` route
    now calls `engine.aclose()` in a `finally` so the httpx client is released.
