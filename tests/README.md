# AI Content & Video Production System (MVP 1) — Test Suite

This directory contains cross-service integration tests (`tests/integration`) and Playwright E2E smoke tests (`tests/e2e`).

---

## 1. Cross-Service Integration Tests (Offline, In-Process)

The integration suite wires **all 4 Python services** (`core-api`, `agent-service`, `footage-service`, and `media-worker`) together in-process using FastAPI `ASGITransport` + `httpx.AsyncClient`:

- **Databases:** Isolated async SQLite in-memory databases for `core-api` and `agent-service`, plus an in-memory session evaluator for `footage-service` (`Search v0` + metadata CRUD).
- **Object Storage & MQ:** Shared in-memory S3 stub (`InMemoryS3Backend`) and in-memory RabbitMQ publisher/exchange (`InMemoryMQPublisher` / `InMemoryMediaExchange`).
- **Claude SDK & Media Processing:** Mocked `claude_agent_sdk.query` executing real `content_tools` MCP calls against `core-api`'s ASGI app, and `MediaIngestWorker` running real FFmpeg/FFprobe (with automatic mock fallback if FFmpeg is not installed).

### Covered Scenarios
1. **`tests/integration/test_mvp1_happy_path.py`**:
   - Create Topic (`POST /api/topics`) -> Create Project (`POST /api/projects`)
   - Chat SSE Turn 1 (`POST /api/projects/{id}/chat`) -> `agent-service` invokes `content_tools` MCP (`set_outline`, `upsert_scene`, `validate_script`) -> `core-api` persists `core.script_versions` and `core.messages` and injects `message_id` into `agent.done`
   - Manual script edit (`PUT /api/projects/{id}/script`) -> Chat SSE Turn 2 verifies `[USER_SCRIPT_DIFF]` injection
   - Approve Script -> Upload 2 footage clips (`POST /api/footage`) -> `media-worker` ingests & callbacks `PATCH /internal/footage/{id}/ingest-result`
   - Batch Search (`POST /api/projects/{id}/footage/search-batch`) -> Select 1 library clip + 1 `ai-gen-mock` -> Approve Footage -> Fetch `GET /api/projects/{id}/manifest` and validate `ProductionManifest` + `playable_urls` keyed by `scene_id`
2. **`tests/integration/test_contracts_and_security.py`**:
   - Missing or invalid `X-Internal-Service-Token` on `/internal/*` across `core-api`, `agent-service`, and `footage-service` returns `401 ErrorResponse` (`UNAUTHORIZED_INTERNAL`)
   - Invalid state transitions return `409 ErrorResponse` (`CONFLICT_STATE_TRANSITION`)
   - `PreToolUse` sandbox hook denies `../` path traversal, writes outside `scratch/`, and disallowed built-in tools (`FORBIDDEN_PATH`)
3. **`tests/integration/test_media_worker_dlq.py`**:
   - After `MAX_INGEST_RETRIES` failures, `media-worker` sends `PATCH /internal/footage/{id}/ingest-result` with `status="failed"` (updating `footage.items.status` to `failed`) and calls `nack(requeue=False)` for `footage.ingest.dlq`
   - RabbitMQ topology declaration (`media.direct`, `media.dlx`, `footage.ingest`, `footage.ingest.dlq`)

### Running Integration Tests Offline
From the repository root:

```bash
uv run --no-sync pytest tests/integration -v
```

---

## 2. Playwright E2E Tests (Against Live Docker Compose Stack)

The Playwright suite in `tests/e2e/` exercises the full **6-screen MVP 1 workflow** against the live running stack (`http://localhost:5173`):

`Topics (/topics)` -> `Library Upload (/footage)` -> `New Project (/projects/new)` -> `Script Brainstorm + Manual Edit + Diff (/projects/:id/script)` -> `Footage Verify (/projects/:id/footage)` -> `Output Manifest (/projects/:id/output)`

### Prerequisites
1. Start the full stack from the repository root:
   ```bash
   docker compose up -d --build
   make migrate
   ```
   Verify `http://localhost:5173` (Web) and `http://localhost:8000/health` (`core-api`) are healthy, and `ffmpeg` is available on `PATH` for generating synthetic test clips.
2. Install Playwright dependencies once inside `tests/e2e/`:
   ```bash
   cd tests/e2e
   npm install
   npx playwright install chromium
   ```

### Running E2E Tests
```bash
cd tests/e2e
npx playwright test
```

Optional environment overrides:
- `E2E_WEB_URL` (default: `http://localhost:5173`)
- `E2E_API_URL` (default: `http://localhost:8000`)
