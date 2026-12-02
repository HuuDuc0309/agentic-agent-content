# MVP 1 Master Contract Specification

> **Trạng thái:** LOCKED v0.1.1 — Single Source of Truth cho toàn bộ đội ngũ Multi-Agent.
> Mọi thay đổi trong tài liệu này hoặc `packages/contracts/` chỉ được thực hiện bởi **Team Lead / Architect** và phải thông báo tới toàn bộ các service agent liên quan.

---

## 1. Cấu trúc dữ liệu dùng chung (`packages/contracts`)

Tất cả các service Python (`core-api`, `agent-service`, `footage-service`, `media-worker`) **bắt buộc** import Pydantic models trực tiếp từ `contracts` (`contracts.models`, `contracts.api`, `contracts.events`, `contracts.errors`, `contracts.enums`, `contracts.ports`) — tuyệt đối không tự định nghĩa lại DTO trùng lặp. Frontend (`apps/web`) sinh TypeScript types từ `core-api` `/openapi.json` bằng `openapi-typescript`.

### 1.1 Contracts nghiệp vụ C1–C6 (`schema_version = "0.1"`)
- **C1 — `ProjectParams`**: `target_duration_s` (`10..300`, default `45`), `output_language` (`"vi" | "en"`, default `"vi"`), `aspect_ratio` (`"9:16" | "16:9" | "1:1"`, default `"9:16"`), `tone`, `audience`, `extra: dict[str, Any]`.
- **C2 — `TopicConfig`**: `writing_skill`, `structure_hint`, `scene_rules` (`min_scenes`, `max_scenes`, `scene_duration_range_s`), `extra_fields: list[ExtraFieldDef]` (`key` khớp `^[a-z][a-z0-9_]*$`), `kb_scope`, `footage_hints`.
- **C3 — `ScriptDocument`**: `hook`, `caption`, `cta`, `scenes: list[SceneItem]`.
  - `SceneItem`: `scene_id`, `order` (`>=1`), `role`, `narration`, `on_screen_text`, `est_duration_s` (`0.5..60.0`), `footage_query: FootageQueryV0`, `notes`.
  - `OutlineItem` *(dùng cho `set_outline`)*: `scene_id`, `order`, `role`, `key_point`, `est_duration_s`, `visual_hint`.
- **C4 — `FootageMetadataV0`**: `title`, `description`, `summary`, `tags: list[str]`, `ext: dict[str, Any]`.
- **C5 — `FootageQueryV0`**: `visual`, `keywords`, `min_duration_s`, `orientation` (`"vertical" | "horizontal" | "square" | null`), `ext: dict[str, Any]`.
- **C6 — `ProductionManifest`**: `project_id`, `script_version`, `params: ProjectParams`, `hook`, `caption`, `cta`, `scenes: list[ManifestScene]`.

### 1.2 State Machines & Khởi tạo mặc định
- **Khởi tạo Project (`POST /api/projects`):** Tạo `core.projects` với `status = "scripting"`, `current_script_version = 1`, đồng thời tạo sẵn bản ghi `core.script_versions(version=1, status="draft", data=ScriptDocument(), created_by="system")`. Nhờ vậy `current_script` luôn tồn tại ở `version >= 1`.
- **`ProjectStatus` transitions:**
  - `draft -> scripting`
  - `scripting -> script_approved` *(khi script có `>= scene_rules.min_scenes` và pass validate)*
  - `script_approved -> footage_review | scripting`
  - `footage_review -> footage_approved | scripting`
  - `footage_approved -> done`
- **`FootageStatus`**: `processing -> ready | failed`
- **`ScriptStatus`**: `draft -> approved` (bất biến sau approve; sửa tạo `version + 1` trạng thái `draft`).

---

## 2. API Contract giữa các Service

### 2.1 Public BFF API (`core-api`: `http://localhost:8000` — chỉ `apps/web` gọi tới)

| Method & Path | Request Body | Response (`2xx`) |
|---|---|---|
| `GET /health` | — | `HealthResponse` (`200`) |
| `GET /api/topics` | — | `list[TopicDTO]` (`200`) |
| `POST /api/topics` | `TopicCreateRequest` | `TopicDTO` (`201`) |
| `GET /api/topics/{topic_id}` | — | `TopicDTO` (`200`) |
| `PUT /api/topics/{topic_id}` | `TopicUpdateRequest` | `TopicDTO` (`200`) |
| `GET /api/projects` | — | `list[ProjectDTO]` (`200`) |
| `POST /api/projects` | `ProjectCreateRequest` | `ProjectDetailDTO` (`201`) |
| `GET /api/projects/{project_id}` | — | `ProjectDetailDTO` (`200`) |
| `GET /api/projects/{project_id}/messages` | — | `list[MessageDTO]` (`200`) |
| `POST /api/projects/{project_id}/chat` | `ChatRequest` | SSE `text/event-stream` (`200`) |
| `GET /api/projects/{project_id}/script` | — | `ScriptVersionDTO` (`200`) |
| `PUT /api/projects/{project_id}/script` | `ScriptSaveRequest` | `ScriptVersionDTO` (`200`) |
| `POST /api/projects/{project_id}/script/approve` | *(empty)* | `ProjectDetailDTO` (`200`) |
| `GET /api/projects/{project_id}/footage` | — | `list[SceneFootageDTO]` (`200`) |
| `POST /api/projects/{project_id}/footage/search-batch` | `FootageBatchSearchOptions` *(optional)* | `FootageBatchSearchResponse` (`200`) |
| `POST /api/projects/{project_id}/scenes/{scene_id}/search` | `SceneSingleSearchRequest` | `SceneSearchResult` (`200`) |
| `PUT /api/projects/{project_id}/scenes/{scene_id}/selection` | `SceneSelectionRequest` | `SceneFootageDTO` (`200`) |
| `POST /api/projects/{project_id}/scenes/{scene_id}/ai-gen-mock` | `AiGenMockRequest` *(optional)* | `SceneFootageDTO` (`200`) |
| `POST /api/projects/{project_id}/footage/approve` | *(empty)* | `ManifestDTO` (`200`) |
| `GET /api/projects/{project_id}/manifest` | — | `ManifestDTO` (`200`) |
| `GET /api/footage` | Query: `status?`, `orientation?`, `limit?`, `offset?` | `FootageListResponse` (`200`) |
| `POST /api/footage` | `multipart/form-data`: `file` + `metadata` (JSON `FootageMetadataV0`) | `FootageItemDTO` (`202`) |
| `GET /api/footage/{footage_id}` | — | `FootageItemDTO` (`200`) |
| `PATCH /api/footage/{footage_id}` | `FootageMetadataPatchRequest` | `FootageItemDTO` (`200`) |
| `POST /api/footage/search` | `SceneSingleSearchRequest` | `SceneSearchResult` (`200`) |

**Quy định bổ sung cho `core-api` Verify & Manifest:**
- Khi `PUT .../selection` nhận `selection_source="library"`, `core-api` gọi `GET /internal/footage/{footage_id}` để kiểm tra clip tồn tại, `status == "ready"`, `out_s <= duration_s` (nếu có `duration_s`), rồi lưu `asset_uri = "s3://{MINIO_BUCKET_PROXY}/{proxy_key}"`.
- Khi `POST .../ai-gen-mock` được gọi, `core-api` gắn `asset_uri = settings.mock_ai_asset_uri` (`s3://footage-proxy/mock/placeholder.mp4`), `selection_source = "mock"`.
- Khi `GET /api/projects/{project_id}/manifest` (hoặc `POST .../footage/approve`) trả `ManifestDTO`, `core-api` gọi `POST /internal/footage/presign` sang `footage-service` với danh sách `s3://...` URIs để điền `playable_urls: dict[scene_id, presigned_http_url]` (`core-api` không kết nối trực tiếp MinIO).

### 2.2 Internal APIs (`core-api` — dành cho `agent-service` MCP tools)
Mọi route `/internal/*` bắt buộc kiểm tra `X-Internal-Service-Token`.

| Method & Path | Request Body | Response (`200`) |
|---|---|---|
| `GET /internal/projects/{project_id}/agent-context` | — | `AgentContextResponse` |
| `GET /internal/projects/{project_id}/script` | — | `ScriptVersionDTO` |
| `PUT /internal/projects/{project_id}/script/outline` | `OutlineUpdateRequest` | `ScriptVersionDTO` |
| `PUT /internal/projects/{project_id}/script/scenes/{scene_id}` | `SceneItem` *(path `scene_id` phải khớp `body.scene_id`, sai → `422`)* | `SceneUpsertResponse` |
| `DELETE /internal/projects/{project_id}/script/scenes/{scene_id}` | — | `ScriptVersionDTO` |
| `PUT /internal/projects/{project_id}/script/reorder` | `ReorderScenesRequest` | `ScriptVersionDTO` |
| `POST /internal/projects/{project_id}/script/validate` | `ScriptValidateRequest` *(optional)* | `ScriptValidationResult` |

### 2.3 Internal API (`agent-service`: `http://agent-service:8001`)

| Method & Path | Request Body | Response |
|---|---|---|
| `GET /health` | — | `HealthResponse` (`200`) |
| `POST /internal/agent/projects/{project_id}/chat` | `AgentChatRequest` | SSE `text/event-stream` (`200`) |
| `POST /internal/agent/projects/{project_id}/workspace/sync` | `WorkspaceSyncRequest` | `WorkspaceSyncResponse` (`200`) |

### 2.4 Internal API (`footage-service`: `http://footage-service:8002`)

| Method & Path | Request Body | Response |
|---|---|---|
| `GET /health` | — | `HealthResponse` (`200`) |
| `POST /internal/footage` | `multipart/form-data`: `file` + `metadata` (JSON `FootageMetadataV0`) | `FootageItemDTO` (`202`) |
| `GET /internal/footage` | Query: `status?`, `orientation?`, `limit?`, `offset?` | `FootageListResponse` (`200`) |
| `GET /internal/footage/{footage_id}` | — | `FootageItemDTO` (`200`) |
| `PATCH /internal/footage/{footage_id}` | `FootageMetadataPatchRequest` | `FootageItemDTO` (`200`) |
| `POST /internal/footage/search` | `FootageBatchSearchRequest` | `FootageBatchSearchResponse` (`200`) |
| `POST /internal/footage/presign` | `FootagePresignRequest` | `FootagePresignResponse` (`200`) |
| `PATCH /internal/footage/{footage_id}/ingest-result` | `FootageIngestResultEvent` | `FootageItemDTO` (`200`) |

---

## 3. Cơ chế Authentication & Authorization

1. **Public BFF (`apps/web` ↔ `core-api`):**
   - MVP 1 chạy chế độ local/single-tenant (chưa có user login). Hỗ trợ optional header `X-Actor-Id` (mặc định `"local-user"`).
   - CORS chỉ mở cho `CORS_ORIGINS`. `apps/web` **không bao giờ** gọi trực tiếp `agent-service`, `footage-service`, RabbitMQ, MinIO hay Postgres.
2. **Service-to-Service (`/internal/*`):**
   - Bắt buộc truyền header `X-Internal-Service-Token: <INTERNAL_SERVICE_TOKEN>`.
   - Mọi endpoint `/internal/*` (kể cả callback từ `media-worker` tới `footage-service`) phải verify bằng `hmac.compare_digest`. Thiếu hoặc sai → `401 UNAUTHORIZED_INTERNAL`.
3. **Agent Sandbox Security (`agent-service`):**
   - `cwd = AGENT_WORKSPACE_DIR` (mặc định `/data/agent_content_workspace`) — **một workspace dùng chung duy nhất**, không theo `project_id`/`topic_id`. User sở hữu và tự chỉnh `CLAUDE.md`, `.claude/skills/`, `scratch/`; service chỉ refresh `context/` theo project đang làm việc và không bao giờ ghi đè file user đã có. Tắt `Bash`, `WebSearch`, `WebFetch`.
   - `PreToolUse` hook chặn mọi path giải mã ra ngoài `AGENT_WORKSPACE_DIR` → trả `FORBIDDEN_PATH`.
   - Agent chỉ sửa DB kịch bản qua 5 MCP tools gọi `core-api`.

---

## 4. Định dạng Error Response chuẩn

Tất cả HTTP lỗi (`4xx`, `5xx`) của `core-api`, `agent-service`, `footage-service` **bắt buộc** trả về `contracts.errors.ErrorResponse`:

```json
{
  "error": {
    "code": "CONFLICT_STATE_TRANSITION",
    "message": "Cannot approve footage while 2 scenes have no selected clip.",
    "details": [{ "field": "scenes[1].scene_id", "reason": "MISSING_FOOTAGE_SELECTION" }],
    "request_id": "req_01J...",
    "service": "core-api"
  }
}
```

| `ErrorCode` | HTTP Status | Ý nghĩa |
|---|---|---|
| `VALIDATION_ERROR` | `422` | Input hoặc Pydantic contract không hợp lệ |
| `NOT_FOUND` | `404` | Không tìm thấy resource |
| `CONFLICT_STATE_TRANSITION` | `409` | Sai trạng thái hoặc thiếu điều kiện approve gate |
| `UNAUTHORIZED_INTERNAL` | `401` | Thiếu hoặc sai `X-Internal-Service-Token` |
| `FORBIDDEN_PATH` | `403` | Vi phạm sandbox workspace path |
| `UPSTREAM_UNAVAILABLE` | `502` / `503` | Service nội bộ, RabbitMQ, MinIO hoặc Anthropic API lỗi |
| `DEPENDENCY_TIMEOUT` | `504` | Timeout khi gọi service nội bộ / model |
| `INTERNAL_ERROR` | `500` | Lỗi không xác định |

---

## 5. Cơ chế Giao tiếp giữa các Service

1. **HTTP nội bộ (`httpx.AsyncClient`):** Luôn truyền `X-Request-Id` và `X-Internal-Service-Token`. Timeout chuẩn: internal REST `10s`, `core-api -> agent-service` SSE connect `10s` / read `180s`.
2. **SSE Streaming (`agent-service` → `core-api` → `apps/web`):**
   - Format `event: <SSEEventType>\ndata: <JSON>\n\n` với payload đã định nghĩa typed trong `contracts.events`:
     - `agent.text_delta` (`SSETextDeltaData`)
     - `agent.tool_start` (`SSEToolStartData`)
     - `agent.tool_result` (`SSEToolResultData`)
     - `agent.script_updated` (`SSEScriptUpdatedData`)
     - `agent.done` (`SSEDoneData` — `agent-service` phát `message_id=""`; `core-api` lưu assistant message vào `core.messages` rồi điền `message_id` thật trước khi forward về `apps/web`)
     - `agent.error` (`SSEErrorData`)
3. **RabbitMQ (`aio-pika`):**
   - Exchange: `media.direct` (`direct`, durable=true) | DLX: `media.dlx` (`direct`, durable=true)
   - Queue: `footage.ingest` (durable, `x-dead-letter-exchange=media.dlx`, `x-dead-letter-routing-key=footage.ingest.dlq`)
   - DLQ: `footage.ingest.dlq` (durable)
   - Payload: `FootageIngestJob` JSON.
   - Retry & Terminal Failure: Tối đa 3 lần retry qua header `x-retry-count`. Khi vượt quá 3 lần retry, `media-worker` **bắt buộc** gọi `PATCH /internal/footage/{id}/ingest-result` (kèm `X-Internal-Service-Token`) với `status="failed"` và `error=...` trước khi `nack(requeue=False)` đẩy message sang `footage.ingest.dlq` để DB không bị kẹt ở `processing`.

---

## 6. Quy ước Đặt tên, DB Schema & Environment Variables

- **S3/MinIO Buckets & Keys (Canonical):**
  - Buckets: `footage-raw`, `footage-proxy`, `footage-thumb`, `exports`.
  - Keys: `{footage_id}/raw.{ext}`, `{footage_id}/proxy.mp4`, `{footage_id}/thumb.jpg`, mock clip `mock/placeholder.mp4` (trong `footage-proxy`).
  - Canonical DB URI: `s3://{bucket}/{key}` (ví dụ `s3://footage-proxy/ft_01/proxy.mp4`).
- **PostgreSQL & Alembic:**
  - 1 Postgres server, 3 schema độc lập: `core`, `agent`, `footage` (được `infra/postgres/init.sql` tạo sẵn khi khởi động).
  - Mỗi service cấu hình `MetaData(schema="<service_schema>")` và Alembic `version_table_schema="<service_schema>"` để tránh đụng `public.alembic_version`.
- **Environment Variables:** Theo đúng `.env.example` (trong đó `DEFAULT_FOOTAGE_LANGUAGE=vi` dùng làm ngôn ngữ mặc định gợi ý trên UI Library/Agent, `MOCK_AI_ASSET_URI=s3://footage-proxy/mock/placeholder.mp4` dùng cho AI Gen Mock).
