import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, FileText, Film, Layers, Plus, Save, Sparkles, Trash2 } from "lucide-react";
import { useState } from "react";
import { api } from "@/api/client";
import type {
  ExtraFieldDef,
  ExtraFieldType,
  SearchProfileV1,
  TopicConfig,
  TopicDTO,
} from "@/api/types";
import { Alert } from "@/components/ui/Alert";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { Input } from "@/components/ui/Input";
import { Label } from "@/components/ui/Label";
import { Select } from "@/components/ui/Select";
import { Spinner } from "@/components/ui/Spinner";
import { Textarea } from "@/components/ui/Textarea";
import { SearchProfileEditor } from "@/components/topics/SearchProfileEditor";
import {
  buildSearchProfile,
  emptySearchProfile,
  hasProfileContent,
  parseFootageHints,
} from "@/lib/searchProfile";
import { EXTRA_FIELD_KEY_REGEX, formatDateTime, parseTagsInput, slugifyKey } from "@/lib/utils";

type TopicFormTab = "content" | "footage";

interface TopicFormState {
  name: string;
  is_active: boolean;
  writing_skill: string;
  structure_hint: string[];
  min_scenes: number;
  max_scenes: number;
  min_scene_dur: number;
  max_scene_dur: number;
  extra_fields: ExtraFieldDef[];
  search_profile: SearchProfileV1;
  legacy_hints: Record<string, unknown>;
  /** Stored topic already uses `footage_hints` as a v0.2 SearchProfileV1. */
  profile_structured: boolean;
}

function emptyTopicForm(): TopicFormState {
  return {
    name: "",
    is_active: true,
    writing_skill: "",
    structure_hint: ["Hook mở đầu gây chú ý", "Giới thiệu vấn đề", "Giải pháp & minh họa", "CTA kêu gọi hành động"],
    min_scenes: 3,
    max_scenes: 12,
    min_scene_dur: 2,
    max_scene_dur: 10,
    extra_fields: [],
    search_profile: emptySearchProfile(),
    legacy_hints: {},
    profile_structured: false,
  };
}

function topicToForm(topic: TopicDTO): TopicFormState {
  const [minDur, maxDur] = topic.config.scene_rules.scene_duration_range_s;
  const parsedHints = parseFootageHints(topic.config.footage_hints);
  return {
    name: topic.name,
    is_active: topic.is_active,
    writing_skill: topic.config.writing_skill,
    structure_hint: [...topic.config.structure_hint],
    min_scenes: topic.config.scene_rules.min_scenes,
    max_scenes: topic.config.scene_rules.max_scenes,
    min_scene_dur: minDur,
    max_scene_dur: maxDur,
    extra_fields: topic.config.extra_fields.map((f) => ({ ...f, options: [...f.options] })),
    search_profile: parsedHints.profile,
    legacy_hints: parsedHints.legacyHints,
    profile_structured: parsedHints.structured,
  };
}

/**
 * Only write `footage_hints` (and lift `TopicConfig` to v0.2) when the operator
 * actually configured something or the topic already carries hints. Saving an
 * unrelated field on a v0.1 topic keeps it v0.1.
 */
function shouldPersistSearchProfile(form: TopicFormState): boolean {
  return (
    form.profile_structured ||
    Object.keys(form.legacy_hints).length > 0 ||
    hasProfileContent(form.search_profile)
  );
}

export function TopicsPage() {
  const queryClient = useQueryClient();
  const [editingTopicId, setEditingTopicId] = useState<string | null>(null);
  const [form, setForm] = useState<TopicFormState>(emptyTopicForm);
  const [newHintInput, setNewHintInput] = useState("");
  const [activeTab, setActiveTab] = useState<TopicFormTab>("content");
  const [validationError, setValidationError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const topicsQuery = useQuery({
    queryKey: ["topics"],
    queryFn: api.listTopics,
  });

  const saveMutation = useMutation({
    mutationFn: async () => {
      const persistProfile = shouldPersistSearchProfile(form);
      const config: TopicConfig = {
        schema_version: persistProfile ? "0.2" : "0.1",
        writing_skill: form.writing_skill.trim(),
        structure_hint: form.structure_hint.map((s) => s.trim()).filter(Boolean),
        scene_rules: {
          min_scenes: Number(form.min_scenes),
          max_scenes: Number(form.max_scenes),
          scene_duration_range_s: [Number(form.min_scene_dur), Number(form.max_scene_dur)],
        },
        extra_fields: form.extra_fields.map((f) => ({
          key: f.key.trim(),
          label: f.label.trim(),
          type: f.type,
          required: f.required,
          options: f.type === "select" ? f.options.map((o) => o.trim()).filter(Boolean) : [],
        })),
        kb_scope: {},
        footage_hints: persistProfile
          ? buildSearchProfile(form.search_profile, form.legacy_hints)
          : {},
      };

      if (editingTopicId) {
        return api.updateTopic(editingTopicId, {
          name: form.name.trim(),
          is_active: form.is_active,
          config,
        });
      }
      return api.createTopic({
        name: form.name.trim(),
        config,
      });
    },
    onSuccess: (saved) => {
      queryClient.invalidateQueries({ queryKey: ["topics"] });
      setEditingTopicId(saved.id);
      setForm(topicToForm(saved));
      setValidationError(null);
      setSuccessMsg(`Đã lưu Topic "${saved.name}" (v${saved.current_version}).`);
    },
  });

  const startNewTopic = () => {
    setEditingTopicId(null);
    setForm(emptyTopicForm());
    setActiveTab("content");
    setValidationError(null);
    setSuccessMsg(null);
  };

  const selectTopic = (topic: TopicDTO) => {
    setEditingTopicId(topic.id);
    setForm(topicToForm(topic));
    setValidationError(null);
    setSuccessMsg(null);
  };

  const fillTemplate = () => {
    setForm({
      name: form.name || "Review Sản Phẩm Ngắn (TikTok/Reels)",
      is_active: true,
      writing_skill: [
        "# Kỹ năng viết kịch bản Review ngắn",
        "- 3 giây đầu phải có hook trực diện đánh vào nỗi đau hoặc sự tò mò của người xem.",
        "- Mỗi scene giữ câu thoại ngắn gọn, tự nhiên như văn nói tiếng Việt.",
        "- Luôn mô tả rõ bối cảnh quay (footage_query.visual) để tìm clip minh họa chính xác.",
      ].join("\n"),
      structure_hint: [
        "Hook gây tò mò (0-3s)",
        "Bối cảnh / Vấn đề thường gặp",
        "Điểm nổi bật sản phẩm",
        "Bằng chứng / Trải nghiệm thực tế",
        "CTA kêu gọi hành động",
      ],
      min_scenes: 4,
      max_scenes: 8,
      min_scene_dur: 3,
      max_scene_dur: 10,
      extra_fields: [
        {
          key: "product_name",
          label: "Tên sản phẩm / dịch vụ",
          type: "text",
          required: true,
          options: [],
        },
        {
          key: "key_benefits",
          label: "3 điểm nổi bật chính",
          type: "textarea",
          required: true,
          options: [],
        },
        {
          key: "platform",
          label: "Nền tảng đăng tải",
          type: "select",
          required: false,
          options: ["TikTok", "YouTube Shorts", "Facebook Reels"],
        },
      ],
      search_profile: form.search_profile,
      legacy_hints: form.legacy_hints,
      profile_structured: form.profile_structured,
    });
    setValidationError(null);
    setActiveTab("footage");
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setSuccessMsg(null);

    if (form.name.trim().length < 2) {
      setValidationError("Tên Topic phải có ít nhất 2 ký tự.");
      return;
    }
    if (!form.writing_skill.trim()) {
      setValidationError("Writing Skill (Markdown) không được để trống.");
      return;
    }
    if (form.min_scenes < 1 || form.min_scenes > form.max_scenes) {
      setValidationError("Số scene tối thiểu phải >= 1 và <= số scene tối đa.");
      return;
    }
    if (form.min_scene_dur <= 0 || form.max_scene_dur < form.min_scene_dur) {
      setValidationError("Thời lượng mỗi scene không hợp lệ (0 < min <= max).");
      return;
    }

    const seenKeys = new Set<string>();
    for (let i = 0; i < form.extra_fields.length; i++) {
      const f = form.extra_fields[i];
      if (!f) continue;
      if (!EXTRA_FIELD_KEY_REGEX.test(f.key)) {
        setValidationError(
          `Extra field #${i + 1}: key "${f.key}" phải khớp ^[a-z][a-z0-9_]*$ (chữ thường, số, gạch dưới, bắt đầu bằng chữ cái).`,
        );
        return;
      }
      if (!f.label.trim()) {
        setValidationError(`Extra field "${f.key}": Label không được để trống.`);
        return;
      }
      if (seenKeys.has(f.key)) {
        setValidationError(`Extra field key "${f.key}" bị trùng lặp.`);
        return;
      }
      seenKeys.add(f.key);
      if (f.type === "select" && f.options.filter((o) => o.trim()).length === 0) {
        setValidationError(`Extra field "${f.key}" (select) cần ít nhất 1 option.`);
        return;
      }
    }

    setValidationError(null);
    saveMutation.mutate();
  };

  const addExtraField = () => {
    const idx = form.extra_fields.length + 1;
    setForm((prev) => ({
      ...prev,
      extra_fields: [
        ...prev.extra_fields,
        {
          key: `field_${idx}`,
          label: `Trường thông tin ${idx}`,
          type: "text",
          required: false,
          options: [],
        },
      ],
    }));
  };

  const updateExtraField = (index: number, patch: Partial<ExtraFieldDef>) => {
    setForm((prev) => ({
      ...prev,
      extra_fields: prev.extra_fields.map((f, i) => (i === index ? { ...f, ...patch } : f)),
    }));
  };

  const removeExtraField = (index: number) => {
    setForm((prev) => ({
      ...prev,
      extra_fields: prev.extra_fields.filter((_, i) => i !== index),
    }));
  };

  const moveExtraField = (index: number, dir: -1 | 1) => {
    const target = index + dir;
    if (target < 0 || target >= form.extra_fields.length) return;
    setForm((prev) => {
      const next = [...prev.extra_fields];
      const current = next[index];
      const swap = next[target];
      if (!current || !swap) return prev;
      next[index] = swap;
      next[target] = current;
      return { ...prev, extra_fields: next };
    });
  };

  const addStructureHint = () => {
    const val = newHintInput.trim();
    if (!val) return;
    setForm((prev) => ({ ...prev, structure_hint: [...prev.structure_hint, val] }));
    setNewHintInput("");
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Quản lý Topics (C2 Config)</h1>
          <p className="text-xs text-slate-500">
            Cấu hình writing skill (Markdown), luật chia scene và form brief động (`extra_fields`) cho Agent.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="outline" size="sm" onClick={fillTemplate}>
            <Sparkles className="h-3.5 w-3.5" />
            Điền mẫu nhanh
          </Button>
          <Button size="sm" onClick={startNewTopic}>
            <Plus className="h-3.5 w-3.5" />
            Tạo Topic mới
          </Button>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* Left: Topics list */}
        <div className="lg:col-span-4 space-y-3">
          <Card>
            <CardHeader>
              <CardTitle className="text-sm">Danh sách Topics</CardTitle>
              <CardDescription>
                {topicsQuery.data ? `${topicsQuery.data.length} topic` : "Đang tải..."}
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-2">
              {topicsQuery.isLoading ? (
                <div className="py-6 flex justify-center">
                  <Spinner label="Đang tải danh sách topics..." />
                </div>
              ) : topicsQuery.error ? (
                <Alert error={topicsQuery.error} />
              ) : !topicsQuery.data || topicsQuery.data.length === 0 ? (
                <EmptyState
                  icon={<Layers className="h-8 w-8" />}
                  title="Chưa có Topic nào"
                  description="Tạo Topic đầu tiên để bắt đầu định nghĩa kịch bản và form tạo project."
                />
              ) : (
                topicsQuery.data.map((topic) => {
                  const selected = topic.id === editingTopicId;
                  return (
                    <button
                      key={topic.id}
                      type="button"
                      onClick={() => selectTopic(topic)}
                      className={`w-full rounded-lg border p-3 text-left transition-colors cursor-pointer ${
                        selected
                          ? "border-indigo-500 bg-indigo-50/70"
                          : "border-slate-200 bg-white hover:bg-slate-50"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-medium text-sm text-slate-900 truncate">
                          {topic.name}
                        </span>
                        <Badge tone={topic.is_active ? "emerald" : "neutral"}>
                          {topic.is_active ? "Active" : "Inactive"}
                        </Badge>
                      </div>
                      <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
                        <span>v{topic.current_version}</span>
                        <span>•</span>
                        <span>
                          {topic.config.scene_rules.min_scenes}–{topic.config.scene_rules.max_scenes} scenes
                        </span>
                        <span>•</span>
                        <span>{topic.config.extra_fields.length} extra fields</span>
                      </div>
                      <div className="mt-1 text-[10px] text-slate-400">
                        Tạo lúc {formatDateTime(topic.created_at)}
                      </div>
                    </button>
                  );
                })
              )}
            </CardContent>
          </Card>
        </div>

        {/* Right: Create / Edit Topic Form */}
        <div className="lg:col-span-8">
          <form onSubmit={handleSubmit}>
            <Card>
              <CardHeader className="flex flex-row items-center justify-between gap-3">
                <div>
                  <CardTitle>
                    {editingTopicId ? "Chỉnh sửa Topic" : "Tạo Topic mới"}
                  </CardTitle>
                  <CardDescription>
                    {editingTopicId
                      ? `ID: ${editingTopicId} — Lưu sẽ tạo version config mới.`
                      : "Khởi tạo Topic mới với writing_skill và extra_fields."}
                  </CardDescription>
                </div>
                <Button type="submit" disabled={saveMutation.isPending}>
                  <Save className="h-4 w-4" />
                  {saveMutation.isPending ? "Đang lưu..." : editingTopicId ? "Cập nhật Topic" : "Tạo Topic"}
                </Button>
              </CardHeader>

              <CardContent className="space-y-5">
                {validationError ? (
                  <Alert variant="error" message={validationError} onDismiss={() => setValidationError(null)} />
                ) : null}
                {saveMutation.error ? <Alert error={saveMutation.error} /> : null}
                {successMsg ? (
                  <Alert variant="success" message={successMsg} onDismiss={() => setSuccessMsg(null)} />
                ) : null}

                <div role="tablist" aria-label="Nhóm cấu hình Topic" className="flex gap-1 border-b border-slate-200">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={activeTab === "content"}
                    onClick={() => setActiveTab("content")}
                    className={`px-4 py-2 text-sm font-medium border-b-2 -mb-px ${
                      activeTab === "content"
                        ? "border-indigo-600 text-indigo-600"
                        : "border-transparent text-slate-500 hover:text-slate-900"
                    }`}
                  >
                    Nội dung
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={activeTab === "footage"}
                    onClick={() => setActiveTab("footage")}
                    className={`inline-flex items-center gap-1.5 px-4 py-2 text-sm font-medium border-b-2 -mb-px ${
                      activeTab === "footage"
                        ? "border-indigo-600 text-indigo-600"
                        : "border-transparent text-slate-500 hover:text-slate-900"
                    }`}
                  >
                    <Film className="h-3.5 w-3.5" />
                    Tìm footage
                  </button>
                </div>

                <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                  <div className="sm:col-span-2">
                    <Label htmlFor="topic-name" required>
                      Tên Topic
                    </Label>
                    <Input
                      id="topic-name"
                      value={form.name}
                      onChange={(e) => setForm((p) => ({ ...p, name: e.target.value }))}
                      placeholder="VD: Review Sản Phẩm Tech 45s"
                    />
                  </div>

                  {editingTopicId ? (
                    <div className="flex items-end pb-1.5">
                      <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={form.is_active}
                          onChange={(e) => setForm((p) => ({ ...p, is_active: e.target.checked }))}
                          className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                        />
                        <span>Đang kích hoạt (Active)</span>
                      </label>
                    </div>
                  ) : null}
                </div>

                {activeTab === "footage" ? (
                  <SearchProfileEditor
                    profile={form.search_profile}
                    legacyHints={form.legacy_hints}
                    topicName={form.name}
                    topicVersion={null}
                    onChange={(search_profile) => setForm((p) => ({ ...p, search_profile }))}
                  />
                ) : null}

                <div className={activeTab === "content" ? "space-y-5" : "hidden"}>
                {/* Writing skill Markdown */}
                <div>
                  <Label htmlFor="writing-skill" required>
                    Writing Skill (Markdown — nạp thành SKILL.md cho Agent)
                  </Label>
                  <Textarea
                    id="writing-skill"
                    rows={7}
                    className="font-mono text-xs leading-relaxed"
                    value={form.writing_skill}
                    onChange={(e) => setForm((p) => ({ ...p, writing_skill: e.target.value }))}
                    placeholder="# Hướng dẫn phong cách viết, giọng văn, cấu trúc hook, quy tắc tìm footage..."
                  />
                </div>

                {/* Scene Rules */}
                <div className="rounded-lg border border-slate-200 bg-slate-50/60 p-4 space-y-3">
                  <div className="flex items-center gap-2 text-xs font-semibold text-slate-800">
                    <FileText className="h-3.5 w-3.5 text-indigo-600" />
                    <span>Quy tắc Scene (SceneRules)</span>
                  </div>
                  <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                    <div>
                      <Label htmlFor="min-scenes">Min scenes</Label>
                      <Input
                        id="min-scenes"
                        type="number"
                        min={1}
                        max={50}
                        value={form.min_scenes}
                        onChange={(e) =>
                          setForm((p) => ({ ...p, min_scenes: Number(e.target.value) || 1 }))
                        }
                      />
                    </div>
                    <div>
                      <Label htmlFor="max-scenes">Max scenes</Label>
                      <Input
                        id="max-scenes"
                        type="number"
                        min={1}
                        max={50}
                        value={form.max_scenes}
                        onChange={(e) =>
                          setForm((p) => ({ ...p, max_scenes: Number(e.target.value) || 1 }))
                        }
                      />
                    </div>
                    <div>
                      <Label htmlFor="min-dur">Min duration (s)</Label>
                      <Input
                        id="min-dur"
                        type="number"
                        step="0.5"
                        min={0.5}
                        max={60}
                        value={form.min_scene_dur}
                        onChange={(e) =>
                          setForm((p) => ({ ...p, min_scene_dur: Number(e.target.value) || 1 }))
                        }
                      />
                    </div>
                    <div>
                      <Label htmlFor="max-dur">Max duration (s)</Label>
                      <Input
                        id="max-dur"
                        type="number"
                        step="0.5"
                        min={1}
                        max={60}
                        value={form.max_scene_dur}
                        onChange={(e) =>
                          setForm((p) => ({ ...p, max_scene_dur: Number(e.target.value) || 1 }))
                        }
                      />
                    </div>
                  </div>
                </div>

                {/* Structure Hint */}
                <div className="space-y-2">
                  <Label>Gợi ý cấu trúc (Structure Hint)</Label>
                  <div className="flex gap-2">
                    <Input
                      value={newHintInput}
                      onChange={(e) => setNewHintInput(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") {
                          e.preventDefault();
                          addStructureHint();
                        }
                      }}
                      placeholder="Thêm bước cấu trúc (VD: Hook 3s đầu)..."
                    />
                    <Button type="button" variant="outline" onClick={addStructureHint}>
                      Thêm
                    </Button>
                  </div>
                  {form.structure_hint.length > 0 ? (
                    <div className="flex flex-wrap gap-1.5 pt-1">
                      {form.structure_hint.map((hint, idx) => (
                        <span
                          key={idx}
                          className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-100 px-2.5 py-1 text-xs text-slate-700"
                        >
                          <span className="font-semibold text-indigo-600">{idx + 1}.</span>
                          <span>{hint}</span>
                          <button
                            type="button"
                            onClick={() =>
                              setForm((p) => ({
                                ...p,
                                structure_hint: p.structure_hint.filter((_, i) => i !== idx),
                              }))
                            }
                            className="ml-0.5 text-slate-400 hover:text-rose-600 cursor-pointer"
                            aria-label="Xóa bước"
                          >
                            ×
                          </button>
                        </span>
                      ))}
                    </div>
                  ) : null}
                </div>

                {/* Dynamic Extra Fields Builder */}
                <div className="space-y-3 rounded-lg border border-slate-200 p-4">
                  <div className="flex items-center justify-between gap-2">
                    <div>
                      <h4 className="text-xs font-semibold text-slate-800">
                        Extra Fields Builder (Form động khi tạo Project)
                      </h4>
                      <p className="text-[11px] text-slate-500">
                        Key phải khớp regex <code className="font-mono">^[a-z][a-z0-9_]*$</code>.
                      </p>
                    </div>
                    <Button type="button" variant="outline" size="sm" onClick={addExtraField}>
                      <Plus className="h-3.5 w-3.5" />
                      Thêm field
                    </Button>
                  </div>

                  {form.extra_fields.length === 0 ? (
                    <p className="text-xs text-slate-400 italic py-2">
                      Chưa có extra field nào. Bấm "Thêm field" nếu Topic cần input riêng (tên sản phẩm, ưu điểm, CTA...).
                    </p>
                  ) : (
                    <div className="space-y-3">
                      {form.extra_fields.map((field, index) => {
                        const keyValid = EXTRA_FIELD_KEY_REGEX.test(field.key);
                        return (
                          <div
                            key={index}
                            className="rounded-lg border border-slate-200 bg-slate-50/70 p-3 space-y-2.5"
                          >
                            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-12">
                              <div className="sm:col-span-4">
                                <Label>Label hiển thị</Label>
                                <Input
                                  value={field.label}
                                  onChange={(e) => {
                                    const label = e.target.value;
                                    updateExtraField(index, { label });
                                  }}
                                  placeholder="VD: Tên sản phẩm"
                                />
                              </div>

                              <div className="sm:col-span-4">
                                <div className="flex items-center justify-between">
                                  <Label>Key</Label>
                                  <button
                                    type="button"
                                    className="text-[10px] text-indigo-600 hover:underline cursor-pointer"
                                    onClick={() =>
                                      updateExtraField(index, {
                                        key: slugifyKey(field.label) || `field_${index + 1}`,
                                      })
                                    }
                                  >
                                    Auto từ label
                                  </button>
                                </div>
                                <Input
                                  value={field.key}
                                  className={!keyValid ? "border-rose-400 focus:border-rose-500" : ""}
                                  onChange={(e) => updateExtraField(index, { key: e.target.value })}
                                  placeholder="product_name"
                                />
                                {!keyValid ? (
                                  <p className="mt-0.5 text-[10px] text-rose-600">
                                    Phải khớp ^[a-z][a-z0-9_]*$
                                  </p>
                                ) : null}
                              </div>

                              <div className="sm:col-span-2">
                                <Label>Loại input</Label>
                                <Select
                                  value={field.type}
                                  onChange={(e) =>
                                    updateExtraField(index, {
                                      type: e.target.value as ExtraFieldType,
                                    })
                                  }
                                >
                                  <option value="text">text</option>
                                  <option value="textarea">textarea</option>
                                  <option value="number">number</option>
                                  <option value="select">select</option>
                                </Select>
                              </div>

                              <div className="sm:col-span-2 flex items-end justify-between gap-1 pb-1">
                                <label className="inline-flex items-center gap-1.5 text-xs text-slate-700 cursor-pointer">
                                  <input
                                    type="checkbox"
                                    checked={field.required}
                                    onChange={(e) =>
                                      updateExtraField(index, { required: e.target.checked })
                                    }
                                    className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-600"
                                  />
                                  <span>Bắt buộc</span>
                                </label>
                                <div className="flex items-center gap-0.5">
                                  <Button
                                    type="button"
                                    variant="ghost"
                                    size="icon"
                                    onClick={() => moveExtraField(index, -1)}
                                    disabled={index === 0}
                                    title="Lên"
                                  >
                                    <ArrowUp className="h-3.5 w-3.5" />
                                  </Button>
                                  <Button
                                    type="button"
                                    variant="ghost"
                                    size="icon"
                                    onClick={() => moveExtraField(index, 1)}
                                    disabled={index === form.extra_fields.length - 1}
                                    title="Xuống"
                                  >
                                    <ArrowDown className="h-3.5 w-3.5" />
                                  </Button>
                                  <Button
                                    type="button"
                                    variant="ghost"
                                    size="icon"
                                    onClick={() => removeExtraField(index)}
                                    title="Xóa field"
                                  >
                                    <Trash2 className="h-3.5 w-3.5 text-rose-500" />
                                  </Button>
                                </div>
                              </div>
                            </div>

                            {field.type === "select" ? (
                              <div>
                                <Label>Danh sách lựa chọn (phân tách bằng dấu phẩy)</Label>
                                <Input
                                  value={field.options.join(", ")}
                                  onChange={(e) =>
                                    updateExtraField(index, {
                                      options: parseTagsInput(e.target.value),
                                    })
                                  }
                                  placeholder="TikTok, YouTube Shorts, Instagram Reels"
                                />
                              </div>
                            ) : null}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
                </div>
              </CardContent>
            </Card>
          </form>
        </div>
      </div>
    </div>
  );
}
