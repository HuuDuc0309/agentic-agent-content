import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  Film,
  FolderPlus,
  RefreshCw,
  Search,
  Video,
  Wand2,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "@/api/client";
import type {
  Candidate,
  FootageQueryV0,
  SceneFootageDTO,
  SceneItem,
  SceneVisualQueryV2,
  SearchFilters,
  SearchMode,
  SearchRequest,
  SearchResult,
} from "@/api/types";
import { SelectionSourceBadge } from "@/components/StatusBadge";
import { WorkflowStepper } from "@/components/WorkflowStepper";
import { Alert } from "@/components/ui/Alert";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { Spinner } from "@/components/ui/Spinner";
import { CandidateCard } from "@/components/verify/CandidateCard";
import { emptyFilters } from "@/components/verify/ChipFilterPanel";
import {
  CoverageStatusBadge,
  topCandidateTitle,
  whyWeak,
} from "@/components/verify/CoverageStatusBadge";
import {
  ManualSearchPanel,
  type ManualSearchInput,
} from "@/components/verify/ManualSearchPanel";
import { emptyV2Query } from "@/components/verify/ParsedQueryEditor";
import { formatDuration } from "@/lib/utils";

const CANDIDATE_POLL_MS = 2000;
const SMART_OFF_DEBOUNCE_MS = 800;
const DEFAULT_TOP_K = 6;

interface SceneSearchState {
  raw: SearchResult | null;
  full: SearchResult | null;
  pendingResult: SearchResult | null;
  pending: boolean;
  rawPending: boolean;
  error: string | null;
  mode: SearchMode;
  text: string | null;
  query: SceneVisualQueryV2 | null;
}

function initialSearchState(): SceneSearchState {
  return {
    raw: null,
    full: null,
    pendingResult: null,
    pending: false,
    rawPending: false,
    error: null,
    mode: "structured",
    text: null,
    query: null,
  };
}

/** MVP 1 scenes may still carry `FootageQueryV0`; Verify v2 always edits v0.2. */
export function toV2Query(query: SceneVisualQueryV2 | FootageQueryV0): SceneVisualQueryV2 {
  if (query.schema_version === "0.2") return query;
  return emptyV2Query({
    visual: query.visual,
    keywords: query.keywords,
    min_duration_s: query.min_duration_s,
    orientation: query.orientation,
  });
}

export function candidateWarningReasons(
  candidate: Candidate | null,
  coverage: string,
): string[] {
  const reasons: string[] = [];
  if (!candidate) {
    reasons.push("Không còn trong kết quả tìm kiếm hiện tại");
  } else {
    if (candidate.verdict === "partial") reasons.push("Verdict: Gần đúng (weak)");
    if (candidate.flags.includes("needs_review")) reasons.push("Metadata cần rà soát");
    if (candidate.flags.includes("too_short")) reasons.push("Clip quá ngắn so với scene");
  }
  if (coverage === "weak") reasons.push("Độ phủ kho: Weak");
  return reasons;
}

export function FootageVerifyPage() {
  const { id: projectId = "" } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const projectQuery = useQuery({
    queryKey: ["project", projectId],
    queryFn: () => api.getProject(projectId),
    enabled: Boolean(projectId),
  });

  const scriptQuery = useQuery({
    queryKey: ["script", projectId],
    queryFn: () => api.getScript(projectId),
    enabled: Boolean(projectId),
  });

  const footageSelectionQuery = useQuery({
    queryKey: ["project-footage", projectId],
    queryFn: () => api.getProjectFootage(projectId),
    enabled: Boolean(projectId),
  });

  const scenes = useMemo<SceneItem[]>(
    () => scriptQuery.data?.data.scenes ?? [],
    [scriptQuery.data],
  );

  const candidatesQuery = useQuery({
    queryKey: ["candidates", projectId],
    queryFn: () => api.getCandidates(projectId),
    enabled: Boolean(projectId) && scenes.length > 0,
    refetchInterval: (query) => {
      const data = query.state.data;
      if (!data) return CANDIDATE_POLL_MS;
      const covered = Object.keys(data.results).length;
      const total = scenes.length || data.total_scenes;
      if (data.ready) return false;
      return covered < total ? CANDIDATE_POLL_MS : false;
    },
  });

  const [selectedSceneId, setSelectedSceneId] = useState<string>("");
  const [searchStates, setSearchStates] = useState<Record<string, SceneSearchState>>({});
  const [manualVisual, setManualVisual] = useState<Record<string, string>>({});
  const [manualKeywords, setManualKeywords] = useState<Record<string, string[]>>({});
  const [manualFilters, setManualFilters] = useState<Record<string, SearchFilters>>({});
  const [smartByScene, setSmartByScene] = useState<Record<string, boolean>>({});
  const [excludedByScene, setExcludedByScene] = useState<Record<string, string[]>>({});
  const [markedMissing, setMarkedMissing] = useState<Record<string, boolean>>({});
  const [topK, setTopK] = useState(DEFAULT_TOP_K);
  const [actionError, setActionError] = useState<string | null>(null);
  const [approveDialogOpen, setApproveDialogOpen] = useState(false);

  const searchControllers = useRef<Record<string, AbortController>>({});
  const hoveringRef = useRef(false);
  const lastDebouncedText = useRef<Record<string, string>>({});

  const activeScene = useMemo(
    () => scenes.find((scene) => scene.scene_id === selectedSceneId) ?? scenes[0] ?? null,
    [scenes, selectedSceneId],
  );

  const selectionByScene = useMemo(() => {
    const map = new Map<string, SceneFootageDTO>();
    for (const item of footageSelectionQuery.data ?? []) {
      map.set(item.scene_id, item);
    }
    return map;
  }, [footageSelectionQuery.data]);

  const prefetchResults = candidatesQuery.data?.results ?? {};

  /** `pendingResult` keeps the order stable under the cursor; `raw` shows first. */
  const effectiveResult = (sceneId: string): SearchResult | null => {
    const state = searchStates[sceneId];
    const fallback = state?.full ?? prefetchResults[sceneId] ?? null;
    if (!state) return fallback;
    if (state.pendingResult) return fallback;
    if (state.rawPending && state.raw) return state.raw;
    return fallback;
  };

  const activeState = activeScene ? searchStates[activeScene.scene_id] : undefined;
  const activeResult = activeScene ? effectiveResult(activeScene.scene_id) : null;
  const activeExcluded = activeScene ? excludedByScene[activeScene.scene_id] ?? [] : [];
  const activeCandidates = (activeResult?.candidates ?? []).filter(
    (candidate) => !activeExcluded.includes(candidate.footage_id),
  );
  const activeSelection = activeScene
    ? selectionByScene.get(activeScene.scene_id) ?? null
    : null;

  const activeText = activeScene
    ? manualVisual[activeScene.scene_id] ?? activeScene.footage_query.visual
    : "";
  const activeKeywords = activeScene
    ? manualKeywords[activeScene.scene_id] ?? toV2Query(activeScene.footage_query).keywords
    : [];
  const activeFilters = activeScene
    ? manualFilters[activeScene.scene_id] ?? emptyFilters()
    : emptyFilters();
  const activeSmart = activeScene ? smartByScene[activeScene.scene_id] ?? true : true;

  const indexStale = Boolean(
    candidatesQuery.data?.results_index_epoch != null &&
      candidatesQuery.data.results_index_epoch !== candidatesQuery.data.current_index_epoch,
  );

  const updateSearchState = (
    sceneId: string,
    patch: (prev: SceneSearchState) => Partial<SceneSearchState>,
  ) => {
    setSearchStates((prev) => {
      const current = prev[sceneId] ?? initialSearchState();
      return { ...prev, [sceneId]: { ...current, ...patch(current) } };
    });
  };

  const buildSearchRequest = (
    scene: SceneItem,
    input: ManualSearchInput,
    options: {
      mode: SearchMode;
      text: string | null;
      query: SceneVisualQueryV2 | null;
      seedFootageId?: string | null;
      fastRaw: boolean;
    },
  ): SearchRequest => ({
    schema_version: "0.2",
    mode: options.mode,
    text: options.text,
    query: options.query,
    seed_footage_id: options.seedFootageId ?? null,
    context: {
      project_id: projectId,
      scene_id: scene.scene_id,
      narration: scene.narration,
      est_duration_s: scene.est_duration_s,
    },
    filters: {
      ...input.filters,
      exclude_footage_ids: excludedByScene[scene.scene_id] ?? [],
    },
    profile: "manual",
    top_k: input.topK,
    explain: true,
    fast_raw: options.fastRaw,
    smart: input.smart,
  });

  const runManualSearch = async (
    scene: SceneItem,
    input: ManualSearchInput,
    override?: {
      mode: SearchMode;
      text: string | null;
      query: SceneVisualQueryV2 | null;
      seedFootageId?: string | null;
    },
  ) => {
    const sceneId = scene.scene_id;
    searchControllers.current[sceneId]?.abort();
    const controller = new AbortController();
    searchControllers.current[sceneId] = controller;

    let mode: SearchMode;
    let text: string | null = null;
    let query: SceneVisualQueryV2 | null = null;

    if (override) {
      mode = override.mode;
      text = override.text;
      query = override.query;
    } else if (input.queryOverride) {
      mode = "structured";
      query = input.queryOverride;
    } else if (input.level === "simple" && input.visual.trim().length >= 3) {
      mode = "free_text";
      text = input.visual.trim();
    } else {
      mode = "structured";
      query = emptyV2Query({ visual: input.visual, keywords: input.keywords });
    }

    if (mode === "structured" && query && query.visual.trim().length < 10) {
      setActionError("Query structured cần visual tối thiểu 10 ký tự (tiếng Anh).");
      return;
    }
    if (mode === "free_text" && (text ?? "").length < 3) {
      setActionError("Nhập câu tìm tối thiểu 3 ký tự.");
      return;
    }

    const isLive = () => searchControllers.current[sceneId] === controller;
    const twoStep = mode === "free_text";

    updateSearchState(sceneId, (prev) => ({
      error: null,
      pending: true,
      rawPending: twoStep,
      raw: twoStep ? null : prev.raw,
      pendingResult: null,
      mode,
      text,
      query,
    }));

    const baseRequest = (fastRaw: boolean) =>
      buildSearchRequest(scene, input, {
        mode,
        text,
        query,
        seedFootageId: override?.seedFootageId ?? null,
        fastRaw,
      });

    if (twoStep) {
      // Stage 1: raw results are shown immediately with *Đang hiểu câu của bạn*.
      void api
        .searchSceneFootage(projectId, sceneId, baseRequest(true), {
          signal: controller.signal,
        })
        .then((rawResult) => {
          if (!isLive()) return;
          if (hoveringRef.current) {
            updateSearchState(sceneId, (prev) => ({
              pendingResult: prev.pendingResult ?? rawResult,
            }));
            return;
          }
          updateSearchState(sceneId, () => ({ raw: rawResult }));
        })
        .catch((error: unknown) => {
          if (!isLive() || controller.signal.aborted) return;
          updateSearchState(sceneId, () => ({
            error: error instanceof Error ? error.message : "Không chạy được tìm thô.",
          }));
        });
    }

    // Stage 2: full pipeline (`fast_raw=false`).
    try {
      const result = await api.searchSceneFootage(projectId, sceneId, baseRequest(false), {
        signal: controller.signal,
      });
      if (!isLive()) return;
      if (hoveringRef.current) {
        updateSearchState(sceneId, () => ({
          pendingResult: result,
          pending: false,
          rawPending: false,
        }));
        return;
      }
      updateSearchState(sceneId, () => ({
        full: result,
        pendingResult: null,
        pending: false,
        rawPending: false,
      }));
    } catch (error) {
      if (!isLive() || controller.signal.aborted) return;
      updateSearchState(sceneId, () => ({
        pending: false,
        rawPending: false,
        error: error instanceof Error ? error.message : "Không chạy được tìm kiếm.",
      }));
    }
  };

  const rerunStructured = (scene: SceneItem, query: SceneVisualQueryV2) => {
    void runManualSearch(
      scene,
      {
        level: "advanced",
        visual: query.visual,
        keywords: query.keywords,
        filters: manualFilters[scene.scene_id] ?? emptyFilters(),
        smart: smartByScene[scene.scene_id] ?? true,
        topK,
      },
      { mode: "structured", text: null, query },
    );
  };

  const moreLikeThis = (scene: SceneItem, candidate: Candidate) => {
    void runManualSearch(
      scene,
      {
        level: "simple",
        visual: manualVisual[scene.scene_id] ?? scene.footage_query.visual,
        keywords: [],
        filters: manualFilters[scene.scene_id] ?? emptyFilters(),
        smart: smartByScene[scene.scene_id] ?? true,
        topK,
      },
      { mode: "more_like_this", text: null, query: null, seedFootageId: candidate.footage_id },
    );
  };

  // Smart OFF: sparse-only search, debounced 800 ms after the operator stops typing.
  useEffect(() => {
    if (!activeScene || activeSmart) return;
    const sceneId = activeScene.scene_id;
    const text = activeText.trim();
    if (text.length < 3) return;
    if (lastDebouncedText.current[sceneId] === text) return;
    const timer = window.setTimeout(() => {
      lastDebouncedText.current[sceneId] = text;
      void runManualSearch(activeScene, {
        level: "simple",
        visual: text,
        keywords: activeKeywords,
        filters: manualFilters[sceneId] ?? emptyFilters(),
        smart: false,
        topK,
      });
    }, SMART_OFF_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
    // `runManualSearch` is intentionally read through the closure at fire time.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeSmart, activeText, activeScene?.scene_id]);

  const prefetchMutation = useMutation({
    mutationFn: () => api.prefetchProjectFootage(projectId, "verify"),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["candidates", projectId] });
      setActionError(null);
    },
  });

  const selectMutation = useMutation({
    mutationFn: ({
      sceneId,
      body,
    }: {
      sceneId: string;
      body: Parameters<typeof api.selectSceneFootage>[2];
    }) => api.selectSceneFootage(projectId, sceneId, body),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["project-footage", projectId] });
      queryClient.invalidateQueries({ queryKey: ["project", projectId] });
      setActionError(null);
    },
  });

  const rejectMutation = useMutation({
    mutationFn: ({
      sceneId,
      result,
      candidate,
      mode,
    }: {
      sceneId: string;
      result: SearchResult;
      candidate: Candidate;
      mode: SearchMode;
    }) =>
      api.sendFootageFeedback({
        request_id: result.request_id,
        project_id: projectId,
        scene_id: sceneId,
        feedback_type: "marked_irrelevant",
        mode,
        chosen_footage_id: null,
        rank_of_chosen: null,
        rejected_footage_ids: [candidate.footage_id],
        raw_text: null,
      }),
    onSuccess: (_data, variables) => {
      setExcludedByScene((prev) => ({
        ...prev,
        [variables.sceneId]: [...(prev[variables.sceneId] ?? []), variables.candidate.footage_id],
      }));
    },
  });

  const markMissingMutation = useMutation({
    mutationFn: ({
      sceneId,
      requestId,
      mode,
    }: {
      sceneId: string;
      requestId: string;
      mode: SearchMode;
    }) =>
      api.sendFootageFeedback({
        request_id: requestId,
        project_id: projectId,
        scene_id: sceneId,
        feedback_type: "marked_missing",
        mode,
        chosen_footage_id: null,
        rank_of_chosen: null,
        rejected_footage_ids: [],
        raw_text: null,
      }),
    onSuccess: (_data, variables) => {
      setMarkedMissing((prev) => ({ ...prev, [variables.sceneId]: true }));
    },
  });

  const mockAiMutation = useMutation({
    mutationFn: ({ sceneId, durationS }: { sceneId: string; durationS: number }) =>
      api.aiGenMockScene(projectId, sceneId, { duration_s: durationS }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["project-footage", projectId] });
      queryClient.invalidateQueries({ queryKey: ["project", projectId] });
      setActionError(null);
    },
  });

  const approveMutation = useMutation({
    mutationFn: () => api.approveFootage(projectId),
    onSuccess: (manifest) => {
      queryClient.setQueryData(["manifest", projectId], manifest);
      queryClient.invalidateQueries({ queryKey: ["project", projectId] });
      setApproveDialogOpen(false);
      navigate(`/projects/${projectId}/output`);
    },
  });

  const handleSelectCandidate = (
    scene: SceneItem,
    candidate: Candidate,
    trim: { in_s: number; out_s: number },
    result: SearchResult | null,
    rank: number,
    mode: SearchMode,
  ) => {
    if (trim.out_s <= trim.in_s) {
      setActionError("Thời điểm kết thúc (out_s) phải lớn hơn bắt đầu (in_s).");
      return;
    }
    if (candidate.footage?.duration_s != null && trim.out_s > candidate.footage.duration_s) {
      setActionError(
        `out_s (${trim.out_s}s) vượt quá thời lượng clip (${candidate.footage.duration_s}s).`,
      );
      return;
    }

    setActionError(null);
    selectMutation.mutate({
      sceneId: scene.scene_id,
      body: {
        selection_source: "library",
        footage_id: candidate.footage_id,
        in_s: trim.in_s,
        out_s: trim.out_s,
        selected_rank: rank,
        selection_via: mode,
        search_request_id: result?.request_id ?? null,
        search_snapshot: result
          ? {
              text: searchStates[scene.scene_id]?.text ?? null,
              query: searchStates[scene.scene_id]?.query ?? null,
              coverage: result.coverage,
              top_footage_ids: result.candidates.slice(0, 5).map((item) => item.footage_id),
              index_epoch: result.index_epoch,
            }
          : null,
      },
    });
  };

  const selectedCount = scenes.filter((scene) => selectionByScene.has(scene.scene_id)).length;
  const allSelected = scenes.length > 0 && selectedCount === scenes.length;

  const approveWarnings = useMemo(() => {
    const rows: Array<{ scene: SceneItem; title: string; reasons: string[] }> = [];
    for (const scene of scenes) {
      const selection = selectionByScene.get(scene.scene_id);
      if (!selection || selection.selection_source !== "library" || !selection.footage_id) {
        continue;
      }
      const state = searchStates[scene.scene_id];
      const result = state?.full ?? prefetchResults[scene.scene_id] ?? null;
      const candidate =
        result?.candidates.find((item) => item.footage_id === selection.footage_id) ?? null;
      const reasons = candidateWarningReasons(candidate, result?.coverage ?? "good");
      if (reasons.length === 0) continue;
      rows.push({
        scene,
        title:
          candidate?.footage?.descriptor?.original?.title ||
          candidate?.footage?.metadata.title ||
          selection.footage_id,
        reasons,
      });
    }
    return rows;
  }, [scenes, selectionByScene, searchStates, prefetchResults]);

  const project = projectQuery.data?.project;
  const topic = projectQuery.data?.topic;

  if (projectQuery.isLoading || scriptQuery.isLoading || footageSelectionQuery.isLoading) {
    return (
      <div className="flex justify-center py-16">
        <Spinner label="Đang tải danh sách scene & footage..." />
      </div>
    );
  }

  if (projectQuery.error || scriptQuery.error || footageSelectionQuery.error) {
    return (
      <Alert error={projectQuery.error ?? scriptQuery.error ?? footageSelectionQuery.error} />
    );
  }

  const activeMissingTerms = activeResult?.missing_terms ?? [];
  const activeSearchMode = activeState?.mode ?? "structured";

  return (
    <div className="space-y-4">
      <WorkflowStepper activeStep="footage" project={project} topicName={topic?.name} />

      {indexStale ? (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900"
        >
          <span className="flex items-center gap-1.5 font-semibold">
            <AlertTriangle className="h-4 w-4" />
            Kho đã thay đổi, làm mới
            <span className="font-normal">
              (index_epoch {candidatesQuery.data?.results_index_epoch} →{" "}
              {candidatesQuery.data?.current_index_epoch})
            </span>
          </span>
          <Button
            size="sm"
            variant="outline"
            onClick={() => prefetchMutation.mutate()}
            disabled={prefetchMutation.isPending}
          >
            <RefreshCw className="h-3.5 w-3.5" />
            {prefetchMutation.isPending ? "Đang làm mới..." : "Làm mới gợi ý"}
          </Button>
        </div>
      ) : null}

      {/* Action Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-xs">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="font-semibold text-slate-800">
            Tiến độ chọn clip: {selectedCount}/{scenes.length} scenes
          </span>
          {allSelected ? (
            <Badge tone="emerald">Đủ 100% — Sẵn sàng Approve</Badge>
          ) : (
            <Badge tone="amber">Còn {scenes.length - selectedCount} scene chưa chọn</Badge>
          )}
          {approveWarnings.length > 0 ? (
            <Badge tone="rose">{approveWarnings.length} scene cần cảnh báo</Badge>
          ) : null}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => prefetchMutation.mutate()}
            disabled={prefetchMutation.isPending || scenes.length === 0}
          >
            <Search className="h-3.5 w-3.5" />
            {prefetchMutation.isPending ? "Đang tìm gợi ý..." : "Tìm gợi ý từ kho (prefetch)"}
          </Button>
          <Button
            variant="success"
            size="sm"
            disabled={!allSelected || approveMutation.isPending}
            onClick={() => {
              if (approveWarnings.length > 0) {
                setApproveDialogOpen(true);
                return;
              }
              approveMutation.mutate();
            }}
            title={
              allSelected
                ? "Duyệt toàn bộ footage và tạo ProductionManifest"
                : "Cần chọn footage cho tất cả scenes trước khi Approve"
            }
          >
            <CheckCircle2 className="h-3.5 w-3.5" />
            {approveMutation.isPending ? "Đang tạo Manifest..." : "Duyệt Footage & Xuất Manifest"}
          </Button>
        </div>
      </div>

      {actionError ? (
        <Alert variant="error" message={actionError} onDismiss={() => setActionError(null)} />
      ) : null}
      {candidatesQuery.error ? (
        <Alert
          variant="warning"
          message="Không tải được gợi ý prefetch. Bấm 'Tìm gợi ý từ kho' để thử lại."
        />
      ) : null}
      {activeState?.error ? <Alert variant="error" message={activeState.error} /> : null}
      {selectMutation.error ? <Alert error={selectMutation.error} /> : null}
      {rejectMutation.error ? <Alert error={rejectMutation.error} /> : null}
      {markMissingMutation.error ? <Alert error={markMissingMutation.error} /> : null}
      {prefetchMutation.error ? <Alert error={prefetchMutation.error} /> : null}
      {mockAiMutation.error ? <Alert error={mockAiMutation.error} /> : null}
      {approveMutation.error ? <Alert error={approveMutation.error} /> : null}

      {scenes.length === 0 ? (
        <EmptyState
          icon={<Film className="h-10 w-10" />}
          title="Kịch bản chưa có scene nào"
          description="Hãy quay lại bước Scripting để tạo và duyệt scenes trước khi tìm footage."
          action={
            <Link to={`/projects/${projectId}/script`}>
              <Button>Quay lại Scripting</Button>
            </Link>
          }
        />
      ) : (
        <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-12">
          {/* LEFT: Scene list with Good / Weak / Missing badges */}
          <Card className="lg:col-span-4">
            <CardHeader className="py-3">
              <CardTitle className="text-sm">Danh sách Scenes ({scenes.length})</CardTitle>
              <CardDescription>
                Badge Good / Weak / Missing kèm top-1 và lý do yếu
                {candidatesQuery.data ? (
                  <span>
                    {" "}
                    • {candidatesQuery.data.completed_scenes}/
                    {candidatesQuery.data.total_scenes} đã có gợi ý
                  </span>
                ) : null}
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-2 p-3">
              {scenes.map((scene) => {
                const selection = selectionByScene.get(scene.scene_id);
                const result = effectiveResult(scene.scene_id);
                const isSelected = activeScene?.scene_id === scene.scene_id;
                const tooltipWeak = result ? whyWeak(result.coverage, result.missing_terms) : "";

                return (
                  <button
                    key={scene.scene_id}
                    type="button"
                    onClick={() => setSelectedSceneId(scene.scene_id)}
                    className={`w-full cursor-pointer space-y-1.5 rounded-lg border p-3 text-left transition-colors ${
                      isSelected
                        ? "border-indigo-500 bg-indigo-50/70"
                        : "border-slate-200 bg-white hover:bg-slate-50"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex min-w-0 items-center gap-1.5">
                        <span className="flex h-5 w-5 items-center justify-center rounded bg-slate-100 text-[11px] font-bold text-slate-700">
                          {scene.order}
                        </span>
                        <span className="truncate text-xs font-semibold text-slate-900">
                          {scene.role || scene.scene_id}
                        </span>
                        <span className="text-[11px] text-slate-400">
                          ({formatDuration(scene.est_duration_s)})
                        </span>
                      </div>
                      {selection ? (
                        <SelectionSourceBadge source={selection.selection_source} />
                      ) : (
                        <Badge tone="neutral">Chưa chọn</Badge>
                      )}
                    </div>

                    <p className="line-clamp-2 text-xs text-slate-600">{scene.narration}</p>

                    <div className="flex items-center justify-between gap-2 pt-0.5">
                      <span className="truncate text-[10px] text-slate-400">
                        {scene.footage_query.visual}
                      </span>
                      {result ? (
                        <CoverageStatusBadge
                          coverage={result.coverage}
                          topTitle={topCandidateTitle(result)}
                          whyWeakText={tooltipWeak}
                        />
                      ) : (
                        <Badge tone="neutral">Chưa có gợi ý</Badge>
                      )}
                    </div>
                    {markedMissing[scene.scene_id] ? (
                      <p className="text-[10px] font-medium text-rose-600">
                        Đã đánh dấu scene thiếu
                      </p>
                    ) : null}
                  </button>
                );
              })}
            </CardContent>
          </Card>

          {/* RIGHT: query + manual search + candidates */}
          {activeScene ? (
            <div className="space-y-4 lg:col-span-8">
              <Card>
                <CardHeader className="py-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <CardTitle className="text-sm">
                        Scene {activeScene.order}: {activeScene.role || activeScene.scene_id}
                      </CardTitle>
                      <CardDescription>
                        Mục tiêu {formatDuration(activeScene.est_duration_s)} •{" "}
                        {activeScene.narration}
                      </CardDescription>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      {activeResult ? (
                        <CoverageStatusBadge
                          coverage={activeResult.coverage}
                          topTitle={topCandidateTitle(activeResult)}
                          whyWeakText={whyWeak(activeResult.coverage, activeResult.missing_terms)}
                        />
                      ) : null}
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() =>
                          mockAiMutation.mutate({
                            sceneId: activeScene.scene_id,
                            durationS: activeScene.est_duration_s,
                          })
                        }
                        disabled={mockAiMutation.isPending}
                      >
                        <Wand2 className="h-3.5 w-3.5 text-violet-600" />
                        {mockAiMutation.isPending ? "Đang gắn Mock..." : "Mock AI Gen"}
                      </Button>
                    </div>
                  </div>
                </CardHeader>

                <CardContent className="space-y-4">
                  {activeSelection ? (
                    <div className="space-y-1 rounded-lg border border-emerald-200 bg-emerald-50/70 p-3 text-xs">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2 font-semibold text-emerald-900">
                          <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                          <span>Đang chọn cho scene này:</span>
                          <SelectionSourceBadge source={activeSelection.selection_source} />
                        </div>
                        <span className="font-mono text-[11px] text-emerald-800">
                          Trim: {activeSelection.in_s}s → {activeSelection.out_s}s
                        </span>
                      </div>
                      <div className="break-all font-mono text-[11px] text-emerald-700">
                        {activeSelection.asset_uri}
                      </div>
                    </div>
                  ) : null}

                  <ManualSearchPanel
                    key={activeScene.scene_id}
                    sceneId={activeScene.scene_id}
                    visual={activeText}
                    keywords={activeKeywords}
                    filters={activeFilters}
                    smart={activeSmart}
                    topK={topK}
                    onSmartChange={(next) =>
                      setSmartByScene((prev) => ({ ...prev, [activeScene.scene_id]: next }))
                    }
                    onFiltersChange={(next) =>
                      setManualFilters((prev) => ({ ...prev, [activeScene.scene_id]: next }))
                    }
                    onTopKChange={setTopK}
                    onVisualChange={(next) =>
                      setManualVisual((prev) => ({ ...prev, [activeScene.scene_id]: next }))
                    }
                    onKeywordsChange={(next) =>
                      setManualKeywords((prev) => ({ ...prev, [activeScene.scene_id]: next }))
                    }
                    onSearch={(input) => void runManualSearch(activeScene, input)}
                    searchPending={activeState?.pending ?? false}
                    rawPending={activeState?.rawPending ?? false}
                    result={activeResult}
                    onRerunStructured={(query) => rerunStructured(activeScene, query)}
                    rerunPending={activeState?.pending ?? false}
                  />
                </CardContent>
              </Card>

              <Card>
                <CardHeader className="py-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <CardTitle className="flex items-center gap-2 text-sm">
                      <Video className="h-4 w-4 text-indigo-600" />
                      Ứng viên cho scene
                      {activeResult ? (
                        <Badge tone="neutral">
                          {activeResult.candidates.length} clip • {activeResult.latency_ms} ms
                        </Badge>
                      ) : null}
                    </CardTitle>
                    {activeState?.pendingResult ? (
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => {
                          const pending = activeState.pendingResult;
                          if (!pending) return;
                          updateSearchState(activeScene.scene_id, () => ({
                            full: pending,
                            pendingResult: null,
                          }));
                        }}
                      >
                        <RefreshCw className="h-3.5 w-3.5" />
                        Cập nhật kết quả
                      </Button>
                    ) : null}
                  </div>
                </CardHeader>

                <CardContent>
                  {!activeResult ? (
                    <EmptyState
                      icon={<Search className="h-8 w-8" />}
                      title="Chưa có gợi ý cho scene này"
                      description="Chạy prefetch để lấy gợi ý từ kho, hoặc gõ câu tìm tay phía trên rồi Enter."
                      action={
                        <Button
                          size="sm"
                          onClick={() => prefetchMutation.mutate()}
                          disabled={prefetchMutation.isPending}
                        >
                          <Search className="h-3.5 w-3.5" />
                          Tìm gợi ý từ kho
                        </Button>
                      }
                    />
                  ) : activeCandidates.length === 0 ? (
                    <EmptyState
                      icon={<AlertTriangle className="h-8 w-8" />}
                      title="Kho có vẻ chưa có cảnh này"
                      description={
                        activeMissingTerms.length > 0
                          ? `Thiếu khái niệm: ${activeMissingTerms.join(", ")}`
                          : "Không còn ứng viên sau khi lọc. Thử nới chip hoặc thêm clip mới."
                      }
                      action={
                        <div className="flex flex-wrap items-center justify-center gap-2">
                          {activeMissingTerms.length > 0 ? (
                            <div className="flex flex-wrap gap-1">
                              {activeMissingTerms.map((term) => (
                                <Badge key={term} tone="rose">
                                  {term}
                                </Badge>
                              ))}
                            </div>
                          ) : null}
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={
                              markMissingMutation.isPending ||
                              Boolean(markedMissing[activeScene.scene_id])
                            }
                            onClick={() =>
                              markMissingMutation.mutate({
                                sceneId: activeScene.scene_id,
                                requestId: activeResult.request_id,
                                mode: activeSearchMode,
                              })
                            }
                          >
                            <AlertTriangle className="h-3.5 w-3.5" />
                            {markedMissing[activeScene.scene_id]
                              ? "Đã đánh dấu scene thiếu"
                              : "Đánh dấu scene thiếu"}
                          </Button>
                          <Link to="/footage">
                            <Button size="sm">
                              <FolderPlus className="h-3.5 w-3.5" />
                              Thêm clip mới
                            </Button>
                          </Link>
                        </div>
                      }
                    />
                  ) : (
                    <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                      {activeCandidates.map((candidate) => {
                        const index = activeResult.candidates.findIndex(
                          (item) => item.footage_id === candidate.footage_id,
                        );
                        const rank = index >= 0 ? index + 1 : 0;
                        const isCurrentlyChosen =
                          activeSelection?.selection_source === "library" &&
                          activeSelection.footage_id === candidate.footage_id;
                        return (
                          <CandidateCard
                            key={candidate.footage_id}
                            candidate={candidate}
                            rank={rank}
                            targetDurationS={activeScene.est_duration_s}
                            selected={Boolean(isCurrentlyChosen)}
                            selectPending={selectMutation.isPending}
                            onHoverChange={(hovering) => {
                              hoveringRef.current = hovering;
                            }}
                            onSelect={(item, trim) =>
                              handleSelectCandidate(
                                activeScene,
                                item,
                                trim,
                                activeResult,
                                rank,
                                activeSearchMode,
                              )
                            }
                            onReject={(item) =>
                              rejectMutation.mutate({
                                sceneId: activeScene.scene_id,
                                result: activeResult,
                                candidate: item,
                                mode: activeSearchMode,
                              })
                            }
                            rejectPending={rejectMutation.isPending}
                            onMoreLikeThis={(item) => moreLikeThis(activeScene, item)}
                          />
                        );
                      })}
                    </div>
                  )}
                </CardContent>
              </Card>
            </div>
          ) : null}
        </div>
      )}

      {approveDialogOpen ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="approve-warning-title"
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4"
        >
          <div className="w-full max-w-xl space-y-3 rounded-xl border border-amber-300 bg-white p-5 shadow-xl">
            <h2
              id="approve-warning-title"
              className="flex items-center gap-2 text-sm font-semibold text-amber-900"
            >
              <AlertTriangle className="h-4 w-4" />
              Cảnh báo trước khi xuất Manifest ({approveWarnings.length} scene)
            </h2>
            <p className="text-xs text-slate-600">
              Một số clip đã chọn là <code>weak</code>, <code>needs_review</code> hoặc{" "}
              <code>too_short</code>. Bạn vẫn có thể xuất Manifest, nhưng nên rà lại các scene sau:
            </p>
            <ul aria-label="Danh sách scene cảnh báo" className="max-h-64 space-y-1.5 overflow-y-auto">
              {approveWarnings.map((row) => (
                <li
                  key={row.scene.scene_id}
                  className="rounded-md border border-amber-200 bg-amber-50/70 px-2.5 py-1.5 text-[11px]"
                >
                  <span className="font-semibold text-slate-900">
                    Scene {row.scene.order}: {row.title}
                  </span>
                  <span className="ml-1 text-slate-600">{row.reasons.join(" • ")}</span>
                </li>
              ))}
            </ul>
            <div className="flex justify-end gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => setApproveDialogOpen(false)}
                disabled={approveMutation.isPending}
              >
                Quay lại rà soát
              </Button>
              <Button
                variant="success"
                size="sm"
                onClick={() => approveMutation.mutate()}
                disabled={approveMutation.isPending}
              >
                <CheckCircle2 className="h-3.5 w-3.5" />
                {approveMutation.isPending ? "Đang tạo Manifest..." : "Vẫn xuất Manifest"}
              </Button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}