# T1-FT-02 — Footage Service: Providers (`Embedding`, `Rerank` stub, `Anthropic LLM`, `LLMCache`)

- **ID:** `T1-FT-02`
- **Wave:** `Wave 1`
- **Owner:** `Footage Service Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T1-FT-01`, `T1-INF-01`
- **Blocks:** `T1-FT-03`, `T1-FT-04`, `T2-FT-02`, `T3-FT-01`

## Dependency Gate
Kiểm tra `T1-FT-01` và `T1-INF-01` đều đã `Status: done`.

## Context
Mọi phụ thuộc model ngoài của `footage-service` đều đi qua interface (`EmbeddingProvider`, `RerankProvider`, `LLMProvider`) để dễ thay model và dễ mock khi test (`TDD §3.3`). Theo quyết định Q1 & Q8:
- `EmbeddingProvider` gọi `inference-service` qua HTTP (`POST /embed`).
- `RerankProvider` giữ dạng interface + `NoopRerankProvider` (hoặc `HttpRerankProvider` xử lý `501` êm) với `ENABLE_RERANK_A=false`.
- `LLMProvider` gọi `anthropic.AsyncAnthropic(base_url=ANTHROPIC_BASE_URL, api_key=ANTHROPIC_API_KEY)` tới `/v1/messages` với model mặc định **`high`**.

## Scope & Ownership
- **Cập nhật:** `services/footage-service/pyproject.toml` *(thêm `anthropic>=0.40.0`, `httpx>=0.27.0`)*
- **Tạo mới:**
  - `services/footage-service/src/footage_service/providers/__init__.py`
  - `services/footage-service/src/footage_service/providers/embedding.py`
  - `services/footage-service/src/footage_service/providers/rerank.py`
  - `services/footage-service/src/footage_service/providers/llm.py`
  - `services/footage-service/src/footage_service/providers/llm_cache.py`
  - `services/footage-service/tests/test_providers.py`

## Implementation Checklist
1. `embedding.py`:
   - `EmbeddingProvider` Protocol: `embed_query(texts: list[str]) -> list[list[float]]`, `embed_passage(texts: list[str]) -> list[list[float]]`.
   - `HttpEmbeddingProvider`: gọi `POST {INFERENCE_SERVICE_URL}/embed` với `EmbedRequest`, timeout cấu hình được, raise `EmbeddingUnavailableError` khi timeout/5xx để tầng search suy giảm êm.
2. `rerank.py`:
   - `RerankProvider` Protocol: `rerank(query: str, documents: list[str]) -> list[float]`.
   - `NoopRerankProvider` & `HttpRerankProvider` (bắt `501`/timeout thành `RerankUnavailableError`).
3. `llm.py`:
   - `LLMProvider` Protocol: `complete_json(kind, system_prompt, user_payload, schema_cls, *, model, timeout_s) -> LLMJsonResult(data, input_tokens, output_tokens, cost_usd)`.
   - `AnthropicLLMProvider`: dùng `AsyncAnthropic`, `temperature=0`, bọc dữ liệu đầu vào trong delimiter `<untrusted_data>...</untrusted_data>` chống prompt injection, parse JSON + tự sửa 1 lần nếu sai cấu trúc Pydantic, tính `cost_usd` ước lượng theo config bảng giá.
4. `llm_cache.py`:
   - Đọc/ghi bảng `footage.llm_cache` bằng `cache_key = sha256(kind, model, prompt_version, canonical_json(input))`, kiểm TTL 30 ngày (`created_at >= now - 30d`).
5. Viết unit tests trong `test_providers.py` bằng mock transport & FakeAsyncSession.

## Acceptance Criteria
- `uv run pytest services/footage-service/tests/test_providers.py` pass 100%.
- `uv run ruff check services/footage-service` sạch lỗi.

## Execution Log
- **Assigned Agent:** `Footage Service Agent`
- **Started At:** 2026-12-08
- **Completed At:** 2026-12-08
- **Verification Output:**
  - `uv run --directory services/footage-service --no-project python -m ruff check .` → `All checks passed!`
  - `uv run --directory services/footage-service --no-project python -m pytest tests -q` → `49 passed` (30 existing + 19 provider tests).
- **Notes / Blockers:**
  - `anthropic==2.18.0` was installed into the service virtualenv only. Root `uv.lock` was restored unchanged after `uv pip install` briefly rewrote it; root `pyproject.toml` and `uv.lock` were not modified.
  - `httpx` was already available through the service dev dependencies, so no extra package was needed for inference-service HTTP calls.
  - Providers: `HttpEmbeddingProvider` sends `X-Internal-Service-Token`; `NoopRerankProvider` and `HttpRerankProvider` map 501/timeout/errors to `RerankUnavailableError`; `AnthropicLLMProvider` uses `AsyncAnthropic`, wraps input in `<untrusted_data>`, retries schema validation once, and estimates cost. `LLMCache` uses a 30-day TTL.
