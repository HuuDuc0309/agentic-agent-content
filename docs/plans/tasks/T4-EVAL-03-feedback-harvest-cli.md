# T4-EVAL-03 — QA / Eval: Feedback Harvest CLI (`make eval-harvest`)

- **ID:** `T4-EVAL-03`
- **Wave:** `Wave 4`
- **Owner:** `QA / Eval Agent`
- **Status:** `cancel` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T4-EVAL-02`
- **Blocks:** `T4-DOC-01`

## Dependency Gate
Kiểm tra `T4-EVAL-02` đã `Status: done`.

## Context
Biến phản hồi sử dụng thật (`non_top1_pick`, `manual_pick`, `marked_irrelevant`, `marked_missing`) trong `footage.search_feedback` thành đề xuất mẫu cho `golden_v1.x` (`TDD §12.7`), tạo vòng phản hồi chuẩn bị cho `footage_lesson` ở MVP 3.

## Scope & Ownership
- **Tạo mới:**
  - `tests/eval/harvest.py`
  - `tests/eval/test_harvest.py`

## Implementation Checklist
1. Query `footage.search_feedback` JOIN `footage.search_events` lọc 4 loại feedback (`non_top1_pick`, `manual_pick`, `marked_irrelevant`, `marked_missing`), loại các `request_id` đã harvest trước đó.
2. Map thành candidate JSONL theo định dạng `footage_golden.jsonl` (gắn `split="dev"`, đánh dấu `needs_label_review=true`; tuyệt đối không ghi vào `test`).
3. Cho phép chạy qua `make eval-harvest`.

## Acceptance Criteria
- `make eval-harvest` chạy sạch, xuất file JSONL hợp lệ; unit test `test_harvest.py` pass 100%.

## Execution Log
- **Assigned Agent:**
- **Started At:**
- **Completed At:**
- **Verification Output:**
- **Notes / Blockers:**
