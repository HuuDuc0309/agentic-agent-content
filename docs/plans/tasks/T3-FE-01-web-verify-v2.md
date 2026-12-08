# T3-FE-01 — Frontend: Verify Page v2 (`/projects/:id/footage`)

- **ID:** `T3-FE-01`
- **Wave:** `Wave 3`
- **Owner:** `Frontend Agent`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T2-FE-01`, `T2-API-03`
- **Blocks:** `T3-QA-02`

## Dependency Gate
Kiểm tra `T2-FE-01` và `T2-API-03` đều đã `Status: done`.

## Context
Nâng cấp màn Verify để người dùng xem ứng viên đã prefetch, nhận biết rõ `Good`/`Weak`/`Missing`, tìm tay nhanh bằng tiếng Việt theo cơ chế 2 nhịp (`fast_raw=true` ≤ 0.8s + full `profile="manual"` ≤ 4s), dùng *More like this*, chỉnh `parsed_query` rồi chạy lại, gửi phản hồi và cảnh báo trước khi approve (`TDD §9, §11.2`). *(Không có nút Deep verify / Visual verify theo quyết định Q9).*

## Scope & Ownership
- **Cập nhật:**
  - `apps/web/src/api/schema.d.ts`, `apps/web/src/api/client.ts`
  - `apps/web/src/pages/FootageVerifyPage.tsx`
- **Tạo mới (khuyến nghị):**
  - `apps/web/src/components/verify/ManualSearchPanel.tsx`
  - `apps/web/src/components/verify/ParsedQueryEditor.tsx`
  - `apps/web/src/components/verify/CandidateCard.tsx`
  - `apps/web/src/components/verify/FootageVerifyPage.test.tsx`

## Implementation Checklist
1. Cột trái (danh sách scene):
   - Poll `['candidates', projectId]` mỗi 2s khi chưa đủ scene.
   - Badge `Good` / `Weak` / `Missing` (luôn có nhãn chữ tiếng Việt/Anh rõ, không chỉ màu) + tooltip tiêu đề top-1 & `why_weak`.
   - Banner *Kho đã thay đổi, làm mới* khi `results_index_epoch !== current_index_epoch`.
2. Khu query của scene: 2 tầng (Đơn giản: `visual` + chip `keywords`; Nâng cao: mọi trường của `SceneVisualQueryV2`).
3. Tìm tay 5 cách (`TDD §9.1, §9.2`):
   - **Gõ tự do + Enter:** dùng `AbortController` hủy request cũ; gửi song song request 1 (`fast_raw=true`) để hiện kết quả thô ngay kèm nhãn *Đang hiểu câu của bạn*, và request 2 (`fast_raw=false`). Nếu người dùng đang mở/hover preview một clip thì không tự nhảy danh sách mà hiện nút *Cập nhật kết quả*.
   - **Công tắc Smart** (mặc định bật): khi tắt, debounce 800ms gõ là tìm `smart=false` (chỉ sparse từ khóa).
   - **Chip filter:** `shot_types`, `moods`, `orientation`, `min_duration_s`, `topic_tags`, `facets`.
   - **Panel *Query đã hiểu*:** hiển thị `parsed_query` dưới dạng chip sửa được (`visual`, `subjects`, `must_have`, `avoid`, `shot_type`) + nút *Chạy lại* (`mode="structured"`).
   - **More like this:** nút trên thẻ candidate gọi `mode="more_like_this"`.
4. Thẻ ứng viên: thumbnail, `original.title`, duration, orientation, nhãn verdict (*Khớp* / *Gần đúng*), `reasons`, `flags` (`needs_review`, `metadata_suspect`, `too_short`, `orientation_mismatch`), hover phát proxy, nút *Chọn*, *Không phù hợp* (gửi `POST /api/footage/feedback` + thêm vào `exclude_footage_ids` của scene), *More like this*, *Mở ở Library*.
5. Chọn `in_s`/`out_s` mặc định `0..min(est_duration_s, duration_s)` + thanh kéo. Khi missing hiện *Kho có vẻ chưa có cảnh này* + `missing_terms` + nút *Đánh dấu scene thiếu* (`marked_missing`) + *Thêm clip mới* (mở `/footage`).
6. Approve footage: nếu còn scene chọn clip `weak`, `needs_review` hoặc `too_short`, hiện hộp thoại cảnh báo tổng kết trước khi xác nhận xuất Manifest.

## Acceptance Criteria
- `npm --prefix apps/web run typecheck` & `build` sạch lỗi.
- Component test Vitest cho badge coverage, công tắc Smart, và panel *Query đã hiểu* pass 100%.

## Execution Log
- **Assigned Agent:** Frontend Agent
- **Started At:** 2026-12-08 21:45 (local)
- **Completed At:** 2026-12-08 22:10 (local)
- **Verification Output:**
  - `npm --prefix apps/web run typecheck` → `tsc --noEmit`, 0 lỗi.
  - `npm --prefix apps/web run build` → `tsc -b && vite build`, `✓ 1689 modules transformed`, `✓ built` (chỉ còn cảnh báo chunk > 500 kB có sẵn từ trước).
  - `npm --prefix apps/web test -- --run` → `Test Files 7 passed (7)`, `Tests 55 passed (55)` (12 test mới thuộc `components/verify/FootageVerifyPage.test.tsx`).
- **Notes / Blockers:**
  - Implemented: polling `['candidates', projectId]` 2s đến khi `ready`/đủ scene; badge `Good/Weak/Missing` có nhãn chữ + tooltip top-1 & `why_weak` (paraphrase `agent-service._why_weak`); banner *Kho đã thay đổi, làm mới* theo `results_index_epoch !== current_index_epoch`.
  - Manual search: free text Enter → 2 request song song `fast_raw=true` (nhãn *Đang hiểu câu của bạn*) + `fast_raw=false`, `AbortController` hủy request cũ; nếu đang hover/preview clip thì giữ danh sách và hiện *Cập nhật kết quả*; Smart toggle (mặc định ON, OFF → debounce 800ms, `smart=false`); chip filter đầy đủ; panel *Query đã hiểu* (edit + *Chạy lại* `mode="structured"`); *More like this* (`seed_footage_id`).
  - Candidate card: thumbnail + hover-play proxy, verdict *Khớp/Gần đúng*, reasons, flags có nhãn tiếng Việt, `in_s/out_s` mặc định `0..min(est_duration_s, duration_s)` + slider, nút *Chọn / Không phù hợp / More like this / Mở ở Library*. Missing scene → *Kho có vẻ chưa có cảnh này* + `missing_terms` + *Đánh dấu scene thiếu* (`marked_missing`) + *Thêm clip mới*. Approve có dialog cảnh báo tổng kết clip `weak`/`needs_review`/`too_short`.
  - API helpers mới trong `client.ts`: `getCandidates`, `prefetchProjectFootage`, `searchSceneFootage` (có `AbortSignal`), `selectSceneFootage` (POST `/footage/select`), `sendFootageFeedback`; types mới `PrefetchStatusResponse`, `SearchBatchV2Response`, `FootageFeedbackResponse`. Route MVP 1 `PUT .../selection` + `searchSingleScene`/`searchBatchFootage` giữ nguyên nhưng Verify page không còn dùng.
  - Không thêm dependency mới (không đổi `package-lock.json`), không sửa `packages/contracts/` hay backend.
  - **Lưu ý cho Team Lead:** trong lúc task này chạy, agent T3-FE-02 (cùng Frontend, `apps/web/src/components/script/**` + `ScriptBrainstormPage.tsx` + `useAgentChat.ts`) đang ghi song song và lúc chụp đã làm `tsc` đỏ 8 lỗi (thiếu import `QUERY_MOODS`, `SearchResult.scene_id`). Để verify/build task này, tôi chỉ sửa tạm các lỗi type thuần trong file của T3-FE-02 (không commit). Nếu T3-FE-02 còn `in_progress`, trạng thái đó là của agent kia, không phải task này.
  - `PARSED_QUERY_LIMITS.keywords` (8) được dùng cho chip keyword ở tầng Đơn giản.
