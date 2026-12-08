# T3-FE-03 — Frontend: Topics Page Tab *Tìm footage* (`/topics`)

- **ID:** `T3-FE-03`
- **Wave:** `Wave 3`
- **Owner:** `Frontend Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T2-FE-01`
- **Blocks:** `T3-QA-02`

## Dependency Gate
Kiểm tra `T2-FE-01` đã `Status: done`.

## Context
Topic tùy biến cách Agent hỏi kho và cách boost kết quả qua `SearchProfileV1` nằm trong `TopicConfig.footage_hints` (`TDD §4.6, §11.4`). Giao diện `/topics` cần tab *Tìm footage* để người dùng cấu hình và xem trước skill sẽ sinh cho Agent.

## Scope & Ownership
- **Cập nhật:** `apps/web/src/pages/TopicsPage.tsx`

## Implementation Checklist
1. Thêm tab *Tìm footage* vào form tạo/sửa Topic.
2. Cho phép chỉnh các trường của `SearchProfileV1`:
   - `preferred_terms` (chip/tag list, max 40)
   - `avoid_default` (chip/tag list, max 10)
   - `boost_topic_tags` (chip/tag list, max 10)
   - `default_shot_types` (multi-select `ShotType`)
   - `facet_keys` (chip/tag list, max 6)
   - `orientation_mode` (`prefer` | `strict`)
3. Bảo toàn `legacy_hints` nếu Topic cũ v0.1 đã có `footage_hints` dạng dict tự do.
4. Thêm khung *Xem trước Skill hướng dẫn Agent* (render template markdown mô phỏng `footage-query-guide/SKILL.md` theo giá trị form hiện tại).

## Acceptance Criteria
- `npm --prefix apps/web run typecheck` & `npm --prefix apps/web run build` sạch lỗi.

## Execution Log
- **Assigned Agent:** `Frontend Agent`
- **Started At:** `2026-12-08 19:05 +07:00`
- **Completed At:** `2026-12-08 19:06 +07:00`
- **Verification Output:**
  - `npm --prefix apps/web run typecheck` → pass (no output from `tsc --noEmit`).
  - `npm --prefix apps/web run build` → pass (`1682 modules transformed`, built in 8.51s; only the pre-existing >500 kB chunk warning).
  - `npm --prefix apps/web test -- --run` → `4 passed (4)` test files, `27 passed (27)` tests. New `src/pages/TopicsPage.test.tsx` contributes 8 tests covering `parseFootageHints`/`buildSearchProfile` legacy preservation, `renderFootageQueryGuideMd` output, and `SearchProfileEditor` rendering + live preview updates.
- **Notes / Blockers:**
  - Added `apps/web/src/lib/searchProfile.ts` (parse/build/preview helpers) and `apps/web/src/components/topics/SearchProfileEditor.tsx` (tab editor) as supporting files for this task.
  - Fixed a missing `</div>` in `TopicsPage.tsx` so the *Nội dung* tab wrapper (`activeTab === "content"`) closes before `</CardContent>`.
  - `TopicConfig.footage_hints` is sent as `buildSearchProfile(...)`; v0.1 free-form dicts are preserved under `legacy_hints` and surfaced in an amber panel.
  - No blockers.
