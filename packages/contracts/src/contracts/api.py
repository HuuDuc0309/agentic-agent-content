from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from contracts.enums import (
    CoverageLevel,
    FootageStatus,
    IndexStatus,
    MessageRole,
    MoodType,
    Orientation,
    ProjectStatus,
    ScriptStatus,
    SelectionSource,
    ShotType,
    VerdictType,
)
from contracts.models import (
    CanonicalText,
    FootageDescriptorV2,
    FootageMetadataV0,
    FootageQueryV0,
    OriginalText,
    OutlineItem,
    ProductionManifest,
    ProjectParams,
    SceneItem,
    SceneVisualQueryV2,
    ScriptDocument,
    TopicConfig,
    coerce_footage_query_payload,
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
    descriptor: FootageDescriptorV2 | None = None
    index_status: IndexStatus = IndexStatus.NONE
    needs_review: bool = False
    metadata_suspect: bool = False
    completeness: int | None = None
    usage_count: int = 0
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


def _coerce_v0_or_v2_query(v: Any) -> Any:
    return coerce_footage_query_payload(v)


class FootageSearchItem(BaseModel):
    scene_id: str
    query: SceneVisualQueryV2 | FootageQueryV0
    top_k: int = Field(ge=1, le=20, default=5)

    @field_validator("query", mode="before")
    @classmethod
    def _validate_query(cls, v: Any) -> Any:
        return _coerce_v0_or_v2_query(v)


class FootageBatchSearchOptions(BaseModel):
    top_k: int = Field(ge=1, le=20, default=5)


class FootageBatchSearchRequest(BaseModel):
    queries: list[FootageSearchItem]


class SceneSingleSearchRequest(BaseModel):
    query: SceneVisualQueryV2 | FootageQueryV0
    top_k: int = Field(ge=1, le=20, default=5)

    @field_validator("query", mode="before")
    @classmethod
    def _validate_query(cls, v: Any) -> Any:
        return _coerce_v0_or_v2_query(v)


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
    selected_rank: int | None = None
    selection_via: Literal["structured", "free_text", "more_like_this", "browse", "mock"] | None = (
        None
    )
    search_request_id: str | None = None
    search_snapshot: dict[str, Any] | None = None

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
    selected_rank: int | None = None
    selection_via: Literal["structured", "free_text", "more_like_this", "browse", "mock"] | None = (
        None
    )
    search_request_id: str | None = None
    search_snapshot: dict[str, Any] | None = None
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


# --- MVP 2: Search, Feedback, Vocabulary, Indexing & Inference DTOs ---
class SearchContext(BaseModel):
    project_id: str | None = None
    scene_id: str | None = None
    topic_id: str | None = None
    narration: str = ""
    est_duration_s: float | None = None
    aspect_ratio: Literal["9:16", "16:9", "1:1"] | None = None


class SearchFilters(BaseModel):
    orientation: Orientation | None = None
    orientation_strict: bool = False
    min_duration_s: float | None = None
    allow_short: bool = False
    shot_types: list[ShotType] = Field(default_factory=list)
    moods: list[MoodType] = Field(default_factory=list)
    topic_tags: list[str] = Field(default_factory=list)
    facets: dict[str, list[str]] = Field(default_factory=dict)
    source: list[Literal["library", "ai_generated", "upload"]] = Field(default_factory=list)
    exclude_footage_ids: list[str] = Field(default_factory=list)
    restrict_to_footage_ids: list[str] | None = None
    needs_review: bool | None = None
    metadata_suspect: bool | None = None


class SearchRequest(BaseModel):
    schema_version: Literal["0.2"] = "0.2"
    mode: Literal["structured", "free_text", "more_like_this", "browse"]
    query: SceneVisualQueryV2 | None = None
    text: str | None = None
    seed_footage_id: str | None = None
    context: SearchContext = Field(default_factory=SearchContext)
    filters: SearchFilters = Field(default_factory=SearchFilters)
    profile: Literal["probe", "verify", "manual"] = "verify"
    top_k: int = Field(default=5, ge=1, le=20)
    explain: bool = True
    fast_raw: bool = False
    smart: bool = True


class Candidate(BaseModel):
    footage_id: str
    footage: FootageItemDTO | None = None
    segment: tuple[float, float] | None = None
    score: float
    verdict: VerdictType = VerdictType.UNVERIFIED
    reasons: list[str] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)
    breakdown: dict[str, float] = Field(default_factory=dict)


class SearchResult(BaseModel):
    schema_version: Literal["0.2"] = "0.2"
    request_id: str
    coverage: CoverageLevel
    candidates: list[Candidate] = Field(default_factory=list)
    parsed_query: SceneVisualQueryV2 | None = None
    missing_terms: list[str] = Field(default_factory=list)
    stages_run: list[str] = Field(default_factory=list)
    stages_skipped: dict[str, str] = Field(default_factory=dict)
    latency_ms: int
    index_epoch: int = 0


class SearchBatchV2Request(BaseModel):
    requests: list[SearchRequest]
    assign: bool = True
    async_prefetch: bool = False
    project_id: str | None = None
    script_version: int | None = None


class SearchBatchV2Response(BaseModel):
    results: list[SearchResult] = Field(default_factory=list)
    accepted: bool = False


class PrefetchStatusResponse(BaseModel):
    project_id: str
    script_version: int
    ready: bool
    total_scenes: int
    completed_scenes: int
    current_index_epoch: int
    results_index_epoch: int | None = None
    results: dict[str, SearchResult] = Field(default_factory=dict)


class SearchFeedback(BaseModel):
    request_id: str
    project_id: str | None = None
    scene_id: str | None = None
    feedback_type: Literal[
        "top1_pick",
        "non_top1_pick",
        "manual_pick",
        "marked_irrelevant",
        "marked_missing",
    ]
    mode: Literal["structured", "free_text", "more_like_this", "browse"]
    chosen_footage_id: str | None = None
    rank_of_chosen: int | None = None
    rejected_footage_ids: list[str] = Field(default_factory=list)
    raw_text: str | None = None


class FootageVocabulary(BaseModel):
    vocab_version: str
    clip_count: int
    subjects: list[tuple[str, int]] = Field(default_factory=list)
    settings: list[tuple[str, int]] = Field(default_factory=list)
    keywords: list[tuple[str, int]] = Field(default_factory=list)
    shot_types: dict[str, int] = Field(default_factory=dict)
    moods: dict[str, int] = Field(default_factory=dict)
    topic_tags: list[tuple[str, int]] = Field(default_factory=list)


class ProbeSceneResult(BaseModel):
    scene_id: str
    coverage: CoverageLevel
    top_score: float
    top_titles: list[str] = Field(default_factory=list)
    why_weak: str = ""
    missing_terms: list[str] = Field(default_factory=list)
    query_errors: list[dict[str, Any]] = Field(default_factory=list)


class IndexStatusDTO(BaseModel):
    footage_id: str | None = None
    index_status: IndexStatus
    descriptor_hash: str | None = None
    skipped: bool = False
    error: str | None = None


class ReindexScope(BaseModel):
    scope: Literal["stale", "all", "ids"]
    footage_ids: list[str] = Field(default_factory=list)


class ReindexRunDTO(BaseModel):
    run_id: str
    scope: dict[str, Any]
    total: int
    done: int
    failed: int
    started_at: datetime
    finished_at: datetime | None = None


class CanonicalizeRequest(BaseModel):
    original: OriginalText
    topic_tags: list[str] = Field(default_factory=list, max_length=10)


class CanonicalizeResponse(BaseModel):
    canonical: CanonicalText
    canonical_source: Literal["user", "auto_translated", "vlm_suggested"] = "auto_translated"
    canonical_reviewed: bool = False
    warnings: list[dict[str, Any]] = Field(default_factory=list)


class UsageIncrementRequest(BaseModel):
    footage_ids: list[str] = Field(default_factory=list)


class EmbedRequest(BaseModel):
    texts: list[str] = Field(min_length=1, max_length=64)
    kind: Literal["query", "passage"]
    model: str | None = None
    dimensions: int | None = None


class EmbedResponse(BaseModel):
    vectors: list[list[float]]
    model: str
    dim: int
    usage_tokens: int = 0


class RerankRequest(BaseModel):
    query: str
    documents: list[str]
    model: str | None = None


class RerankResponse(BaseModel):
    scores: list[float]
    model: str
