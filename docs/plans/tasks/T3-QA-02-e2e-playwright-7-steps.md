# T3-QA-02 — QA: E2E Playwright 7 Bước (MVP 2)

- **ID:** `T3-QA-02`
- **Wave:** `Wave 3`
- **Owner:** `QA / Eval Agent`
- **Status:** `cancel` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T2-AGT-02`, `T3-FE-01`, `T3-FE-02`, `T3-FE-03`, `T3-QA-01`
- **Blocks:** `T4-DOC-01`

## Dependency Gate
Kiểm tra `T2-AGT-02`, `T3-FE-01`, `T3-FE-02`, `T3-FE-03`, `T3-QA-01` đều đã `Status: done`.

## Context
Kiểm thử toàn trình từ lúc upload clip tiếng Việt → duyệt `canonical` → brainstorm với Agent dùng `probe_footage` → approve kịch bản → tìm tay & chọn clip ở Verify → sửa descriptor → approve footage xuất Manifest (`TDD §13` phần E2E, bỏ bước VLM/Visual verify theo quyết định Q9).

## Scope & Ownership
- **Tạo mới:** `tests/e2e/mvp2_footage_flow.spec.ts`

## Implementation Checklist
Viết Playwright test chạy đủ 7 bước:
1. Upload 5 clip với mô tả tiếng Việt trên `/footage`, chờ `ready`, sửa/duyệt `canonical`, kiểm tra badge chuyển `indexed`.
2. Tạo Topic (có `SearchProfileV1` ở tab *Tìm footage*) + Project mới; chat để Agent viết 4 scene kèm `footage_query` v0.2 và gọi `probe_footage`; xác nhận Script Editor hiện badge coverage.
3. Approve kịch bản; xác nhận prefetch chạy và `/projects/:id/footage` hiện ứng viên + coverage.
4. Tìm tay tiếng Việt ở Verify (thấy kết quả thô rồi cập nhật), bấm *More like this*, chọn clip xếp hạng 2; kiểm DB/API `search_feedback` ghi nhận `non_top1_pick`.
5. Bấm *Không phù hợp* trên 1 ứng viên; xác nhận clip đó biến mất khỏi scene đó.
6. Quay lại `/footage` sửa descriptor của 1 clip; chờ chuyển `stale` → `indexed` trong ≤ 10s; tìm lại thấy thay đổi.
7. Approve footage; xác nhận `ProductionManifest` hợp lệ và `in_s`, `out_s` khớp lựa chọn.

## Acceptance Criteria
- `npx playwright test mvp2_footage_flow.spec.ts` pass **3 lần liên tiếp**.

## Execution Log
- **Assigned Agent:**
- **Started At:**
- **Completed At:**
- **Verification Output:**
- **Notes / Blockers:**
