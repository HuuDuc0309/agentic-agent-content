# Agent Service (`agent-service`)

Content Script Agent service powered by `claude-agent-sdk` with per-project isolated workspaces, `PreToolUse` path-guard sandboxing, in-process MCP tools (`content_tools`) backed by `core-api`, manual edit diff injection, and session resume with fallback recovery.

## Endpoints

| Method & Path | Auth | Request | Response |
|---|---|---|---|
| `GET /health` | None | — | `HealthResponse` (`200`) |
| `POST /internal/agent/projects/{project_id}/chat` | `X-Internal-Service-Token` | `AgentChatRequest` | SSE `text/event-stream` (`SSEEvent` frames) |
| `POST /internal/agent/projects/{project_id}/workspace/sync` | `X-Internal-Service-Token` | `WorkspaceSyncRequest` | `WorkspaceSyncResponse` (`200`) |

All `4xx`/`5xx` HTTP errors return `contracts.errors.ErrorResponse` (`service="agent-service"`).

## Workspace Layout — ONE shared workspace

There is exactly **one** agent workspace, owned by you: `AGENT_WORKSPACE_DIR`.
It is not per-project and not per-topic. Projects and topics are data (DB rows);
routing between them is not the workspace's job.

```text
{AGENT_WORKSPACE_DIR}/
├── CLAUDE.md                          # YOU own this. Bootstrap-written once, never overwritten.
├── .claude/skills/topic-guide/SKILL.md # YOU own this. Bootstrap-written once, never overwritten.
├── context/                           # refreshed every turn; read-only from the agent's view
│   ├── project_params.json            # params of the project currently being worked on
│   └── current_script.json            # latest persisted script of that project
└── scratch/                           # agent's only writable area; never cleared by sync
```

`sync_workspace()` is deliberately non-destructive:

- `CLAUDE.md` and `.claude/skills/topic-guide/SKILL.md` are written **only if missing**
  (first-run bootstrap). Once present, your edits persist across every project.
- `context/` is rewritten on every chat turn with the active project's params/script —
  this is per-request context, not user content.
- `scratch/` is created if absent but never wiped.

- `PreToolUse` hook (`src/agent_service/hooks.py`) rejects any file path or glob pattern
  resolving outside `{AGENT_WORKSPACE_DIR}` (`FORBIDDEN_PATH`) and restricts
  `Write`/`Edit`/`MultiEdit`/`NotebookEdit` to `scratch/`.
- `Bash`, `WebSearch`, `WebFetch`, and `Agent` tools are disabled (`disallowed_tools`).

### Where it lives on disk

`docker-compose.yml` bind-mounts `./data/agent_content_workspace` →
`/data/agent_content_workspace`, so the workspace is **in the repo** and editable from the
IDE. `data/` is in `.gitignore` and `.dockerignore`, so it never gets committed.

Running `agent-service` outside Docker? Point `AGENT_WORKSPACE_DIR` at the same folder:

```bash
AGENT_WORKSPACE_DIR=./data/agent_content_workspace pytest ...
```

## In-Process MCP Tools (`content_tools`)

Registered in `src/agent_service/mcp_tools.py` and calling `core-api` `/internal/projects/{project_id}/script*` (plus `/internal/footage/*` for the footage tools) with `X-Internal-Service-Token`:
- `get_script`
- `set_outline`
- `upsert_scene` — accepts both `FootageQueryV0` (v0.1) and `SceneVisualQueryV2` (v0.2); a `422` from `core-api` is forwarded with its field-level `details` so the Agent can self-correct.
- `delete_scene`
- `reorder_scenes`
- `validate_script`
- `footage_vocabulary` (`readOnlyHint`) — `GET /internal/footage/vocabulary`, cached in memory by `vocab_version` (revalidated at most every 60 s; `refresh=true` forces a re-read).
- `probe_footage` (`readOnlyHint`) — `POST /internal/footage/search_batch` with `profile="probe"`, `assign=true`; returns one `ProbeSceneResult` per scene (`coverage`, `top_score`, up to 2 `top_titles`, Vietnamese `why_weak`, `missing_terms`, `query_errors`).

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
| `PROBE_TIMEOUT_S` | `5.0` | Shorter timeout (seconds) for `probe_footage` so a slow footage search never hangs the chat turn |
| `ANTHROPIC_API_KEY` | `""` | API key for the Anthropic-compatible endpoint passed to Claude Code CLI |
| `ANTHROPIC_BASE_URL` | `http://160.187.229.104:20128/v1` | Anthropic-compatible gateway base URL (9router); set to empty to use the official API |
| `CLAUDE_MODEL` | `VIP` | Model ID requested from the gateway |
| `AGENT_WORKSPACE_DIR` | `/data/agent_content_workspace` | The single shared agent workspace (bind-mounted from `./data/agent_content_workspace` — see below) |
| `AGENT_MAX_TURNS` | `12` | Max agent turns per chat request |

## Local Testing & Linting

```bash
# From services/agent-service/
.venv/Scripts/pytest.exe -v tests
.venv/Scripts/ruff.exe check src tests alembic
```
