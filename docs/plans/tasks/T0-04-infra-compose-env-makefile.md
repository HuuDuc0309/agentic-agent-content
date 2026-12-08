# T0-04 — Infrastructure: Compose, `.env.example`, Postgres `unaccent`, `Makefile`, `Dockerfile`

- **ID:** `T0-04`
- **Wave:** `Wave 0`
- **Owner:** `Infrastructure Agent` *(phối hợp `Team Lead` phần `.env.example`)*
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T0-02`
- **Blocks:** `T1-INF-01`, `T1-FT-01`, `T1-EVAL-01`

## Dependency Gate
Kiểm tra `T0-02` đã `Status: done`.

## Context
Dựng hạ tầng Docker và build cho service mới `inference-service` (port nội bộ `8003`, chỉ nằm trong network `ai-content`, **không publish port ra host** theo TDD §14.4), mở rộng Postgres extension `unaccent` cho sparse tiếng Việt, cập nhật env MVP 2 và các target `Makefile` cho eval/calibration/benchmark. Tuyệt đối không ghi API key thật vào `.env.example` hay `docker-compose.yml`.

Tham chiếu chi tiết:
- `docs/contracts/MVP-2-CONTRACT.md` §2.4, §6
- `docker-compose.yml`, `Makefile`, `infra/postgres/init.sql`, `.env.example`

## Scope & Ownership
- **Tạo mới:** `services/inference-service/Dockerfile`
- **Cập nhật:**
  - `docker-compose.yml`
  - `infra/postgres/init.sql`
  - `Makefile`
  - `.env.example`
- **Không sửa:** Code Python bên trong `services/*` hay `packages/contracts`.

## Implementation Checklist
1. `services/inference-service/Dockerfile`: multi-stage/uv build tương tự `services/footage-service/Dockerfile`, chạy `uvicorn inference_service.main:app --host 0.0.0.0 --port 8003`.
2. `docker-compose.yml`:
   - Thêm service `inference-service` (không mở `ports:` ra host; `networks: [ai-content]`, healthcheck `http://127.0.0.1:8003/health`, truyền `EMBEDDING_PROVIDER_BASE_URL`, `EMBEDDING_API_KEY`, `EMBEDDING_MODEL`, `EMBEDDING_DIM`, `INTERNAL_SERVICE_TOKEN`).
   - Cập nhật `footage-service`: thêm `depends_on` `inference-service` (hoặc `service_started` để `footage-service` vẫn khởi động & suy giảm êm được khi `inference-service` chậm), truyền toàn bộ env MVP 2 (`INFERENCE_SERVICE_URL`, `ENGINE_IMPL`, `TEMPLATE_VARIANT`, `EMBEDDING_MODEL`, `EMBEDDING_DIM`, `LLM_FAST_MODEL`, `LLM_STRONG_MODEL`, `ANTHROPIC_BASE_URL`, `ANTHROPIC_API_KEY`, các cờ `ENABLE_*`, weights, timeouts, `LLM_COST_CAP_PER_SEARCH_USD`).
   - Cập nhật `agent-service`: đổi default `CLAUDE_MODEL=${CLAUDE_MODEL:-high}`.
3. `infra/postgres/init.sql`: thêm `CREATE EXTENSION IF NOT EXISTS unaccent;` ngay cạnh `CREATE EXTENSION IF NOT EXISTS vector;`.
4. `Makefile`: thêm targets `eval-footage`, `eval-footage-smoke`, `eval-harvest`, `calibrate-footage`, `bench-footage` (đều nhận `ARGS` qua env/flag).
5. `.env.example`: bổ sung đầy đủ biến ở `MVP-2-CONTRACT.md` §6 (các key/token để trống hoặc placeholder dev, tuyệt đối không ghi key thật).

## Acceptance Criteria
- `docker compose config` chạy không lỗi.
- `git diff` kiểm tra không có secret/API key thật nào bị lộ.

## Execution Log
- **Assigned Agent:** Infrastructure Agent
- **Started At:** 2026-12-08T17:41:19+07:00
- **Completed At:** 2026-12-08T17:42:35+07:00
- **Verification Output:**

```text
$ docker compose config > /dev/null
exit=0   # config rendered cleanly, no warnings on stderr

$ git diff -- docker-compose.yml .env.example Makefile infra/postgres/init.sql | grep -E "^\+.*(sk-|AKIA|ghp_|xox[bap]-|-----BEGIN)"
(no output — no secret-like additions)

$ git check-ignore -v .env.example
exit=1   # .env.example is tracked (only .env is gitignored)
```

- `docker compose config` shows `inference-service` with `expose: ["8003"]` and **no `ports:`** entry, `networks: [ai-content]`, healthcheck on `http://127.0.0.1:8003/health`, and `EMBEDDING_API_KEY: ""` (empty).
- `footage-service` renders all MVP-2 env vars and `depends_on.inference-service.condition: service_started`.
- `agent-service` renders `CLAUDE_MODEL: high`.
- `embedded` secrets: only dev placeholders (`dev-internal-service-token-change-me`, `minioadmin`) remain; `EMBEDDING_API_KEY=` / `ANTHROPIC_API_KEY=` stay empty in both `.env.example` and `docker-compose.yml`.

- **Notes / Blockers:**
  - `make eval-footage/eval-footage-smoke` call `tests/eval/run_eval.py`; `eval-harvest` calls `tests/eval/harvest.py` (T4-EVAL-03); `calibrate-footage` calls `footage_service.scripts.calibrate` (T3-FT-03); `bench-footage` calls `tests/eval/benchmark.py`. These target scripts are created by later Wave tasks — make targets are wired now, so running them before those tasks land will fail until the files exist.
  - `inference-service/Dockerfile` copies `pyproject.toml` + `packages/contracts` + `services/inference-service` mirroring the `footage-service` pattern; `services/inference-service/pyproject.toml` and app code are owned by `T1-INF-01` (Inference Service Agent) and are not present yet, so an image build will only succeed after that task lands.
  - The local, uncommitted `.env` contains a real `ANTHROPIC_API_KEY`/`CLAUDE_MODEL=VIP` for MVP 1; it is gitignored. No changes were made to `.env` (out of scope). Note that `docker compose config` renders `.env` values, so its output will show that local key — do not paste that output into docs or commits.
