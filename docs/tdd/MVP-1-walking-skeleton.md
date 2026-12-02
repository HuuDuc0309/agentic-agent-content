# TDD MVP 1: Walking Skeleton, Multi-Service Infra & Core Boundaries

- **Trạng thái:** Locked Tech Decisions — Ready for Scaffold
- **Mục tiêu:** Dựng hệ thống **tách service hoàn chỉnh với hạ tầng cơ bản đầy đủ ngay từ đầu** (ReactTS + Core API + Agent Service dùng `claude-agent-sdk` kèm workspace riêng + Footage Service + Media Worker qua RabbitMQ + PostgreSQL + MinIO), chạy thông luồng nghiệp vụ từ đầu đến cuối; các logic tối ưu chi tiết để ở mức v0/stub để nâng cấp dần ở MVP 2–4.
- **Ngoài phạm vi MVP 1:** Embedding/pgvector, Reranker, KB RAG, Memory RAG, AI Gen thật, TTS/Subtitle/Edit Agent.

---

## 1. Kiến trúc Multi-Service & Hạ tầng MVP 1

### 1.1 Cấu trúc Monorepo tách Service
```text
ai-content-system/
├── docker-compose.yml               # postgres, rabbitmq, minio, core-api, agent-service, footage-service, media-worker, web
├── Makefile                         # up, down, migrate, test, gen-types
├── packages/
│   └── contracts/                   # Shared Python package: Pydantic v2 models C1–C6, events RabbitMQ, SSE schemas
├── apps/
│   └── web/                         # React + TypeScript + Vite + Tailwind + shadcn/ui + TanStack Query
└── services/
    ├── core-api/                    # FastAPI BFF: Topics, Projects, Scripts, Messages, Verify state, Manifests
    ├── agent-service/               # FastAPI + claude-agent-sdk + in-process MCP tools + /data/workspaces/{project_id}
    ├── footage-service/             # FastAPI: Footage metadata CRUD, Search v0, Presigned URLs, publish RabbitMQ jobs
    └── media-worker/                # Python RabbitMQ consumer (aio-pika): FFmpeg probe/thumbnail/proxy (+ render v0/embed ở MVP sau)
```

### 1.2 Sơ đồ liên kết giữa các Service
```mermaid
flowchart TB
    WEB[React + TS Web<br/>Vite SPA] -->|REST / SSE| CORE[core-api<br/>FastAPI BFF]

    CORE -->|HTTP / SSE stream| AGENT[agent-service<br/>claude-agent-sdk]
    AGENT -->|workspace I/O| WS[(Agent Workspaces<br/>/data/workspaces/project_id)]
    AGENT -->|in-process MCP tools -> REST| CORE
    AGENT -->|probe/vocab MVP2+| FOOT

    CORE -->|REST search / metadata / upload proxy| FOOT[footage-service<br/>FastAPI]
    WEB -.->|Presigned proxy/thumb playback| S3[(MinIO S3)]

    FOOT -->|publish: footage.ingest| RMQ{{RabbitMQ}}
    RMQ -->|consume: footage.ingest| WORKER[media-worker<br/>FFmpeg + aio-pika]
    WORKER -->|callback / status update| FOOT

    CORE --> PG[(PostgreSQL<br/>schema: core)]
    AGENT --> PG
    FOOT --> PG
    FOOT --> S3[(MinIO S3)]
    WORKER --> S3
```

**Nguyên tắc tách Service sạch ở MVP 1:**
- **1 Postgres Server, tách Schema độc lập:** `core` (thuộc `core-api`), `agent` (thuộc `agent-service`), `footage` (thuộc `footage-service`). Tuyệt đối **không** JOIN chéo giữa các schema; giao tiếp giữa các service chỉ qua REST nội bộ hoặc RabbitMQ event.
- **1 Shared Contracts Package (`packages/contracts`):** dùng chung giữa 4 service Python (`core-api`, `agent-service`, `footage-service`, `media-worker`). `core-api` xuất `/openapi.json` cho `apps/web` sinh type TypeScript bằng `openapi-typescript`.
- **Điểm cắm sẵn cho MVP 4:** sau này thêm `ai-gen-worker` và `edit-worker` chỉ cần nối vào `RabbitMQ` exchange (`video.events` / `jobs.direct`), không đụng `core-api` hay `footage-service`.

---

## 2. Chốt Stack Công nghệ MVP 1

| Thành phần | Công nghệ chốt | Ghi chú triển khai |
|---|---|---|
| **Frontend** | **React 19 + TypeScript + Vite** | React Router v7 (hoặc v6), TanStack Query v5, Tailwind CSS, shadcn/ui, `openapi-typescript` + `openapi-fetch` |
| **Backend Services** | **Python 3.12 + FastAPI + Pydantic v2** | Quản lý workspace/deps bằng **`uv`**, lint **`ruff`**, test **`pytest`** |
| **ORM & Migration** | **SQLAlchemy 2.0 (async `asyncpg`) + Alembic** | Mỗi service quản lý migration cho schema của mình |
| **Content Agent** | **`claude-agent-sdk` (Python)** | Chạy trong `agent-service`, gắn workspace folder riêng theo `project_id`, custom tools qua MCP in-process |
| **Message Queue** | **RabbitMQ 3 (`rabbitmq:3-management`)** | Thư viện **`aio-pika`** (async, hỗ trợ Dead-Letter Queue `*.dlq`, retry & ack thủ công) |
| **Database** | **PostgreSQL 16 (`pgvector/pgvector:pg16`)** | MVP 1 dùng JSONB + `tsvector`; MVP 2 bật `CREATE EXTENSION vector` ngay trên cùng container |
| **Object Storage** | **MinIO + `boto3`** | Bucket `footage-raw`, `footage-proxy`, `footage-thumb`, `exports` |
| **Video Processing** | **FFmpeg / FFprobe CLI** | Chạy trong `media-worker` qua `asyncio.create_subprocess_exec` |

---

## 3. Thiết kế Contracts v0.1 (`packages/contracts`)

### 3.1 C1: `ProjectParams` (`v0.1`)
```python
class ProjectParams(BaseModel):
    schema_version: Literal["0.1"] = "0.1"
    target_duration_s: int = Field(ge=10, le=300, default=45)
    output_language: Literal["vi", "en"] = "vi"
    aspect_ratio: Literal["9:16", "16:9", "1:1"] = "9:16"
    tone: str = "thân thiện"
    audience: str = "phổ thông"
    extra: dict[str, Any] = Field(default_factory=dict)
```

### 3.2 C2: `TopicConfig` (`v0.1`)
```python
class ExtraFieldDef(BaseModel):
    key: str
    label: str
    type: Literal["text", "textarea", "number", "select"]
    required: bool = False
    options: list[str] = Field(default_factory=list)

class SceneRules(BaseModel):
    min_scenes: int = 3
    max_scenes: int = 12
    scene_duration_range_s: tuple[float, float] = (2.0, 10.0)

class TopicConfig(BaseModel):
    schema_version: Literal["0.1"] = "0.1"
    writing_skill: str
    structure_hint: list[str] = Field(default_factory=list)
    scene_rules: SceneRules = Field(default_factory=SceneRules)
    extra_fields: list[ExtraFieldDef] = Field(default_factory=list)
    kb_scope: dict[str, Any] = Field(default_factory=dict)
    footage_hints: dict[str, Any] = Field(default_factory=dict)
```

### 3.3 C5 (Tối giản v0.1) & C3: `ScriptDocument`
```python
class FootageQueryV0(BaseModel):
    schema_version: Literal["0.1"] = "0.1"
    visual: str = Field(min_length=5, max_length=500)
    keywords: list[str] = Field(default_factory=list, max_length=10)
    min_duration_s: float | None = None
    orientation: Literal["vertical", "horizontal", "square"] | None = None
    ext: dict[str, Any] = Field(default_factory=dict)  # chừa cho MVP 2

class SceneItem(BaseModel):
    scene_id: str
    order: int = Field(ge=1)
    role: str = ""
    narration: str = Field(min_length=1)
    on_screen_text: str = ""
    est_duration_s: float = Field(gt=0.5, le=60.0)
    footage_query: FootageQueryV0
    notes: str = ""

class ScriptDocument(BaseModel):
    schema_version: Literal["0.1"] = "0.1"
    hook: str = ""
    caption: str = ""
    cta: str = ""
    scenes: list[SceneItem] = Field(default_factory=list)
```

### 3.4 C4 (Tối giản v0.1) & C6: `FootageMetadata` & `ProductionManifest`
```python
class FootageMetadataV0(BaseModel):
    schema_version: Literal["0.1"] = "0.1"
    title: str = Field(min_length=2, max_length=200)
    description: str = Field(min_length=5, max_length=2000)
    summary: str = ""
    tags: list[str] = Field(default_factory=list)
    ext: dict[str, Any] = Field(default_factory=dict)

class ManifestSceneFootage(BaseModel):
    source: Literal["library", "ai_generated", "mock"]
    asset_id: str
    uri: str
    in_s: float = 0.0
    out_s: float
    edits: list[dict[str, Any]] = Field(default_factory=list)

class ManifestScene(BaseModel):
    scene_id: str
    order: int
    narration: str
    on_screen_text: str
    target_duration_s: float
    footage: ManifestSceneFootage

class ProductionManifest(BaseModel):
    schema_version: Literal["0.1"] = "0.1"
    project_id: str
    script_version: int
    params: ProjectParams
    hook: str
    caption: str
    cta: str
    scenes: list[ManifestScene]
```

### 3.5 RabbitMQ Job Contracts (`packages/contracts/events.py`)
```python
class FootageIngestJob(BaseModel):
    job_id: str
    footage_id: str
    raw_s3_key: str
    callback_url: str

class FootageIngestResultEvent(BaseModel):
    job_id: str
    footage_id: str
    status: Literal["ready", "failed"]
    proxy_s3_key: str | None = None
    thumbnail_s3_key: str | None = None
    duration_s: float | None = None
    width: int | None = None
    height: int | None = None
    orientation: Literal["vertical", "horizontal", "square"] | None = None
    error: str | None = None
```

---

## 4. Database Schemas theo từng Service (PostgreSQL)

### 4.1 Schema `core` (owned by `core-api`)
| Bảng | Cột chính | Ghi chú |
|---|---|---|
| `core.topics` | `id (PK)`, `name`, `is_active`, `current_version`, `created_at` | Danh mục topic |
| `core.topic_versions` | `id (PK)`, `topic_id`, `version`, `config (JSONB C2)`, `created_at` | `UNIQUE(topic_id, version)` |
| `core.projects` | `id (PK)`, `name`, `topic_id`, `topic_version`, `params (JSONB C1)`, `status`, `current_script_version`, `created_at`, `updated_at` | State machine: `draft \| scripting \| script_approved \| footage_review \| footage_approved \| done` |
| `core.messages` | `id (PK)`, `project_id`, `role`, `content`, `tool_calls (JSONB)`, `script_version_after`, `created_at` | Lịch sử chat nguồn sự thật |
| `core.script_versions` | `id (PK)`, `project_id`, `version`, `status (draft\|approved)`, `data (JSONB C3)`, `created_by`, `created_at` | `UNIQUE(project_id, version)` |
| `core.scene_footage` | `id (PK)`, `project_id`, `script_version`, `scene_id`, `selection_source`, `footage_id`, `asset_uri`, `in_s`, `out_s`, `edits (JSONB)`, `updated_at` | `UNIQUE(project_id, script_version, scene_id)` |
| `core.manifests` | `id (PK)`, `project_id`, `script_version`, `data (JSONB C6)`, `created_at` | Bất biến sau approve |

### 4.2 Schema `agent` (owned by `agent-service`)
| Bảng | Cột chính | Ghi chú |
|---|---|---|
| `agent.sessions` | `project_id (PK)`, `sdk_session_id`, `workspace_path`, `topic_id`, `topic_version`, `last_seen_script_version`, `last_seen_snapshot (JSONB)`, `updated_at` | Map project ↔ session của `claude-agent-sdk` + tracking diff |

### 4.3 Schema `footage` (owned by `footage-service`)
| Bảng | Cột chính | Ghi chú |
|---|---|---|
| `footage.items` | `id (PK)`, `status (processing\|ready\|failed)`, `raw_key`, `proxy_key`, `thumbnail_key`, `duration_s`, `width`, `height`, `orientation`, `source`, `metadata (JSONB C4)`, `search_tsv (TSVECTOR)`, `is_active`, `created_at` | `search_tsv` đánh GIN index |

---

## 5. Thiết kế chi tiết từng Service ở MVP 1

### 5.1 `agent-service` (`claude-agent-sdk` + Workspace riêng)

#### A. Quản lý Workspace riêng cho Agent
- Docker mount 1 volume chung: `agent_workspaces:/data/workspaces`.
- Khi một project bước vào giai đoạn `scripting` (hoặc lần chat đầu tiên), `agent-service` khởi tạo thư mục cô lập:
```text
/data/workspaces/{project_id}/
├── CLAUDE.md                 # Quy tắc cứng cho session (nhiệm vụ, quy tắc dùng MCP tools, không bịa thông số)
├── .claude/
│   └── skills/
│       └── topic-guide/
│           └── SKILL.md      # Kết xuất từ TopicConfig.writing_skill + scene_rules (dùng được Agent Skills)
├── context/
│   ├── project_params.json   # Bản chụp C1 để agent đọc tham chiếu nếu cần
│   └── current_script.json   # Mirror read-only của kịch bản mới nhất (cập nhật mỗi lượt)
└── scratch/                  # Thư mục tạm agent được phép ghi nháp/notes trong phiên
```
- **Cách ly & An toàn (`ClaudeAgentOptions`):**
  - Đặt `cwd = "/data/workspaces/{project_id}"`.
  - `setting_sources = ["project"]` để agent nạp `CLAUDE.md` và `.claude/skills/` trong chính workspace đó.
  - **Tắt** các built-in tool nguy hiểm (như `Bash`, `WebSearch`, `WebFetch` nếu chưa cần); chỉ cho phép đọc/viết file trong `scratch/` (hoặc tắt cả `Write`/`Edit` nếu chỉ muốn agent đọc workspace và sửa kịch bản qua MCP tools) bằng `allowed_tools` / hook `PreToolUse` kiểm tra đường dẫn **không được thoát ra khỏi `/data/workspaces/{project_id}`** (chống path traversal `../`).
  - Đăng ký **in-process MCP server (`content_tools`)** chứa 5 custom tools:
    1. `get_script()` → gọi `GET core-api/internal/projects/{id}/script`
    2. `set_outline(hook, cta, caption, outline_items)` → ghi qua `core-api`
    3. `upsert_scene(scene: SceneItem)` → validate Pydantic C3/C5, ghi qua `core-api`
    4. `delete_scene(scene_id)` / `reorder_scenes(scene_ids)`
    5. `validate_script()` → kiểm tra rules & tổng thời lượng

#### B. Session Resume & Diff Sync (Nguồn sự thật vẫn là DB)
- Lần chat đầu: chạy `claude-agent-sdk` tạo session mới, lưu `sdk_session_id` vào `agent.sessions`.
- Các lượt sau: thử `resume=sdk_session_id`. **Fallback bắt buộc:** nếu `sdk_session_id` hết hạn/hỏng hoặc container restart mất local session state, `agent-service` tạo session mới và nạp tóm tắt lịch sử từ `core.messages` + `current_script` (đảm bảo không bao giờ mất tiến độ).
- **Diff Injection:** Trước mỗi lượt gửi prompt cho SDK, `agent-service` lấy `current_script` từ `core-api`. Nếu `version > last_seen_script_version`, tính diff và gắn vào đầu tin nhắn lượt đó để agent biết user vừa sửa tay gì trên UI React.
- **Streaming SSE:** `agent-service` stream các sự kiện chuẩn (`agent.text_delta`, `agent.tool_start`, `agent.tool_result`, `agent.script_updated`, `agent.done`, `agent.error`) về `core-api`; `core-api` lưu message vào `core.messages`, điền `message_id` vào `agent.done` và forward SSE về React frontend.

### 5.2 `footage-service` + `media-worker` + RabbitMQ
- **Queues & Exchanges trong RabbitMQ:**
  - Exchange: `media.direct` (durable)
  - Queue chính: `footage.ingest` (durable, `x-dead-letter-exchange: media.dlx`, `x-dead-letter-routing-key: footage.ingest.dlq`)
  - Dead-letter Queue: `footage.ingest.dlq` (giữ các job lỗi sau 3 lần retry để debug)
- **Luồng Ingest bất đồng bộ:**
  1. React upload file + metadata C4 qua `core-api` (`POST /api/footage`) → proxy sang `footage-service` (`POST /internal/footage`).
  2. `footage-service` đẩy file gốc lên MinIO (`{footage_id}/raw.{ext}`), tạo row `footage.items(status='processing')`, build `search_tsv` ngay lập tức, rồi publish `FootageIngestJob` vào `footage.ingest`. Trả HTTP `202` về FE.
  3. `media-worker` (chạy `aio-pika` với `prefetch_count=2`) nhận message → tải file từ MinIO → chạy `ffprobe` & `ffmpeg` tạo `{footage_id}/thumb.jpg` và `{footage_id}/proxy.mp4` → upload lên MinIO → gọi `PATCH /internal/footage/{footage_id}/ingest-result` (kèm `X-Internal-Service-Token`) → `ack` message. Nếu lỗi vượt 3 lần retry, gửi `status='failed'` về callback trước khi `nack(requeue=False)` đẩy vào `footage.ingest.dlq`.
- **Search v0:** `POST /internal/footage/search` thực hiện lọc cứng (`is_active`, `status='ready'`, `duration_s`, `orientation`) + rank bằng `ts_rank` trên `search_tsv` + fallback `ILIKE`.

### 5.3 `core-api` (BFF & State Machine)
- Là cổng duy nhất mà `apps/web` (ReactTS) gọi tới.
- Quản lý Project State Machine (`draft → scripting → script_approved → footage_review → footage_approved → done`) và các cổng **Approve**.
- **AI Gen Stub & Output v0:**
  - Endpoint `POST /api/projects/{id}/scenes/{sid}/ai-gen-mock` lưu selection `mock` với clip placeholder trong MinIO.
  - Endpoint `POST /api/projects/{id}/footage/approve` kiểm tra 100% scene có selection → tạo `ProductionManifest` lưu vào `core.manifests`.

---

## 6. Frontend: React + TypeScript (`apps/web`)

### 6.1 Kiến trúc FE
- **Stack:** Vite + React 19 + TypeScript (strict) + React Router + TanStack Query + Tailwind CSS + shadcn/ui.
- **API Client:** Chạy script `make gen-types` đọc OpenAPI từ `core-api` → sinh `src/api/schema.d.ts` (khớp 100% Pydantic contracts C1–C6).
- **SSE Chat Hook (`useAgentChat`):** Dùng `fetch` + `ReadableStream` (POST `/api/projects/:id/chat`) để parse SSE events; khi nhận `agent.script_updated` tự động `queryClient.invalidateQueries(['script', projectId])` giúp cột Script Editor bên phải cập nhật real-time theo từng tool call của Agent.

### 6.2 6 Màn hình MVP 1
1. `/topics`: Quản lý Topic, viết `writing_skill` (Markdown), cấu hình `scene_rules` & `extra_fields`.
2. `/projects` & `/projects/new`: Tạo Project với form động sinh từ `extra_fields` của Topic.
3. `/projects/:id/script` (Brainstorm): Split-pane — Trái: Chat SSE + hiển thị trạng thái tool call (`Đang cập nhật scene 2...`); Phải: Script Editor sửa tay từng scene + Save + Approve.
4. `/projects/:id/footage` (Verify): Danh sách scene bên trái; bên phải chỉnh `footage_query` + tìm lại, xem video proxy từ MinIO, chọn clip hoặc bấm `Mock AI Gen`, Approve.
5. `/projects/:id/output` (Manifest Preview): Xem JSON Manifest + trình phát nối tiếp các clip proxy kèm overlay `narration`.
6. `/footage` (Library): Upload clip (hiển thị trạng thái `processing → ready` bằng polling nhẹ hoặc SSE), xem proxy, sửa metadata, test search.

---

## 7. Test & Verification Plan (MVP 1)

| Tầng | Phạm vi test | Công cụ | Tiêu chí Pass |
|---|---|---|---|
| **Unit Tests (`packages/contracts`, services)** | • Pydantic C1–C6 validation<br>• Project state machine transitions<br>• Diff calculation khi user sửa tay<br>• Workspace path-guard hook (chặn `../` thoát khỏi `/data/workspaces/{project_id}`) | `pytest` | Pass 100%, chạy < 3s |
| **Integration Tests (Multi-service + Infra)** | • `footage-service` publish `FootageIngestJob` → RabbitMQ → `media-worker` chạy FFmpeg thật trên clip mẫu 3s → upload MinIO → DB `footage.items` chuyển `ready` + có `duration_s`, `orientation`<br>• DLQ test: gửi file lỗi → retry 3 lần → message rơi vào `footage.ingest.dlq`<br>• `agent-service` khởi tạo đúng folder `/data/workspaces/{project_id}/.claude/skills/topic-guide/SKILL.md` và gọi MCP tool cập nhật `core-api` | `pytest` + Docker Compose test stack | Toàn bộ infra Postgres + RabbitMQ + MinIO chạy thông |
| **Frontend & E2E Smoke Test** | • `tsc --noEmit` + `vite build` sạch lỗi<br>• Luồng E2E: Tạo Topic → Upload 5 clip (chờ worker chuyển `ready`) → Tạo Project → Chat Agent tạo 4 scenes → Sửa tay 1 scene → Chat tiếp xác nhận Agent thấy diff → Approve → Verify & chọn clip + 1 Mock AI → Approve ra Manifest | `Playwright` | Chạy thông 3 lần liên tiếp trên Docker Compose |
