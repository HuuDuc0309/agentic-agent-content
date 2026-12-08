from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from contracts.enums import Lang, MoodType, Orientation, SelectionSource, ShotType


# --- C1: ProjectParams ---
class ProjectParams(BaseModel):
    schema_version: Literal["0.1"] = "0.1"
    target_duration_s: int = Field(ge=10, le=300, default=45)
    output_language: Literal["vi", "en"] = "vi"
    aspect_ratio: Literal["9:16", "16:9", "1:1"] = "9:16"
    tone: str = Field(default="thân thiện", min_length=1, max_length=100)
    audience: str = Field(default="phổ thông", min_length=1, max_length=100)
    extra: dict[str, Any] = Field(default_factory=dict)


# --- C2: TopicConfig ---
class ExtraFieldDef(BaseModel):
    key: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]*$")
    label: str = Field(min_length=1, max_length=120)
    type: Literal["text", "textarea", "number", "select"]
    required: bool = False
    options: list[str] = Field(default_factory=list)


class SceneRules(BaseModel):
    min_scenes: int = Field(ge=1, le=50, default=3)
    max_scenes: int = Field(ge=1, le=50, default=12)
    scene_duration_range_s: tuple[float, float] = (2.0, 10.0)

    @model_validator(mode="after")
    def validate_ranges(self) -> "SceneRules":
        if self.min_scenes > self.max_scenes:
            raise ValueError("min_scenes must be <= max_scenes")
        lo, hi = self.scene_duration_range_s
        if lo <= 0 or hi < lo:
            raise ValueError("scene_duration_range_s must have 0 < min <= max")
        return self


class SearchProfileV1(BaseModel):
    # Legacy v0.1 ``footage_hints`` dictionaries carry arbitrary keys; forbidding
    # extras keeps the ``SearchProfileV1 | dict`` union from silently swallowing
    # them and losing data (see ``parse_search_profile``).
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["0.2"] = "0.2"
    preferred_terms: list[str] = Field(default_factory=list, max_length=40)
    avoid_default: list[str] = Field(default_factory=list, max_length=10)
    boost_topic_tags: list[str] = Field(default_factory=list, max_length=10)
    default_shot_types: list[ShotType] = Field(default_factory=list)
    facet_keys: list[str] = Field(default_factory=list, max_length=6)
    orientation_mode: Literal["prefer", "strict"] = "prefer"
    legacy_hints: dict[str, Any] = Field(default_factory=dict)


class TopicConfig(BaseModel):
    schema_version: Literal["0.1", "0.2"] = "0.1"
    writing_skill: str = Field(min_length=1)
    structure_hint: list[str] = Field(default_factory=list)
    scene_rules: SceneRules = Field(default_factory=SceneRules)
    extra_fields: list[ExtraFieldDef] = Field(default_factory=list)
    kb_scope: dict[str, Any] = Field(default_factory=dict)
    footage_hints: SearchProfileV1 | dict[str, Any] = Field(default_factory=dict)

    @field_validator("footage_hints", mode="before")
    @classmethod
    def _coerce_footage_hints(cls, v: Any) -> Any:
        if isinstance(v, SearchProfileV1):
            return v
        if isinstance(v, dict):
            if not v:
                return {}
            if v.get("schema_version") == "0.2" or set(v.keys()).issubset(
                set(SearchProfileV1.model_fields.keys())
            ):
                return SearchProfileV1.model_validate(v)
            return v
        return v


# --- C5 (v0.1 & v0.2): FootageQueryV0, SceneVisualQueryV2 & C3: ScriptDocument ---
class FootageQueryV0(BaseModel):
    schema_version: Literal["0.1"] = "0.1"
    visual: str = Field(min_length=5, max_length=500)
    keywords: list[str] = Field(default_factory=list, max_length=10)
    min_duration_s: float | None = Field(default=None, gt=0.0, le=300.0)
    orientation: Orientation | None = None
    ext: dict[str, Any] = Field(default_factory=dict)


class SceneVisualQueryV2(BaseModel):
    schema_version: Literal["0.2"] = "0.2"
    visual: str = Field(min_length=10, max_length=400)
    alt_visuals: list[str] = Field(default_factory=list, max_length=2)
    subjects: list[str] = Field(default_factory=list, max_length=5)
    actions: list[str] = Field(default_factory=list, max_length=5)
    setting: str = ""
    keywords: list[str] = Field(default_factory=list, max_length=8)
    shot_type: ShotType | None = None
    mood: MoodType | None = None
    must_have: list[str] = Field(default_factory=list, max_length=3)
    avoid: list[str] = Field(default_factory=list, max_length=5)
    min_duration_s: float | None = None
    orientation: Orientation | None = None


# Keys that exist only on ``SceneVisualQueryV2``.  A versionless payload is
# treated as v0.2 only when it carries at least one of them; otherwise it is a
# legacy v0.1 query (``visual``, ``keywords``, ``min_duration_s``,
# ``orientation``, ``ext``) and must stay ``FootageQueryV0`` so MVP-1 callers are
# not rejected by the v0.2 8-40 word lint.
_V2_QUERY_ONLY_KEYS: frozenset[str] = frozenset(
    {"alt_visuals", "subjects", "actions", "setting", "shot_type", "mood", "must_have", "avoid"}
)


def coerce_footage_query_payload(v: Any) -> Any:
    """Route a query payload to the correct contract version.

    Shared by ``SceneItem.footage_query`` and the API search DTOs so every entry
    point applies the same backward-compatible rule.
    """

    if isinstance(v, (SceneVisualQueryV2, FootageQueryV0)):
        return v
    if isinstance(v, dict):
        schema_version = v.get("schema_version")
        if schema_version == "0.1":
            return FootageQueryV0.model_validate(v)
        if schema_version == "0.2":
            return SceneVisualQueryV2.model_validate(v)
        if schema_version is None and _V2_QUERY_ONLY_KEYS & set(v.keys()):
            return SceneVisualQueryV2.model_validate(v)
        return FootageQueryV0.model_validate(v)
    return v


class SceneItem(BaseModel):
    scene_id: str = Field(min_length=1, max_length=64)
    order: int = Field(ge=1)
    role: str = Field(default="", max_length=64)
    narration: str = Field(min_length=1)
    on_screen_text: str = Field(default="", max_length=300)
    est_duration_s: float = Field(gt=0.5, le=60.0)
    footage_query: SceneVisualQueryV2 | FootageQueryV0
    notes: str = ""

    @field_validator("footage_query", mode="before")
    @classmethod
    def _coerce_footage_query(cls, v: Any) -> Any:
        return coerce_footage_query_payload(v)


class OutlineItem(BaseModel):
    scene_id: str = Field(min_length=1, max_length=64)
    order: int = Field(ge=1)
    role: str = Field(min_length=1, max_length=64)
    key_point: str = Field(min_length=1, max_length=500)
    est_duration_s: float = Field(gt=0.5, le=60.0)
    visual_hint: str = Field(default="Cảnh minh họa phù hợp nội dung", min_length=5, max_length=300)


class ScriptDocument(BaseModel):
    schema_version: Literal["0.1", "0.2"] = "0.2"
    hook: str = ""
    caption: str = ""
    cta: str = ""
    scenes: list[SceneItem] = Field(default_factory=list)


# --- C4 (v0.1 & v0.2): FootageMetadataV0 & FootageDescriptorV2 ---
class FootageMetadataV0(BaseModel):
    schema_version: Literal["0.1"] = "0.1"
    title: str = Field(min_length=2, max_length=200)
    description: str = Field(min_length=5, max_length=2000)
    summary: str = Field(default="", max_length=500)
    tags: list[str] = Field(default_factory=list, max_length=30)
    ext: dict[str, Any] = Field(default_factory=dict)


class CanonicalText(BaseModel):
    visual: str = Field(min_length=15, max_length=600)
    subjects: list[str] = Field(default_factory=list, max_length=8)
    actions: list[str] = Field(default_factory=list, max_length=8)
    setting: str = Field(default="", max_length=120)
    keywords: list[str] = Field(min_length=2, max_length=15)


class OriginalText(BaseModel):
    lang: Lang
    title: str = Field(min_length=2, max_length=200)
    visual: str = ""
    summary: str = Field(default="", max_length=600)
    keywords: list[str] = Field(default_factory=list, max_length=15)


class SegmentOverride(BaseModel):
    segment_id: str = Field(min_length=1)
    start_s: float = Field(ge=0.0)
    end_s: float = Field(gt=0.0)
    visual_override: str = ""
    keywords_extra: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_segment_range(self) -> "SegmentOverride":
        if self.end_s <= self.start_s:
            raise ValueError("end_s must be greater than start_s")
        return self


class FootageDescriptorV2(BaseModel):
    schema_version: Literal["0.2"] = "0.2"
    canonical: CanonicalText
    original: OriginalText
    shot_type: ShotType = ShotType.UNKNOWN
    mood: MoodType = MoodType.UNKNOWN
    on_screen_text: str = ""
    topic_tags: list[str] = Field(default_factory=list, max_length=10)
    facets: dict[str, list[str]] = Field(default_factory=dict)
    canonical_source: Literal["user", "auto_translated", "vlm_suggested"] = "user"
    canonical_reviewed: bool = False
    segments: list[SegmentOverride] = Field(default_factory=list)


# --- C6: ProductionManifest ---
class ManifestSceneFootage(BaseModel):
    source: SelectionSource
    asset_id: str = Field(min_length=1)
    uri: str = Field(min_length=1)
    in_s: float = Field(ge=0.0, default=0.0)
    out_s: float = Field(gt=0.0)
    edits: list[dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_trim(self) -> "ManifestSceneFootage":
        if self.out_s <= self.in_s:
            raise ValueError("out_s must be greater than in_s")
        return self


class ManifestScene(BaseModel):
    scene_id: str
    order: int = Field(ge=1)
    narration: str
    on_screen_text: str = ""
    target_duration_s: float = Field(gt=0.0)
    footage: ManifestSceneFootage


class ProductionManifest(BaseModel):
    schema_version: Literal["0.1"] = "0.1"
    project_id: str
    script_version: int = Field(ge=1)
    params: ProjectParams
    hook: str = ""
    caption: str = ""
    cta: str = ""
    scenes: list[ManifestScene]
