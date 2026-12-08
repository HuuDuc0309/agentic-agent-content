# Inference Service (`inference-service`)

FastAPI gateway that is the single abstraction for embedding (and later rerank) in MVP 2. It does not load a model into RAM: it proxies to an OpenAI-compatible `POST {EMBEDDING_PROVIDER_BASE_URL}/v1/embeddings` endpoint using `gemini/gemini-embedding-001` with `dimensions=1024`. It is reachable only inside the Docker network (`http://inference-service:8003`), never published to the host.

## Endpoints

All routes except `/health` require the header `X-Internal-Service-Token` (same shared internal token used by every `footage-service` `/internal/*` route). Requests from `footage-service` (for example its `HttpEmbeddingProvider`) must send `X-Internal-Service-Token: <INTERNAL_SERVICE_TOKEN>`.

- `GET /health` (`200`) — `HealthResponse`. `details` contains `embedding_model`, `dim`, `rerank_configured`, `embedding_provider_configured`.
- `POST /embed` — `EmbedRequest` -> `EmbedResponse`.
  - Body: `{"texts": [...], "kind": "query" | "passage", "model": null, "dimensions": 1024}`
  - Batches `texts` by `EMBEDDING_BATCH_SIZE`; every upstream call sends `{"model", "input", "dimensions"}` with `Authorization: Bearer <EMBEDDING_API_KEY>` (header omitted when the key is empty).
  - Upstream `data[].index` is sorted ascending so output vectors always match input order.
  - Validates each vector length against the requested `dimensions`.
  - Errors use the shared `contracts.errors.ErrorResponse` envelope: upstream `429`/`5xx`/connection failure -> `503 UPSTREAM_UNAVAILABLE`; timeout -> `504 DEPENDENCY_TIMEOUT`.
- `POST /rerank` — `RerankRequest`. In MVP 2 no reranker is wired: returns `501` with `ErrorResponse` (`UPSTREAM_UNAVAILABLE`, message `Rerank model is not configured in MVP 2`) when `RERANK_MODEL` is empty. `footage-service` catches this and degrades gracefully.

### Upstream URL

`EMBEDDING_PROVIDER_BASE_URL` may include `/v1` (the documented default does). The service appends `/embeddings` when the base URL already ends in `/v1`, otherwise `/v1/embeddings`, so it never produces `/v1/v1/embeddings`.

## Environment Variables

| Variable | Description | Default |
|---|---|---|
| `APP_ENV` | Runtime environment | `development` |
| `LOG_LEVEL` | Log level | `INFO` |
| `INFERENCE_SERVICE_PORT` | HTTP server port | `8003` |
| `INTERNAL_SERVICE_TOKEN` | Shared token required on `/embed` and `/rerank` | `dev-internal-service-token-change-me` |
| `EMBEDDING_PROVIDER_BASE_URL` | OpenAI-compatible provider base (with or without `/v1`) | `http://160.187.229.104:20128/v1` |
| `EMBEDDING_API_KEY` | Bearer token for the upstream provider (never commit a real key) | empty |
| `EMBEDDING_MODEL` | Upstream embedding model | `gemini/gemini-embedding-001` |
| `EMBEDDING_DIM` | Embedding dimensions | `1024` |
| `EMBEDDING_TIMEOUT_S` | Upstream request timeout (seconds) | `15.0` |
| `EMBEDDING_BATCH_SIZE` | Max texts per upstream request | `32` |
| `RERANK_MODEL` | Rerank model id; empty disables `/rerank` (returns `501`) | empty |

## Running Locally

The service is a `uv` workspace member (`contracts = { workspace = true }`). From the repo root:

```bash
uv sync --all-packages   # once, if the new service is not yet in .venv
uv run uvicorn inference_service.main:app --host 0.0.0.0 --port 8003
```

## Running Tests & Lint Locally

```bash
uv run pytest services/inference-service/tests
uv run ruff check services/inference-service
```

Unit tests mock the upstream with `httpx.MockTransport`; no real network call is made.