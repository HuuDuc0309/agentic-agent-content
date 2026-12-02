import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Layers } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "@/api/client";
import type { AspectRatio, OutputLanguage, ProjectParams } from "@/api/types";
import { WorkflowStepper } from "@/components/WorkflowStepper";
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

export function NewProjectPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const topicsQuery = useQuery({
    queryKey: ["topics"],
    queryFn: api.listTopics,
  });

  const activeTopics = useMemo(
    () => (topicsQuery.data ?? []).filter((t) => t.is_active),
    [topicsQuery.data],
  );

  const [name, setName] = useState("");
  const [selectedTopicId, setSelectedTopicId] = useState("");
  const [targetDuration, setTargetDuration] = useState(45);
  const [aspectRatio, setAspectRatio] = useState<AspectRatio>("9:16");
  const [outputLanguage, setOutputLanguage] = useState<OutputLanguage>("vi");
  const [tone, setTone] = useState("thân thiện");
  const [audience, setAudience] = useState("phổ thông");
  const [extraValues, setExtraValues] = useState<Record<string, string>>({});
  const [validationError, setValidationError] = useState<string | null>(null);

  useEffect(() => {
    if (!selectedTopicId && activeTopics.length > 0 && activeTopics[0]) {
      setSelectedTopicId(activeTopics[0].id);
    }
  }, [activeTopics, selectedTopicId]);

  const selectedTopic = useMemo(
    () => (topicsQuery.data ?? []).find((t) => t.id === selectedTopicId) ?? null,
    [selectedTopicId, topicsQuery.data],
  );

  // Initialize select defaults when topic changes
  useEffect(() => {
    if (!selectedTopic) return;
    setExtraValues((prev) => {
      const next: Record<string, string> = {};
      for (const field of selectedTopic.config.extra_fields) {
        if (prev[field.key] !== undefined) {
          next[field.key] = prev[field.key] ?? "";
        } else if (field.type === "select" && field.options.length > 0) {
          next[field.key] = field.options[0] ?? "";
        } else {
          next[field.key] = "";
        }
      }
      return next;
    });
  }, [selectedTopic]);

  const createMutation = useMutation({
    mutationFn: async () => {
      if (!selectedTopic) {
        throw new Error("Vui lòng chọn Topic.");
      }

      const extraPayload: Record<string, unknown> = {};
      for (const field of selectedTopic.config.extra_fields) {
        const raw = extraValues[field.key] ?? "";
        if (field.type === "number") {
          if (raw.trim() !== "") {
            extraPayload[field.key] = Number(raw);
          }
        } else if (raw.trim() !== "") {
          extraPayload[field.key] = raw.trim();
        }
      }

      const params: ProjectParams = {
        schema_version: "0.1",
        target_duration_s: Number(targetDuration),
        output_language: outputLanguage,
        aspect_ratio: aspectRatio,
        tone: tone.trim() || "thân thiện",
        audience: audience.trim() || "phổ thông",
        extra: extraPayload,
      };

      return api.createProject({
        name: name.trim(),
        topic_id: selectedTopic.id,
        params,
      });
    },
    onSuccess: (detail) => {
      queryClient.invalidateQueries({ queryKey: ["projects"] });
      navigate(`/projects/${detail.project.id}/script`);
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (name.trim().length < 2) {
      setValidationError("Tên Project phải có ít nhất 2 ký tự.");
      return;
    }
    if (!selectedTopic) {
      setValidationError("Vui lòng chọn một Topic.");
      return;
    }
    if (targetDuration < 10 || targetDuration > 300) {
      setValidationError("Thời lượng mục tiêu phải từ 10 đến 300 giây.");
      return;
    }
    for (const field of selectedTopic.config.extra_fields) {
      const val = (extraValues[field.key] ?? "").trim();
      if (field.required && !val) {
        setValidationError(`Trường "${field.label}" là bắt buộc.`);
        return;
      }
      if (field.type === "number" && val && Number.isNaN(Number(val))) {
        setValidationError(`Trường "${field.label}" phải là số hợp lệ.`);
        return;
      }
    }

    setValidationError(null);
    createMutation.mutate();
  };

  return (
    <div>
      <WorkflowStepper activeStep="topic" />

      {topicsQuery.isLoading ? (
        <div className="py-12 flex justify-center">
          <Spinner label="Đang tải Topics..." />
        </div>
      ) : topicsQuery.error ? (
        <Alert error={topicsQuery.error} />
      ) : activeTopics.length === 0 ? (
        <EmptyState
          icon={<Layers className="h-10 w-10" />}
          title="Chưa có Topic đang kích hoạt"
          description="Bạn cần tạo ít nhất một Topic active trước khi tạo Project mới."
          action={
            <Link to="/topics">
              <Button>Đi tới Quản lý Topics</Button>
            </Link>
          }
        />
      ) : (
        <form onSubmit={handleSubmit} className="grid grid-cols-1 gap-5 lg:grid-cols-12">
          <div className="lg:col-span-8 space-y-5">
            <Card>
              <CardHeader>
                <CardTitle>Thông tin Project &amp; ProjectParams (C1)</CardTitle>
                <CardDescription>
                  Thiết lập mục tiêu thời lượng, tỷ lệ khung hình, giọng văn và thông tin theo Topic.
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-4">
                {validationError ? (
                  <Alert
                    variant="error"
                    message={validationError}
                    onDismiss={() => setValidationError(null)}
                  />
                ) : null}
                {createMutation.error ? <Alert error={createMutation.error} /> : null}

                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                  <div>
                    <Label htmlFor="project-name" required>
                      Tên Project
                    </Label>
                    <Input
                      id="project-name"
                      value={name}
                      onChange={(e) => setName(e.target.value)}
                      placeholder="VD: Video review Tai nghe chống ồn XYZ"
                    />
                  </div>

                  <div>
                    <Label htmlFor="project-topic" required>
                      Chọn Topic
                    </Label>
                    <Select
                      id="project-topic"
                      value={selectedTopicId}
                      onChange={(e) => setSelectedTopicId(e.target.value)}
                    >
                      {activeTopics.map((t) => (
                        <option key={t.id} value={t.id}>
                          {t.name} (v{t.current_version})
                        </option>
                      ))}
                    </Select>
                  </div>
                </div>

                <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                  <div>
                    <Label htmlFor="target-duration" required>
                      Thời lượng mục tiêu (10–300s)
                    </Label>
                    <Input
                      id="target-duration"
                      type="number"
                      min={10}
                      max={300}
                      value={targetDuration}
                      onChange={(e) => setTargetDuration(Number(e.target.value) || 45)}
                    />
                  </div>
                  <div>
                    <Label htmlFor="aspect-ratio" required>
                      Tỷ lệ khung hình
                    </Label>
                    <Select
                      id="aspect-ratio"
                      value={aspectRatio}
                      onChange={(e) => setAspectRatio(e.target.value as AspectRatio)}
                    >
                      <option value="9:16">9:16 (Dọc — TikTok/Reels/Shorts)</option>
                      <option value="16:9">16:9 (Ngang — YouTube)</option>
                      <option value="1:1">1:1 (Vuông — Social Feed)</option>
                    </Select>
                  </div>
                  <div>
                    <Label htmlFor="output-lang" required>
                      Ngôn ngữ đầu ra
                    </Label>
                    <Select
                      id="output-lang"
                      value={outputLanguage}
                      onChange={(e) => setOutputLanguage(e.target.value as OutputLanguage)}
                    >
                      <option value="vi">Tiếng Việt (vi)</option>
                      <option value="en">English (en)</option>
                    </Select>
                  </div>
                </div>

                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                  <div>
                    <Label htmlFor="tone" required>
                      Giọng điệu (Tone)
                    </Label>
                    <Input
                      id="tone"
                      value={tone}
                      onChange={(e) => setTone(e.target.value)}
                      placeholder="thân thiện, chuyên gia, hài hước..."
                    />
                  </div>
                  <div>
                    <Label htmlFor="audience" required>
                      Đối tượng khán giả (Audience)
                    </Label>
                    <Input
                      id="audience"
                      value={audience}
                      onChange={(e) => setAudience(e.target.value)}
                      placeholder="phổ thông, Gen Z, dân văn phòng..."
                    />
                  </div>
                </div>

                {/* Dynamic Extra Fields */}
                {selectedTopic && selectedTopic.config.extra_fields.length > 0 ? (
                  <div className="rounded-lg border border-indigo-100 bg-indigo-50/40 p-4 space-y-3">
                    <div className="flex items-center justify-between">
                      <h4 className="text-xs font-semibold text-indigo-900">
                        Thông tin bổ sung theo Topic "{selectedTopic.name}"
                      </h4>
                      <Badge tone="indigo">
                        {selectedTopic.config.extra_fields.length} trường
                      </Badge>
                    </div>

                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                      {selectedTopic.config.extra_fields.map((field) => {
                        const value = extraValues[field.key] ?? "";
                        const fullWidth = field.type === "textarea";
                        return (
                          <div key={field.key} className={fullWidth ? "sm:col-span-2" : ""}>
                            <Label htmlFor={`extra-${field.key}`} required={field.required}>
                              {field.label}
                            </Label>
                            {field.type === "textarea" ? (
                              <Textarea
                                id={`extra-${field.key}`}
                                rows={3}
                                value={value}
                                onChange={(e) =>
                                  setExtraValues((p) => ({ ...p, [field.key]: e.target.value }))
                                }
                              />
                            ) : field.type === "select" ? (
                              <Select
                                id={`extra-${field.key}`}
                                value={value}
                                onChange={(e) =>
                                  setExtraValues((p) => ({ ...p, [field.key]: e.target.value }))
                                }
                              >
                                {!field.required ? <option value="">-- Chọn --</option> : null}
                                {field.options.map((opt) => (
                                  <option key={opt} value={opt}>
                                    {opt}
                                  </option>
                                ))}
                              </Select>
                            ) : (
                              <Input
                                id={`extra-${field.key}`}
                                type={field.type === "number" ? "number" : "text"}
                                value={value}
                                onChange={(e) =>
                                  setExtraValues((p) => ({ ...p, [field.key]: e.target.value }))
                                }
                              />
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                ) : null}

                <div className="flex justify-end pt-2">
                  <Button type="submit" size="lg" disabled={createMutation.isPending}>
                    <span>
                      {createMutation.isPending
                        ? "Đang khởi tạo Project..."
                        : "Tạo Project & Bắt đầu viết kịch bản"}
                    </span>
                    <ArrowRight className="h-4 w-4" />
                  </Button>
                </div>
              </CardContent>
            </Card>
          </div>

          {/* Right: Topic preview */}
          <div className="lg:col-span-4">
            {selectedTopic ? (
              <Card>
                <CardHeader>
                  <CardTitle className="text-sm">Tham chiếu Topic: {selectedTopic.name}</CardTitle>
                  <CardDescription>
                    Rules: {selectedTopic.config.scene_rules.min_scenes}–
                    {selectedTopic.config.scene_rules.max_scenes} scenes (
                    {selectedTopic.config.scene_rules.scene_duration_range_s[0]}–
                    {selectedTopic.config.scene_rules.scene_duration_range_s[1]}s / scene)
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-3">
                  {selectedTopic.config.structure_hint.length > 0 ? (
                    <div>
                      <p className="text-xs font-semibold text-slate-700 mb-1">Cấu trúc gợi ý</p>
                      <ol className="list-decimal pl-4 space-y-0.5 text-xs text-slate-600">
                        {selectedTopic.config.structure_hint.map((step, i) => (
                          <li key={i}>{step}</li>
                        ))}
                      </ol>
                    </div>
                  ) : null}

                  <div>
                    <p className="text-xs font-semibold text-slate-700 mb-1">Writing Skill</p>
                    <pre className="max-h-72 overflow-y-auto whitespace-pre-wrap rounded-lg bg-slate-50 p-2.5 text-[11px] font-mono text-slate-700 border border-slate-200">
                      {selectedTopic.config.writing_skill}
                    </pre>
                  </div>
                </CardContent>
              </Card>
            ) : null}
          </div>
        </form>
      )}
    </div>
  );
}
