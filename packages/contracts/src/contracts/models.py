from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from contracts.enums import Orientation, SelectionSource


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


class TopicConfig(BaseModel):
    schema_version: Literal["0.1"] = "0.1"
    writing_skill: str = Field(min_length=1)
    structure_hint: list[str] = Field(default_factory=list)
    scene_rules: SceneRules = Field(default_factory=SceneRules)
    extra_fields: list[ExtraFieldDef] = Field(default_factory=list)
    kb_scope: dict[str, Any] = Field(default_factory=dict)
    footage_hints: dict[str, Any] = Field(default_factory=dict)


# --- C5 (v0.1): FootageQueryV0 & C3: ScriptDocument ---
class FootageQueryV0(BaseModel):
    schema_version: Literal["0.1"] = "0.1"
    visual: str = Field(min_length=5, max_length=500)
    keywords: list[str] = Field(default_factory=list, max_length=10)
    min_duration_s: float | None = Field(default=None, gt=0.0, le=300.0)
    orientation: Orientation | None = None
    ext: dict[str, Any] = Field(default_factory=dict)


class SceneItem(BaseModel):
    scene_id: str = Field(min_length=1, max_length=64)
    order: int = Field(ge=1)
    role: str = Field(default="", max_length=64)
    narration: str = Field(min_length=1)
    on_screen_text: str = Field(default="", max_length=300)
    est_duration_s: float = Field(gt=0.5, le=60.0)
    footage_query: FootageQueryV0
    notes: str = ""


class OutlineItem(BaseModel):
    scene_id: str = Field(min_length=1, max_length=64)
    order: int = Field(ge=1)
    role: str = Field(min_length=1, max_length=64)
    key_point: str = Field(min_length=1, max_length=500)
    est_duration_s: float = Field(gt=0.5, le=60.0)
    visual_hint: str = Field(default="Cảnh minh họa phù hợp nội dung", min_length=5, max_length=300)


class ScriptDocument(BaseModel):
    schema_version: Literal["0.1"] = "0.1"
    hook: str = ""
    caption: str = ""
    cta: str = ""
    scenes: list[SceneItem] = Field(default_factory=list)


# --- C4 (v0.1): FootageMetadataV0 ---
class FootageMetadataV0(BaseModel):
    schema_version: Literal["0.1"] = "0.1"
    title: str = Field(min_length=2, max_length=200)
    description: str = Field(min_length=5, max_length=2000)
    summary: str = Field(default="", max_length=500)
    tags: list[str] = Field(default_factory=list, max_length=30)
    ext: dict[str, Any] = Field(default_factory=dict)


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
