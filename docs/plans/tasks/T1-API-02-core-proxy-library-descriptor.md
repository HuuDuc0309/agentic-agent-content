# T1-API-02 — Core API: Proxy Library, Descriptor, Canonicalize & Reindex Endpoints

- **ID:** `T1-API-02`
- **Wave:** `Wave 1`
- **Owner:** `Core API Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T0-02`, `T0-03`
- **Blocks:** `T2-FE-01`, `T2-API-01`, `T2-API-02`

## Dependency Gate
Kiểm tra `T0-02` và `T0-03` đã `Status: done`. *(Code song song được với `T1-FT-03` vì tuân thủ `docs/contracts/MVP-2-CONTRACT.md`)*.

## Context
Mở rộng BFF `core-api` để `apps/web` có thể dùng Library Page v2: upload kèm `FootageMetadataV0` hoặc `FootageDescriptorV2`, lọc theo `index_status` / `needs_review` / `metadata_suspect` / `completeness_lt` / chip, đọc/lưu descriptor, preview bản dịch `canonical`, và kích hoạt/theo dõi reindex.

Tham chiếu: `docs/contracts/MVP-2-CONTRACT.md` §2.1, `services/core-api/src/core_api/clients.py`, `routers/footage_library.py`.

## Scope & Ownership
- **Cập nhật:**
  - `services/core-api/src/core_api/clients.py`
  - `services/core-api/src/core_api/routers/footage_library.py`
  - `services/core-api/tests/test_footage_library.py`
- **Không sửa:** `services/core-api/src/core_api/routers/verify.py` hay `services/scripts.py` (để `T2-API-*`).

## Implementation Checklist
1. `clients.py` (`FootageServiceClient`):
   - Mở rộng `list_footage(...)` nhận `index_status`, `needs_review`, `metadata_suspect`, `completeness_lt`, `shot_type`, `mood`, `topic_tag`.
   - Thêm methods: `get_descriptor`, `put_descriptor`, `canonicalize`, `trigger_reindex`, `get_reindex_run`.
2. `routers/footage_library.py`:
   - `POST /api/footage`: nhận `metadata` JSON là `FootageDescriptorV2 | FootageMetadataV0` (validate cả hai).
   - `GET /api/footage`: truyền đầy đủ query filter mới xuống `footage-service`.
   - `GET /api/footage/{footage_id}/descriptor` → `FootageDescriptorV2`
   - `PUT /api/footage/{footage_id}/descriptor` → `FootageItemDTO` (nhận `FootageDescriptorV2 | FootageMetadataV0`)
   - `POST /api/footage/{footage_id}/canonicalize` → `CanonicalizeResponse`
   - `POST /api/footage/reindex` (`202`) & `GET /api/footage/reindex/{run_id}` (`200`).
3. Cập nhật `test_footage_library.py` kiểm tra roundtrip v0.1, v0.2, filter mới, descriptor, canonicalize, reindex.

## Acceptance Criteria
- `uv run pytest services/core-api/tests/test_footage_library.py` pass 100%.
- `uv run ruff check services/core-api` sạch lỗi.

## Execution Log
- **Assigned Agent:** `Core API Agent`
- **Started At:** `2026-12-08 17:51 +07:00`
- **Completed At:** `2026-12-08 17:53 +07:00`
- **Verification Output:**
  - `uv run --directory services/core-api --extra dev ruff check src tests alembic` → `All checks passed!`
  - `uv run --directory services/core-api --extra dev pytest tests` → `17 passed in 1.30s` (7 in `test_footage_library.py`).
- **Notes / Blockers:**
  - `FootageServiceClient.list_footage` now forwards `index_status`, `needs_review`, `metadata_suspect`, `completeness_lt`, `shot_type`, `mood`, `topic_tag`.
  - Added `get_descriptor`, `put_descriptor`, `canonicalize`, `trigger_reindex`, `get_reindex_run` mapping to the §2.3 internal footage-service routes.
  - `POST /api/footage` validates `metadata` JSON as `FootageDescriptorV2 | FootageMetadataV0` via a `TypeAdapter` discriminated on `schema_version`, returning `ErrorResponse` 422 with per-field `details` on failure.
  - `PUT /api/footage/{id}/descriptor` accepts either schema; v0.1 payloads are upgraded via `contracts.footage_utils.upgrade_metadata_v0_to_descriptor_v2` before proxying so the downstream internal route always receives v0.2.
  - Routes `/api/footage/reindex` and `/api/footage/reindex/{run_id}` are declared before `/{footage_id}` to avoid path shadowing.
  - `verify.py` and `services/scripts.py` untouched (reserved for `T2-API-02` / `T2-API-03`).
