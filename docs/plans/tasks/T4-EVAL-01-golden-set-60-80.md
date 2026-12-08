# T4-EVAL-01 — QA / Eval: Xây dựng Golden Set `golden_v1` (60–80 mẫu, dev/test)

- **ID:** `T4-EVAL-01`
- **Wave:** `Wave 4`
- **Owner:** `QA / Eval Agent` + `User` (duyệt nhãn)
- **Status:** `cancel` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T1-EVAL-01`, `T4-DATA-01`
- **Blocks:** `T4-EVAL-02`

## Dependency Gate
Kiểm tra `T1-EVAL-01` và `T4-DATA-01` đều đã `Status: done`.

## Context
Chất lượng search không được đo bằng cảm tính. Cần bộ `golden_v1` trên kho clip thật để chạy ablation, tune trên dev và kiểm gate trên tập test đóng băng (`TDD §12.1, §12.2`).

## Scope & Ownership
- **Tạo mới:**
  - `tests/eval/footage_golden.jsonl`
  - `tests/eval/golden_v1.snapshot.json`

## Implementation Checklist
1. Thu thập 60–80 query theo đúng cơ cấu TDD §12.1:
   - ~50% query thật từ kịch bản Agent viết, ~25% cảnh trừu tượng/khó, 15–20 mẫu câu gõ tay tiếng Việt `free_text`.
   - ≥ 15–20% mẫu `missing`; ≥ 25% cảnh trừu tượng; ≥ 2 topic; kèm `hard_negatives`.
2. Gán nhãn `0 / 1 / 2` dựa trên video proxy (không nhìn ranking của hệ thống trước khi gán); gán lại 20% mẫu kiểm tra self-consistency ≥ 90%.
3. Chia 70% `dev` / 30% `test` phân tầng theo topic & kind, **đóng băng split `test`**.
4. Xuất `golden_v1.snapshot.json` ghi danh sách `footage_id` & `descriptor_hash` tại thời điểm gán nhãn.

## Acceptance Criteria
- File JSONL hợp lệ, đủ 60–80 mẫu theo đúng tỉ lệ quy định.
- Self-consistency ≥ 90%.

## Execution Log
- **Assigned Agent:**
- **Started At:**
- **Completed At:**
- **Verification Output:**
- **Notes / Blockers:**
