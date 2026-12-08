# T3-FE-02 — Frontend: Script Editor Coverage Badge (`/projects/:id/script`)

- **ID:** `T3-FE-02`
- **Wave:** `Wave 3`
- **Owner:** `Frontend Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T2-FE-01`, `T2-API-03`
- **Blocks:** `T3-QA-02`

## Dependency Gate
Kiểm tra `T2-FE-01` và `T2-API-03` đều đã `Status: done`.

## Context
Ngay tại màn Script Editor `/projects/:id/script`, người dùng cần thấy scene nào đang `Good`/`Weak`/`Missing` sau khi Agent gọi `probe_footage` hoặc khi user tự bấm *Kiểm tra độ phủ kho* (`TDD §11.3`).

## Scope & Ownership
- **Cập nhật:**
  - `apps/web/src/pages/ScriptBrainstormPage.tsx`
  - `apps/web/src/hooks/useAgentChat.ts`
  - `apps/web/src/api/client.ts` *(nếu chưa thêm helper `prefetchProbe` ở `T3-FE-01` — phối hợp sạch trong cùng Frontend Agent)*

## Implementation Checklist
1. Trên mỗi card scene: hiện badge `Good` / `Weak` / `Missing` (có chữ + màu) từ query `['coverage', projectId]`, tooltip hiện tiêu đề top-1 và `why_weak`.
2. Thêm nút *Kiểm tra độ phủ kho*: gọi `POST /api/projects/{id}/footage/prefetch` với `{"profile": "probe"}` và cập nhật dữ liệu `['coverage', projectId]`.
3. Trong `useAgentChat.ts`: khi nhận SSE event `agent.tool_result` có `tool_name === "probe_footage"` và `ok === true`, tự động `queryClient.invalidateQueries({ queryKey: ['coverage', projectId] })` hoặc kích hoạt refresh badge coverage.
4. Đảm bảo form sửa tay `footage_query` trong Script Editor hỗ trợ đọc/sửa được `SceneVisualQueryV2` (`visual`, `keywords`, `shot_type`, `mood`, `alt_visuals`, `must_have`, `avoid`) tương thích cả script v0.1 cũ.

## Acceptance Criteria
- `npm --prefix apps/web run typecheck` & `npm --prefix apps/web run build` sạch lỗi.
- `npm --prefix apps/web test -- --run` pass.

## Execution Log
- **Assigned Agent:** Frontend Agent
- **Started At:** 2026-12-08 19:10 +07:00
- **Completed At:** 2026-12-08 22:08 +07:00
- **Verification Output:**
  - `npm --prefix apps/web run typecheck` → exit 0 (no output)
  - `npm --prefix apps/web run build` → exit 0, `✓ built in 5.44s` (only pre-existing chunk-size warning)
  - `npm --prefix apps/web test -- --run` → `Test Files 7 passed (7)`, `Tests 54 passed (54)`
    - New: `src/components/script/ScriptCoverageBadge.test.tsx` (12) + `src/hooks/useAgentChat.test.tsx` (3)
- **Notes / Blockers:**
  - Reused existing `api.getCandidates` / `api.prefetchProjectFootage(projectId, "probe")` helpers (no `client.ts` edit needed).
  - `POST /footage/prefetch` `probe` results are NOT persisted server-side by the footage service, so the page caches a normalised `CoverageSnapshot` under `['coverage', projectId]`; `getCandidates` results are merged over it (probe-only scenes survive refetch).
  - Probe `SearchResult` carries no `scene_id`; ids are backfilled by request order (`assignSceneIds`).
  - `useAgentChat` invalidates `['coverage', projectId]` on `agent.tool_result` where `tool_name === "probe_footage" && ok`.
  - Manual query editor supports v0.1 and v0.2: core-field edits preserve stored version; v0.2-only fields (`alt_visuals`, `shot_type`, `mood`, `must_have`, `avoid`, plus `subjects`/`actions`/`setting`) render after an explicit *Nâng lên v0.2* upgrade. Validation is version-aware (visual ≥5/≥10, keywords ≤10/≤8).
  - `npm run typecheck` (`tsc --noEmit`) is vacuous with the solution-style root tsconfig; `npm run build` (`tsc -b`) is the real gate.
