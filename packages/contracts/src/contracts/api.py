from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, model_validator

from contracts.enums import (
    FootageStatus,
    MessageRole,
    Orientation,
    ProjectStatus,
    ScriptStatus,
    SelectionSource,
)
from contracts.models import (
    FootageMetadataV0,
    FootageQueryV0,
    OutlineItem,
    ProductionManifest,
    ProjectParams,
    SceneItem,
    ScriptDocument,
    TopicConfig,
)


# --- Health ---
class HealthResponse(BaseModel):
    status: str = "ok"
    service: str
    details: dict[str, Any] = Field(default_factory=dict)


# --- Topics ---
class TopicCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    config: TopicConfig


class TopicUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    is_active: bool | None = None
    config: TopicConfig


class TopicDTO(BaseModel):
    id: str
    name: str
    is_active: bool
    current_version: int
    config: TopicConfig
    created_at: datetime


# --- Projects ---
class ProjectCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    topic_id: str
    params: ProjectParams


class ProjectDTO(BaseModel):
    id: str
    name: str
    topic_id: str
    topic_version: int
    params: ProjectParams
    status: ProjectStatus
    current_script_version: int
    created_at: datetime
    updated_at: datetime


class ToolCallRecord(BaseModel):
    tool_use_id: str
    tool_name: str
    ok: bool = True
    summary: str = ""


class MessageDTO(BaseModel):
    id: str
    project_id: str
    role: MessageRole
    content: str
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)
    script_version_after: int | None = None
    created_at: datetime


class ScriptVersionDTO(BaseModel):
    id: str
    project_id: str
    version: int
    status: ScriptStatus
    data: ScriptDocument
    created_by: str
    created_at: datetime


class ProjectDetailDTO(BaseModel):
    project: ProjectDTO
    topic: TopicDTO
    script: ScriptVersionDTO


# --- Chat & Agent Service Internal API ---
class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=10000)


class AgentChatRequest(BaseModel):
    project_id: str
    user_message: str = Field(min_length=1, max_length=10000)
    topic_id: str
    topic_version: int
    topic_config: TopicConfig
    params: ProjectParams
    current_script_version: int
    current_script: ScriptDocument
    recent_messages: list[MessageDTO] = Field(default_factory=list)


class AgentContextResponse(BaseModel):
    project: ProjectDTO
    topic_config: TopicConfig
    current_script_version: int
    current_script: ScriptDocument
    recent_messages: list[MessageDTO] = Field(default_factory=list)


class WorkspaceSyncRequest(BaseModel):
    topic_id: str
    topic_version: int
    topic_config: TopicConfig
    params: ProjectParams
    current_script_version: int
    current_script: ScriptDocument


class WorkspaceSyncResponse(BaseModel):
    project_id: str
    workspace_path: str
    synced_at: datetime


class OutlineUpdateRequest(BaseModel):
    hook: str = ""
    caption: str = ""
    cta: str = ""
    outline_items: list[OutlineItem]


class ReorderScenesRequest(BaseModel):
    scene_ids: list[str] = Field(min_length=1)


class ScriptValidateRequest(BaseModel):
    script: ScriptDocument | None = None


class ValidationIssue(BaseModel):
    path: str
    code: str
    message: str


class ScriptValidationResult(BaseModel):
    valid: bool
    total_est_duration_s: float
    scene_count: int
    issues: list[ValidationIssue] = Field(default_factory=list)


# --- Footage Service & Verify ---
class FootageItemDTO(BaseModel):
    id: str
    status: FootageStatus
    raw_key: str
    proxy_key: str | None = None
    thumbnail_key: str | None = None
    proxy_url: str | None = None
    thumbnail_url: str | None = None
    duration_s: float | None = None
    width: int | None = None
    height: int | None = None
    orientation: Orientation | None = None
    source: SelectionSource = SelectionSource.LIBRARY
    metadata: FootageMetadataV0
    is_active: bool = True
    created_at: datetime


class FootageListResponse(BaseModel):
    items: list[FootageItemDTO]
    total: int


class FootageMetadataPatchRequest(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = Field(default=None, min_length=5, max_length=2000)
    summary: str | None = Field(default=None, max_length=500)
    tags: list[str] | None = Field(default=None, max_length=30)
    is_active: bool | None = None


class FootagePresignRequest(BaseModel):
    s3_uris: list[str] = Field(min_length=1, max_length=100)


class FootagePresignResponse(BaseModel):
    urls: dict[str, str]  # s3_uri -> presigned HTTP URL


class FootageSearchItem(BaseModel):
    scene_id: str
    query: FootageQueryV0
    top_k: int = Field(ge=1, le=20, default=5)


class FootageBatchSearchOptions(BaseModel):
    top_k: int = Field(ge=1, le=20, default=5)


class FootageBatchSearchRequest(BaseModel):
    queries: list[FootageSearchItem]


class SceneSingleSearchRequest(BaseModel):
    query: FootageQueryV0
    top_k: int = Field(ge=1, le=20, default=5)


class FootageCandidate(BaseModel):
    footage: FootageItemDTO
    score: float
    match_reasons: list[str] = Field(default_factory=list)


class SceneSearchResult(BaseModel):
    scene_id: str
    coverage: str = "good"  # v0: "good" | "weak" | "missing"
    candidates: list[FootageCandidate] = Field(default_factory=list)


class FootageBatchSearchResponse(BaseModel):
    results: list[SceneSearchResult]


class SceneSelectionRequest(BaseModel):
    selection_source: SelectionSource = SelectionSource.LIBRARY
    footage_id: str | None = None
    asset_uri: str | None = None
    in_s: float = Field(ge=0.0, default=0.0)
    out_s: float = Field(gt=0.0)
    edits: list[dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_selection(self) -> "SceneSelectionRequest":
        if self.out_s <= self.in_s:
            raise ValueError("out_s must be greater than in_s")
        if self.selection_source == SelectionSource.LIBRARY and not self.footage_id:
            raise ValueError("footage_id is required when selection_source is 'library'")
        if self.selection_source != SelectionSource.LIBRARY and not self.asset_uri:
            raise ValueError("asset_uri is required when selection_source is not 'library'")
        return self


class AiGenMockRequest(BaseModel):
    duration_s: float | None = Field(default=None, gt=0.5, le=60.0)


class SceneFootageDTO(BaseModel):
    id: str
    project_id: str
    script_version: int
    scene_id: str
    selection_source: SelectionSource
    footage_id: str | None = None
    asset_uri: str
    in_s: float
    out_s: float
    edits: list[dict[str, Any]] = Field(default_factory=list)
    updated_at: datetime


class ManifestDTO(BaseModel):
    id: str
    project_id: str
    script_version: int
    data: ProductionManifest
    playable_urls: dict[str, str] = Field(default_factory=dict)  # scene_id -> presigned HTTP URL
    created_at: datetime


class ScriptSaveRequest(BaseModel):
    data: ScriptDocument


class SceneUpsertResponse(BaseModel):
    script_version: int
    script: ScriptDocument
    scene: SceneItem
