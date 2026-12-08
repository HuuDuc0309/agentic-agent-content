# T3-QA-01 — QA: Contract API Tests & Graceful Degradation Integration Tests

- **ID:** `T3-QA-01`
- **Wave:** `Wave 3`
- **Owner:** `QA / Eval Agent`
- **Status:** `cancel` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T1-MW-01`, `T2-API-03`, `T3-FT-01`, `T3-FT-02`, `T3-FT-03`
- **Blocks:** `T3-QA-02`, `T4-EVAL-02`

## Dependency Gate
Kiểm tra `T1-MW-01`, `T2-API-03`, `T3-FT-01`, `T3-FT-02`, `T3-FT-03` đều đã `Status: done`.

## Context
Xác nhận hệ thống liên kết giữa `core-api`, `footage-service`, `inference-service`, `media-worker`, Postgres/pgvector và RabbitMQ chạy thông và **suy giảm êm** khi các dependency ngoài gặp sự cố (`TDD §8.13, §13`).

## Scope & Ownership
- **Tạo mới:**
  - `tests/integration/test_mvp2_contracts_and_degradation.py`
  - `tests/integration/test_mvp2_index_and_dlq.py`

## Implementation Checklist
1. `test_mvp2_contracts_and_degradation.py`:
   - Kiểm tra OpenAPI schema & HTTP `422` format trên `core-api` (nhận cả `0.1` và `0.2`, check `X-Internal-Service-Token`).
   - Kịch bản tắt/lỗi `inference-service`: `POST /api/footage/search` vẫn trả `200` bằng sparse-only, `stages_skipped` ghi lý do.
   - Kịch bản LLM timeout/lỗi: `free_text` fallback raw path, Rerank B fallback pre-rerank, không trả `500`.
   - Kịch bản không có dòng index khớp `template_variant`: `structured`/`probe` trả `409`, `manual` fallback `SearchV0Adapter`.
2. `test_mvp2_index_and_dlq.py`:
   - Upload → ingest ready → auto index (`index_status == 'indexed'`).
   - Sửa descriptor → `descriptor_hash` đổi → re-index cập nhật `index_epoch`.
   - Giả lập `footage.index` lỗi 3 lần → `index_status == 'failed'` và message nằm trong `footage.index.dlq`.
   - Reindex hàng loạt: search trong lúc reindex vẫn trả kết quả từ dòng cũ.

## Acceptance Criteria
- `uv run pytest tests/integration` chạy thông và pass **3 lần liên tiếp**.
- `uv run ruff check tests/integration` sạch lỗi.

## Execution Log
- **Assigned Agent:**
- **Started At:**
- **Completed At:**
- **Verification Output:**
- **Notes / Blockers:**
