# T1-MW-01 — Media Worker: Consumers cho `footage.index` & `footage.reindex`

- **ID:** `T1-MW-01`
- **Wave:** `Wave 1`
- **Owner:** `Media Worker Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T0-02`, `T1-FT-03`
- **Blocks:** `T3-QA-01`

## Dependency Gate
Kiểm tra `T0-02` và `T1-FT-03` đã `Status: done` *(có thể chuẩn bị code dựa trên contract `T0-02`, nhưng chỉ test tích hợp và chốt `done` sau khi `T1-FT-03` có endpoint `/internal/footage/{id}/index` và `/index-status`)*.

## Context
Theo quyết định Q15, MVP 2 **KHÔNG** trích xuất keyframe hay `scene_cuts_s` trong `media-worker` — giữ nguyên luồng `ffmpeg.py` MVP 1 (`ffprobe`, `thumb.jpg`, `proxy.mp4`). Phần mới duy nhất của `media-worker` là tiêu thụ hai queue nền `footage.index` (retry khi embedding lỗi tạm thời) và `footage.reindex` (reindex hàng loạt không chặn web/API). `media-worker` tuyệt đối không nối Postgres trực tiếp, mọi cập nhật trạng thái gọi qua REST `footage-service` kèm `X-Internal-Service-Token`.

Tham chiếu: `docs/contracts/MVP-2-CONTRACT.md` §2.3, §3; `docs/tdd/MVP-2-footage-engine.md` §7.8.

## Scope & Ownership
- **Cập nhật:**
  - `services/media-worker/src/media_worker/worker.py`
  - `services/media-worker/src/media_worker/main.py`
  - `services/media-worker/README.md`
- **Tạo mới:**
  - `services/media-worker/tests/test_index_consumers.py`
- **Không sửa:** `services/media-worker/src/media_worker/ffmpeg.py` (không thêm keyframe), `services/media-worker/Dockerfile`.

## Implementation Checklist
1. Mở rộng `declare_topology(channel)`:
   - Khai báo thêm `RMQ_QUEUE_FOOTAGE_INDEX` (+ DLQ `footage.index.dlq`) và `RMQ_QUEUE_FOOTAGE_REINDEX` (+ DLQ `footage.reindex.dlq`) trên `media.direct` / `media.dlx`, `prefetch_count=2`.
2. Consumer `footage.index` (`FootageIndexJob`):
   - Gọi `POST {FOOTAGE_SERVICE_URL}/internal/footage/{footage_id}/index?force={force}` (truyền `X-Internal-Service-Token`, `X-Request-Id`).
   - Retry tối đa 3 lần với backoff `10s / 60s / 300s` (dùng non-blocking `asyncio.sleep` hoặc RabbitMQ delayed queue `x-message-ttl` + DLX để tránh block channel; lưu ý `prefetch_count=2`).
   - Sau 3 lần thất bại: gọi `PATCH {FOOTAGE_SERVICE_URL}/internal/footage/{footage_id}/index-status` với `{"index_status": "failed", "error": ...}` trước khi `nack(requeue=False)` đẩy vào `footage.index.dlq`.
3. Consumer `footage.reindex` (`FootageReindexJob`):
   - Gọi `POST {FOOTAGE_SERVICE_URL}/internal/footage/{footage_id}/index?force=true&run_id={run_id}`, retry 3 lần, fail sau 3 lần đẩy `footage.reindex.dlq`.
4. Đăng ký các consumer mới trong `main.py`.
5. Unit test bằng fake AMQP message + `httpx.MockTransport` kiểm tra thành công, retry backoff, callback `failed` sau 3 lần lỗi và `nack(requeue=False)`.

## Acceptance Criteria
- `uv run pytest services/media-worker/tests` pass 100%.
- `uv run ruff check services/media-worker` pass 100%.

## Execution Log
- **Assigned Agent:** `Media Worker Agent`
- **Started At:** `2026-12-08`
- **Completed At:** `2026-12-08`
- **Verification Output:**
  ```
  $ uv run --directory services/media-worker --no-project python -m pytest tests -q
  ..........................................................               [100%]
  58 passed in 2.05s

  $ uv run --no-project ruff check services/media-worker
  All checks passed!
  ```
- **Notes / Blockers:**
  - Dependency gate passed: `T0-02` và `T1-FT-03` đều `Status: done`; `POST /internal/footage/{id}/index` và `PATCH /internal/footage/{id}/index-status` đã tồn tại trong `footage-service`.
  - `declare_topology(channel)` nay khai báo thêm `footage.index` + `footage.index.dlq` và `footage.reindex` + `footage.reindex.dlq` trên `media.direct` / `media.dlx`, `arguments` chỉ gồm `x-dead-letter-exchange` và `x-dead-letter-routing-key`, khớp chính xác `footage-service/src/footage_service/mq.py` (tránh `PRECONDITION_FAILED`). `prefetch_count=2` giữ nguyên từ `MEDIA_WORKER_PREFETCH` trong `main.py`.
  - `FootageIndexWorker` (trong `worker.py`) xử lý cả hai consumer với `httpx.AsyncClient` dùng chung; retry non-blocking qua `asyncio.sleep` (injectable cho test), lịch backoff lấy từ `INDEX_RETRY_BACKOFFS_S` của contract (`10s / 60s / 300s`, có thể override bằng `MEDIA_WORKER_INDEX_RETRY_BACKOFFS_S`). Ngữ nghĩa: 1 lần gọi đầu + 3 lần retry = 4 lần thử, khớp cách hiểu "retry 3 lần" của contract/TDD.
  - Sau khi hết retry: gọi `PATCH /internal/footage/{id}/index-status` với body đầy đủ `{"footage_id", "index_status": "failed", "error"}` (`IndexStatusDTO` yêu cầu `footage_id`), kèm `?run_id=` cho reindex để `IndexingService.record_failed` tăng `reindex_runs.failed`; nếu PATCH lỗi vẫn `nack(requeue=False)` vào DLQ tương ứng.
  - Lỗi HTTP từ footage-service được nâng thành `HTTPStatusError` với message ngắn gọn (`METHOD path -> status: detail`) để `index_status.error` có ngữ cảnh thay vì chỉ status code.
  - `main.py` đăng ký thêm 2 consumer và hủy tất cả consumer tag khi shutdown; `README.md` cập nhật thêm hành vi MVP 2, biến môi trường và bảng topology.
  - `services/media-worker/tests/test_worker.py` được cập nhật assertion topology cho 6 queue; `test_index_consumers.py` mới phủ success, force/run_id truyền đúng, backoff, retry rồi thành công, callback `failed` sau khi hết retry, lỗi PATCH vẫn nack, payload sai và các mã lỗi HTTP 4xx/5xx.
  - Không sửa `ffmpeg.py`, `Dockerfile`, `packages/contracts/`, root `pyproject.toml`/`uv.lock`.
