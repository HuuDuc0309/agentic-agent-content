# T2-API-01 — Core API: Internal Proxy cho Agent (`vocabulary` & `search_batch`)

- **ID:** `T2-API-01`
- **Wave:** `Wave 2`
- **Owner:** `Core API Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T1-API-02`, `T2-FT-01`, `T2-FT-03`
- **Blocks:** `T2-AGT-01`

## Dependency Gate
Kiểm tra `T1-API-02`, `T2-FT-01`, `T2-FT-03` đều đã `Status: done`.

## Context
Theo quyết định Q5 đã chốt: `agent-service` **chỉ gọi `core-api`**, không gọi trực tiếp `footage-service`. `core-api` cần mở 2 endpoint nội bộ (`/internal/footage/vocabulary` và `/internal/footage/search_batch`) để `agent-service` gọi cho 2 MCP tools mới, có kiểm tra `X-Internal-Service-Token` và timeout ngắn để bảo vệ độ trễ chat.

Tham chiếu: `docs/contracts/MVP-2-CONTRACT.md` §0(5), §2.2.

## Scope & Ownership
- **Tạo mới:**
  - `services/core-api/src/core_api/routers/internal_footage.py`
  - `services/core-api/tests/test_internal_footage_proxy.py`
- **Cập nhật:**
  - `services/core-api/src/core_api/clients.py` *(thêm `get_vocabulary`, `search_batch_v2`)*
  - `services/core-api/src/core_api/main.py` *(include router)*

## Implementation Checklist
1. `clients.py`: thêm `get_vocabulary(limit_per_group=30)` và `search_batch_v2(req: SearchBatchV2Request)` tới `footage-service`.
2. `routers/internal_footage.py`:
   - `APIRouter(prefix="/internal/footage", tags=["internal-footage"], dependencies=[Depends(verify_internal_token)])`.
   - `GET /internal/footage/vocabulary` → `FootageVocabulary`.
   - `POST /internal/footage/search_batch` → `SearchBatchV2Response`.
3. Test internal token `401` + roundtrip proxy.

## Acceptance Criteria
- `uv run pytest services/core-api/tests/test_internal_footage_proxy.py` pass 100%.

## Execution Log
- **Assigned Agent:** Core API Agent
- **Started At:** 2026-12-08
- **Completed At:** 2026-12-08
- **Verification Output:**
  ```
  $ uv run --directory services/core-api --extra dev pytest tests -q
  ..............................                                           [100%]
  30 passed in 1.83s

  $ uv run ruff check services/core-api
  All checks passed!
  ```
- **Notes / Blockers:**
  - `FootageServiceClient` gained `get_vocabulary(limit_per_group=30)` and `search_batch_v2(req)`; both forward `X-Internal-Service-Token` and use a short 5.0s proxy timeout (module constant `FOOTAGE_PROXY_TIMEOUT_S`) to protect chat latency.
  - Upstream timeout → `504 DEPENDENCY_TIMEOUT`; upstream 5xx/transport failure → `502`/`503 UPSTREAM_UNAVAILABLE` in `ErrorResponse` shape via the existing `_map_upstream_http_error`.
  - `POST /internal/footage/search_batch` propagates upstream `accepted=true` as HTTP `202` for async prefetch.
  - Tests use `httpx.MockTransport` injected via a new optional `transport` kwarg on `FootageServiceClient` (no network calls).
  - No changes outside `services/core-api/**` and this task file.
