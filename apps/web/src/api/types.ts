/**
 * TypeScript contract types matching packages/contracts (v0.1) and docs/contracts/MVP-1-CONTRACT.md 1-to-1.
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

export interface TopicConfig {
  schema_version: "0.1";
  writing_skill: string;
  structure_hint: string[];
  scene_rules: SceneRules;
  extra_fields: ExtraFieldDef[];
  kb_scope: Record<string, unknown>;
  footage_hints: Record<string, unknown>;
}

// --- C5 (v0.1): FootageQueryV0 & C3: ScriptDocument ---
export interface FootageQueryV0 {
  schema_version: "0.1";
  visual: string;
  keywords: string[];
  min_duration_s: number | null;
  orientation: Orientation | null;
  ext: Record<string, unknown>;
}

export interface SceneItem {
  scene_id: string;
  order: number;
  role: string;
  narration: string;
  on_screen_text: string;
  est_duration_s: number;
  footage_query: FootageQueryV0;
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
  schema_version: "0.1";
  hook: string;
  caption: string;
  cta: string;
  scenes: SceneItem[];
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
  query: FootageQueryV0;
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

export type AgentSSEEvent =
  | { event: "agent.text_delta"; data: SSETextDeltaData }
  | { event: "agent.tool_start"; data: SSEToolStartData }
  | { event: "agent.tool_result"; data: SSEToolResultData }
  | { event: "agent.script_updated"; data: SSEScriptUpdatedData }
  | { event: "agent.done"; data: SSEDoneData }
  | { event: "agent.error"; data: SSEErrorData };
