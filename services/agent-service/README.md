# Agent Service (`agent-service`)

Content Script Agent service powered by `claude-agent-sdk` with per-project isolated workspaces, `PreToolUse` path-guard sandboxing, in-process MCP tools (`content_tools`) backed by `core-api`, manual edit diff injection, and session resume with fallback recovery.

## Endpoints

| Method & Path | Auth | Request | Response |
|---|---|---|---|
| `GET /health` | None | — | `HealthResponse` (`200`) |
| `POST /internal/agent/projects/{project_id}/chat` | `X-Internal-Service-Token` | `AgentChatRequest` | SSE `text/event-stream` (`SSEEvent` frames) |
| `POST /internal/agent/projects/{project_id}/workspace/sync` | `X-Internal-Service-Token` | `WorkspaceSyncRequest` | `WorkspaceSyncResponse` (`200`) |

All `4xx`/`5xx` HTTP errors return `contracts.errors.ErrorResponse` (`service="agent-service"`).

## Workspace Layout

For each `project_id`, `sync_workspace()` maintains an isolated directory under `AGENT_WORKSPACES_ROOT/{project_id}`:

```text
{AGENT_WORKSPACES_ROOT}/{project_id}/
├── CLAUDE.md
├── .claude/skills/topic-guide/SKILL.md
├── context/
│   ├── project_params.json
│   └── current_script.json
└── scratch/
```

- `PreToolUse` hook (`src/agent_service/hooks.py`) rejects any file path or glob pattern resolving outside `{AGENT_WORKSPACES_ROOT}/{project_id}` (`FORBIDDEN_PATH`) and restricts `Write`/`Edit`/`MultiEdit`/`NotebookEdit` to `scratch/`.
- `Bash`, `WebSearch`, `WebFetch`, and `Agent` tools are disabled (`disallowed_tools`).

## In-Process MCP Tools (`content_tools`)

Registered in `src/agent_service/mcp_tools.py` and calling `core-api` `/internal/projects/{project_id}/script*` with `X-Internal-Service-Token`:
- `get_script`
- `set_outline`
- `upsert_scene`
- `delete_scene`
- `reorder_scenes`
- `validate_script`

## Database & Migrations

Owns schema `agent` (`agent.sessions`) exclusively via Alembic (`alembic.ini`, `version_table_schema="agent"`).

```bash
cd services/agent-service
alembic upgrade head
```

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `APP_ENV` | `development` | Application environment |
| `LOG_LEVEL` | `INFO` | Logging level |
| `AGENT_SERVICE_PORT` | `8001` | HTTP server port |
| `INTERNAL_SERVICE_TOKEN` | `dev-internal-service-token-change-me` | Shared token for `/internal/*` routes |
| `DATABASE_URL` | `postgresql+asyncpg://postgres:postgres@postgres:5432/ai_content` | Async PostgreSQL connection string |
| `CORE_API_URL` | `http://core-api:8000` | Base URL for `core-api` internal endpoints |
| `CORE_API_TIMEOUT_S` | `10.0` | Timeout (seconds) for internal `core-api` calls |
| `ANTHROPIC_API_KEY` | `""` | Anthropic API key passed to Claude Code CLI |
| `CLAUDE_MODEL` | `claude-opus-5-5` | Claude model ID |
| `AGENT_WORKSPACES_ROOT` | `/data/workspaces` | Root directory for per-project workspaces |
| `AGENT_MAX_TURNS` | `12` | Max agent turns per chat request |

## Local Testing & Linting

```bash
# From services/agent-service/
.venv/Scripts/pytest.exe -v tests
.venv/Scripts/ruff.exe check src tests alembic
```
