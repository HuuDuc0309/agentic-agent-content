# T0-02 — Contracts: API DTOs, Inference DTOs, Ports & Events v0.2

- **ID:** `T0-02`
- **Wave:** `Wave 0`
- **Owner:** `Team Lead`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T0-01`
- **Blocks:** `T0-03`, `T0-04`, `T1-INF-01`, `T1-FT-01`, `T1-MW-01`, `T1-API-01`, `T1-API-02`

## Dependency Gate
Trước khi chuyển sang `in_progress`, kiểm tra `docs/plans/tasks/T0-01-contracts-enums-models.md` phải có `Status: done`.

## Context
Mọi giao tiếp giữa `core-api`, `footage-service`, `agent-service`, `media-worker` và `inference-service` phải dùng chung DTO từ `packages/contracts`. Task này hoàn thiện toàn bộ API DTOs, `FootageEnginePort`, Inference DTOs và RabbitMQ events cho `footage.index` / `footage.reindex`. Lưu ý: theo quyết định chốt trước dự án, **không** thêm `keyframes` hay `scene_cuts_s` vào `FootageIngestResultEvent`, và hỗ trợ `fast_raw` / `smart` trong `SearchRequest` cho tìm tay 2 nhịp.

Tham chiếu chi tiết:
- `docs/contracts/MVP-2-CONTRACT.md` §1.3–§1.5, §3
- `packages/contracts/src/contracts/api.py`, `ports.py`, `events.py`, `__init__.py`

## Scope & Ownership
- **Được sửa:**
  - `packages/contracts/src/contracts/api.py`
  - `packages/contracts/src/contracts/ports.py`
  - `packages/contracts/src/contracts/events.py`
  - `packages/contracts/src/contracts/__init__.py`
- **Không sửa:** Service code.

## Implementation Checklist
1. Trong `api.py`, thêm:
   - `SearchContext`, `SearchFilters` (gồm `restrict_to_footage_ids: list[str] | None = None`, `needs_review`, `metadata_suspect`), `SearchRequest` (`fast_raw: bool = False`, `smart: bool = True`, `mode` nhận `structured|free_text|more_like_this|browse`).
   - `Candidate`, `SearchResult` (`index_epoch: int = 0`), `SearchBatchV2Request`, `SearchBatchV2Response`, `PrefetchStatusResponse`.
   - `SearchFeedback`, `FootageVocabulary`, `ProbeSceneResult`, `IndexStatusDTO`, `ReindexScope`, `ReindexRunDTO`, `CanonicalizeRequest`, `CanonicalizeResponse`, `UsageIncrementRequest`.
   - `EmbedRequest`, `EmbedResponse`, `RerankRequest`, `RerankResponse` cho `inference-service`.
   - Mở rộng `FootageItemDTO`: thêm `descriptor: FootageDescriptorV2 | None = None`, `index_status: IndexStatus = IndexStatus.NONE`, `needs_review: bool = False`, `metadata_suspect: bool = False`, `completeness: int | None = None`, `usage_count: int = 0` (giữ `metadata: FootageMetadataV0` cho compat).
   - Mở rộng `SceneSelectionRequest` & `SceneFootageDTO`: thêm optional `selected_rank`, `selection_via`, `search_request_id`, `search_snapshot`.
2. Trong `ports.py`, cập nhật `FootageEnginePort` Protocol đủ 7 methods: `upsert_descriptor`, `search`, `search_batch`, `similar`, `vocabulary`, `record_feedback`, `reindex`.
3. Trong `events.py`, thêm constants & payloads:
   - `RMQ_QUEUE_FOOTAGE_INDEX`, `RMQ_ROUTING_FOOTAGE_INDEX`, `RMQ_QUEUE_FOOTAGE_INDEX_DLQ`, `RMQ_ROUTING_FOOTAGE_INDEX_DLQ`
   - `RMQ_QUEUE_FOOTAGE_REINDEX`, `RMQ_ROUTING_FOOTAGE_REINDEX`, `RMQ_QUEUE_FOOTAGE_REINDEX_DLQ`, `RMQ_ROUTING_FOOTAGE_REINDEX_DLQ`
   - `FootageIndexJob`, `FootageReindexJob`.
4. Re-export đầy đủ symbols mới qua `contracts/__init__.py`.

## Acceptance Criteria
- `uv run ruff check packages/contracts` pass.
- `uv run pytest packages/contracts/tests/test_contracts.py` pass 100%.

## Execution Log
- **Assigned Agent:** Team Lead
- **Started At:** 2026-12-08T17:37:41+07:00
- **Completed At:** 2026-12-08T17:39:43+07:00
- **Verification Output:** `uv run ruff check packages/contracts` -> `All checks passed!`; `uv run pytest packages/contracts/tests/test_contracts.py` -> `8 passed in 0.16s`; MVP-1 compat verified: `core-api` (11 passed), `footage-service` (30 passed), `agent-service` (23 passed).
- **Notes / Blockers:** `FootageSearchItem.query` and `SceneSingleSearchRequest.query` were widened to `SceneVisualQueryV2 | FootageQueryV0` (with v0.1 coercion helper) so `core-api`'s legacy `search_batch_footage` / `search_single_scene_footage` forward `SceneItem.footage_query` seamlessly while keeping 100% MVP-1 compatibility.
