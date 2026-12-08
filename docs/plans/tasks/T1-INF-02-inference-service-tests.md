# T1-INF-02 — Inference Service: Unit Tests (Mock Upstream Transport)

- **ID:** `T1-INF-02`
- **Wave:** `Wave 1`
- **Owner:** `Inference Service Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T1-INF-01`
- **Blocks:** `T1-FT-05`, `T1-EVAL-01`

## Dependency Gate
Kiểm tra `T1-INF-01` đã `Status: done`.

## Context
Đảm bảo `inference-service` gọi đúng payload OpenAI-compatible tới `gemini/gemini-embedding-001`, xử lý batch nhiều text, giữ đúng thứ tự vector theo `index`, và trả `ErrorResponse` chuẩn khi upstream lỗi hoặc `/rerank` chưa cấu hình. Không gọi API thật trong unit tests.

## Scope & Ownership
- **Tạo mới:**
  - `services/inference-service/tests/__init__.py`
  - `services/inference-service/tests/test_inference_api.py`

## Implementation Checklist
1. Dùng `httpx.MockTransport` giả lập `/v1/embeddings`.
2. Test `POST /embed`:
   - Kiểm request body gửi đúng `model`, `input`, `dimensions=1024` và header `Authorization: Bearer ...`.
   - Kiểm tra response đảo thứ tự `index` vẫn được sắp xếp đúng `0..N-1`.
   - Kiểm tra chunking khi số câu vượt `EMBEDDING_BATCH_SIZE`.
   - Kiểm tra `429`/`503` → `503 UPSTREAM_UNAVAILABLE`, timeout → `504 DEPENDENCY_TIMEOUT`.
3. Test `POST /rerank`: trả `501` theo `ErrorResponse`.
4. Test `GET /health`: trả `200` với `status="ok"`.

## Acceptance Criteria
- `uv run pytest services/inference-service/tests` pass 100%.
- `uv run ruff check services/inference-service` pass 100%.

## Execution Log
- **Assigned Agent:** Inference Service Agent
- **Started At:** 2026-12-08T17:46:30+07:00
- **Completed At:** 2026-12-08T17:48:14+07:00
- **Verification Output:**
  ```
  $ uv run --no-sync pytest services/inference-service/tests
  collected 12 items

  services\inference-service\tests\test_inference_api.py ............      [100%]

  ============================= 12 passed in 0.68s ==============================

  $ uv run --no-sync ruff check services/inference-service
  All checks passed!
  ```
- **Notes / Blockers:**
  - Coverage: health 200 + details; missing/wrong `X-Internal-Service-Token` → 401 `UNAUTHORIZED_INTERNAL`; OpenAI payload + `Authorization: Bearer`; `/v1` de-duplication; out-of-order `index` sorting; batch chunking (batch_size=2 over 3 texts → two upstream calls); `429`/`503` → `503 UPSTREAM_UNAVAILABLE`; timeout → `504 DEPENDENCY_TIMEOUT`; dimension mismatch → `503`; `/rerank` → `501` `ErrorResponse`.
  - Tests inject `httpx.MockTransport` via `app.state.embedding_client` (`EmbeddingClient(settings, transport=...)`) and never hit the network.
  - Note: `packages/contracts/tests` currently has 4 pre-existing failures in `test_contracts_v2.py` (owned by Team Lead; unrelated to this service) — not modified here.
