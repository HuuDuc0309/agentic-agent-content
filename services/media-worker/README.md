# Media Worker (`media-worker`)

Asynchronous RabbitMQ media ingestion worker for the AI Content & Video Production System (MVP 1).

## Responsibilities

- Consumes `FootageIngestJob` messages from RabbitMQ queue `footage.ingest` (bound to `media.direct`, dead-lettered to `media.dlx` -> `footage.ingest.dlq`).
- Downloads raw footage from MinIO (`MINIO_BUCKET_RAW`).
- Runs `ffprobe` to extract `duration_s`, `width`, `height`, and canonical `Orientation` (`horizontal`, `vertical`, `square`).
- Runs `ffmpeg` to generate:
  - JPEG thumbnail (`{footage_id}/thumb.jpg`) -> `MINIO_BUCKET_THUMB`
  - 480p H.264/AAC MP4 proxy with `+faststart` (`{footage_id}/proxy.mp4`) -> `MINIO_BUCKET_PROXY`
- Sends completion or terminal failure callback via `PATCH {job.callback_url}` with header `X-Internal-Service-Token`.
- Retries failed jobs up to `MEDIA_WORKER_MAX_RETRIES` (default `3`) via `x-retry-count` header before reporting `status="failed"` and `nack(requeue=False)` to `footage.ingest.dlq`.
- Does **not** connect to PostgreSQL directly.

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
| `MEDIA_WORKER_PREFETCH` | `2` | RabbitMQ channel `prefetch_count` |
| `MEDIA_WORKER_MAX_RETRIES` | `3` | Max retry republishes via `x-retry-count` before DLQ |
| `TEMP_WORK_DIR` | `/tmp/media-worker` | Root directory for per-job temporary working folders |
| `CALLBACK_TIMEOUT_S` | `10.0` | HTTP timeout (seconds) for internal callback `PATCH` |
| `FFMPEG_BIN` | `ffmpeg` | Path/name of `ffmpeg` binary |
| `FFPROBE_BIN` | `ffprobe` | Path/name of `ffprobe` binary |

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
