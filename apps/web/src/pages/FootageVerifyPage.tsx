import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  Film,
  Search,
  Sparkles,
  Video,
  Wand2,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "@/api/client";
import type {
  FootageCandidate,
  FootageQueryV0,
  Orientation,
  SceneFootageDTO,
  SceneSearchResult,
  SceneVisualQueryV2,
} from "@/api/types";
import { CoverageBadge, SelectionSourceBadge } from "@/components/StatusBadge";
import { WorkflowStepper } from "@/components/WorkflowStepper";
import { Alert } from "@/components/ui/Alert";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { Input } from "@/components/ui/Input";
import { Label } from "@/components/ui/Label";
import { Select } from "@/components/ui/Select";
import { Spinner } from "@/components/ui/Spinner";
import { formatDuration, parseTagsInput } from "@/lib/utils";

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

  const scenes = useMemo(
    () => scriptQuery.data?.data.scenes ?? [],
    [scriptQuery.data],
  );

  const [selectedSceneId, setSelectedSceneId] = useState<string>("");
  const [searchResultsMap, setSearchResultsMap] = useState<Record<string, SceneSearchResult>>({});
  const [queryEdits, setQueryEdits] = useState<Record<string, FootageQueryV0 | SceneVisualQueryV2>>(
    {},
  );
  const [trimMap, setTrimMap] = useState<Record<string, { in_s: number; out_s: number }>>({});
  const [actionError, setActionError] = useState<string | null>(null);

  useEffect(() => {
    if (!selectedSceneId && scenes.length > 0 && scenes[0]) {
      setSelectedSceneId(scenes[0].scene_id);
    }
  }, [scenes, selectedSceneId]);

  const selectionByScene = useMemo(() => {
    const map = new Map<string, SceneFootageDTO>();
    for (const item of footageSelectionQuery.data ?? []) {
      map.set(item.scene_id, item);
    }
    return map;
  }, [footageSelectionQuery.data]);

  const activeScene = useMemo(
    () => scenes.find((s) => s.scene_id === selectedSceneId) ?? scenes[0] ?? null,
    [scenes, selectedSceneId],
  );

  const activeQuery: FootageQueryV0 | SceneVisualQueryV2 | null = useMemo(() => {
    if (!activeScene) return null;
    return queryEdits[activeScene.scene_id] ?? activeScene.footage_query;
  }, [activeScene, queryEdits]);

  const activeSelection = activeScene ? selectionByScene.get(activeScene.scene_id) ?? null : null;
  const activeSearchResult = activeScene ? searchResultsMap[activeScene.scene_id] ?? null : null;

  const batchSearchMutation = useMutation({
    mutationFn: () => api.searchBatchFootage(projectId, { top_k: 5 }),
    onSuccess: (res) => {
      const next: Record<string, SceneSearchResult> = {};
      for (const r of res.results) {
        next[r.scene_id] = r;
      }
      setSearchResultsMap((prev) => ({ ...prev, ...next }));
      setActionError(null);
    },
  });

  const singleSearchMutation = useMutation({
    mutationFn: ({
      sceneId,
      query,
    }: {
      sceneId: string;
      query: FootageQueryV0 | SceneVisualQueryV2;
    }) => api.searchSingleScene(projectId, sceneId, { query, top_k: 6 }),
    onSuccess: (res) => {
      setSearchResultsMap((prev) => ({ ...prev, [res.scene_id]: res }));
      setActionError(null);
    },
  });

  const selectClipMutation = useMutation({
    mutationFn: ({
      sceneId,
      footageId,
      in_s,
      out_s,
    }: {
      sceneId: string;
      footageId: string;
      in_s: number;
      out_s: number;
    }) =>
      api.selectSceneFootage(projectId, sceneId, {
        selection_source: "library",
        footage_id: footageId,
        in_s,
        out_s,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["project-footage", projectId] });
      queryClient.invalidateQueries({ queryKey: ["project", projectId] });
      setActionError(null);
    },
  });

  const mockAiMutation = useMutation({
    mutationFn: ({ sceneId, duration_s }: { sceneId: string; duration_s: number }) =>
      api.aiGenMockScene(projectId, sceneId, { duration_s }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["project-footage", projectId] });
      queryClient.invalidateQueries({ queryKey: ["project", projectId] });
      setActionError(null);
    },
  });

  const approveFootageMutation = useMutation({
    mutationFn: () => api.approveFootage(projectId),
    onSuccess: (manifest) => {
      queryClient.setQueryData(["manifest", projectId], manifest);
      queryClient.invalidateQueries({ queryKey: ["project", projectId] });
      navigate(`/projects/${projectId}/output`);
    },
  });

  const updateActiveQuery = (patch: Partial<FootageQueryV0>) => {
    if (!activeScene || !activeQuery) return;
    if (activeQuery.schema_version !== "0.1") return;
    setQueryEdits((prev) => ({
      ...prev,
      [activeScene.scene_id]: {
        ...activeQuery,
        ...patch,
      },
    }));
  };

  const getTrimForCandidate = (sceneId: string, candidate: FootageCandidate, targetDur: number) => {
    const key = `${sceneId}:${candidate.footage.id}`;
    const existing = trimMap[key];
    if (existing) return existing;
    const maxDur = candidate.footage.duration_s ?? targetDur;
    return {
      in_s: 0,
      out_s: Number(Math.max(0.5, Math.min(targetDur, maxDur)).toFixed(1)),
    };
  };

  const setTrimForCandidate = (
    sceneId: string,
    footageId: string,
    patch: Partial<{ in_s: number; out_s: number }>,
    fallback: { in_s: number; out_s: number },
  ) => {
    const key = `${sceneId}:${footageId}`;
    setTrimMap((prev) => ({
      ...prev,
      [key]: {
        ...(prev[key] ?? fallback),
        ...patch,
      },
    }));
  };

  const handleSelectCandidate = (candidate: FootageCandidate) => {
    if (!activeScene) return;
    const trim = getTrimForCandidate(
      activeScene.scene_id,
      candidate,
      activeScene.est_duration_s,
    );
    if (trim.out_s <= trim.in_s) {
      setActionError("Thời điểm kết thúc (out_s) phải lớn hơn bắt đầu (in_s).");
      return;
    }
    if (
      candidate.footage.duration_s !== null &&
      trim.out_s > candidate.footage.duration_s
    ) {
      setActionError(
        `out_s (${trim.out_s}s) vượt quá thời lượng clip (${candidate.footage.duration_s}s).`,
      );
      return;
    }

    setActionError(null);
    selectClipMutation.mutate({
      sceneId: activeScene.scene_id,
      footageId: candidate.footage.id,
      in_s: trim.in_s,
      out_s: trim.out_s,
    });
  };

  const selectedCount = scenes.filter((s) => selectionByScene.has(s.scene_id)).length;
  const allSelected = scenes.length > 0 && selectedCount === scenes.length;

  const project = projectQuery.data?.project;
  const topic = projectQuery.data?.topic;

  if (projectQuery.isLoading || scriptQuery.isLoading || footageSelectionQuery.isLoading) {
    return (
      <div className="py-16 flex justify-center">
        <Spinner label="Đang tải danh sách scene & footage..." />
      </div>
    );
  }

  if (projectQuery.error || scriptQuery.error || footageSelectionQuery.error) {
    return (
      <Alert error={projectQuery.error ?? scriptQuery.error ?? footageSelectionQuery.error} />
    );
  }

  return (
    <div className="space-y-4">
      <WorkflowStepper activeStep="footage" project={project} topicName={topic?.name} />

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
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => batchSearchMutation.mutate()}
            disabled={batchSearchMutation.isPending || scenes.length === 0}
          >
            <Search className="h-3.5 w-3.5" />
            {batchSearchMutation.isPending ? "Đang tìm toàn bộ..." : "Tìm tất cả Scenes (Batch)"}
          </Button>
          <Button
            variant="success"
            size="sm"
            disabled={!allSelected || approveFootageMutation.isPending}
            onClick={() => approveFootageMutation.mutate()}
            title={
              allSelected
                ? "Duyệt toàn bộ footage và tạo ProductionManifest"
                : "Cần chọn footage (hoặc Mock AI Gen) cho tất cả scenes trước khi Approve"
            }
          >
            <CheckCircle2 className="h-3.5 w-3.5" />
            {approveFootageMutation.isPending
              ? "Đang tạo Manifest..."
              : "Duyệt Footage & Xuất Manifest"}
          </Button>
        </div>
      </div>

      {actionError ? (
        <Alert variant="error" message={actionError} onDismiss={() => setActionError(null)} />
      ) : null}
      {batchSearchMutation.error ? <Alert error={batchSearchMutation.error} /> : null}
      {singleSearchMutation.error ? <Alert error={singleSearchMutation.error} /> : null}
      {selectClipMutation.error ? <Alert error={selectClipMutation.error} /> : null}
      {mockAiMutation.error ? <Alert error={mockAiMutation.error} /> : null}
      {approveFootageMutation.error ? <Alert error={approveFootageMutation.error} /> : null}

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
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12 items-start">
          {/* LEFT: Scene List */}
          <Card className="lg:col-span-4">
            <CardHeader className="py-3">
              <CardTitle className="text-sm">Danh sách Scenes ({scenes.length})</CardTitle>
              <CardDescription>Chọn từng scene để tìm và gắn video clip</CardDescription>
            </CardHeader>
            <CardContent className="space-y-2 p-3">
              {scenes.map((scene) => {
                const selection = selectionByScene.get(scene.scene_id);
                const searchRes = searchResultsMap[scene.scene_id];
                const isSelected = activeScene?.scene_id === scene.scene_id;

                return (
                  <button
                    key={scene.scene_id}
                    type="button"
                    onClick={() => setSelectedSceneId(scene.scene_id)}
                    className={`w-full rounded-lg border p-3 text-left transition-colors cursor-pointer space-y-1.5 ${
                      isSelected
                        ? "border-indigo-500 bg-indigo-50/70"
                        : "border-slate-200 bg-white hover:bg-slate-50"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5">
                        <span className="flex h-5 w-5 items-center justify-center rounded bg-slate-100 text-[11px] font-bold text-slate-700">
                          {scene.order}
                        </span>
                        <span className="text-xs font-semibold text-slate-900">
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
                      {searchRes ? <CoverageBadge coverage={searchRes.coverage} /> : null}
                    </div>
                  </button>
                );
              })}
            </CardContent>
          </Card>

          {/* RIGHT: Query Editor + Candidates + Mock AI */}
          {activeScene && activeQuery ? (
            <div className="lg:col-span-8 space-y-4">
              {/* Scene Overview & Current Selection */}
              <Card>
                <CardHeader className="py-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <CardTitle className="text-sm">
                        Scene {activeScene.order}: {activeScene.role || activeScene.scene_id}
                      </CardTitle>
                      <CardDescription>
                        Mục tiêu {formatDuration(activeScene.est_duration_s)} • {activeScene.narration}
                      </CardDescription>
                    </div>
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() =>
                        mockAiMutation.mutate({
                          sceneId: activeScene.scene_id,
                          duration_s: activeScene.est_duration_s,
                        })
                      }
                      disabled={mockAiMutation.isPending}
                    >
                      <Wand2 className="h-3.5 w-3.5 text-violet-600" />
                      {mockAiMutation.isPending ? "Đang gắn Mock..." : "Mock AI Gen"}
                    </Button>
                  </div>
                </CardHeader>

                <CardContent className="space-y-4">
                  {/* Active selection banner */}
                  {activeSelection ? (
                    <div className="rounded-lg border border-emerald-200 bg-emerald-50/70 p-3 text-xs space-y-1">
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
                      <div className="font-mono text-[11px] text-emerald-700 break-all">
                        {activeSelection.asset_uri}
                        {activeSelection.footage_id ? ` (footage_id: ${activeSelection.footage_id})` : ""}
                      </div>
                    </div>
                  ) : null}

                  {/* Editable FootageQueryV0 */}
                  <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3.5 space-y-3">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-semibold text-slate-800">
                        Chỉnh sửa Footage Query &amp; Tìm lại
                      </span>
                      <Button
                        size="sm"
                        onClick={() => {
                          if (activeQuery.visual.trim().length < 5) {
                            setActionError("Mô tả visual phải có ít nhất 5 ký tự.");
                            return;
                          }
                          singleSearchMutation.mutate({
                            sceneId: activeScene.scene_id,
                            query: activeQuery,
                          });
                        }}
                        disabled={singleSearchMutation.isPending}
                      >
                        <Search className="h-3.5 w-3.5" />
                        {singleSearchMutation.isPending ? "Đang tìm..." : "Tìm scene này"}
                      </Button>
                    </div>

                    <div>
                      <Label>Mô tả visual</Label>
                      <Input
                        value={activeQuery.visual}
                        onChange={(e) => updateActiveQuery({ visual: e.target.value })}
                      />
                    </div>

                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                      <div>
                        <Label>Keywords (dấu phẩy)</Label>
                        <Input
                          value={activeQuery.keywords.join(", ")}
                          onChange={(e) =>
                            updateActiveQuery({
                              keywords: parseTagsInput(e.target.value).slice(0, 10),
                            })
                          }
                        />
                      </div>
                      <div>
                        <Label>Orientation</Label>
                        <Select
                          value={activeQuery.orientation ?? ""}
                          onChange={(e) =>
                            updateActiveQuery({
                              orientation: (e.target.value || null) as Orientation | null,
                            })
                          }
                        >
                          <option value="">Bất kỳ</option>
                          <option value="vertical">Dọc (vertical)</option>
                          <option value="horizontal">Ngang (horizontal)</option>
                          <option value="square">Vuông (square)</option>
                        </Select>
                      </div>
                      <div>
                        <Label>Min duration (s)</Label>
                        <Input
                          type="number"
                          step="0.5"
                          min={0}
                          value={activeQuery.min_duration_s ?? ""}
                          onChange={(e) =>
                            updateActiveQuery({
                              min_duration_s: e.target.value ? Number(e.target.value) : null,
                            })
                          }
                          placeholder="Không giới hạn"
                        />
                      </div>
                    </div>
                  </div>
                </CardContent>
              </Card>

              {/* Search Candidates */}
              <Card>
                <CardHeader className="py-3">
                  <div className="flex items-center justify-between">
                    <CardTitle className="text-sm flex items-center gap-2">
                      <Video className="h-4 w-4 text-indigo-600" />
                      <span>Kết quả đề xuất từ Thư viện</span>
                    </CardTitle>
                    {activeSearchResult ? (
                      <CoverageBadge coverage={activeSearchResult.coverage} />
                    ) : null}
                  </div>
                </CardHeader>

                <CardContent>
                  {!activeSearchResult ? (
                    <EmptyState
                      icon={<Search className="h-8 w-8" />}
                      title="Chưa chạy tìm kiếm cho scene này"
                      description="Bấm 'Tìm scene này' hoặc 'Tìm tất cả Scenes (Batch)' để lấy clip ứng viên từ thư viện."
                      action={
                        <Button
                          size="sm"
                          onClick={() =>
                            singleSearchMutation.mutate({
                              sceneId: activeScene.scene_id,
                              query: activeQuery,
                            })
                          }
                        >
                          <Search className="h-3.5 w-3.5" />
                          Tìm clip ngay
                        </Button>
                      }
                    />
                  ) : activeSearchResult.candidates.length === 0 ? (
                    <EmptyState
                      icon={<Sparkles className="h-8 w-8" />}
                      title="Không tìm thấy clip khớp trong thư viện"
                      description="Bạn có thể sửa từ khóa tìm kiếm ở trên, upload thêm clip ở Footage Library, hoặc dùng Mock AI Gen."
                      action={
                        <div className="flex gap-2">
                          <Link to="/footage">
                            <Button variant="outline" size="sm">
                              Upload thêm clip
                            </Button>
                          </Link>
                          <Button
                            size="sm"
                            onClick={() =>
                              mockAiMutation.mutate({
                                sceneId: activeScene.scene_id,
                                duration_s: activeScene.est_duration_s,
                              })
                            }
                          >
                            <Wand2 className="h-3.5 w-3.5" />
                            Dùng Mock AI Gen
                          </Button>
                        </div>
                      }
                    />
                  ) : (
                    <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                      {activeSearchResult.candidates.map((cand) => {
                        const trim = getTrimForCandidate(
                          activeScene.scene_id,
                          cand,
                          activeScene.est_duration_s,
                        );
                        const isCurrentlyChosen =
                          activeSelection?.selection_source === "library" &&
                          activeSelection.footage_id === cand.footage.id;

                        return (
                          <div
                            key={cand.footage.id}
                            className={`rounded-xl border p-3.5 space-y-3 ${
                              isCurrentlyChosen
                                ? "border-emerald-500 bg-emerald-50/30 ring-1 ring-emerald-500/30"
                                : "border-slate-200 bg-white"
                            }`}
                          >
                            {/* Video Proxy Preview */}
                            <div className="overflow-hidden rounded-lg bg-slate-950 aspect-video flex items-center justify-center">
                              {cand.footage.proxy_url ? (
                                <video
                                  controls
                                  preload="metadata"
                                  poster={cand.footage.thumbnail_url ?? undefined}
                                  src={cand.footage.proxy_url}
                                  className="h-full w-full object-contain"
                                />
                              ) : (
                                <span className="text-xs text-slate-400">Không có proxy URL</span>
                              )}
                            </div>

                            <div className="space-y-1">
                              <div className="flex items-start justify-between gap-2">
                                <h4 className="font-semibold text-xs text-slate-900">
                                  {cand.footage.metadata.title}
                                </h4>
                                <Badge tone="indigo">Score {cand.score.toFixed(2)}</Badge>
                              </div>
                              <p className="line-clamp-2 text-[11px] text-slate-500">
                                {cand.footage.metadata.description}
                              </p>
                              <div className="flex flex-wrap gap-1 pt-0.5 text-[10px] text-slate-500">
                                <span>{formatDuration(cand.footage.duration_s)}</span>
                                {cand.footage.orientation ? (
                                  <span>• {cand.footage.orientation}</span>
                                ) : null}
                                {cand.match_reasons.map((r, i) => (
                                  <Badge key={i} tone="neutral" className="text-[10px] px-1.5 py-0">
                                    {r}
                                  </Badge>
                                ))}
                              </div>
                            </div>

                            {/* Trim in/out + Select */}
                            <div className="grid grid-cols-2 gap-2 pt-1">
                              <div>
                                <Label>in_s (s)</Label>
                                <Input
                                  type="number"
                                  step="0.1"
                                  min={0}
                                  value={trim.in_s}
                                  onChange={(e) =>
                                    setTrimForCandidate(
                                      activeScene.scene_id,
                                      cand.footage.id,
                                      { in_s: Number(e.target.value) || 0 },
                                      trim,
                                    )
                                  }
                                  className="h-8 text-xs"
                                />
                              </div>
                              <div>
                                <Label>out_s (s)</Label>
                                <Input
                                  type="number"
                                  step="0.1"
                                  min={0.5}
                                  value={trim.out_s}
                                  onChange={(e) =>
                                    setTrimForCandidate(
                                      activeScene.scene_id,
                                      cand.footage.id,
                                      { out_s: Number(e.target.value) || 1 },
                                      trim,
                                    )
                                  }
                                  className="h-8 text-xs"
                                />
                              </div>
                            </div>

                            <Button
                              className="w-full"
                              size="sm"
                              variant={isCurrentlyChosen ? "success" : "default"}
                              disabled={selectClipMutation.isPending}
                              onClick={() => handleSelectCandidate(cand)}
                            >
                              <CheckCircle2 className="h-3.5 w-3.5" />
                              {isCurrentlyChosen ? "Đã chọn (Cập nhật trim)" : "Chọn clip này"}
                            </Button>
                          </div>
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
    </div>
  );
}
