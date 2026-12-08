# CLAUDE.md — Multi-Agent Engineering Governance & Contract Rules

Tài liệu này áp dụng cho **tất cả Claude Code agents** làm việc trong repo `AI-gen-content`.

## 1. Quy tắc Contract (BẤT KHẢ XÂM PHẠM)
1. **Single Source of Truth:** Toàn bộ data contracts (`C1–C6` v0.1 & v0.2), DTOs giao tiếp liên service, RabbitMQ payloads, SSE events, `ErrorResponse`, shared render/lint/completeness helpers và Port protocols nằm trong `packages/contracts/`, `docs/contracts/MVP-1-CONTRACT.md` và `docs/contracts/MVP-2-CONTRACT.md`.
2. **Không tự ý sửa `packages/contracts/`:** Chỉ **Team Lead / Architect** được sửa `packages/contracts/` hoặc `docs/contracts/`. Nếu một service agent phát hiện thiếu field hoặc lỗi contract, hãy báo lại cho Team Lead thay vì tự chỉnh sửa.
3. **Import trực tiếp:** Các service Python (`core-api`, `agent-service`, `footage-service`, `media-worker`, `inference-service`) phải import models từ `contracts.models`, `contracts.api`, `contracts.events`, `contracts.errors`, `contracts.enums`, `contracts.ports` (và `contracts.footage_utils` ở v0.2) — tuyệt đối không định nghĩa bản sao DTO nội bộ.
4. **Error Response thống nhất:** Mọi HTTP error `4xx`/`5xx` phải trả JSON theo `contracts.errors.ErrorResponse` (lỗi validation `SceneVisualQueryV2` có `details` theo `MVP-2-CONTRACT.md` §4).
5. **Internal Auth:** Mọi route `/internal/*` (bao gồm webhook/callback nội bộ) phải kiểm tra header `X-Internal-Service-Token` khớp `settings.internal_service_token`.

## 2. Quy tắc Cô lập Service, Workspace & Database
1. **Ownership nghiêm ngặt (chạy nhiều subagent song song không xung đột file):**
   - `Team Lead`: `packages/contracts/**`, `docs/**`, `pyproject.toml`, `uv.lock`, `.env.example`, `.gitignore`, `CLAUDE.md`
   - `Infrastructure Agent`: `docker-compose.yml`, `Makefile`, `infra/**` (bao gồm `infra/postgres/init.sql` tạo 3 schema `core`/`agent`/`footage`, và `infra/minio/` init buckets + upload `mock/placeholder.mp4`), `services/*/Dockerfile`, `apps/web/Dockerfile`
   - `Inference Service Agent`: `services/inference-service/**` *(trừ `services/inference-service/Dockerfile`)*
   - `Core API Agent`: `services/core-api/**` *(trừ `services/core-api/Dockerfile`)*
   - `Agent Service Agent`: `services/agent-service/**` *(trừ `services/agent-service/Dockerfile`)*
   - `Footage Service Agent`: `services/footage-service/**` *(trừ `services/footage-service/Dockerfile`)*
   - `Media Worker Agent`: `services/media-worker/**` *(trừ `services/media-worker/Dockerfile`)*
   - `Frontend Agent`: `apps/web/**` *(trừ `apps/web/Dockerfile`)*
   - `QA / Eval Agent`: `tests/**`, `eval/**`, `reports/**`
   - `Architecture Reviewer`: *Read-only* toàn repo
2. **Cô lập Dependency (`uv`):** Mỗi Python service giữ `pyproject.toml` riêng trong `services/<name>/pyproject.toml` (khai báo dependency local tới `contracts`). Service Agents **không tự sửa** root `pyproject.toml` hay `uv.lock` để tránh xung đột song song; Team Lead sẽ sync workspace khi tích hợp.
3. **Database Schema Isolation & Alembic:**
   - `core-api` chỉ chạm schema `core` (`version_table_schema="core"`)
   - `agent-service` chỉ chạm schema `agent` (`version_table_schema="agent"`)
   - `footage-service` chỉ chạm schema `footage` (`version_table_schema="footage"`)
   - `media-worker` và `inference-service` **không** kết nối Postgres trực tiếp
   - **Cấm** JOIN hoặc foreign key xuyên schema.
4. **Ranh giới giao tiếp dịch vụ (MVP 2):**
   - `apps/web` chỉ gọi `core-api`.
   - `agent-service` chỉ gọi `core-api` (kể cả `footage_vocabulary` và `probe_footage`).
   - `footage-service` gọi `inference-service` (`/embed`, `/rerank`) và LLM API (`high`).
   - `media-worker` gọi `footage-service` qua REST `/internal/*` và nhận job từ RabbitMQ.

## 3. Tiêu chuẩn bàn giao của mỗi Service Agent
Mỗi service hoàn thành bắt buộc phải có:
1. Code chạy được với `ruff` / `tsc --noEmit` sạch lỗi.
2. Unit tests + service-level integration tests bằng `pytest` (hoặc Vitest nếu dùng cho Web).
3. `README.md` ngắn trong thư mục service ghi rõ endpoints, biến môi trường sử dụng, và cách chạy test local.
4. Không lưu secrets thật vào git (chỉ dùng `.env.example` / biến môi trường).
5. Cập nhật trạng thái task tương ứng (`Status: pending | in_progress | done | cancel | failed`) trong file task riêng tại `docs/plans/tasks/<TASK_ID>-*.md` khi bắt đầu, hoàn thành hoặc gặp lỗi; trước khi chuyển sang `in_progress` phải đọc các file task trong `Depends On` và xác nhận tất cả đều đã `done`.
