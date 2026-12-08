# T1-FT-04 — Footage Service: `SearchV0Adapter` & `HybridFootageEngine` Cơ bản (A1–A4)

- **ID:** `T1-FT-04`
- **Wave:** `Wave 1`
- **Owner:** `Footage Service Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T0-03`, `T1-FT-01`, `T1-FT-02`, `T1-FT-03`
- **Blocks:** `T1-FT-05`, `T2-FT-01`, `T2-FT-02`

## Dependency Gate
Kiểm tra `T0-03`, `T1-FT-01`, `T1-FT-02`, `T1-FT-03` đều đã `Status: done`.

## Context
Thay thế `SearchV0` bằng kiến trúc `HybridFootageEngine` theo `FootageEnginePort`, nhưng giữ `SearchV0Adapter` (chọn bằng `ENGINE_IMPL=v0|hybrid`) làm đường lùi an toàn và làm baseline `A0`. Trong task này xây dựng trọn vẹn phần lõi retrieval: Hard filter (Tầng 2) → Dense + Sparse EN + Sparse orig (Tầng 4) → Weighted RRF (Tầng 5) → Boost/Penalty (Tầng 6) → Coverage sơ bộ + Logging `search_events` + Suy giảm êm khi `inference-service` lỗi.

Tham chiếu: `docs/tdd/MVP-2-footage-engine.md` §3.3, §8.3, §8.5, §8.6, §8.13.

## Scope & Ownership
- **Tạo mới package `services/footage-service/src/footage_service/search/`:**
  - `__init__.py`
  - `v0_adapter.py`
  - `filters.py`
  - `retrieval.py`
  - `fusion.py`
  - `boost.py`
  - `hybrid_engine.py`
- **Cập nhật:**
  - `services/footage-service/src/footage_service/search.py` *(chuyển sang factory / compatibility wrapper hoặc giữ `FootageSearchEngine` alias để test cũ không gãy)*
  - `services/footage-service/src/footage_service/routers/footage.py` *(cập nhật `POST /internal/footage/search` nhận cả v0.1 & v0.2)*

## Implementation Checklist
1. `v0_adapter.py`: di chuyển `FootageSearchEngine` MVP 1 vào `SearchV0Adapter` implement `FootageEnginePort`.
2. `filters.py` (Tầng 2):
   - Luôn lọc `is_active=True`, `items.status='ready'`, `footage_id NOT IN exclude_footage_ids`.
   - Độ dài: `duration_s >= 0.75 * est_duration_s` (nếu có `est_duration_s`, trừ khi `allow_short=True` hoặc `min_duration_s` ghi đè).
   - Hướng: chỉ lọc cứng khi `orientation_strict=True` hoặc profile `strict`; ngược lại để xuống Tầng 6 boost/penalize.
   - Chip filters: `shot_types`, `moods`, `topic_tags`, `facets`, `source`, `restrict_to_footage_ids` (cho eval snapshot).
3. `retrieval.py` (Tầng 4):
   - Dense top-30 theo cosine (`1 - (embedding <=> :qvec)`), đặt `SET LOCAL hnsw.ef_search = 80` và `SET LOCAL hnsw.iterative_scan = relaxed_order` (khi có filter).
   - Sparse EN top-30 (`ts_rank_cd(tsv_en, to_tsquery('english', :q_en), 32)`).
   - Sparse gốc top-30 (`ts_rank_cd(tsv_orig, to_tsquery('simple', unaccent(:q_orig)), 32)` khi có `free_text`).
4. `fusion.py` (Tầng 5):
   - `RRF(d) = sum(w_l / (k + rank_l(d)))`, `k=60`, `w_dense=1.0`, `w_dense_alt=0.6`, `w_sparse_en=0.5`, `w_sparse_orig=0.3`. Giữ top-30.
5. `boost.py` (Tầng 6):
   - Áp 9 hệ số TDD §8.6 (`shot_type` match `1.08` / mismatch khác `unknown` `0.95`, `mood` `1.04`, `boost_topic_tags` `1.05`, `must_have` đủ `1.10` / thiếu mỗi mục `0.85` sàn `0.6`, `avoid` `0.5`, orientation prefer `1.05/0.92`, `duration >= est` `1.03`).
   - Chia cho max score để chuẩn hóa `[0, 1]`; ghi `breakdown`, `reasons`, `flags` (`needs_review`, `too_short`, `orientation_mismatch`).
6. `hybrid_engine.py`:
   - Kiểm tra xem có `index_rows` khớp `template_variant` & `embedding_model` hiện hành; nếu không có → `409` cho `structured`/`probe`, fallback `SearchV0Adapter` cho `manual`.
   - Suy giảm êm khi `EmbeddingProvider` lỗi → bỏ dense, chỉ chạy sparse, ghi `stages_skipped['dense']`.
   - Lưu `footage.search_events` (kèm `index_epoch`, `latency_ms`, `stages_run`, `stages_skipped`), không log full narration ra stdout.

## Acceptance Criteria
- Tất cả unit tests MVP 1 trong `test_search.py` vẫn pass.
- `uv run ruff check services/footage-service` sạch lỗi.

## Execution Log
- **Assigned Agent:** Footage Service Agent
- **Started At:** 2026-12-08
- **Completed At:** 2026-12-08
- **Verification Output:**
  - `uv run --directory services/footage-service --no-project python -m pytest tests -q` → `84 passed in 4.97s`
  - `uv run --directory services/footage-service --no-project python -m ruff check .` → `All checks passed!`
- **Notes / Blockers:**
  - `search/retrieval.py`: `bindparam` was used in `_vector_param` (L133) but missing from the `sqlalchemy` import; added it so the dense channel SQL compiles.
  - `tests/test_search_layers.py`: fixed `test_must_have_penalty_has_floor_and_avoid_halves` — the embedding text now contains `"charger"` only (2 of 3 must-haves missing → `0.85^2 = 0.7225`), and the floor sub-case uses 4 missing terms so `0.85^4 = 0.522` actually clamps to `MUST_HAVE_MISS_FLOOR = 0.6` (3 misses yields `0.614125`, which never reaches the floor).
  - Removed unused imports flagged by ruff (`HybridFootageEngine`, `HybridSearchDependencies`, `Candidate`).
