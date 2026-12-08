# T0-01 — Contracts: Enums & Models v0.2 (C2/C3/C4/C5)

- **ID:** `T0-01`
- **Wave:** `Wave 0`
- **Owner:** `Team Lead`
- **Status:** `done` *(Allowed: `pending` | `in_progress` | `done` | `cancel` | `failed`)*
- **Depends On:** `None` *(có thể bắt đầu ngay)*
- **Blocks:** `T0-02`, `T0-03`

## Dependency Gate
Không phụ thuộc task nào. Có thể thực thi ngay.

## Context
MVP 2 nâng cấp mô tả clip (C4) và query từ scene (C5) lên `schema_version = "0.2"` để tạo **tính đối xứng hai phía** (clip và query dùng chung enum, cấu trúc trường và hàm render), đồng thời bổ sung `SearchProfileV1` trong `TopicConfig` (C2) để topic tùy biến cách tìm mà không tách kho clip (quyết định D1: kho dùng chung). Trong suốt MVP 2, hệ thống phải đọc được cả `"0.1"` và `"0.2"` để không làm gãy dữ liệu cũ.

Tham chiếu chi tiết:
- `docs/contracts/MVP-2-CONTRACT.md` §1.1, §1.2
- `docs/tdd/MVP-2-footage-engine.md` §4.3–§4.6
- Code MVP 1 hiện có: `packages/contracts/src/contracts/enums.py`, `packages/contracts/src/contracts/models.py`

## Scope & Ownership
- **Được sửa:**
  - `packages/contracts/src/contracts/enums.py`
  - `packages/contracts/src/contracts/models.py`
- **Không sửa:** Các service khác; để `api.py`, `ports.py`, `events.py` cho `T0-02`.

## Implementation Checklist
1. Trong `enums.py`, bổ sung `StrEnum`:
   - `ShotType`: `extreme_close_up`, `close_up`, `medium`, `wide`, `aerial`, `pov`, `screen_capture`, `unknown`
   - `MoodType`: `calm`, `energetic`, `warm`, `serious`, `playful`, `dramatic`, `neutral`, `unknown`
   - `IndexStatus`: `none`, `pending`, `indexed`, `stale`, `failed`
   - `CoverageLevel`: `good`, `weak`, `missing`
   - `VerdictType`: `match`, `partial`, `mismatch`, `unverified`
   - Type alias `Lang = Literal["vi", "en"]`
2. Trong `models.py`, bổ sung:
   - `CanonicalText` (`visual` 15..600, `subjects` max 8, `actions` max 8, `setting` max 120, `keywords` 2..15)
   - `OriginalText` (`lang: Lang`, `title` 2..200, `visual`, `summary` max 600, `keywords` max 15)
   - `SegmentOverride` (`segment_id`, `start_s >= 0`, `end_s > start_s`, `visual_override`, `keywords_extra`) — giữ sẵn schema cho Phase 4
   - `FootageDescriptorV2` (`schema_version: Literal["0.2"] = "0.2"`, `canonical`, `original`, `shot_type=UNKNOWN`, `mood=UNKNOWN`, `on_screen_text=""`, `topic_tags` max 10, `facets`, `canonical_source`, `canonical_reviewed=False`, `segments=[]`)
   - `SceneVisualQueryV2` (`schema_version: Literal["0.2"] = "0.2"`, `visual` 10..400, `alt_visuals` max 2, `subjects` max 5, `actions` max 5, `setting`, `keywords` max 8, `shot_type: ShotType | None`, `mood: MoodType | None`, `must_have` max 3, `avoid` max 5, `min_duration_s`, `orientation`)
   - `SearchProfileV1` (`schema_version: Literal["0.2"] = "0.2"`, `preferred_terms` max 40, `avoid_default` max 10, `boost_topic_tags` max 10, `default_shot_types`, `facet_keys` max 6, `orientation_mode: Literal["prefer", "strict"] = "prefer"`, `legacy_hints: dict[str, Any] = {}`)
3. Cập nhật model hiện có tương thích ngược:
   - `SceneItem.footage_query: SceneVisualQueryV2 | FootageQueryV0`
   - `ScriptDocument.schema_version: Literal["0.1", "0.2"] = "0.2"`
   - `TopicConfig.footage_hints: SearchProfileV1 | dict[str, Any] = Field(default_factory=dict)`

## Acceptance Criteria
- `uv run ruff check packages/contracts` pass không có lỗi/warning.
- `uv run pytest packages/contracts/tests/test_contracts.py` pass 100% (tương thích hoàn toàn test MVP 1).

## Execution Log
- **Assigned Agent:** Team Lead
- **Started At:** 2026-12-08T17:36:29+07:00
- **Completed At:** 2026-12-08T17:37:31+07:00
- **Verification Output:** `uv run ruff check packages/contracts` -> `All checks passed!`; `uv run pytest packages/contracts/tests/test_contracts.py` -> `8 passed in 0.41s`
- **Notes / Blockers:** Preserved full backward compatibility for v0.1 (`TopicConfig.footage_hints` preserves `{}` and legacy dicts; `SceneItem.footage_query` routes explicit `schema_version="0.1"` / `ext` / short-visual / >8-keyword payloads to `FootageQueryV0` while accepting `SceneVisualQueryV2`).
