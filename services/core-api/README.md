# Core API (`core-api`)

FastAPI Backend-for-Frontend (BFF), Project State Machine, Script Versioning, Verify & Manifest, and Internal MCP APIs for the AI Content & Video Production System (MVP 1).

## Responsibilities

- **Topics & Projects:** CRUD for Topics (`core.topics`, `core.topic_versions`) and Projects (`core.projects`) with dynamic `extra_fields` validation and initial draft `ScriptDocument` (`version=1`).
- **Chat & SSE Relay:** Persists user and assistant messages (`core.messages`), streams SSE events from `agent-service`, accumulates `ToolCallRecord`s, and injects persisted `message_id` into `agent.done`.
- **Script Versioning & State Machine:** Manages `core.script_versions`, script rule validation, and `draft -> scripting -> script_approved -> footage_review -> footage_approved -> done` transitions.
- **Verify & Production Manifest:** Coordinates footage search, library/mock clip selection (`core.scene_footage`), 100% scene approval gating, immutable `ProductionManifest` creation (`core.manifests`), and presigned playback URLs via `footage-service`.
- **Internal APIs (`/internal/*`):** Authenticated via `X-Internal-Service-Token` (`hmac.compare_digest`) for `agent-service` MCP tools.

## Endpoints

### Public BFF (`http://localhost:8000`)

- `GET /health`
- `GET /api/topics`, `POST /api/topics`, `GET /api/topics/{topic_id}`, `PUT /api/topics/{topic_id}`
- `GET /api/projects`, `POST /api/projects`, `GET /api/projects/{project_id}`
- `GET /api/projects/{project_id}/messages`, `POST /api/projects/{project_id}/chat` (SSE)
- `GET /api/projects/{project_id}/script`, `PUT /api/projects/{project_id}/script`, `POST /api/projects/{project_id}/script/approve`
- `GET /api/projects/{project_id}/footage`, `POST /api/projects/{project_id}/footage/search-batch`
- `POST /api/projects/{project_id}/scenes/{scene_id}/search`, `PUT /api/projects/{project_id}/scenes/{scene_id}/selection`, `POST /api/projects/{project_id}/scenes/{scene_id}/ai-gen-mock`
- `POST /api/projects/{project_id}/footage/approve`, `GET /api/projects/{project_id}/manifest`
- `GET /api/footage`, `POST /api/footage`, `GET /api/footage/{footage_id}`, `PATCH /api/footage/{footage_id}`, `POST /api/footage/search`

### Internal MCP APIs (`/internal/projects/{project_id}/*`)

- `GET /internal/projects/{project_id}/agent-context`
- `GET /internal/projects/{project_id}/script`
- `PUT /internal/projects/{project_id}/script/outline`
- `PUT /internal/projects/{project_id}/script/scenes/{scene_id}`
- `DELETE /internal/projects/{project_id}/script/scenes/{scene_id}`
- `PUT /internal/projects/{project_id}/script/reorder`
- `POST /internal/projects/{project_id}/script/validate`

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://postgres:postgres@postgres:5432/ai_content` | PostgreSQL async connection string |
| `INTERNAL_SERVICE_TOKEN` | `dev-internal-service-token-change-me` | Shared secret for `/internal/*` routes |
| `AGENT_SERVICE_URL` | `http://agent-service:8001` | Upstream `agent-service` base URL |
| `FOOTAGE_SERVICE_URL` | `http://footage-service:8002` | Upstream `footage-service` base URL |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Allowed CORS origins |
| `MINIO_BUCKET_PROXY` | `footage-proxy` | Bucket prefix for library proxy `s3://` URIs |
| `MOCK_AI_ASSET_URI` | `s3://footage-proxy/mock/placeholder.mp4` | Asset URI used by AI Gen Mock |
| `CORE_API_PORT` | `8000` | Service HTTP port |

## Database Migrations (Schema `core`)

Alembic is isolated to PostgreSQL schema `core` (`version_table_schema="core"`):

```bash
cd services/core-api
alembic upgrade head
```

## Running Tests & Lint

Without modifying root `uv.lock`:

```bash
cd services/core-api
uv run --no-project --with-editable ../../packages/contracts --with-editable . \
  --with fastapi --with "sqlalchemy[asyncio]" --with httpx --with pydantic-settings \
  --with python-multipart --with pytest --with pytest-asyncio --with aiosqlite \
  pytest

uv run --no-project --with ruff ruff check src tests alembic
```
