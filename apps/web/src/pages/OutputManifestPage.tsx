import { useQuery } from "@tanstack/react-query";
import {
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Download,
  FileJson,
  Pause,
  Play,
  SkipBack,
  SkipForward,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "@/api/client";
import type { AspectRatio } from "@/api/types";
import { SelectionSourceBadge } from "@/components/StatusBadge";
import { WorkflowStepper } from "@/components/WorkflowStepper";
import { Alert } from "@/components/ui/Alert";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { Spinner } from "@/components/ui/Spinner";
import { formatDateTime, formatDuration } from "@/lib/utils";

function getAspectClass(ratio?: AspectRatio): string {
  switch (ratio) {
    case "9:16":
      return "aspect-[9/16] max-h-[540px] mx-auto";
    case "1:1":
      return "aspect-square max-h-[480px] mx-auto";
    default:
      return "aspect-video w-full";
  }
}

export function OutputManifestPage() {
  const { id: projectId = "" } = useParams<{ id: string }>();
  const videoRef = useRef<HTMLVideoElement | null>(null);

  const projectQuery = useQuery({
    queryKey: ["project", projectId],
    queryFn: () => api.getProject(projectId),
    enabled: Boolean(projectId),
  });

  const manifestQuery = useQuery({
    queryKey: ["manifest", projectId],
    queryFn: () => api.getManifest(projectId),
    enabled: Boolean(projectId),
  });

  const scenes = useMemo(() => {
    const list = manifestQuery.data?.data.scenes ?? [];
    return [...list].sort((a, b) => a.order - b.order);
  }, [manifestQuery.data]);

  const [currentIndex, setCurrentIndex] = useState(0);
  const [isSequencePlaying, setIsSequencePlaying] = useState(false);
  const [jsonExpanded, setJsonExpanded] = useState(true);
  const [copied, setCopied] = useState(false);

  const currentScene = scenes[currentIndex] ?? null;
  const currentUrl =
    currentScene && manifestQuery.data
      ? manifestQuery.data.playable_urls[currentScene.scene_id] ?? ""
      : "";

  // Auto-play when advancing scenes during sequential playback
  useEffect(() => {
    const video = videoRef.current;
    if (!video || !currentUrl) return;
    if (isSequencePlaying) {
      video.play().catch(() => {
        setIsSequencePlaying(false);
      });
    }
  }, [currentIndex, currentUrl, isSequencePlaying]);

  const handleLoadedMetadata = () => {
    const video = videoRef.current;
    if (!video || !currentScene) return;
    const startAt = currentScene.footage.in_s;
    if (startAt > 0 && Number.isFinite(video.duration) && startAt < video.duration) {
      video.currentTime = startAt;
    }
  };

  const advanceToNextScene = () => {
    if (currentIndex < scenes.length - 1) {
      setCurrentIndex((i) => i + 1);
    } else {
      setIsSequencePlaying(false);
    }
  };

  const handleTimeUpdate = () => {
    const video = videoRef.current;
    if (!video || !currentScene || !isSequencePlaying) return;
    const outS = currentScene.footage.out_s;
    if (outS > 0 && video.currentTime >= outS) {
      advanceToNextScene();
    }
  };

  const togglePlaySequence = () => {
    const video = videoRef.current;
    if (!video) return;
    if (isSequencePlaying) {
      video.pause();
      setIsSequencePlaying(false);
    } else {
      setIsSequencePlaying(true);
      video.play().catch(() => {
        setIsSequencePlaying(false);
      });
    }
  };

  const formattedJson = useMemo(() => {
    if (!manifestQuery.data) return "";
    return JSON.stringify(manifestQuery.data.data, null, 2);
  }, [manifestQuery.data]);

  const handleCopyJson = async () => {
    if (!formattedJson) return;
    await navigator.clipboard.writeText(formattedJson);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const handleDownloadJson = () => {
    if (!formattedJson || !manifestQuery.data) return;
    const blob = new Blob([formattedJson], { type: "application/json;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `manifest-${manifestQuery.data.project_id}-v${manifestQuery.data.script_version}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  if (projectQuery.isLoading || manifestQuery.isLoading) {
    return (
      <div className="py-16 flex justify-center">
        <Spinner label="Đang tải ProductionManifest & presigned URLs..." />
      </div>
    );
  }

  if (projectQuery.error || manifestQuery.error) {
    return (
      <div className="space-y-4">
        <WorkflowStepper
          activeStep="output"
          project={projectQuery.data?.project}
          topicName={projectQuery.data?.topic.name}
        />
        <Alert error={manifestQuery.error ?? projectQuery.error} />
        <Link to={`/projects/${projectId}/footage`}>
          <Button variant="outline">Quay lại Verify Footage</Button>
        </Link>
      </div>
    );
  }

  const manifest = manifestQuery.data;
  const project = projectQuery.data?.project;
  const topic = projectQuery.data?.topic;

  return (
    <div className="space-y-4">
      <WorkflowStepper activeStep="output" project={project} topicName={topic?.name} />

      {!manifest || scenes.length === 0 ? (
        <EmptyState
          icon={<FileJson className="h-10 w-10" />}
          title="Chưa có ProductionManifest"
          description="Hãy hoàn thành chọn footage và bấm Approve ở bước Verify Footage."
          action={
            <Link to={`/projects/${projectId}/footage`}>
              <Button>Tới Verify Footage</Button>
            </Link>
          }
        />
      ) : (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-12 items-start">
          {/* LEFT: Sequential Proxy Player */}
          <div className="lg:col-span-6 space-y-4">
            <Card>
              <CardHeader className="py-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <CardTitle className="text-sm">Sequential Proxy Player</CardTitle>
                    <CardDescription>
                      Phát nối tiếp {scenes.length} scenes theo ProductionManifest (C6)
                    </CardDescription>
                  </div>
                  <Badge tone="indigo">
                    Scene {currentIndex + 1} / {scenes.length}
                  </Badge>
                </div>
              </CardHeader>

              <CardContent className="space-y-3">
                {/* Video stage with overlays */}
                <div className="relative rounded-xl bg-slate-950 p-2 overflow-hidden">
                  <div
                    className={`relative overflow-hidden rounded-lg bg-black ${getAspectClass(
                      manifest.data.params.aspect_ratio,
                    )}`}
                  >
                    {currentUrl ? (
                      <video
                        ref={videoRef}
                        key={`${currentScene?.scene_id}-${currentUrl}`}
                        src={currentUrl}
                        controls
                        playsInline
                        onLoadedMetadata={handleLoadedMetadata}
                        onTimeUpdate={handleTimeUpdate}
                        onEnded={advanceToNextScene}
                        className="h-full w-full object-contain"
                      />
                    ) : (
                      <div className="flex h-full w-full items-center justify-center text-xs text-slate-400">
                        Không có playable_url cho scene {currentScene?.scene_id}
                      </div>
                    )}

                    {/* On-screen text overlay */}
                    {currentScene?.on_screen_text ? (
                      <div className="pointer-events-none absolute top-4 left-4 right-4 flex justify-center">
                        <div className="rounded-lg bg-amber-400/95 px-3 py-1.5 text-center text-xs font-bold text-slate-950 shadow-md">
                          {currentScene.on_screen_text}
                        </div>
                      </div>
                    ) : null}

                    {/* Narration subtitle overlay */}
                    {currentScene?.narration ? (
                      <div className="pointer-events-none absolute bottom-12 left-3 right-3 flex justify-center">
                        <div className="rounded-lg bg-black/75 px-3 py-2 text-center text-xs text-white backdrop-blur-xs">
                          {currentScene.narration}
                        </div>
                      </div>
                    ) : null}
                  </div>
                </div>

                {/* Transport controls */}
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2">
                  <div className="flex items-center gap-1.5">
                    <Button
                      variant="outline"
                      size="icon"
                      onClick={() => setCurrentIndex((i) => Math.max(0, i - 1))}
                      disabled={currentIndex === 0}
                      title="Scene trước"
                    >
                      <SkipBack className="h-3.5 w-3.5" />
                    </Button>
                    <Button size="sm" onClick={togglePlaySequence}>
                      {isSequencePlaying ? (
                        <>
                          <Pause className="h-3.5 w-3.5" />
                          <span>Tạm dừng</span>
                        </>
                      ) : (
                        <>
                          <Play className="h-3.5 w-3.5" />
                          <span>Phát nối tiếp</span>
                        </>
                      )}
                    </Button>
                    <Button
                      variant="outline"
                      size="icon"
                      onClick={() => setCurrentIndex((i) => Math.min(scenes.length - 1, i + 1))}
                      disabled={currentIndex >= scenes.length - 1}
                      title="Scene tiếp"
                    >
                      <SkipForward className="h-3.5 w-3.5" />
                    </Button>
                  </div>

                  {currentScene ? (
                    <div className="flex items-center gap-2 text-[11px] text-slate-600">
                      <SelectionSourceBadge source={currentScene.footage.source} />
                      <span className="font-mono">
                        {currentScene.footage.in_s}s → {currentScene.footage.out_s}s
                      </span>
                    </div>
                  ) : null}
                </div>

                {/* Scene timeline */}
                <div className="space-y-1.5">
                  <p className="text-[11px] font-semibold text-slate-600">Timeline Scenes</p>
                  <div className="space-y-1.5 max-h-60 overflow-y-auto">
                    {scenes.map((scene, idx) => {
                      const active = idx === currentIndex;
                      return (
                        <button
                          key={scene.scene_id}
                          type="button"
                          onClick={() => setCurrentIndex(idx)}
                          className={`w-full rounded-lg border px-3 py-2 text-left text-xs transition-colors cursor-pointer ${
                            active
                              ? "border-indigo-500 bg-indigo-50/70"
                              : "border-slate-200 bg-white hover:bg-slate-50"
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <div className="flex items-center gap-2 font-medium text-slate-900">
                              <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-bold">
                                #{scene.order}
                              </span>
                              <span>{scene.scene_id}</span>
                              <span className="text-[11px] text-slate-400">
                                ({formatDuration(scene.target_duration_s)})
                              </span>
                            </div>
                            <SelectionSourceBadge source={scene.footage.source} />
                          </div>
                          <p className="mt-1 line-clamp-1 text-[11px] text-slate-600">
                            {scene.narration}
                          </p>
                        </button>
                      );
                    })}
                  </div>
                </div>
              </CardContent>
            </Card>
          </div>

          {/* RIGHT: Summary & Collapsible Manifest JSON */}
          <div className="lg:col-span-6 space-y-4">
            <Card>
              <CardHeader className="py-3">
                <CardTitle className="text-sm">Thông tin xuất bản</CardTitle>
                <CardDescription>
                  Manifest ID: {manifest.id} • Script v{manifest.script_version} •{" "}
                  {formatDateTime(manifest.created_at)}
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-2.5 text-xs">
                <div className="rounded-lg bg-slate-50 p-3">
                  <span className="font-semibold text-slate-700">Hook: </span>
                  <span className="text-slate-800">{manifest.data.hook || "—"}</span>
                </div>
                <div className="rounded-lg bg-slate-50 p-3">
                  <span className="font-semibold text-slate-700">Caption: </span>
                  <span className="text-slate-800">{manifest.data.caption || "—"}</span>
                </div>
                <div className="rounded-lg bg-slate-50 p-3">
                  <span className="font-semibold text-slate-700">CTA: </span>
                  <span className="text-slate-800">{manifest.data.cta || "—"}</span>
                </div>
              </CardContent>
            </Card>

            <Card>
              <CardHeader className="py-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <button
                    type="button"
                    onClick={() => setJsonExpanded((v) => !v)}
                    className="flex items-center gap-1.5 text-sm font-semibold text-slate-900 cursor-pointer"
                  >
                    {jsonExpanded ? (
                      <ChevronDown className="h-4 w-4 text-slate-500" />
                    ) : (
                      <ChevronRight className="h-4 w-4 text-slate-500" />
                    )}
                    <span>ProductionManifest JSON (C6)</span>
                  </button>

                  <div className="flex items-center gap-2">
                    <Button variant="outline" size="sm" onClick={handleCopyJson}>
                      {copied ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
                      {copied ? "Đã copy" : "Copy JSON"}
                    </Button>
                    <Button size="sm" onClick={handleDownloadJson}>
                      <Download className="h-3.5 w-3.5" />
                      Tải JSON
                    </Button>
                  </div>
                </div>
              </CardHeader>

              {jsonExpanded ? (
                <CardContent className="pt-2">
                  <pre className="max-h-[500px] overflow-auto rounded-lg border border-slate-200 bg-slate-950 p-4 text-[11px] font-mono leading-relaxed text-slate-100">
                    {formattedJson}
                  </pre>
                </CardContent>
              ) : null}
            </Card>
          </div>
        </div>
      )}
    </div>
  );
}
