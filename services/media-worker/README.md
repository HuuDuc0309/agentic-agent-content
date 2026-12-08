# Media Worker (`media-worker`)

Asynchronous RabbitMQ media ingestion worker for the AI Content & Video Production System (MVP 1 ingest + MVP 2 background indexing).

## Responsibilities

### MVP 1 — ingest (`footage.ingest`)

- Consumes `FootageIngestJob` messages from RabbitMQ queue `footage.ingest` (bound to `media.direct`, dead-lettered to `media.dlx` -> `footage.ingest.dlq`).
- Downloads raw footage from MinIO (`MINIO_BUCKET_RAW`).
- Runs `ffprobe` to extract `duration_s`, `width`, `height`, and canonical `Orientation` (`horizontal`, `vertical`, `square`).
- Runs `ffmpeg` to generate:
  - JPEG thumbnail (`{footage_id}/thumb.jpg`) -> `MINIO_BUCKET_THUMB`
  - 480p H.264/AAC MP4 proxy with `+faststart` (`{footage_id}/proxy.mp4`) -> `MINIO_BUCKET_PROXY`
- Sends completion or terminal failure callback via `PATCH {job.callback_url}` with header `X-Internal-Service-Token`.
- Retries failed jobs up to `MEDIA_WORKER_MAX_RETRIES` (default `3`) via `x-retry-count` header before reporting `status="failed"` and `nack(requeue=False)` to `footage.ingest.dlq`.

### MVP 2 — background indexing (`footage.index` / `footage.reindex`)

- Consumes `FootageIndexJob` from `footage.index` and `FootageReindexJob` from `footage.reindex` (same `media.direct` / `media.dlx` topology, DLQs `footage.index.dlq` / `footage.reindex.dlq`, `prefetch_count=2`).
- Calls footage-service synchronously (indexing runs inside that service, so a transient embedding failure surfaces as an HTTP error):
  - `footage.index`: `POST {FOOTAGE_SERVICE_URL}/internal/footage/{footage_id}/index?force={force}`
  - `footage.reindex`: `POST {FOOTAGE_SERVICE_URL}/internal/footage/{footage_id}/index?force=true&run_id={run_id}`
  - All calls send `X-Internal-Service-Token` and `X-Request-Id` (`job_id` for index, `run_id` for reindex).
- Retries with non-blocking `asyncio.sleep` using `INDEX_RETRY_BACKOFFS_S` from the contract: 1 initial attempt + 3 retries at `10s / 60s / 300s`.
- After the retries are exhausted, reports failure before dead-lettering:
  - `footage.index`: `PATCH /internal/footage/{footage_id}/index-status` with `{"footage_id", "index_status": "failed", "error"}`
  - `footage.reindex`: same PATCH with `?run_id={run_id}` so `reindex_runs.failed` is incremented
  - then `nack(requeue=False)` into the matching DLQ.
- Does **not** extract keyframes / `scene_cuts_s` and does **not** connect to PostgreSQL directly.

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `APP_ENV` | `development` | Application environment |
| `LOG_LEVEL` | `INFO` | Python logging level |
| `INTERNAL_SERVICE_TOKEN` | `dev-internal-service-token-change-me` | Shared secret sent in `X-Internal-Service-Token` callback header |
| `RABBITMQ_URL` | `amqp://guest:guest@rabbitmq:5672/` | RabbitMQ AMQP connection URL |
| `RABBITMQ_CONNECT_RETRY_DELAY_S` | `3.0` | Seconds between RabbitMQ startup connection attempts |
| `RABBITMQ_CONNECT_MAX_ATTEMPTS` | `30` | Maximum startup connection attempts |
| `MINIO_ENDPOINT` | `http://minio:9000` | MinIO S3 endpoint URL |
| `MINIO_ACCESS_KEY` | `minioadmin` | MinIO access key |
| `MINIO_SECRET_KEY` | `minioadmin` | MinIO secret key |
| `MINIO_REGION` | `us-east-1` | S3 region |
| `MINIO_BUCKET_RAW` | `footage-raw` | Source bucket for raw uploaded clips |
| `MINIO_BUCKET_PROXY` | `footage-proxy` | Destination bucket for transcoded 480p proxy MP4s |
| `MINIO_BUCKET_THUMB` | `footage-thumb` | Destination bucket for JPEG thumbnails |
| `FOOTAGE_SERVICE_URL` | `http://footage-service:8002` | Base URL for footage-service internal REST (`/internal/footage/...`) |
| `MEDIA_WORKER_PREFETCH` | `2` | RabbitMQ channel `prefetch_count` |
| `MEDIA_WORKER_MAX_RETRIES` | `3` | Max retry republishes via `x-retry-count` before DLQ |
| `MEDIA_WORKER_INDEX_RETRY_BACKOFFS_S` | `[10, 60, 300]` | Backoff schedule (seconds) for `footage.index` / `footage.reindex` retries |
| `TEMP_WORK_DIR` | `/tmp/media-worker` | Root directory for per-job temporary working folders |
| `CALLBACK_TIMEOUT_S` | `10.0` | HTTP timeout (seconds) for internal HTTP calls |
| `FFMPEG_BIN` | `ffmpeg` | Path/name of `ffmpeg` binary |
| `FFPROBE_BIN` | `ffprobe` | Path/name of `ffprobe` binary |

## Internal Endpoints Consumed

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/internal/footage/{id}/index?force=&run_id=` | Trigger indexing (`force=true` + `run_id` for reindex jobs) |
| `PATCH` | `/internal/footage/{id}/index-status?run_id=` | Report `index_status="failed"` after retries are exhausted |

## RabbitMQ Topology

| Queue | Routing key | DLQ | Payload |
|---|---|---|---|
| `footage.ingest` | `footage.ingest` | `footage.ingest.dlq` | `FootageIngestJob` |
| `footage.index` | `footage.index` | `footage.index.dlq` | `FootageIndexJob` |
| `footage.reindex` | `footage.reindex` | `footage.reindex.dlq` | `FootageReindexJob` |

All queues are declared durable with only `x-dead-letter-exchange=media.dlx` and `x-dead-letter-routing-key=<dlq>` so the declarations match `footage-service/mq.py` exactly (avoids `PRECONDITION_FAILED`).

## Running Locally

```bash
# Run worker (requires RabbitMQ, MinIO, ffmpeg, ffprobe)
uv run media-worker
```

## Running Tests & Lint

```bash
cd services/media-worker
pytest
ruff check src tests
```
