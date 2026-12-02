# AI Content & Video Production System — Web Frontend (`apps/web`)

React 19 + TypeScript (strict) + Vite + Tailwind CSS + TanStack Query v5 + React Router frontend for MVP 1.

## Routes & Screens

1. `/topics` — Quản lý Topic (`writing_skill` Markdown, `structure_hint`, `scene_rules`, dynamic `extra_fields` builder enforcing `^[a-z][a-z0-9_]*$`).
2. `/projects` — Danh sách Projects kèm status badges và điều hướng nhanh theo trạng thái.
3. `/projects/new` — Khởi tạo Project với form động render từ `TopicConfig.extra_fields` và `ProjectParams`.
4. `/projects/:id/script` — Split-pane Script Brainstorm: Chat SSE (`useAgentChat`) bên trái hiển thị tool activity real-time + Editable Script Editor bên phải (Save nháp & Approve).
5. `/projects/:id/footage` — Verify Footage: chỉnh sửa `FootageQueryV0`, tìm kiếm đơn/batch, xem video proxy từ MinIO, trim `in_s`/`out_s`, gắn clip hoặc `Mock AI Gen`, và Approve Footage.
6. `/projects/:id/output` — Sequential Proxy Video Player (phát nối tiếp `manifest.data.scenes` kèm overlay `on_screen_text` & `narration`) + `ProductionManifest` JSON viewer (Copy / Download).
7. `/footage` — Footage Library: upload clip multipart (`POST /api/footage`), auto-poll trạng thái `processing -> ready | failed`, xem proxy, sửa metadata (`PATCH /api/footage/:id`) và test Search v0.

## Environment Variables

- `VITE_API_BASE_URL` (mặc định: `http://localhost:8000`, trỏ tới `core-api` BFF).

## Scripts

```bash
npm install
npm run dev         # Chạy dev server ở http://localhost:5173
npm run typecheck   # tsc --noEmit
npm run test        # Chạy Vitest unit tests
npm run build       # tsc -b && vite build
npm run gen-types   # Đồng bộ src/api/schema.d.ts từ http://localhost:8000/openapi.json
```
