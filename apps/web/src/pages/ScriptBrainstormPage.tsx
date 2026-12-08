import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowDown,
  ArrowRight,
  ArrowUp,
  Bot,
  CheckCircle2,
  Loader2,
  Plus,
  RefreshCw,
  Save,
  Send,
  Square,
  Trash2,
  User,
  Wrench,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "@/api/client";
import type {
  CoverageLevel,
  MoodType,
  Orientation,
  SceneItem,
  ScriptDocument,
  SceneVisualQueryV2,
  ShotType,
} from "@/api/types";
import {
  COVERAGE_LABELS,
  ProbeCoverageButton,
  ScriptCoverageBadge,
  coverageQueryKey,
  coverageSnapshotFromStatus,
  type CoverageSnapshot,
} from "@/components/script/CoverageBadge";
import {
  isSceneVisualQueryV2,
  maxKeywords,
  QUERY_MOODS,
  minVisualLength,
  patchCoreQuery,
  patchV2Query,
  upgradeToV2Query,
  QUERY_SHOT_TYPES,
  type SceneQuery,
} from "@/components/script/scriptFootageQuery";
import { ScriptStatusBadge } from "@/components/StatusBadge";
import { WorkflowStepper } from "@/components/WorkflowStepper";
import { Alert } from "@/components/ui/Alert";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { Label } from "@/components/ui/Label";
import { Select } from "@/components/ui/Select";
import { Spinner } from "@/components/ui/Spinner";
import { Textarea } from "@/components/ui/Textarea";
import { useAgentChat } from "@/hooks/useAgentChat";
import { formatDateTime, formatDuration, parseTagsInput } from "@/lib/utils";

function cloneScript(doc: ScriptDocument): ScriptDocument {
  return {
    schema_version: "0.1",
    hook: doc.hook,
    caption: doc.caption,
    cta: doc.cta,
    scenes: doc.scenes.map((s) => ({
      ...s,
      footage_query: isSceneVisualQueryV2(s.footage_query)
        ? {
            ...s.footage_query,
            keywords: [...s.footage_query.keywords],
            alt_visuals: [...s.footage_query.alt_visuals],
            subjects: [...s.footage_query.subjects],
            actions: [...s.footage_query.actions],
            must_have: [...s.footage_query.must_have],
            avoid: [...s.footage_query.avoid],
          }
        : {
            ...s.footage_query,
            keywords: [...s.footage_query.keywords],
            ext: { ...s.footage_query.ext },
          },
    })),
  };
}

function defaultOrientationFromAspect(aspect?: string): Orientation | null {
  if (aspect === "9:16") return "vertical";
  if (aspect === "16:9") return "horizontal";
  if (aspect === "1:1") return "square";
  return null;
}

interface V2QueryFieldsProps {
  query: SceneVisualQueryV2;
  onChange: (patch: Partial<SceneVisualQueryV2>) => void;
}

/** v0.2-only editor fields; rendered only once a scene is on `SceneVisualQueryV2`. */
function V2QueryFields({ query, onChange }: V2QueryFieldsProps) {
  const listField = (
    label: string,
    key: "alt_visuals" | "must_have" | "avoid" | "subjects" | "actions",
    placeholder: string,
    max: number,
  ) => (
    <div>
      <Label>
        {label} (phân tách dấu phẩy, tối đa {max})
      </Label>
      <Input
        value={query[key].join(", ")}
        onChange={(e) =>
          onChange({ [key]: parseTagsInput(e.target.value).slice(0, max) })
        }
        placeholder={placeholder}
      />
    </div>
  );

  return (
    <div className="space-y-2.5 border-t border-slate-200/70 pt-2.5">
      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
        <div>
          <Label>Loại cảnh (shot_type)</Label>
          <Select
            value={query.shot_type ?? ""}
            onChange={(e) =>
              onChange({ shot_type: (e.target.value || null) as ShotType | null })
            }
          >
            <option value="">Bất kỳ</option>
            {QUERY_SHOT_TYPES.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </Select>
        </div>
        <div>
          <Label>Cảm xúc (mood)</Label>
          <Select
            value={query.mood ?? ""}
            onChange={(e) => onChange({ mood: (e.target.value || null) as MoodType | null })}
          >
            <option value="">Bất kỳ</option>
            {QUERY_MOODS.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </Select>
        </div>
      </div>
      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
        {listField("Alt visuals (phương án thay thế)", "alt_visuals", "wide shot, ...", 2)}
        {listField("Must have (bắt buộc có)", "must_have", "charger, hand", 3)}
      </div>
      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
        <div>
          <Label>Setting (bối cảnh)</Label>
          <Input
            value={query.setting}
            onChange={(e) => onChange({ setting: e.target.value })}
            placeholder="wooden desk"
          />
        </div>
        {listField("Avoid (cần tránh)", "avoid", "logo, text overlay", 5)}
      </div>
      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
        {listField("Subjects (chủ thể)", "subjects", "hand, smartphone", 5)}
        {listField("Actions (hành động)", "actions", "plugging in", 5)}
      </div>
    </div>
  );
}

export function ScriptBrainstormPage() {
  const { id: projectId = "" } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const messagesEndRef = useRef<HTMLDivElement | null>(null);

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

  const messagesQuery = useQuery({
    queryKey: ["messages", projectId],
    queryFn: () => api.listMessages(projectId),
    enabled: Boolean(projectId),
  });

  // Coverage badges: merge prefetch results into the snapshot the probe seeds,
  // so a candidates refetch never drops probe-only scenes.
  const coverageQuery = useQuery<CoverageSnapshot>({
    queryKey: coverageQueryKey(projectId),
    queryFn: async () => {
      const status = await api.getCandidates(projectId);
      return coverageSnapshotFromStatus(status);
    },
    enabled: Boolean(projectId),
    staleTime: 30_000,
    retry: false,
  });

  const chat = useAgentChat(projectId);
  const [chatInput, setChatInput] = useState("");

  // Local Script Editor State
  const [draft, setDraft] = useState<ScriptDocument | null>(null);
  const [syncedVersion, setSyncedVersion] = useState<number | null>(null);
  const [isDirty, setIsDirty] = useState(false);
  const [editorValidationError, setEditorValidationError] = useState<string | null>(null);
  const [saveNotice, setSaveNotice] = useState<string | null>(null);

  // Sync server script -> local draft if clean or initial load
  useEffect(() => {
    const serverScript = scriptQuery.data;
    if (!serverScript) return;
    if (!draft || (!isDirty && syncedVersion !== serverScript.version)) {
      setDraft(cloneScript(serverScript.data));
      setSyncedVersion(serverScript.version);
      setIsDirty(false);
    }
  }, [draft, isDirty, scriptQuery.data, syncedVersion]);

  const hasNewerServerVersion = Boolean(
    isDirty && scriptQuery.data && syncedVersion !== null && scriptQuery.data.version > syncedVersion,
  );

  // Scroll chat to bottom when messages or streaming text change
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messagesQuery.data?.length, chat.streamingText, chat.toolActivities.length]);

  const saveMutation = useMutation({
    mutationFn: (doc: ScriptDocument) => api.saveScript(projectId, { data: doc }),
    onSuccess: (saved) => {
      queryClient.setQueryData(["script", projectId], saved);
      queryClient.invalidateQueries({ queryKey: ["project", projectId] });
      setDraft(cloneScript(saved.data));
      setSyncedVersion(saved.version);
      setIsDirty(false);
      setEditorValidationError(null);
      setSaveNotice(`Đã lưu kịch bản v${saved.version}.`);
    },
  });

  const approveMutation = useMutation({
    mutationFn: async () => {
      if (isDirty && draft) {
        validateScriptDoc(draft);
        await api.saveScript(projectId, { data: draft });
      }
      return api.approveScript(projectId);
    },
    onSuccess: (detail) => {
      queryClient.setQueryData(["project", projectId], detail);
      queryClient.invalidateQueries({ queryKey: ["script", projectId] });
      setIsDirty(false);
      navigate(`/projects/${projectId}/footage`);
    },
  });

  function validateScriptDoc(doc: ScriptDocument): void {
    for (let i = 0; i < doc.scenes.length; i++) {
      const s = doc.scenes[i];
      if (!s) continue;
      if (!s.scene_id.trim()) {
        throw new Error(`Scene #${i + 1}: scene_id không được để trống.`);
      }
      if (!s.narration.trim()) {
        throw new Error(`Scene #${i + 1} (${s.scene_id}): Lời thoại (narration) không được trống.`);
      }
      if (s.est_duration_s <= 0.5 || s.est_duration_s > 60) {
        throw new Error(`Scene #${i + 1}: Thời lượng phải > 0.5s và <= 60s.`);
      }
      if (s.footage_query.visual.trim().length < minVisualLength(s.footage_query)) {
        throw new Error(
          `Scene #${i + 1}: Mô tả hình ảnh (footage_query.visual) phải có ít nhất ${minVisualLength(
            s.footage_query,
          )} ký tự.`,
        );
      }
      if (s.footage_query.keywords.length > maxKeywords(s.footage_query)) {
        throw new Error(`Scene #${i + 1}: Tối đa ${maxKeywords(s.footage_query)} keywords.`);
      }
    }
  }

  const handleSaveManual = () => {
    if (!draft) return;
    setSaveNotice(null);
    try {
      validateScriptDoc(draft);
      setEditorValidationError(null);
      saveMutation.mutate(draft);
    } catch (err) {
      setEditorValidationError(err instanceof Error ? err.message : "Dữ liệu kịch bản không hợp lệ.");
    }
  };

  const handleApprove = () => {
    if (!draft) return;
    setSaveNotice(null);
    try {
      validateScriptDoc(draft);
      setEditorValidationError(null);
      approveMutation.mutate();
    } catch (err) {
      setEditorValidationError(err instanceof Error ? err.message : "Dữ liệu kịch bản không hợp lệ.");
    }
  };

  const updateDraft = (updater: (prev: ScriptDocument) => ScriptDocument) => {
    setDraft((prev) => {
      if (!prev) return prev;
      setIsDirty(true);
      setSaveNotice(null);
      return updater(prev);
    });
  };

  const updateScene = (index: number, patch: Partial<SceneItem>) => {
    updateDraft((prev) => ({
      ...prev,
      scenes: prev.scenes.map((s, i) => (i === index ? { ...s, ...patch } : s)),
    }));
  };

  const updateSceneQuery = (index: number, updater: (q: SceneQuery) => SceneQuery) => {
    updateDraft((prev) => ({
      ...prev,
      scenes: prev.scenes.map((s, i) =>
        i === index ? { ...s, footage_query: updater(s.footage_query) } : s,
      ),
    }));
  };

  const coverageResults = coverageQuery.data?.results ?? {};
  const coverageCounts = useMemo(() => {
    const counts: Record<CoverageLevel, number> = { good: 0, weak: 0, missing: 0 };
    for (const s of draft?.scenes ?? []) {
      const info = coverageResults[s.scene_id];
      if (info) counts[info.coverage] += 1;
    }
    return counts;
  }, [coverageResults, draft?.scenes]);

  const addScene = () => {
    if (!draft) return;
    const nextNum = draft.scenes.length + 1;
    const existingIds = new Set(draft.scenes.map((s) => s.scene_id));
    let candidateId = `scene_${nextNum}`;
    let counter = nextNum;
    while (existingIds.has(candidateId)) {
      counter += 1;
      candidateId = `scene_${counter}`;
    }

    const defaultOrient = defaultOrientationFromAspect(projectQuery.data?.project.params.aspect_ratio);
    const newScene: SceneItem = {
      scene_id: candidateId,
      order: nextNum,
      role: nextNum === 1 ? "hook" : "body",
      narration: "Nội dung lời thoại cho scene này...",
      on_screen_text: "",
      est_duration_s: 5,
      footage_query: {
        schema_version: "0.1",
        visual: "Cảnh quay minh họa phù hợp nội dung scene",
        keywords: [],
        min_duration_s: 3,
        orientation: defaultOrient,
        ext: {},
      },
      notes: "",
    };

    updateDraft((prev) => ({
      ...prev,
      scenes: [...prev.scenes, newScene],
    }));
  };

  const removeScene = (index: number) => {
    updateDraft((prev) => ({
      ...prev,
      scenes: prev.scenes
        .filter((_, i) => i !== index)
        .map((s, idx) => ({ ...s, order: idx + 1 })),
    }));
  };

  const moveScene = (index: number, dir: -1 | 1) => {
    if (!draft) return;
    const target = index + dir;
    if (target < 0 || target >= draft.scenes.length) return;
    updateDraft((prev) => {
      const next = [...prev.scenes];
      const a = next[index];
      const b = next[target];
      if (!a || !b) return prev;
      next[index] = b;
      next[target] = a;
      return {
        ...prev,
        scenes: next.map((s, idx) => ({ ...s, order: idx + 1 })),
      };
    });
  };

  const handleSendChat = async (e?: React.FormEvent) => {
    e?.preventDefault();
    if (!chatInput.trim() || chat.isStreaming) return;
    const msg = chatInput;
    setChatInput("");
    await chat.sendMessage(msg);
  };

  const totalEstDuration = useMemo(
    () => (draft?.scenes ?? []).reduce((sum, s) => sum + (Number(s.est_duration_s) || 0), 0),
    [draft?.scenes],
  );

  const project = projectQuery.data?.project;
  const topic = projectQuery.data?.topic;
  const minScenes = topic?.config.scene_rules.min_scenes ?? 3;
  const maxScenes = topic?.config.scene_rules.max_scenes ?? 12;

  if (projectQuery.isLoading || scriptQuery.isLoading) {
    return (
      <div className="py-16 flex justify-center">
        <Spinner label="Đang tải không gian viết kịch bản..." />
      </div>
    );
  }

  if (projectQuery.error || scriptQuery.error) {
    return <Alert error={projectQuery.error ?? scriptQuery.error} />;
  }

  return (
    <div className="space-y-4">
      <WorkflowStepper activeStep="scripting" project={project} topicName={topic?.name} />

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12 items-start">
        {/* LEFT PANE: Chat SSE */}
        <Card className="lg:col-span-5 flex flex-col lg:h-[calc(100vh-12.5rem)]">
          <CardHeader className="py-3">
            <div className="flex items-center justify-between gap-2">
              <CardTitle className="text-sm flex items-center gap-2">
                <Bot className="h-4 w-4 text-indigo-600" />
                <span>AI Script Assistant (SSE)</span>
              </CardTitle>
              {chat.isStreaming ? (
                <Badge tone="indigo">
                  <Loader2 className="h-3 w-3 animate-spin" />
                  Đang phản hồi
                </Badge>
              ) : (
                <Badge tone="neutral">Sẵn sàng</Badge>
              )}
            </div>
          </CardHeader>

          {/* Messages scroll area */}
          <CardContent className="flex-1 overflow-y-auto space-y-3 py-3 max-h-[480px] lg:max-h-none">
            {messagesQuery.isLoading ? (
              <div className="py-6 flex justify-center">
                <Spinner label="Đang tải lịch sử chat..." />
              </div>
            ) : (messagesQuery.data?.length ?? 0) === 0 && !chat.pendingUserMessage ? (
              <div className="rounded-lg border border-dashed border-slate-200 bg-slate-50 p-4 text-xs text-slate-600 space-y-2">
                <p className="font-medium text-slate-800">
                  Bắt đầu brainstorm kịch bản cùng Agent
                </p>
                <p>
                  Agent đã nạp sẵn Topic skill và Project params. Bạn có thể yêu cầu lên dàn ý,
                  viết từng scene hoặc chỉnh sửa hook/CTA.
                </p>
                <div className="flex flex-wrap gap-1.5 pt-1">
                  {[
                    "Hãy lên dàn ý và viết kịch bản đầy đủ cho project này",
                    "Viết lại hook 3 giây đầu ấn tượng hơn",
                    "Tối ưu tổng thời lượng khớp mục tiêu",
                  ].map((prompt) => (
                    <button
                      key={prompt}
                      type="button"
                      onClick={() => chat.sendMessage(prompt)}
                      className="rounded-full border border-indigo-200 bg-white px-2.5 py-1 text-[11px] text-indigo-700 hover:bg-indigo-50 cursor-pointer"
                    >
                      {prompt}
                    </button>
                  ))}
                </div>
              </div>
            ) : null}

            {(messagesQuery.data ?? []).map((msg) => {
              const isUser = msg.role === "user";
              return (
                <div
                  key={msg.id}
                  className={`flex flex-col gap-1 ${isUser ? "items-end" : "items-start"}`}
                >
                  <div className="flex items-center gap-1.5 text-[10px] text-slate-400 px-1">
                    {isUser ? <User className="h-3 w-3" /> : <Bot className="h-3 w-3 text-indigo-500" />}
                    <span>{isUser ? "Bạn" : "Agent"}</span>
                    <span>•</span>
                    <span>{formatDateTime(msg.created_at)}</span>
                    {msg.script_version_after ? (
                      <Badge tone="indigo" className="py-0 px-1.5 text-[10px]">
                        Script v{msg.script_version_after}
                      </Badge>
                    ) : null}
                  </div>
                  <div
                    className={`max-w-[92%] rounded-xl px-3.5 py-2.5 text-xs whitespace-pre-wrap leading-relaxed ${
                      isUser
                        ? "bg-indigo-600 text-white"
                        : "border border-slate-200 bg-slate-50 text-slate-800"
                    }`}
                  >
                    {msg.content}
                    {msg.tool_calls && msg.tool_calls.length > 0 ? (
                      <div className="mt-2 flex flex-wrap gap-1 border-t border-slate-200/70 pt-1.5">
                        {msg.tool_calls.map((tc) => (
                          <span
                            key={tc.tool_use_id}
                            className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] ${
                              tc.ok
                                ? "bg-emerald-50 text-emerald-700 border border-emerald-200"
                                : "bg-rose-50 text-rose-700 border border-rose-200"
                            }`}
                            title={tc.summary}
                          >
                            <Wrench className="h-2.5 w-2.5" />
                            {tc.tool_name}
                          </span>
                        ))}
                      </div>
                    ) : null}
                  </div>
                </div>
              );
            })}

            {/* Optimistic pending user bubble while streaming */}
            {chat.pendingUserMessage ? (
              <div className="flex flex-col items-end gap-1">
                <div className="text-[10px] text-slate-400 px-1">Bạn • Đang gửi</div>
                <div className="max-w-[92%] rounded-xl bg-indigo-600 px-3.5 py-2.5 text-xs text-white whitespace-pre-wrap">
                  {chat.pendingUserMessage}
                </div>
              </div>
            ) : null}

            {/* Active Tool Calls + Streaming Assistant Bubble */}
            {chat.isStreaming || chat.toolActivities.length > 0 || chat.streamingText ? (
              <div className="flex flex-col items-start gap-1.5">
                {chat.toolActivities.length > 0 ? (
                  <div className="w-full space-y-1">
                    {chat.toolActivities.map((tool) => (
                      <div
                        key={tool.toolUseId}
                        className="flex items-center gap-2 rounded-lg border border-indigo-100 bg-indigo-50/70 px-2.5 py-1.5 text-[11px] text-indigo-800"
                      >
                        {tool.status === "running" ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin text-indigo-600 shrink-0" />
                        ) : tool.status === "done" ? (
                          <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600 shrink-0" />
                        ) : (
                          <AlertTriangle className="h-3.5 w-3.5 text-rose-600 shrink-0" />
                        )}
                        <span className="font-medium">
                          {tool.status === "running" ? tool.label : `${tool.toolName}`}
                        </span>
                        {tool.summary ? (
                          <span className="truncate text-slate-500">— {tool.summary}</span>
                        ) : null}
                      </div>
                    ))}
                  </div>
                ) : null}

                {chat.streamingText || chat.isStreaming ? (
                  <div className="max-w-[92%] rounded-xl border border-indigo-200 bg-white px-3.5 py-2.5 text-xs text-slate-800 whitespace-pre-wrap leading-relaxed shadow-xs">
                    {chat.streamingText || (
                      <span className="inline-flex items-center gap-1.5 text-slate-400">
                        <Loader2 className="h-3 w-3 animate-spin" />
                        Agent đang suy nghĩ...
                      </span>
                    )}
                  </div>
                ) : null}
              </div>
            ) : null}

            {chat.error ? (
              <Alert variant="error" message={chat.error} onDismiss={chat.clearError} />
            ) : null}

            <div ref={messagesEndRef} />
          </CardContent>

          {/* Chat Input */}
          <form onSubmit={handleSendChat} className="border-t border-slate-100 p-3 space-y-2">
            <Textarea
              rows={2}
              value={chatInput}
              onChange={(e) => setChatInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void handleSendChat();
                }
              }}
              placeholder="Nhắn với AI Agent (Enter để gửi, Shift+Enter xuống dòng)..."
              disabled={chat.isStreaming}
            />
            <div className="flex items-center justify-between gap-2">
              <span className="text-[10px] text-slate-400">
                {chat.lastScriptUpdatedReason
                  ? `Cập nhật: ${chat.lastScriptUpdatedReason}`
                  : "Thay đổi từ Script Editor tự đồng bộ sang Agent"}
              </span>
              {chat.isStreaming ? (
                <Button type="button" variant="destructive" size="sm" onClick={chat.stop}>
                  <Square className="h-3 w-3" />
                  Dừng
                </Button>
              ) : (
                <Button type="submit" size="sm" disabled={!chatInput.trim()}>
                  <Send className="h-3.5 w-3.5" />
                  Gửi
                </Button>
              )}
            </div>
          </form>
        </Card>

        {/* RIGHT PANE: Editable Script Editor */}
        <div className="lg:col-span-7 space-y-4">
          <Card>
            <CardHeader className="py-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <CardTitle className="text-sm">
                    Script Editor (v{scriptQuery.data?.version ?? 1})
                  </CardTitle>
                  {scriptQuery.data ? <ScriptStatusBadge status={scriptQuery.data.status} /> : null}
                  {isDirty ? <Badge tone="amber">Chưa lưu</Badge> : null}
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <ProbeCoverageButton
                    projectId={projectId}
                    sceneIds={(scriptQuery.data?.data.scenes ?? []).map((s) => s.scene_id)}
                  />
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={handleSaveManual}
                    disabled={!draft || saveMutation.isPending}
                  >
                    <Save className="h-3.5 w-3.5" />
                    {saveMutation.isPending ? "Đang lưu..." : "Lưu nháp"}
                  </Button>
                  <Button
                    variant="success"
                    size="sm"
                    onClick={handleApprove}
                    disabled={
                      !draft ||
                      approveMutation.isPending ||
                      draft.scenes.length < minScenes
                    }
                    title={
                      draft && draft.scenes.length < minScenes
                        ? `Cần tối thiểu ${minScenes} scenes để duyệt`
                        : "Duyệt kịch bản và chuyển sang Verify Footage"
                    }
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    {approveMutation.isPending ? "Đang duyệt..." : "Duyệt kịch bản"}
                  </Button>
                </div>
              </div>

              {/* Metrics strip */}
              <div className="mt-2 flex flex-wrap items-center gap-3 text-[11px] text-slate-600">
                <span>
                  Số scenes:{" "}
                  <strong
                    className={
                      (draft?.scenes.length ?? 0) < minScenes ||
                      (draft?.scenes.length ?? 0) > maxScenes
                        ? "text-amber-700"
                        : "text-emerald-700"
                    }
                  >
                    {draft?.scenes.length ?? 0}
                  </strong>{" "}
                  / yêu cầu {minScenes}–{maxScenes}
                </span>
                <span>•</span>
                <span>
                  Tổng thời lượng ước tính:{" "}
                  <strong className="text-slate-900">{formatDuration(totalEstDuration)}</strong> /
                  mục tiêu {formatDuration(project?.params.target_duration_s)}
                </span>
                {project &&
                ["script_approved", "footage_review", "footage_approved", "done"].includes(
                  project.status,
                ) ? (
                  <>
                    <span>•</span>
                    <Link
                      to={`/projects/${projectId}/footage`}
                      className="inline-flex items-center gap-1 font-medium text-indigo-600 hover:underline"
                    >
                      <span>Tới Verify Footage</span>
                      <ArrowRight className="h-3 w-3" />
                    </Link>
                  </>
                ) : null}
                <span>•</span>
                <span className="inline-flex items-center gap-1.5" aria-live="polite">
                  <span>Độ phủ kho:</span>
                  <Badge tone="emerald">{COVERAGE_LABELS.good} {coverageCounts.good}</Badge>
                  <Badge tone="amber">{COVERAGE_LABELS.weak} {coverageCounts.weak}</Badge>
                  <Badge tone="rose">{COVERAGE_LABELS.missing} {coverageCounts.missing}</Badge>
                </span>
              </div>
            </CardHeader>

            <CardContent className="space-y-4">
              {hasNewerServerVersion && scriptQuery.data ? (
                <Alert
                  variant="info"
                  title={`Agent vừa cập nhật kịch bản lên v${scriptQuery.data.version}`}
                  message="Bạn đang có chỉnh sửa tay chưa lưu nên editor chưa tự ghi đè."
                />
              ) : null}
              {hasNewerServerVersion && scriptQuery.data ? (
                <div className="flex justify-end">
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => {
                      if (!scriptQuery.data) return;
                      setDraft(cloneScript(scriptQuery.data.data));
                      setSyncedVersion(scriptQuery.data.version);
                      setIsDirty(false);
                    }}
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                    Nạp bản v{scriptQuery.data.version} từ Agent
                  </Button>
                </div>
              ) : null}

              {editorValidationError ? (
                <Alert
                  variant="error"
                  message={editorValidationError}
                  onDismiss={() => setEditorValidationError(null)}
                />
              ) : null}
              {saveMutation.error ? <Alert error={saveMutation.error} /> : null}
              {approveMutation.error ? <Alert error={approveMutation.error} /> : null}
              {saveNotice ? (
                <Alert
                  variant="success"
                  message={saveNotice}
                  onDismiss={() => setSaveNotice(null)}
                />
              ) : null}

              {draft ? (
                <>
                  {/* Hook / Caption / CTA */}
                  <div className="grid grid-cols-1 gap-3 rounded-lg border border-slate-200 bg-slate-50/70 p-3.5">
                    <div>
                      <Label>Hook (Câu mở đầu 3s)</Label>
                      <Input
                        value={draft.hook}
                        onChange={(e) => updateDraft((p) => ({ ...p, hook: e.target.value }))}
                        placeholder="Hook thu hút sự chú ý..."
                      />
                    </div>
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                      <div>
                        <Label>Caption (Mô tả bài đăng)</Label>
                        <Textarea
                          rows={2}
                          value={draft.caption}
                          onChange={(e) => updateDraft((p) => ({ ...p, caption: e.target.value }))}
                          placeholder="Caption mạng xã hội..."
                        />
                      </div>
                      <div>
                        <Label>CTA (Kêu gọi hành động)</Label>
                        <Textarea
                          rows={2}
                          value={draft.cta}
                          onChange={(e) => updateDraft((p) => ({ ...p, cta: e.target.value }))}
                          placeholder="Follow, comment hoặc click link..."
                        />
                      </div>
                    </div>
                  </div>

                  {/* Scenes */}
                  <div className="space-y-3">
                    <div className="flex items-center justify-between">
                      <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-600">
                        Danh sách Scenes ({draft.scenes.length})
                      </h4>
                      <Button variant="outline" size="sm" onClick={addScene}>
                        <Plus className="h-3.5 w-3.5" />
                        Thêm Scene
                      </Button>
                    </div>

                    {draft.scenes.length === 0 ? (
                      <div className="rounded-lg border border-dashed border-slate-300 py-8 text-center text-xs text-slate-500">
                        Chưa có scene nào. Hãy chat với AI Agent bên trái hoặc bấm "Thêm Scene".
                      </div>
                    ) : (
                      draft.scenes.map((scene, index) => (
                        <div
                          key={`${scene.scene_id}-${index}`}
                          className="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs space-y-3"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-2">
                            <div className="flex items-center gap-2">
                              <span className="flex h-6 w-6 items-center justify-center rounded-md bg-indigo-50 text-xs font-bold text-indigo-700">
                                {scene.order}
                              </span>
                              <code className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] font-mono text-slate-700">
                                {scene.scene_id}
                              </code>
                              <ScriptCoverageBadge info={coverageResults[scene.scene_id]} />
                              <Input
                                value={scene.role}
                                onChange={(e) => updateScene(index, { role: e.target.value })}
                                placeholder="role (hook/body/cta)"
                                className="h-7 w-32 text-xs"
                              />
                            </div>

                            <div className="flex items-center gap-1">
                              <div className="flex items-center gap-1 mr-2">
                                <span className="text-[11px] text-slate-500">Thời lượng (s):</span>
                                <Input
                                  type="number"
                                  step="0.5"
                                  min={0.6}
                                  max={60}
                                  value={scene.est_duration_s}
                                  onChange={(e) =>
                                    updateScene(index, {
                                      est_duration_s: Number(e.target.value) || 1,
                                    })
                                  }
                                  className="h-7 w-16 text-xs"
                                />
                              </div>
                              <Button
                                variant="ghost"
                                size="icon"
                                onClick={() => moveScene(index, -1)}
                                disabled={index === 0}
                                title="Di chuyển lên"
                              >
                                <ArrowUp className="h-3.5 w-3.5" />
                              </Button>
                              <Button
                                variant="ghost"
                                size="icon"
                                onClick={() => moveScene(index, 1)}
                                disabled={index === draft.scenes.length - 1}
                                title="Di chuyển xuống"
                              >
                                <ArrowDown className="h-3.5 w-3.5" />
                              </Button>
                              <Button
                                variant="ghost"
                                size="icon"
                                onClick={() => removeScene(index)}
                                title="Xóa scene"
                              >
                                <Trash2 className="h-3.5 w-3.5 text-rose-500" />
                              </Button>
                            </div>
                          </div>

                          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                            <div>
                              <Label required>Lời thoại (Narration)</Label>
                              <Textarea
                                rows={3}
                                value={scene.narration}
                                onChange={(e) => updateScene(index, { narration: e.target.value })}
                              />
                            </div>
                            <div>
                              <Label>Chữ trên màn hình (On-screen text)</Label>
                              <Textarea
                                rows={3}
                                value={scene.on_screen_text}
                                onChange={(e) =>
                                  updateScene(index, { on_screen_text: e.target.value })
                                }
                              />
                            </div>
                          </div>

                          {/* Footage Query V0 */}
                          <div className="rounded-lg bg-slate-50 p-3 space-y-2.5 border border-slate-200/70">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="text-[11px] font-semibold text-slate-700">
                                Footage Query (C5 · {isSceneVisualQueryV2(scene.footage_query) ? "v0.2" : "v0.1"})
                              </div>
                              {isSceneVisualQueryV2(scene.footage_query) ? null : (
                                <Button
                                  variant="ghost"
                                  size="sm"
                                  onClick={() =>
                                    updateSceneQuery(index, (q) => upgradeToV2Query(q))
                                  }
                                  title="Nâng query lên SceneVisualQueryV2 (giữ nguyên visual/keywords hiện có)"
                                >
                                  <Wrench className="h-3 w-3" />
                                  Nâng lên v0.2
                                </Button>
                              )}
                            </div>
                            <div>
                              <Label required>
                                Mô tả hình ảnh cần tìm (visual, tối thiểu{" "}
                                {minVisualLength(scene.footage_query)} ký tự)
                              </Label>
                              <Input
                                value={scene.footage_query.visual}
                                onChange={(e) =>
                                  updateSceneQuery(index, (q) =>
                                    patchCoreQuery(q, { visual: e.target.value }),
                                  )
                                }
                              />
                            </div>
                            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                              <div className="sm:col-span-2">
                                <Label>
                                  Keywords (phân tách dấu phẩy, tối đa{" "}
                                  {maxKeywords(scene.footage_query)})
                                </Label>
                                <Input
                                  value={scene.footage_query.keywords.join(", ")}
                                  onChange={(e) =>
                                    updateSceneQuery(index, (q) =>
                                      patchCoreQuery(q, {
                                        keywords: parseTagsInput(e.target.value).slice(
                                          0,
                                          maxKeywords(q),
                                        ),
                                      }),
                                    )
                                  }
                                  placeholder="coffee, desk, morning"
                                />
                              </div>
                              <div>
                                <Label>Hướng khung hình</Label>
                                <Select
                                  value={scene.footage_query.orientation ?? ""}
                                  onChange={(e) =>
                                    updateSceneQuery(index, (q) =>
                                      patchCoreQuery(q, {
                                        orientation: (e.target.value || null) as Orientation | null,
                                      }),
                                    )
                                  }
                                >
                                  <option value="">Bất kỳ</option>
                                  <option value="vertical">Dọc (vertical)</option>
                                  <option value="horizontal">Ngang (horizontal)</option>
                                  <option value="square">Vuông (square)</option>
                                </Select>
                              </div>
                            </div>

                            {isSceneVisualQueryV2(scene.footage_query) ? (
                              <V2QueryFields
                                query={scene.footage_query}
                                onChange={(patch) =>
                                  updateSceneQuery(index, (q) => patchV2Query(q, patch))
                                }
                              />
                            ) : (
                              <p className="text-[11px] text-slate-500">
                                Script v0.1 chỉ có visual/keywords/hướng khung hình. Bấm{" "}
                                <em>Nâng lên v0.2</em> để thêm shot_type, mood, alt_visuals,
                                must_have và avoid.
                              </p>
                            )}
                          </div>

                          <div>
                            <Label>Ghi chú sản xuất (Notes)</Label>
                            <Input
                              value={scene.notes}
                              onChange={(e) => updateScene(index, { notes: e.target.value })}
                              placeholder="Ghi chú thêm cho editor hoặc dựng..."
                            />
                          </div>
                        </div>
                      ))
                    )}
                  </div>
                </>
              ) : null}
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}
