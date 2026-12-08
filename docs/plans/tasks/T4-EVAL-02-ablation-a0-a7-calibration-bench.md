# T4-EVAL-02 — QA / Eval: Calibration, Ablation `A0→A7`, Tuning & Benchmark

- **ID:** `T4-EVAL-02`
- **Wave:** `Wave 4`
- **Owner:** `QA / Eval Agent` + `Footage Service Agent`
- **Status:** `cancel` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T3-FT-03`, `T3-QA-01`, `T4-EVAL-01`
- **Blocks:** `T4-EVAL-03`, `T4-DOC-01`

## Dependency Gate
Kiểm tra `T3-FT-03`, `T3-QA-01` và `T4-EVAL-01` đều đã `Status: done`.

## Context
Chạy thực nghiệm toàn diện trên kho 80–150 clip thật để chứng minh từng tầng pipeline đều xứng đáng bật mặc định theo quy tắc TDD §12.4, hiệu chuẩn ngưỡng `T_low`/`T_high`, và đo p95 hiệu năng đạt gate mục 1.

## Scope & Ownership
- **Xuất kết quả vào:** `reports/footage/*`
- **Cập nhật (nếu tune thay đổi default):** `.env.example`, `eval/configs/*.yaml`

## Implementation Checklist
1. Chạy A/B ngang trên `dev`: `natural` vs `labeled` template; `canonical` EN vs giữ VI; `LLM_STRONG_MODEL` vs fast cho Rerank B.
2. Chạy Ablation `A0` → `A7` trên `dev`: chỉ bật mặc định `ENABLE_MULTI_QUERY`, `ENABLE_RERANK_B` nếu tăng ≥ 2 điểm % Hit@3 hoặc MRR@5 trên dev, không giảm > 1 điểm trên test, Missing Precision ≥ gate, p95 trong ngân sách, chi phí dưới trần.
3. Grid tuning nhỏ trên `dev`: `w_sparse_en ∈ {0.3, 0.5, 0.8}`, boost scale `{0.5, 1.0, 1.5}`.
4. Chạy `make calibrate-footage` tính `T_low`, `T_high` trên `dev` và lưu `footage.calibration (is_active=True)`.
5. Chạy đánh giá cuối trên **split `test` đã đóng băng** → xác nhận toàn bộ gate đạt (`Hit@3 >= 0.80`, `Hit@1 >= 0.55`, `Missing Recall >= 0.85`, `Missing Precision >= 0.80`, `Hit@3 free_text >= 0.70`).
6. Chạy `make bench-footage`: xác nhận `p95 probe` (8 scene) ≤ 1.5s và `p95 tìm tay` thô ≤ 0.8s / rerank ≤ 4s.

## Acceptance Criteria
- Báo cáo đầy đủ lưu trong `reports/footage/`.
- Mọi chỉ số gate TDD §1 đạt trên cả `dev` lẫn `test`.

## Execution Log
- **Assigned Agent:**
- **Started At:**
- **Completed At:**
- **Verification Output:**
- **Notes / Blockers:**
