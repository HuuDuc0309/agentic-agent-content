import createClient from "openapi-fetch";
import type { paths } from "./schema";
import type {
  AiGenMockRequest,
  CanonicalizeRequest,
  CanonicalizeResponse,
  ErrorCode,
  ErrorDetail,
  ErrorResponse,
  FootageBatchSearchOptions,
  FootageBatchSearchResponse,
  FootageDescriptorV2,
  FootageItemDTO,
  FootageListResponse,
  FootageFeedbackResponse,
  FootageMetadataPatchRequest,
  FootageMetadataV0,
  FootageStatus,
  HealthResponse,
  IndexStatus,
  ManifestDTO,
  MessageDTO,
  MoodType,
  Orientation,
  ProjectCreateRequest,
  ProjectDTO,
  ProjectDetailDTO,
  PrefetchStatusResponse,
  ReindexRunDTO,
  ReindexScope,
  SceneFootageDTO,
  SceneSearchResult,
  SceneSelectionRequest,
  SceneSingleSearchRequest,
  ScriptSaveRequest,
  ScriptVersionDTO,
  SearchBatchV2Response,
  SearchFeedback,
  SearchMode,
  SearchProfileName,
  SearchRequest,
  SearchResult,
  ShotType,
  TopicCreateRequest,
  TopicDTO,
  TopicUpdateRequest,
} from "./types";

export const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL || "http://localhost:8000"
).replace(/\/+$/, "");

export const openapiClient = createClient<paths>({
  baseUrl: API_BASE_URL,
});

export class ApiError extends Error {
  readonly status: number;
  readonly code: ErrorCode | "HTTP_ERROR" | "NETWORK_ERROR";
  readonly details: ErrorDetail[];
  readonly requestId: string;
  readonly service: string;

  constructor(params: {
    status: number;
    code: ErrorCode | "HTTP_ERROR" | "NETWORK_ERROR";
    message: string;
    details?: ErrorDetail[];
    requestId?: string;
    service?: string;
  }) {
    super(params.message);
    this.name = "ApiError";
    this.status = params.status;
    this.code = params.code;
    this.details = params.details ?? [];
    this.requestId = params.requestId ?? "";
    this.service = params.service ?? "core-api";
  }
}

export function isErrorResponse(payload: unknown): payload is ErrorResponse {
  if (!payload || typeof payload !== "object") return false;
  const candidate = payload as Record<string, unknown>;
  if (!candidate.error || typeof candidate.error !== "object") return false;
  const err = candidate.error as Record<string, unknown>;
  return typeof err.code === "string" && typeof err.message === "string";
}

export async function parseApiErrorResponse(res: Response): Promise<ApiError> {
  const status = res.status;
  let text = "";
  try {
    text = await res.text();
  } catch {
    return new ApiError({
      status,
      code: "HTTP_ERROR",
      message: res.statusText || `HTTP ${status}`,
    });
  }

  if (text) {
    try {
      const parsed: unknown = JSON.parse(text);
      if (isErrorResponse(parsed)) {
        return new ApiError({
          status,
          code: parsed.error.code,
          message: parsed.error.message,
          details: Array.isArray(parsed.error.details) ? parsed.error.details : [],
          requestId: parsed.error.request_id || "",
          service: parsed.error.service || "core-api",
        });
      }
      if (parsed && typeof parsed === "object" && "detail" in parsed) {
        const detail = (parsed as { detail: unknown }).detail;
        return new ApiError({
          status,
          code: status === 422 ? "VALIDATION_ERROR" : "HTTP_ERROR",
          message: typeof detail === "string" ? detail : JSON.stringify(detail),
        });
      }
    } catch {
      // fall through to raw text
    }
  }

  return new ApiError({
    status,
    code: "HTTP_ERROR",
    message: text || res.statusText || `HTTP ${status}`,
  });
}

async function requestJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (!(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (!headers.has("X-Actor-Id")) {
    headers.set("X-Actor-Id", "local-user");
  }

  let res: Response;
  try {
    res = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      headers,
    });
  } catch (err) {
    throw new ApiError({
      status: 0,
      code: "NETWORK_ERROR",
      message:
        err instanceof Error
          ? `Không thể kết nối tới core-api (${API_BASE_URL}): ${err.message}`
          : `Không thể kết nối tới core-api (${API_BASE_URL})`,
    });
  }

  if (!res.ok) {
    throw await parseApiErrorResponse(res);
  }

  if (res.status === 204) {
    return undefined as T;
  }

  return (await res.json()) as T;
}

export const api = {
  // Health
  getHealth: () => requestJson<HealthResponse>("/health"),

  // Topics
  listTopics: () => requestJson<TopicDTO[]>("/api/topics"),
  getTopic: (topicId: string) => requestJson<TopicDTO>(`/api/topics/${encodeURIComponent(topicId)}`),
  createTopic: (body: TopicCreateRequest) =>
    requestJson<TopicDTO>("/api/topics", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  updateTopic: (topicId: string, body: TopicUpdateRequest) =>
    requestJson<TopicDTO>(`/api/topics/${encodeURIComponent(topicId)}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),

  // Projects
  listProjects: () => requestJson<ProjectDTO[]>("/api/projects"),
  getProject: (projectId: string) =>
    requestJson<ProjectDetailDTO>(`/api/projects/${encodeURIComponent(projectId)}`),
  createProject: (body: ProjectCreateRequest) =>
    requestJson<ProjectDetailDTO>("/api/projects", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  // Messages
  listMessages: (projectId: string) =>
    requestJson<MessageDTO[]>(`/api/projects/${encodeURIComponent(projectId)}/messages`),

  // Script
  getScript: (projectId: string) =>
    requestJson<ScriptVersionDTO>(`/api/projects/${encodeURIComponent(projectId)}/script`),
  saveScript: (projectId: string, body: ScriptSaveRequest) =>
    requestJson<ScriptVersionDTO>(`/api/projects/${encodeURIComponent(projectId)}/script`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  approveScript: (projectId: string) =>
    requestJson<ProjectDetailDTO>(`/api/projects/${encodeURIComponent(projectId)}/script/approve`, {
      method: "POST",
    }),

  // Project Footage Verify & Manifest
  getProjectFootage: (projectId: string) =>
    requestJson<SceneFootageDTO[]>(`/api/projects/${encodeURIComponent(projectId)}/footage`),
  searchBatchFootage: (projectId: string, options?: FootageBatchSearchOptions) =>
    requestJson<FootageBatchSearchResponse>(
      `/api/projects/${encodeURIComponent(projectId)}/footage/search-batch`,
      {
        method: "POST",
        body: JSON.stringify(options ?? {}),
      },
    ),
  searchSingleScene: (projectId: string, sceneId: string, body: SceneSingleSearchRequest) =>
    requestJson<SceneSearchResult>(
      `/api/projects/${encodeURIComponent(projectId)}/scenes/${encodeURIComponent(sceneId)}/search`,
      {
        method: "POST",
        body: JSON.stringify(body),
      },
    ),
  aiGenMockScene: (projectId: string, sceneId: string, body?: AiGenMockRequest) =>
    requestJson<SceneFootageDTO>(
      `/api/projects/${encodeURIComponent(projectId)}/scenes/${encodeURIComponent(sceneId)}/ai-gen-mock`,
      {
        method: "POST",
        body: JSON.stringify(body ?? {}),
      },
    ),
  approveFootage: (projectId: string) =>
    requestJson<ManifestDTO>(`/api/projects/${encodeURIComponent(projectId)}/footage/approve`, {
      method: "POST",
    }),
  getManifest: (projectId: string) =>
    requestJson<ManifestDTO>(`/api/projects/${encodeURIComponent(projectId)}/manifest`),

  // --- MVP 2: Verify Page v2 (TDD §9, §10.6, §11.2) ---
  /** Poll prefetch coverage + per-scene `SearchResult` until every scene is covered. */
  getCandidates: (projectId: string) =>
    requestJson<PrefetchStatusResponse>(
      `/api/projects/${encodeURIComponent(projectId)}/footage/candidates`,
    ),
  /** `profile="verify"` returns `202` (async prefetch); `profile="probe"` returns `200`. */
  prefetchProjectFootage: (
    projectId: string,
    profile: "probe" | "verify" = "verify",
  ) =>
    requestJson<SearchBatchV2Response>(
      `/api/projects/${encodeURIComponent(projectId)}/footage/prefetch`,
      {
        method: "POST",
        body: JSON.stringify({ profile }),
      },
    ),
  /** Manual search for one scene; `options.signal` aborts the previous keystroke's request. */
  searchSceneFootage: (
    projectId: string,
    sceneId: string,
    body: SearchRequest,
    options?: { signal?: AbortSignal },
  ) =>
    requestJson<SearchResult>(
      `/api/projects/${encodeURIComponent(projectId)}/scenes/${encodeURIComponent(sceneId)}/footage/search`,
      {
        method: "POST",
        body: JSON.stringify(body),
        signal: options?.signal,
      },
    ),
  selectSceneFootage: (projectId: string, sceneId: string, body: SceneSelectionRequest) =>
    requestJson<SceneFootageDTO>(
      `/api/projects/${encodeURIComponent(projectId)}/scenes/${encodeURIComponent(sceneId)}/footage/select`,
      {
        method: "POST",
        body: JSON.stringify(body),
      },
    ),
  sendFootageFeedback: (body: SearchFeedback) =>
    requestJson<FootageFeedbackResponse>("/api/footage/feedback", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  // Footage Library
  listFootage: (params?: FootageListParams) => {
    const qs = new URLSearchParams();
    if (params?.status) qs.set("status", params.status);
    if (params?.orientation) qs.set("orientation", params.orientation);
    if (params?.index_status) qs.set("index_status", params.index_status);
    if (params?.needs_review !== undefined) {
      qs.set("needs_review", String(params.needs_review));
    }
    if (params?.metadata_suspect !== undefined) {
      qs.set("metadata_suspect", String(params.metadata_suspect));
    }
    if (params?.completeness_lt !== undefined) {
      qs.set("completeness_lt", String(params.completeness_lt));
    }
    if (params?.shot_type) qs.set("shot_type", params.shot_type);
    if (params?.mood) qs.set("mood", params.mood);
    if (params?.topic_tag) qs.set("topic_tag", params.topic_tag);
    if (params?.limit !== undefined) qs.set("limit", String(params.limit));
    if (params?.offset !== undefined) qs.set("offset", String(params.offset));
    const query = qs.toString();
    return requestJson<FootageListResponse>(`/api/footage${query ? `?${query}` : ""}`);
  },
  getFootage: (footageId: string) =>
    requestJson<FootageItemDTO>(`/api/footage/${encodeURIComponent(footageId)}`),
  uploadFootage: (file: File, metadata: FootageMetadataV0) => {
    const form = new FormData();
    form.append("file", file);
    form.append("metadata", JSON.stringify(metadata));
    return requestJson<FootageItemDTO>("/api/footage", {
      method: "POST",
      body: form,
    });
  },
  patchFootageMetadata: (footageId: string, body: FootageMetadataPatchRequest) =>
    requestJson<FootageItemDTO>(`/api/footage/${encodeURIComponent(footageId)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  searchLibraryFootage: (body: SceneSingleSearchRequest) =>
    requestJson<SceneSearchResult>("/api/footage/search", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  // --- MVP 2: Footage Library v2 ---
  getDescriptor: (footageId: string) =>
    requestJson<FootageDescriptorV2>(
      `/api/footage/${encodeURIComponent(footageId)}/descriptor`,
    ),
  putDescriptor: (footageId: string, body: FootageDescriptorV2 | FootageMetadataV0) =>
    requestJson<FootageItemDTO>(
      `/api/footage/${encodeURIComponent(footageId)}/descriptor`,
      {
        method: "PUT",
        body: JSON.stringify(body),
      },
    ),
  canonicalize: (footageId: string, body: CanonicalizeRequest) =>
    requestJson<CanonicalizeResponse>(
      `/api/footage/${encodeURIComponent(footageId)}/canonicalize`,
      {
        method: "POST",
        body: JSON.stringify(body),
      },
    ),
  triggerReindex: (body: ReindexScope) =>
    requestJson<ReindexRunDTO>("/api/footage/reindex", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  getReindexRun: (runId: string) =>
    requestJson<ReindexRunDTO>(`/api/footage/reindex/${encodeURIComponent(runId)}`),
  searchFootageEngine: (
    body: SearchRequest,
    options?: { signal?: AbortSignal; fastRaw?: boolean },
  ) =>
    requestJson<SearchResult>("/api/footage/search", {
      method: "POST",
      body: JSON.stringify({ ...body, fast_raw: options?.fastRaw ?? body.fast_raw }),
      signal: options?.signal,
    }),
};

export interface FootageListParams {
  status?: FootageStatus | "";
  orientation?: Orientation | "";
  index_status?: IndexStatus | "";
  needs_review?: boolean;
  metadata_suspect?: boolean;
  completeness_lt?: number;
  shot_type?: ShotType | "";
  mood?: MoodType | "";
  topic_tag?: string;
  limit?: number;
  offset?: number;
}

export type { SearchMode, SearchProfileName };
