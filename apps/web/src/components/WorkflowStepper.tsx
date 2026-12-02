import { Check, ChevronRight } from "lucide-react";
import { Link } from "react-router-dom";
import type { ProjectDTO, ProjectStatus } from "@/api/types";
import { ProjectStatusBadge } from "@/components/StatusBadge";
import { cn, formatDuration } from "@/lib/utils";

export type WorkflowStepKey = "topic" | "scripting" | "footage" | "output";

interface StepDef {
  key: WorkflowStepKey;
  index: number;
  label: string;
  sublabel: string;
}

const STEPS: StepDef[] = [
  { key: "topic", index: 1, label: "Topic", sublabel: "Brief & Params" },
  { key: "scripting", index: 2, label: "Scripting", sublabel: "AI Chat & Editor" },
  { key: "footage", index: 3, label: "Verify Footage", sublabel: "Search & Trim" },
  { key: "output", index: 4, label: "Output Manifest", sublabel: "Preview & Export" },
];

function getStatusRank(status?: ProjectStatus): number {
  switch (status) {
    case "draft":
    case "scripting":
      return 2;
    case "script_approved":
    case "footage_review":
      return 3;
    case "footage_approved":
    case "done":
      return 4;
    default:
      return 1;
  }
}

export function WorkflowStepper({
  activeStep,
  project,
  topicName,
}: {
  activeStep: WorkflowStepKey;
  project?: ProjectDTO;
  topicName?: string;
}) {
  const rank = getStatusRank(project?.status);

  const getStepHref = (step: WorkflowStepKey): string | null => {
    if (!project) return step === "topic" ? "/projects/new" : null;
    switch (step) {
      case "topic":
        return "/topics";
      case "scripting":
        return `/projects/${project.id}/script`;
      case "footage":
        return rank >= 3 ? `/projects/${project.id}/footage` : null;
      case "output":
        return rank >= 4 ? `/projects/${project.id}/output` : null;
    }
  };

  return (
    <div className="mb-5 rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-xs">
      <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
        {project ? (
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="truncate text-base font-semibold text-slate-900">{project.name}</h1>
              <ProjectStatusBadge status={project.status} />
            </div>
            <p className="mt-0.5 text-xs text-slate-500">
              {topicName ? <span>Topic: {topicName} • </span> : null}
              <span>{project.params.aspect_ratio}</span>
              <span> • Mục tiêu {formatDuration(project.params.target_duration_s)}</span>
              <span> • Script v{project.current_script_version}</span>
            </p>
          </div>
        ) : (
          <div>
            <h1 className="text-base font-semibold text-slate-900">Khởi tạo Project mới</h1>
            <p className="text-xs text-slate-500">
              Chọn Topic, thiết lập thông số và điền form brief động.
            </p>
          </div>
        )}

        <ol className="flex flex-wrap items-center gap-1.5">
          {STEPS.map((step, i) => {
            const isCurrent = step.key === activeStep;
            const isCompleted = project ? rank > step.index : false;
            const href = getStepHref(step.key);
            const isAccessible = Boolean(href);

            const content = (
              <div
                className={cn(
                  "flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs transition-colors",
                  isCurrent
                    ? "bg-indigo-50 text-indigo-800 ring-1 ring-indigo-200"
                    : isCompleted
                      ? "bg-emerald-50/70 text-emerald-800 hover:bg-emerald-100/70"
                      : isAccessible
                        ? "text-slate-700 hover:bg-slate-100"
                        : "text-slate-400 cursor-not-allowed",
                )}
              >
                <span
                  className={cn(
                    "flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold",
                    isCurrent
                      ? "bg-indigo-600 text-white"
                      : isCompleted
                        ? "bg-emerald-600 text-white"
                        : "bg-slate-200 text-slate-600",
                  )}
                >
                  {isCompleted && !isCurrent ? <Check className="h-3 w-3" /> : step.index}
                </span>
                <div className="leading-tight">
                  <div className="font-medium">{step.label}</div>
                  <div className="hidden sm:block text-[10px] opacity-75">{step.sublabel}</div>
                </div>
              </div>
            );

            return (
              <li key={step.key} className="flex items-center gap-1">
                {href && !isCurrent ? <Link to={href}>{content}</Link> : content}
                {i < STEPS.length - 1 ? (
                  <ChevronRight className="h-3.5 w-3.5 text-slate-300 shrink-0" />
                ) : null}
              </li>
            );
          })}
        </ol>
      </div>
    </div>
  );
}
