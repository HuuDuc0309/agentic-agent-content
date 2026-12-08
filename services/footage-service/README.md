# Footage Service (`footage-service`)

FastAPI microservice managing the MVP 1 footage library: raw upload to MinIO, async ingest job publishing to RabbitMQ, PostgreSQL metadata CRUD (`footage.items`), Search v0 (`tsvector` + `ILIKE`), and MinIO presigned playback URLs.

## Endpoints

- `GET /health` — Health check (`HealthResponse`)
- All `/internal/*` endpoints require header `X-Internal-Service-Token`:
  - `POST /internal/footage` (`202`) — Upload `multipart/form-data` (`file` + `metadata` JSON `FootageMetadataV0`), store `{footage_id}/raw.{ext}` in `MINIO_BUCKET_RAW`, create `footage.items(status='processing')`, publish `FootageIngestJob` to RabbitMQ.
  - `GET /internal/footage` (`200`) — List footage (`status?`, `orientation?`, `limit?`, `offset?`).
  - `GET /internal/footage/{footage_id}` (`200`) — Get footage item with presigned `proxy_url` & `thumbnail_url`.
  - `PATCH /internal/footage/{footage_id}` (`200`) — Update `FootageMetadataV0` / `is_active` and rebuild `search_tsv`.
  - `POST /internal/footage/search` (`200`) — Search v0 (`FootageBatchSearchRequest` -> `FootageBatchSearchResponse`, implementing `contracts.ports.FootageEnginePort`).
  - `POST /internal/footage/search_batch` (`200`/`202`) — MVP 2 batch search (`SearchBatchV2Request` -> `SearchBatchV2Response`). One batched `embed_query` call for all scenes, up to 4 scenes concurrently. `async_prefetch=false` returns the results (`200`); `async_prefetch=true` requires `project_id` + `script_version`, schedules a background job and returns `202` with `accepted=true`.
  - `GET /internal/footage/prefetch/{project_id}?script_version=N` (`200`) — `PrefetchStatusResponse` from `footage.prefetch_results` plus `current_index_epoch` (`footage.settings`); `results_index_epoch != current_index_epoch` signals stale results.
  - `POST /internal/footage/feedback` (`200`) — Persist `SearchFeedback`; `404` when `request_id` is absent from `footage.search_events`.
  - `POST /internal/footage/usage-increment` (`200`) — `UsageIncrementRequest`; bumps `footage.items.usage_count` for known ids.
  - `POST /internal/footage/presign` (`200`) — Presign batch of `s3://{bucket}/{key}` URIs (`FootagePresignRequest` -> `FootagePresignResponse`).
  - `PATCH /internal/footage/{footage_id}/ingest-result` (`200`) — Callback from `media-worker` (`FootageIngestResultEvent`) updating `status`, keys, dimensions, duration, and orientation.

## Environment Variables

| Variable | Description | Default |
|---|---|---|
| `INTERNAL_SERVICE_TOKEN` | Shared token for `/internal/*` routes | `dev-internal-service-token-change-me` |
| `DATABASE_URL` | Async PostgreSQL connection string | `postgresql+asyncpg://postgres:postgres@postgres:5432/ai_content` |
| `RABBITMQ_URL` | AMQP connection URL | `amqp://guest:guest@rabbitmq:5672/` |
| `MINIO_ENDPOINT` | Internal S3 endpoint for uploads/checks | `http://minio:9000` |
| `MINIO_PUBLIC_ENDPOINT` | Public S3 endpoint for presigned GET URLs | `http://localhost:9000` |
| `MINIO_ACCESS_KEY` / `MINIO_SECRET_KEY` | MinIO credentials | `minioadmin` / `minioadmin` |
| `MINIO_REGION` | S3 region | `us-east-1` |
| `MINIO_BUCKET_RAW` | Bucket for raw uploads | `footage-raw` |
| `MINIO_BUCKET_PROXY` | Bucket for transcoded proxy clips | `footage-proxy` |
| `MINIO_BUCKET_THUMB` | Bucket for thumbnails | `footage-thumb` |
| `FOOTAGE_SERVICE_URL` | Internal callback base URL | `http://footage-service:8002` |
| `FOOTAGE_SERVICE_PORT` | HTTP server port | `8002` |
| `PRESIGN_EXPIRY_SECONDS` | Presigned URL TTL in seconds | `3600` |

## Database Migrations (Alembic)

Alembic is isolated to PostgreSQL schema `footage` (`version_table_schema="footage"`):

```bash
cd services/footage-service
alembic upgrade head
```

## Running Tests & Lint Locally

```bash
cd services/footage-service
pytest
ruff check .
```
