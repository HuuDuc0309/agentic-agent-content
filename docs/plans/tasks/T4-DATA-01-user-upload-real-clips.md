# T4-DATA-01 — User: Nạp 80–150 Clip Thật & Duyệt Canonical (≥ 90%)

- **ID:** `T4-DATA-01`
- **Wave:** `Wave 4`
- **Owner:** `User` *(hỗ trợ kỹ thuật bởi `T1-FT-06` nếu đã có clip từ MVP 1)*
- **Status:** `cancel` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T2-FE-01`, `T1-FT-06`
- **Blocks:** `T4-EVAL-01`

## Dependency Gate
Kiểm tra `T2-FE-01` (Library UI v2) và `T1-FT-06` (nếu migrate dữ liệu MVP 1) đã `Status: done`.

## Context
Theo quyết định Q6, bạn tự chuẩn bị và nạp bộ clip thật (80–150 clip, 3–60s/clip, ≥ 2 topic) sau khi Library UI v2 hoàn tất, áp dụng hướng dẫn nhập metadata TDD §5 (mô tả cái camera thấy, 8–40 từ, không từ cảm tính) và duyệt bản dịch `canonical` tiếng Anh.

## Scope & Ownership
- Thực hiện qua UI `/footage` trên môi trường Docker Compose đang chạy.

## Implementation Checklist
1. Nếu có sẵn clip từ MVP 1: chạy script `migrate_v1_to_v2` một lần.
2. Upload thêm clip thật qua hàng đợi nhập nhanh của `/footage` tới mốc 80–150 clip.
3. Dùng bộ lọc *Cần rà soát* để sửa mô tả dưới 70 điểm Completeness và bấm *Đã duyệt* (`canonical_reviewed=true`) đạt ≥ 90% số clip.
4. Xử lý hết các clip `index_status='failed'` (nếu có) bằng nút *Thử lại*.

## Acceptance Criteria
- Tổng clip `status='ready'` và `index_status='indexed'` trong khoảng 80–150.
- Tỉ lệ `canonical_reviewed = true` ≥ 90%.
- `count(index_status='failed') == 0`.

## Execution Log
- **Assigned Agent:**
- **Started At:**
- **Completed At:**
- **Verification Output:**
- **Notes / Blockers:**
