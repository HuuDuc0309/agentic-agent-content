# T0-03 — Contracts: Render, Lint/Validator, Completeness, Hash, Upgrade & Tests

- **ID:** `T0-03`
- **Wave:** `Wave 0`
- **Owner:** `Team Lead`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `T0-01`, `T0-02`
- **Blocks:** `T1-FT-03`, `T1-FT-04`, `T1-API-02`, `T1-EVAL-01`, `T2-API-02`

## Dependency Gate
Trước khi bắt đầu, kiểm tra `T0-01` và `T0-02` đều đã `Status: done`.

## Context
Clip trong kho và query sinh từ kịch bản bắt buộc dùng chung **cùng một** hàm render và bộ validator/lint (`TDD §4.9–§4.12`) để đảm bảo tính đối xứng vector và chuẩn hóa lỗi `422` cho Agent tự sửa. Hàm pure Python nằm trong `packages/contracts` giúp `agent-service`, `core-api`, `footage-service` và harness eval dùng chung một nguồn duy nhất.

Tham chiếu chi tiết:
- `docs/tdd/MVP-2-footage-engine.md` §4.9–§4.12
- `docs/contracts/MVP-2-CONTRACT.md` §1.5, §4

## Scope & Ownership
- **Tạo mới:**
  - `packages/contracts/src/contracts/footage_utils.py`
  - `packages/contracts/tests/test_contracts_v2.py`
- **Cập nhật:**
  - `packages/contracts/src/contracts/__init__.py`

## Implementation Checklist
1. `normalize_text(text)` & `normalize_list(items)` (Unicode NFC, collapse whitespace, lowercase keywords / strip `#`, dedup giữ nguyên thứ tự).
2. `render_embedding_text(visual, subjects, actions, setting, variant="natural"|"labeled") -> str` đúng nguyên mẫu TDD §4.9.
3. `validate_footage_query(query, *, strict_lang=True)` & `lint_descriptor(descriptor)`:
   - Trả cấu trúc máy đọc được `{valid, errors, warnings}` với mỗi item `{path, code, message, allowed?}`.
   - Đủ 9 mã theo bảng TDD §4.10: `ENUM`, `VISUAL_LEN` (query ngoài 8–40 từ = error; clip < 8 từ = warn), `NOT_ENGLISH`, `DIALOGUE_IN_VISUAL`, `LIMIT_EXCEEDED`, `ABSTRACT_WORDS` (warn), `NO_SUBJECT_OR_ACTION` (warn), `MULTI_SCENE_VISUAL` (warn), `NORMALIZED` (auto-fix).
4. `compute_completeness(descriptor) -> tuple[int, list[str]]` (tổng 100 điểm: `canonical.visual` ≥ 8 từ = 30, `canonical_reviewed` = 15, `keywords` ≥ 3 = 15, `subjects` = 10, `actions` = 10, `setting` = 5, `shot_type != unknown` = 5, `mood != unknown` = 5, `original.summary` = 5).
5. `compute_descriptor_hash(descriptor) -> str`: SHA-256 JSON chuẩn hóa (`sort_keys=True`) của `canonical`, `shot_type`, `mood`, `facets`, `topic_tags`.
6. Migration helpers:
   - `upgrade_metadata_v0_to_descriptor_v2(meta: FootageMetadataV0, *, lang_detector=...)`
   - `upgrade_query_v0_to_v2(q: FootageQueryV0) -> SceneVisualQueryV2`
   - `parse_search_profile(topic_config: TopicConfig) -> SearchProfileV1` (bọc `dict` v0.1 vào `legacy_hints`).
7. Viết unit test đầy đủ trong `test_contracts_v2.py` (kèm test idempotency, symmetry cả 2 variant, lint codes, completeness edge cases).

## Acceptance Criteria
- `uv run pytest packages/contracts/tests` pass 100% trong < 5 giây.
- `uv run ruff check packages/contracts` sạch lỗi.

## Execution Log
- **Assigned Agent:** Team Lead
- **Started At:** 2026-12-08T17:41:47+07:00
- **Completed At:** 2026-12-08T17:49:10+07:00
- **Verification Output:** `uv run ruff check packages/contracts` -> `All checks passed!`; `uv run pytest packages/contracts/tests` -> `24 passed in 0.45s`; `uv run --directory services/core-api --extra dev pytest tests/test_verify_and_manifest.py` -> `1 passed in 0.24s`
- **Notes / Blockers:** Backward-compat coercion fix (post-review): the versionless-dict heuristic in `SceneItem.footage_query` and the duplicate helper in `api.py` (`FootageSearchItem` / `SceneSingleSearchRequest`) now share `coerce_footage_query_payload` in `models.py`. A dict without `schema_version` routes to `SceneVisualQueryV2` only when it contains a v0.2-only key (`alt_visuals`, `subjects`, `actions`, `setting`, `shot_type`, `mood`, `must_have`, `avoid`); otherwise it routes to `FootageQueryV0`, so MVP-1 payloads such as `{"visual": "Close up pouring coffee", "keywords": ["coffee"]}` are no longer rejected by the v0.2 8–40 word lint. Explicit `schema_version` still wins. `SearchProfileV1` sets `extra="forbid"` so `TopicConfig.footage_hints` keeps arbitrary legacy dicts and `parse_search_profile` wraps them in `legacy_hints`. Other semantics: `VISUAL_LEN` is an error for query word counts outside 8–40 (plus 10–400 chars); `ABSTRACT_WORDS`/`NO_SUBJECT_OR_ACTION`/`MULTI_SCENE_VISUAL`/`NORMALIZED` are warnings (`NORMALIZED` is advisory, inputs are not mutated); `compute_descriptor_hash` intentionally hashes `canonical.visual`/`subjects`/`actions`/`setting` too because they drive the embedding text. Known downstream gap (outside T0-03, owned by `T2-API-02`): `core-api`'s `RequestValidationError` handler returns Pydantic's `enum` type instead of the `ENUM` detail shape, which is why `test_upsert_scene_validates_v2_query` / `test_validate_script_checks_v2_queries` fail; the PM-specified `test_verify_and_manifest.py` passes.
