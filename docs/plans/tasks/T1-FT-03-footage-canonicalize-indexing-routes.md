# T1-FT-03 — Footage Service: Canonicalizer, `IndexingService`, Reindex & Descriptor Routes

- **ID:** `T1-FT-03`
- **Wave:** `Wave 1`
- **Owner:** `Footage Service Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T0-03`, `T1-FT-01`, `T1-FT-02`
- **Blocks:** `T1-FT-04`, `T1-FT-06`, `T1-MW-01`, `T2-FT-01`

## Dependency Gate
Kiểm tra `T0-03`, `T1-FT-01` và `T1-FT-02` đều đã `Status: done`.

## Context
Hiện thực hóa luồng Ingest → Canonicalize → Build Index → Reindex trong `footage-service` (`TDD §7`, `MVP-2-CONTRACT.md §2.3, §3`). Mọi việc ghi DB index chỉ nằm trong `footage-service` (một đường code duy nhất `IndexingService`), còn `media-worker` chỉ là queue runner gọi lại `/internal/footage/{id}/index`. Lưu ý: hàm tiền xử lý tiếng Việt (`unaccent` + bigram âm tiết `tai_nghe`) phải được tách dùng chung cho cả lúc index (`tsv_orig`) lẫn lúc tìm tay (`T1-FT-04`).

## Scope & Ownership
- **Tạo mới:**
  - `services/footage-service/src/footage_service/text_prep.py`
  - `services/footage-service/src/footage_service/canonicalize.py`
  - `services/footage-service/src/footage_service/indexing.py`
- **Cập nhật:**
  - `services/footage-service/src/footage_service/mq.py` *(publish `FootageIndexJob` & `FootageReindexJob`)*
  - `services/footage-service/src/footage_service/routers/footage.py`

## Implementation Checklist
1. `text_prep.py`:
   - `prepare_orig_sparse_text(text: str) -> str`: normalize Unicode, lowercase, tách âm tiết, tạo thêm bigram nối bằng `_` (`tai nghe` → `tai nghe tai_nghe`) để dùng trước `unaccent` + `to_tsvector('simple', ...)`.
   - `build_tsquery_en(terms: list[str]) -> str` & `build_tsquery_orig(text: str) -> str`: làm sạch toán tử đặc biệt (`&`, `|`, `!`, `:`, `(`, `)`, `*`), cụm nhiều từ trong `en` nối `<->`, còn lại nối `|`.
2. `canonicalize.py`:
   - `canonicalize_descriptor(original: OriginalText, topic_tags: list[str], top_keywords: list[str]) -> CanonicalText`:
     - Nếu `original.lang == "en"`: chuẩn hóa trực tiếp không gọi LLM (`canonical_source="user"`, `canonical_reviewed=True`).
     - Nếu `original.lang == "vi"`: gọi `LLMProvider` (`LLM_FAST_MODEL="high"`, cached via `LLMCache`), tuân thủ quy tắc §7.4 (giữ tên riêng/thương hiệu, `motorbike (xe máy)`, không thêm chi tiết).
3. `indexing.py` (`IndexingService`):
   - `maybe_index(footage_id)`: gọi từ cả `PATCH /ingest-result` (khi `status=='ready'`) và `PUT /descriptor` / `POST /footage`.
   - `index(footage_id, force=False, run_id=None)`:
     1. Kiểm khớp `descriptor_hash`, `contract_version`, `embedding_model`, `template_variant`; skip nếu trùng và không `force`.
     2. Render bằng `render_embedding_text(..., variant=settings.template_variant)`.
     3. Gọi `EmbeddingProvider.embed_passage`. Nếu lỗi → set `index_status='pending'` + publish `FootageIndexJob` (giữ nguyên dòng cũ trong `index_rows`).
     4. Build `tsv_en` (weight A/B/C/D) và `tsv_orig` (qua `prepare_orig_sparse_text` + `unaccent`).
     5. Transaction: xóa dòng `primary` cũ + insert dòng mới vào `index_rows`, cập nhật `items.index_status='indexed'`, tăng `index_epoch` & `vocab_version` trong `footage.settings`, nếu có `run_id` cập nhật `reindex_runs.done += 1`.
   - Reindex: `start_reindex(scope)`, tạo `reindex_runs`, publish lô 16 clip `FootageReindexJob`. Hỗ trợ `index_rows_next` khi `embedding_dim` đổi.
4. `routers/footage.py`:
   - Cập nhật `POST /internal/footage` (nhận `FootageMetadataV0` hoặc `FootageDescriptorV2`), `PATCH /ingest-result` (gọi `maybe_index`).
   - Mở rộng `GET /internal/footage` hỗ trợ các filter mới (`index_status`, `needs_review`, `metadata_suspect`, `completeness_lt`, `shot_type`, `mood`, `topic_tag`).
   - Thêm routes: `GET/PUT /internal/footage/{id}/descriptor`, `POST /internal/footage/{id}/canonicalize`, `POST /internal/footage/{id}/index`, `PATCH /internal/footage/{id}/index-status`, `POST /internal/footage/reindex`, `GET /internal/footage/reindex/{run_id}`.

## Acceptance Criteria
- Gọi `index` 2 lần liên tiếp không tạo dòng thừa, không tăng `index_epoch` lần 2.
- `text_prep` cho ra bigram ổn định, không crash với ký tự đặc biệt trong query.
- `uv run ruff check services/footage-service` pass.

## Execution Log
- **Assigned Agent:** `Footage Service Agent`
- **Started At:** 2026-12-08
- **Completed At:** 2026-12-08
- **Verification Output:**
  - `uv run --directory services/footage-service --no-project python -m pytest tests -q` → `59 passed in 3.84s`
  - `uv run --directory services/footage-service --no-project python -m ruff check .` → `All checks passed!`
- **Notes / Blockers:**
  - PM review gaps fixed:
    - `POST /internal/footage/{id}/index` now accepts optional `run_id` query param and forwards it to `IndexingService.index(..., run_id=run_id)`; `start_reindex` explicitly initialises `done=0, failed=0`.
    - `PATCH /internal/footage/{id}/index-status` accepts optional `run_id`; when the payload status is `failed`, `IndexingService.record_failed(run_id)` increments `reindex_runs.failed` and sets `finished_at` once `done + failed >= total`.
    - `mq._declare_queue` no longer sets `x-death-retry-backoffs-s`; index/reindex queues now declare only `x-dead-letter-exchange` + `x-dead-letter-routing-key`, matching `media-worker` and avoiding RabbitMQ `PRECONDITION_FAILED`.
    - `pyproject.toml` gained `anthropic>=0.40.0` and `httpx>=0.27.0` under `[project] dependencies` (missed from `T1-FT-02`).
  - New tests in `tests/test_indexing.py`: index route `run_id` → `reindex_runs.done`/`finished_at`; index-status `run_id` failure accounting; reindex start → GET roundtrip (incl. 404); `PUT /descriptor` lint rejection and warning-save path.
  - `tests/conftest.py`: `FakeAsyncSession` now tracks `ReindexRun` rows and resolves reindex-run selects; reusable `app` fixture added so tests can override `get_indexing_service`.
  - `PUT /descriptor` maps `canonical.keywords` below the 2-item minimum to body validation (`body.canonical.keywords`), which the test asserts by substring.
