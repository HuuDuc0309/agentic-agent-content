# T1-INF-01 — Inference Service: FastAPI Embedding Gateway (`/embed`, `/rerank` stub, `/health`)

- **ID:** `T1-INF-01`
- **Wave:** `Wave 1`
- **Owner:** `Inference Service Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T0-02`, `T0-04`
- **Blocks:** `T1-INF-02`, `T1-FT-02`

## Dependency Gate
Kiểm tra `T0-02` và `T0-04` đều đã `Status: done`.

## Context
Theo quyết định đã chốt: `services/inference-service` là lớp trừu tượng duy nhất cho việc tính embedding (và sau này là rerank). Trong MVP 2, service này không nạp model nặng vào RAM mà gọi ra API OpenAI-compatible `POST {EMBEDDING_PROVIDER_BASE_URL}/v1/embeddings` với model `gemini/gemini-embedding-001` và `dimensions=1024`. Sau này muốn chuyển sang model local hoặc đổi nhà cung cấp, chỉ cần sửa bên trong `inference-service`.

Format API upstream đã xác nhận:
- Request: `POST /v1/embeddings`, headers `Content-Type: application/json` + `Authorization: Bearer <EMBEDDING_API_KEY>`, body `{"model": "gemini/gemini-embedding-001", "input": [...], "dimensions": 1024}`
- Response: `{"object": "list", "data": [{"object": "embedding", "index": 0, "embedding": [...]}], "model": "...", "usage": {"prompt_tokens": ..., "total_tokens": ...}}`

Tham chiếu: `docs/contracts/MVP-2-CONTRACT.md` §1.4, §2.4, §6.

## Scope & Ownership
- **Tạo mới:**
  - `services/inference-service/pyproject.toml`
  - `services/inference-service/src/inference_service/__init__.py`
  - `services/inference-service/src/inference_service/config.py`
  - `services/inference-service/src/inference_service/clients.py`
  - `services/inference-service/src/inference_service/main.py`
  - `services/inference-service/README.md`
- **Không sửa:** `services/inference-service/Dockerfile`, `packages/contracts/`, root `pyproject.toml`.

## Implementation Checklist
1. `pyproject.toml`: khai báo package `inference-service`, dependencies `contracts` (`{ workspace = true }`), `fastapi`, `uvicorn`, `httpx`, `pydantic-settings`; dev deps `pytest`, `pytest-asyncio`, `ruff`.
2. `config.py`: đọc `INFERENCE_SERVICE_PORT=8003`, `INTERNAL_SERVICE_TOKEN`, `EMBEDDING_PROVIDER_BASE_URL`, `EMBEDDING_API_KEY`, `EMBEDDING_MODEL=gemini/gemini-embedding-001`, `EMBEDDING_DIM=1024`, `RERANK_MODEL=""`, `EMBEDDING_TIMEOUT_S=15.0`, `EMBEDDING_BATCH_SIZE=32`.
3. `clients.py`: async client gọi `/v1/embeddings`, tự chunk nếu `len(texts) > batch_size`, sắp xếp kết quả theo `item["index"]`, validate số chiều vector khớp `dimensions` (nếu upstream trả vector lệch dim → raise lỗi rõ ràng), map lỗi upstream (`429`, `5xx`, timeout) sang `ErrorCode.UPSTREAM_UNAVAILABLE` / `DEPENDENCY_TIMEOUT`.
4. `main.py`:
   - `GET /health` → `HealthResponse` (chứa `embedding_model`, `dim`, `rerank_configured`).
   - `POST /embed` (check `X-Internal-Service-Token` nếu bật auth nội bộ, nhận `EmbedRequest` → `EmbedResponse`).
   - `POST /rerank`: nhận `RerankRequest`; khi `RERANK_MODEL` rỗng trả HTTP `501` theo `contracts.errors.ErrorResponse` (`message="Rerank model is not configured in MVP 2"`).
   - Exception handler chuẩn hóa mọi lỗi về `contracts.errors.ErrorResponse`.
5. `README.md`: mô tả endpoints, biến env và cách chạy test local.

## Acceptance Criteria
- Service import sạch từ `contracts`.
- `uv run ruff check services/inference-service` sạch lỗi.
- Docker build `services/inference-service/Dockerfile` thành công (hoặc import app test pass).

## Execution Log
- **Assigned Agent:** Inference Service Agent
- **Started At:** 2026-12-08T17:44:02+07:00
- **Completed At:** 2026-12-08T17:46:03+07:00
- **Verification Output:**
  - `uv run --no-sync ruff check services/inference-service` → `All checks passed!`
  - `uv run --no-sync python -c "from inference_service.main import app"` → `import ok`
  - Exposed routes: `['/embed', '/health', '/rerank']`
- **Notes / Blockers:**
  - Dependency gate confirmed: `T0-02` and `T0-04` are both `Status: done`.
  - Environment: adding the workspace member required a one-time `uv sync --all-packages`, which rewrote `uv.lock`; the lockfile was reverted (`git checkout -- uv.lock`) per ownership rules. Afterwards `uv run --no-sync` works and `services/inference-service` is installed editable (`uv pip install -e services/inference-service --no-deps`). No edits to `pyproject.toml`, `uv.lock`, `packages/contracts/`, or `Dockerfile`.
  - `/embed` requires `X-Internal-Service-Token` (matches `footage-service`'s internal-token pattern); `/health` is unauthenticated. `/rerank` returns `501` `ErrorResponse` with `ErrorCode.UPSTREAM_UNAVAILABLE` when `RERANK_MODEL` is empty.
  - Upstream URL builder avoids `/v1/v1`: appends `/embeddings` when the base URL already ends with `/v1`, otherwise `/v1/embeddings`.
