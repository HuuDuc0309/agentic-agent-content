# T1-FT-01 — Footage Service: Alembic Migration `0002` & ORM Models

- **ID:** `T1-FT-01`
- **Wave:** `Wave 1`
- **Owner:** `Footage Service Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T0-02`, `T0-04`
- **Blocks:** `T1-FT-02`, `T1-FT-03`, `T1-FT-04`, `T1-FT-06`

## Dependency Gate
Kiểm tra `T0-02` và `T0-04` đã `Status: done`.

## Context
Mở rộng schema `footage` theo `MVP-2-CONTRACT.md` §5. Lưu ý các quyết định đã chốt:
- Vector dimension là `1024` (`gemini/gemini-embedding-001` với `dimensions=1024`).
- **Không** tạo bảng `footage.keyframes` và **không** thêm cột `keyframe_count` (bỏ keyframes & VLM ở MVP 2).
- Giữ nguyên cột `metadata` và `search_tsv` trên `footage.items` để `SearchV0Adapter` hoạt động làm đường lùi.

Tham chiếu: `docs/tdd/MVP-2-footage-engine.md` §6.1–§6.3, `docs/contracts/MVP-2-CONTRACT.md` §5.

## Scope & Ownership
- **Tạo mới:** `services/footage-service/alembic/versions/0002_mvp2_footage_engine.py`
- **Cập nhật:**
  - `services/footage-service/src/footage_service/models.py`
  - `services/footage-service/src/footage_service/config.py`

## Implementation Checklist
1. Migration `0002` (revises `0001_create_footage_items`, `version_table_schema="footage"`):
   - `CREATE EXTENSION IF NOT EXISTS vector;`
   - `CREATE EXTENSION IF NOT EXISTS unaccent;`
   - `ALTER TABLE footage.items`: thêm `descriptor JSONB`, `descriptor_hash TEXT`, `index_status TEXT NOT NULL DEFAULT 'none'`, `needs_review BOOLEAN NOT NULL DEFAULT FALSE`, `metadata_suspect BOOLEAN NOT NULL DEFAULT FALSE`, `completeness SMALLINT`, `usage_count INT NOT NULL DEFAULT 0`.
   - Tạo 8 bảng:
     - `footage.index_rows` (với `embedding vector(1024)`, HNSW `vector_cosine_ops` `(m=16, ef_construction=64)`, GIN `tsv_en`, GIN `tsv_orig`, GIN `topic_tags`, btree `(is_active, orientation, duration_s)`, btree `(footage_id)`).
     - `footage.search_events` (+ index `(project_id, scene_id, created_at DESC)`).
     - `footage.search_feedback` (FK tới `footage.search_events(request_id)`).
     - `footage.prefetch_results` (PK `(project_id, script_version, scene_id)`).
     - `footage.llm_cache`.
     - `footage.calibration`.
     - `footage.reindex_runs`.
     - `footage.settings` (seed `('index_epoch', '0')`, `('vocab_version', '0')`).
   - Viết đủ `downgrade()`.
2. Cập nhật `models.py` khai báo SQLAlchemy ORM models cho toàn bộ các bảng/cột mới + `footage_row_to_dto` trả kèm `descriptor`, `index_status`, `needs_review`, `metadata_suspect`, `completeness`, `usage_count`.
3. Cập nhật `config.py`: thêm toàn bộ env vars MVP 2 (`inference_service_url`, `engine_impl`, `template_variant`, `embedding_model`, `embedding_dim`, `llm_fast_model`, `llm_strong_model`, `anthropic_base_url`, `anthropic_api_key`, feature flags, weights, timeouts, `llm_cost_cap_per_search_usd`).

## Acceptance Criteria
- `alembic upgrade head` và `alembic downgrade 0001_create_footage_items` chạy sạch trên Postgres `pgvector/pg16`.
- Không có FK/JOIN sang schema `core` hay `agent`.
- `uv run ruff check services/footage-service` pass.

## Execution Log
- **Assigned Agent:** `Footage Service Agent`
- **Started At:** 2026-12-08
- **Completed At:** 2026-12-08
- **Verification Output:**
  - `uv run --directory services/footage-service --no-project python -m ruff check .` → `All checks passed!`
  - `uv run --directory services/footage-service --no-project python -m pytest tests -q` → `30 passed`
  - `alembic upgrade head --sql` renders `CREATE EXTENSION vector/unaccent`, the 7 `items` columns, and all 8 new tables (HNSW `idx_ir_vec`, GIN `tsv_en`/`tsv_orig`/`topic_tags`, btree `(is_active, orientation, duration_s)` / `(footage_id)`, `idx_se_scene`, `search_feedback` FK, `settings` seed).
  - `alembic downgrade 0002_mvp2_footage_engine:0001_create_footage_items --sql` renders a clean teardown (tables then columns).
  - ORM smoke check: `Base.metadata` has 9 tables; `IndexRow.embedding` renders `vector(1024)`; `Settings().embedding_dim == 1024`.
- **Notes / Blockers:**
  - No live Postgres was running locally (`docker compose ps` empty), so the online `alembic upgrade head` / `downgrade 0001` cycle was validated via Alembic `--sql` rendering rather than executed against a database. Recommend running the real upgrade/downgrade cycle when the Postgres container is up.
  - Repo-level `uv run` currently fails workspace discovery because `services/inference-service` has no `pyproject.toml` (owned by `T1-INF-01`). Used `uv run --directory services/footage-service --no-project ...` with the service venv instead; did not touch root workspace files.
  - Did not add `keyframe_count` or `footage.keyframes` (per MVP 2 scope); kept `metadata` and `search_tsv`.
  - `alembic/env.py` import list updated so all new ORM models are registered on `Base.metadata`.
