# T4-DOC-01 — Team Lead: Diễn tập Runbook Reindex & Cập nhật `ROADMAP.md` / TDD §16

- **ID:** `T4-DOC-01`
- **Wave:** `Wave 4`
- **Owner:** `Team Lead`
- **Status:** `cancel` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T3-QA-02`, `T4-EVAL-02`, `T4-EVAL-03`
- **Blocks:** `None` *(Đóng Exit Gate MVP 2)*

## Dependency Gate
Kiểm tra `T3-QA-02`, `T4-EVAL-02`, `T4-EVAL-03` đều đã `Status: done`.

## Context
Hoàn tất thủ tục Exit Gate MVP 2 trước khi sang MVP 3 (`TDD §15.2`): diễn tập đổi template & reindex theo runbook, cập nhật số gate & Port trong `docs/ROADMAP.md`, và chốt nhật ký quyết định mục 16 trong `docs/tdd/MVP-2-footage-engine.md`.

## Scope & Ownership
- **Cập nhật:**
  - `docs/ROADMAP.md`
  - `docs/tdd/MVP-2-footage-engine.md`

## Implementation Checklist
1. Diễn tập 1 lần theo runbook §14.5: đổi `TEMPLATE_VARIANT` (`natural` → `labeled` hoặc ngược lại) → `POST /api/footage/reindex (scope="all")` → kiểm chứng search trong lúc reindex vẫn hoạt động → `make eval-footage` → `make calibrate-footage` → trả về variant thắng ở `T4-EVAL-02`.
2. Cập nhật `docs/ROADMAP.md`:
   - Đổi ngưỡng Exit Gate MVP 2 cho khớp TDD (`80–150` clip, `60–80` queries, `Hit@3 >= 0.80`, `Missing Recall >= 0.85`, `Missing Precision >= 0.80`).
   - Bảng Port `FootageEnginePort` ghi nhận `HybridFootageEngine` (kèm `inference-service` gateway `gemini/gemini-embedding-001` 1024d).
3. Cập nhật mục 16 của `docs/tdd/MVP-2-footage-engine.md` ghi lại toàn bộ các quyết định đã chốt (`D1`, `D2`, `D3`, `D4=gemini/gemini-embedding-001 1024d`, `D5=inference-service API gateway`, `D6/D7=bỏ ở MVP 2`, `LLM=high`, `agent-service -> core-api`).

## Acceptance Criteria
- Toàn bộ checklist Exit Gate MVP 2 được xác nhận `pass` và ghi rõ kết quả trong Execution Log.

## Execution Log
- **Assigned Agent:**
- **Started At:**
- **Completed At:**
- **Verification Output:**
- **Notes / Blockers:**
