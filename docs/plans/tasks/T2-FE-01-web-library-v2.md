# T2-FE-01 — Frontend: Regenerate Types & Library Page v2 (`/footage`)

- **ID:** `T2-FE-01`
- **Wave:** `Wave 2`
- **Owner:** `Frontend Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T1-API-02`
- **Blocks:** `T3-FE-01`, `T3-FE-02`, `T3-FE-03`, `T4-DATA-01`

## Dependency Gate
Kiểm tra `T1-API-02` đã `Status: done`.

## Context
Trang Library `/footage` là công cụ để người dùng nhập tay 80–150 clip nhanh (< 60s/clip) và rà soát bản dịch `canonical` tiếng Anh (`TDD §5, §11.1`). Theo quyết định Q9 & Q15: **không** làm nút VLM gợi ý mô tả và **không** làm dải ảnh keyframe; giữ video player proxy + `thumb.jpg` của MVP 1.

Tham chiếu: `apps/web/src/pages/FootageLibraryPage.tsx`, `apps/web/src/api/client.ts`, `docs/tdd/MVP-2-footage-engine.md` §5, §11.1.

## Scope & Ownership
- **Cập nhật:**
  - `apps/web/src/api/schema.d.ts`, `apps/web/src/api/types.ts`, `apps/web/src/api/client.ts`
  - `apps/web/src/pages/FootageLibraryPage.tsx`
- **Tạo mới (khuyến nghị tách gọn):**
  - `apps/web/src/components/footage/DescriptorEditorForm.tsx`
  - `apps/web/src/components/footage/LintAndCompletenessPanel.tsx`
  - `apps/web/src/components/footage/TestQueryPanel.tsx`
  - `apps/web/src/components/footage/FootageLibraryPage.test.tsx`

## Implementation Checklist
1. Cập nhật OpenAPI types (`make gen-types` hoặc cập nhật đồng bộ theo `MVP-2-CONTRACT.md`) và các method API client (`getDescriptor`, `putDescriptor`, `canonicalize`, `triggerReindex`, `getReindexRun`, filter mới).
2. Danh sách clip:
   - Hiển thị thumbnail, title, duration, orientation, thanh `Completeness` (0–100), badges chữ (`index_status`, `needs_review`, `metadata_suspect` — không chỉ dựa vào màu).
   - Filter bar + tab lọc nhanh *Cần rà soát* (`needs_review`, `metadata_suspect`, `completeness < 70`).
   - Nút *Thử lại* cho clip `index_status='failed'`.
   - Nút *Reindex clip cũ* kèm thanh tiến độ poll `GET /api/footage/reindex/{run_id}`.
   - Polling 2s với `TanStack Query` khi danh sách có clip `processing` hoặc `pending`.
3. Form 2 cột:
   - **Cột trái:** video player proxy, các trường gốc (`lang`, `title`, `visual`, `summary`, `keywords`, `shot_type`, `mood`, `topic_tags`, `on_screen_text`, dynamic `facets` theo topic).
   - **Cột phải:** panel `canonical` tiếng Anh (hiện rõ khi `lang='vi'`, nút gọi `/canonicalize` xem trước, cho sửa trực tiếp, nút/tick *Đã duyệt* set `canonical_reviewed=true`), panel lint chạy live phía client khớp rule §4.10 + thanh Completeness, và panel hướng dẫn nhập metadata §5 thu gọn được.
4. Tính năng nhập nhanh:
   - Hàng đợi multi-file upload, lưu xong tự chuyển sang clip kế tiếp.
   - Nút *Sao chép từ clip trước*; chọn nhiều clip áp hàng loạt `topic_tags`, `setting`, `facets`.
   - Tự lưu nháp cục bộ vào `localStorage` mỗi 5 giây (bọc `try/catch`).
   - Phím tắt `Ctrl+Enter` để lưu và chuyển clip kế tiếp.
5. Panel *Test query*: nhập query/free text, chọn profile, xem `stages_run`, `latency_ms` và breakdown điểm (`dense_rank`, `sparse_rank`, `rrf`, `boost`, `final`).

## Acceptance Criteria
- `npm --prefix apps/web run typecheck` và `npm --prefix apps/web run build` sạch lỗi.
- `npm --prefix apps/web test -- --run` pass component tests (lint panel, completeness bar, canonical review).

## Execution Log
- **Assigned Agent:** `Frontend Agent`
- **Started At:** `2026-12-08 18:30 +07:00`
- **Completed At:** `2026-12-08 18:36 +07:00`
- **Verification Output:**
  - `npm --prefix apps/web run typecheck` → clean (`tsc --noEmit`, exit 0).
  - `npm --prefix apps/web run build` → `✓ built in 7.54s` (only the pre-existing >500 kB chunk-size advisory).
  - `npm --prefix apps/web test -- --run` → `Test Files 3 passed (3)`, `Tests 19 passed (19)` (11 new Library v2 component tests + existing 8).
- **Notes / Blockers:**
  - Regenerated `apps/web/src/api/schema.d.ts` with `openapi-typescript` from a temp dump of `core_api.main.app.openapi()` (server need not run). The generated schema covers all `T1-API-02` routes; v0.2 `SearchRequest`/`SearchResult` (contracts.api) are hand-mirrored in `types.ts` because `/api/footage/search` still returns the legacy `SceneSearchResult` until `T2-API-03`.
  - `types.ts` extended with v0.2 enums/models (`FootageDescriptorV2`, `SceneVisualQueryV2`, `SearchRequest/Result`, `Candidate`, `ReindexRunDTO`, `Canonicalize*`, …) matching `MVP-2-CONTRACT.md` §1–§2.1. `client.ts` gained `getDescriptor`, `putDescriptor`, `canonicalize`, `triggerReindex`, `getReindexRun`, `searchFootageEngine`, and v2 list filters.
  - New components under `apps/web/src/components/footage/`: `DescriptorEditorForm`, `LintAndCompletenessPanel` (live lint §4.10 + completeness bar §4.11 + collapsible §5 guide), `TestQueryPanel`, `FootageClipCard`, `TagInput`, `testFixtures.ts`, `FootageLibraryPage.test.tsx`. Client-side lint/completeness port lives in `apps/web/src/lib/footageLint.ts`.
  - Honoured finalized decisions: no VLM suggest button, no keyframe filmstrip (proxy player + `thumb.jpg` only).
  - Retry button only on `index_status='failed'` (calls `POST /api/footage/reindex` scope `ids`); ingest-failed clips show a text hint instead because no retry-ingest route exists.
  - Test query panel renders `stages_run`, `latency_ms`, `coverage`, `stages_skipped` and per-candidate `breakdown`; if the backend is still on v0.1 `SceneSearchResult`, the panel renders an empty state rather than crashing.
  - Added dev deps `@testing-library/react`, `@testing-library/user-event`, `@testing-library/jest-dom`, `jsdom`; `vitest.config.ts` switched to `jsdom`.
  - Two out-of-scope compile fixes were required by the widened `SceneItem.footage_query` union (`FootageQueryV0 | SceneVisualQueryV2`): `FootageVerifyPage.tsx` (`queryEdits`/mutation typed as the union, edits disabled for v0.2) and `ScriptBrainstormPage.tsx` (`ext` guarded with `"in"`). No behaviour change to those pages and no backend files touched.
