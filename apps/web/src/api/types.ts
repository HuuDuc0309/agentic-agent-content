/**
 * TypeScript contract types matching packages/contracts (v0.1 + v0.2) and
 * docs/contracts/MVP-1-CONTRACT.md & docs/contracts/MVP-2-CONTRACT.md 1-to-1.
 */

// --- Enums ---
export type ProjectStatus =
  | "draft"
  | "scripting"
  | "script_approved"
  | "footage_review"
  | "footage_approved"
  | "done";

export type ScriptStatus = "draft" | "approved";

export type FootageStatus = "processing" | "ready" | "failed";

export type Orientation = "vertical" | "horizontal" | "square";

export type SelectionSource = "library" | "ai_generated" | "mock";

export type MessageRole = "user" | "assistant" | "system";

export type OutputLanguage = "vi" | "en";

export type AspectRatio = "9:16" | "16:9" | "1:1";

export type ExtraFieldType = "text" | "textarea" | "number" | "select";

// --- MVP 2 enums & literals (contracts.enums) ---
export type Lang = "vi" | "en";

export type ShotType =
  | "extreme_close_up"
  | "close_up"
  | "medium"
  | "wide"
  | "aerial"
  | "pov"
  | "screen_capture"
  | "unknown";

export type MoodType =
  | "calm"
  | "energetic"
  | "warm"
  | "serious"
  | "playful"
  | "dramatic"
  | "neutral"
  | "unknown";

export type IndexStatus = "none" | "pending" | "indexed" | "stale" | "failed";

export type CoverageLevel = "good" | "weak" | "missing";

export type VerdictType = "match" | "partial" | "mismatch" | "unverified";

export type SearchMode = "structured" | "free_text" | "more_like_this" | "browse";

export type SearchProfileName = "probe" | "verify" | "manual";

export type CanonicalSource = "user" | "auto_translated" | "vlm_suggested";

export type ErrorCode =
  | "VALIDATION_ERROR"
  | "NOT_FOUND"
  | "CONFLICT_STATE_TRANSITION"
  | "UNAUTHORIZED_INTERNAL"
  | "FORBIDDEN_PATH"
  | "UPSTREAM_UNAVAILABLE"
  | "DEPENDENCY_TIMEOUT"
  | "INTERNAL_ERROR";

export type SSEEventType =
  | "agent.text_delta"
  | "agent.tool_start"
  | "agent.tool_result"
  | "agent.script_updated"
  | "agent.done"
  | "agent.error";

// --- Errors ---
export interface ErrorDetail {
  field?: string | null;
  reason: string;
  extra?: Record<string, unknown>;
}

export interface ErrorBody {
  code: ErrorCode;
  message: string;
  details: ErrorDetail[];
  request_id: string;
  service: string;
}

export interface ErrorResponse {
  error: ErrorBody;
}

// --- C1: ProjectParams ---
export interface ProjectParams {
  schema_version: "0.1";
  target_duration_s: number;
  output_language: OutputLanguage;
  aspect_ratio: AspectRatio;
  tone: string;
  audience: string;
  extra: Record<string, unknown>;
}

// --- C2: TopicConfig ---
export interface ExtraFieldDef {
  key: string;
  label: string;
  type: ExtraFieldType;
  required: boolean;
  options: string[];
}

export interface SceneRules {
  min_scenes: number;
  max_scenes: number;
  scene_duration_range_s: [number, number];
}

export interface SearchProfileV1 {
  schema_version: "0.2";
  preferred_terms: string[];
  avoid_default: string[];
  boost_topic_tags: string[];
  default_shot_types: ShotType[];
  facet_keys: string[];
  orientation_mode: "prefer" | "strict";
  legacy_hints: Record<string, unknown>;
}

export interface TopicConfig {
  schema_version: "0.1" | "0.2";
  writing_skill: string;
  structure_hint: string[];
  scene_rules: SceneRules;
  extra_fields: ExtraFieldDef[];
  kb_scope: Record<string, unknown>;
  footage_hints: SearchProfileV1 | Record<string, unknown>;
}

// --- C5 (v0.1): FootageQueryV0 & C3: ScriptDocument ---
export interface FootageQueryV0 {
  schema_version: "0.1";
  visual: string;
  keywords: string[];
  min_duration_s: number | null;
  orientation: Orientation | null;
  ext?: Record<string, unknown>;
}

// --- C5 (v0.2): SceneVisualQueryV2 ---
export interface SceneVisualQueryV2 {
  schema_version: "0.2";
  visual: string;
  alt_visuals: string[];
  subjects: string[];
  actions: string[];
  setting: string;
  keywords: string[];
  shot_type: ShotType | null;
  mood: MoodType | null;
  must_have: string[];
  avoid: string[];
  min_duration_s: number | null;
  orientation: Orientation | null;
}

export interface SceneItem {
  scene_id: string;
  order: number;
  role: string;
  narration: string;
  on_screen_text: string;
  est_duration_s: number;
  footage_query: SceneVisualQueryV2 | FootageQueryV0;
  notes: string;
}

export interface OutlineItem {
  scene_id: string;
  order: number;
  role: string;
  key_point: string;
  est_duration_s: number;
  visual_hint: string;
}

export interface ScriptDocument {
  schema_version: "0.1" | "0.2";
  hook: string;
  caption: string;
  cta: string;
  scenes: SceneItem[];
}

// --- C4 (v0.2): FootageDescriptorV2 ---
export interface CanonicalText {
  visual: string;
  subjects: string[];
  actions: string[];
  setting: string;
  keywords: string[];
}

export interface OriginalText {
  lang: Lang;
  title: string;
  visual: string;
  summary: string;
  keywords: string[];
}

export interface SegmentOverride {
  segment_id: string;
  start_s: number;
  end_s: number;
  visual_override: string;
  keywords_extra: string[];
}

export interface FootageDescriptorV2 {
  schema_version: "0.2";
  canonical: CanonicalText;
  original: OriginalText;
  shot_type: ShotType;
  mood: MoodType;
  on_screen_text: string;
  topic_tags: string[];
  facets: Record<string, string[]>;
  canonical_source: CanonicalSource;
  canonical_reviewed: boolean;
  segments: SegmentOverride[];
}

// --- C4 (v0.1): FootageMetadataV0 ---
export interface FootageMetadataV0 {
  schema_version: "0.1";
  title: string;
  description: string;
  summary: string;
  tags: string[];
  ext: Record<string, unknown>;
}

// --- C6: ProductionManifest ---
export interface ManifestSceneFootage {
  source: SelectionSource;
  asset_id: string;
  uri: string;
  in_s: number;
  out_s: number;
  edits: Array<Record<string, unknown>>;
}

export interface ManifestScene {
  scene_id: string;
  order: number;
  narration: string;
  on_screen_text: string;
  target_duration_s: number;
  footage: ManifestSceneFootage;
}

export interface ProductionManifest {
  schema_version: "0.1";
  project_id: string;
  script_version: number;
  params: ProjectParams;
  hook: string;
  caption: string;
  cta: string;
  scenes: ManifestScene[];
}

// --- API DTOs & Requests ---
export interface HealthResponse {
  status: string;
  service: string;
  details: Record<string, unknown>;
}

export interface TopicCreateRequest {
  name: string;
  config: TopicConfig;
}

export interface TopicUpdateRequest {
  name?: string | null;
  is_active?: boolean | null;
  config: TopicConfig;
}

export interface TopicDTO {
  id: string;
  name: string;
  is_active: boolean;
  current_version: number;
  config: TopicConfig;
  created_at: string;
}

export interface ProjectCreateRequest {
  name: string;
  topic_id: string;
  params: ProjectParams;
}

export interface ProjectDTO {
  id: string;
  name: string;
  topic_id: string;
  topic_version: number;
  params: ProjectParams;
  status: ProjectStatus;
  current_script_version: number;
  created_at: string;
  updated_at: string;
}

export interface ToolCallRecord {
  tool_use_id: string;
  tool_name: string;
  ok: boolean;
  summary: string;
}

export interface MessageDTO {
  id: string;
  project_id: string;
  role: MessageRole;
  content: string;
  tool_calls: ToolCallRecord[];
  script_version_after: number | null;
  created_at: string;
}

export interface ScriptVersionDTO {
  id: string;
  project_id: string;
  version: number;
  status: ScriptStatus;
  data: ScriptDocument;
  created_by: string;
  created_at: string;
}

export interface ProjectDetailDTO {
  project: ProjectDTO;
  topic: TopicDTO;
  script: ScriptVersionDTO;
}

export interface ChatRequest {
  message: string;
}

export interface ScriptSaveRequest {
  data: ScriptDocument;
}

export interface FootageItemDTO {
  id: string;
  status: FootageStatus;
  raw_key: string;
  proxy_key: string | null;
  thumbnail_key: string | null;
  proxy_url: string | null;
  thumbnail_url: string | null;
  duration_s: number | null;
  width: number | null;
  height: number | null;
  orientation: Orientation | null;
  source: SelectionSource;
  metadata: FootageMetadataV0;
  descriptor?: FootageDescriptorV2 | null;
  index_status: IndexStatus;
  needs_review: boolean;
  metadata_suspect: boolean;
  completeness?: number | null;
  usage_count: number;
  is_active: boolean;
  created_at: string;
}

export interface FootageListResponse {
  items: FootageItemDTO[];
  total: number;
}

export interface FootageMetadataPatchRequest {
  title?: string | null;
  description?: string | null;
  summary?: string | null;
  tags?: string[] | null;
  is_active?: boolean | null;
}

export interface FootageBatchSearchOptions {
  top_k?: number;
}

export interface SceneSingleSearchRequest {
  query: FootageQueryV0 | SceneVisualQueryV2;
  top_k?: number;
}

export interface FootageCandidate {
  footage: FootageItemDTO;
  score: number;
  match_reasons: string[];
}

export interface SceneSearchResult {
  scene_id: string;
  coverage: "good" | "weak" | "missing" | string;
  candidates: FootageCandidate[];
}

export interface FootageBatchSearchResponse {
  results: SceneSearchResult[];
}

export interface SceneSelectionRequest {
  selection_source: SelectionSource;
  footage_id?: string | null;
  asset_uri?: string | null;
  in_s?: number;
  out_s: number;
  edits?: Array<Record<string, unknown>>;
  selected_rank?: number | null;
  selection_via?: SearchMode | "mock" | null;
  search_request_id?: string | null;
  search_snapshot?: Record<string, unknown> | null;
}

export interface AiGenMockRequest {
  duration_s?: number | null;
}

export interface SceneFootageDTO {
  id: string;
  project_id: string;
  script_version: number;
  scene_id: string;
  selection_source: SelectionSource;
  footage_id: string | null;
  asset_uri: string;
  in_s: number;
  out_s: number;
  edits: Array<Record<string, unknown>>;
  selected_rank?: number | null;
  selection_via?: SearchMode | "mock" | null;
  search_request_id?: string | null;
  search_snapshot?: Record<string, unknown> | null;
  updated_at: string;
}

export interface ManifestDTO {
  id: string;
  project_id: string;
  script_version: number;
  data: ProductionManifest;
  playable_urls: Record<string, string>;
  created_at: string;
}

// --- Typed SSE Event Payloads ---
export interface SSETextDeltaData {
  delta: string;
}

export interface SSEToolStartData {
  tool_name: string;
  tool_use_id: string;
}

export interface SSEToolResultData {
  tool_name: string;
  tool_use_id: string;
  ok: boolean;
  summary: string;
}

export interface SSEScriptUpdatedData {
  script_version: number;
  reason: string;
}

export interface SSEDoneData {
  message_id: string;
  script_version: number;
  sdk_session_id: string;
}

export interface SSEErrorData {
  code: ErrorCode;
  message: string;
}

// --- MVP 2: Search, Feedback, Vocabulary, Canonicalize & Reindex DTOs ---
export interface SearchContext {
  project_id?: string | null;
  scene_id?: string | null;
  topic_id?: string | null;
  narration: string;
  est_duration_s?: number | null;
  aspect_ratio?: AspectRatio | null;
}

export interface SearchFilters {
  orientation?: Orientation | null;
  orientation_strict: boolean;
  min_duration_s?: number | null;
  allow_short: boolean;
  shot_types: ShotType[];
  moods: MoodType[];
  topic_tags: string[];
  facets: Record<string, string[]>;
  source: Array<"library" | "ai_generated" | "upload">;
  exclude_footage_ids: string[];
  restrict_to_footage_ids?: string[] | null;
  needs_review?: boolean | null;
  metadata_suspect?: boolean | null;
}

export interface SearchRequest {
  schema_version: "0.2";
  mode: SearchMode;
  query?: SceneVisualQueryV2 | null;
  text?: string | null;
  seed_footage_id?: string | null;
  context: SearchContext;
  filters: SearchFilters;
  profile: SearchProfileName;
  top_k: number;
  explain: boolean;
  fast_raw: boolean;
  smart: boolean;
}

export interface Candidate {
  footage_id: string;
  footage?: FootageItemDTO | null;
  segment?: [number, number] | null;
  score: number;
  verdict: VerdictType;
  reasons: string[];
  flags: string[];
  breakdown: Record<string, number>;
}

export interface SearchResult {
  schema_version: "0.2";
  request_id: string;
  coverage: CoverageLevel;
  candidates: Candidate[];
  parsed_query?: SceneVisualQueryV2 | null;
  missing_terms: string[];
  stages_run: string[];
  stages_skipped: Record<string, string>;
  latency_ms: number;
  index_epoch: number;
}

export interface SearchFeedback {
  request_id: string;
  project_id?: string | null;
  scene_id?: string | null;
  feedback_type:
    | "top1_pick"
    | "non_top1_pick"
    | "manual_pick"
    | "marked_irrelevant"
    | "marked_missing";
  mode: SearchMode;
  chosen_footage_id?: string | null;
  rank_of_chosen?: number | null;
  rejected_footage_ids: string[];
  raw_text?: string | null;
}

export interface FootageFeedbackResponse {
  ok: boolean;
  id?: string | null;
  request_id: string;
}

export interface SearchBatchV2Response {
  results: SearchResult[];
  accepted: boolean;
}

/**
 * `GET /api/projects/{id}/footage/candidates` — prefetch status + per-scene
 * `SearchResult` keyed by `scene_id` (TDD §10.6).
 */
export interface PrefetchStatusResponse {
  project_id: string;
  script_version: number;
  ready: boolean;
  total_scenes: number;
  completed_scenes: number;
  current_index_epoch: number;
  results_index_epoch?: number | null;
  results: Record<string, SearchResult>;
}

export interface FootageVocabulary {
  vocab_version: string;
  clip_count: number;
  subjects: Array<[string, number]>;
  settings: Array<[string, number]>;
  keywords: Array<[string, number]>;
  shot_types: Record<string, number>;
  moods: Record<string, number>;
  topic_tags: Array<[string, number]>;
}

export interface ReindexScope {
  scope: "stale" | "all" | "ids";
  footage_ids: string[];
}

export interface ReindexRunDTO {
  run_id: string;
  scope: Record<string, unknown>;
  total: number;
  done: number;
  failed: number;
  started_at: string;
  finished_at: string | null;
}

export interface CanonicalizeRequest {
  original: OriginalText;
  topic_tags: string[];
}

export interface CanonicalizeResponse {
  canonical: CanonicalText;
  canonical_source: CanonicalSource;
  canonical_reviewed: boolean;
  warnings: Array<Record<string, unknown>>;
}

export type AgentSSEEvent =
  | { event: "agent.text_delta"; data: SSETextDeltaData }
  | { event: "agent.tool_start"; data: SSEToolStartData }
  | { event: "agent.tool_result"; data: SSEToolResultData }
  | { event: "agent.script_updated"; data: SSEScriptUpdatedData }
  | { event: "agent.done"; data: SSEDoneData }
  | { event: "agent.error"; data: SSEErrorData };
