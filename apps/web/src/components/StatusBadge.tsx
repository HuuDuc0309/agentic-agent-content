import { Loader2 } from "lucide-react";
import { Badge, type BadgeTone } from "@/components/ui/Badge";
import type { FootageStatus, ProjectStatus, ScriptStatus, SelectionSource } from "@/api/types";
import { getProjectStatusLabel } from "@/lib/utils";

const projectStatusTones: Record<ProjectStatus, BadgeTone> = {
  draft: "neutral",
  scripting: "indigo",
  script_approved: "sky",
  footage_review: "amber",
  footage_approved: "violet",
  done: "emerald",
};

export function ProjectStatusBadge({ status }: { status: ProjectStatus }) {
  return <Badge tone={projectStatusTones[status]}>{getProjectStatusLabel(status)}</Badge>;
}

export function ScriptStatusBadge({ status }: { status: ScriptStatus }) {
  return (
    <Badge tone={status === "approved" ? "emerald" : "amber"}>
      {status === "approved" ? "Đã duyệt" : "Bản nháp"}
    </Badge>
  );
}

export function FootageStatusBadge({ status }: { status: FootageStatus }) {
  if (status === "processing") {
    return (
      <Badge tone="amber">
        <Loader2 className="h-3 w-3 animate-spin" />
        Đang xử lý
      </Badge>
    );
  }
  if (status === "ready") {
    return <Badge tone="emerald">Sẵn sàng</Badge>;
  }
  return <Badge tone="rose">Lỗi ingest</Badge>;
}

export function SelectionSourceBadge({ source }: { source: SelectionSource }) {
  switch (source) {
    case "library":
      return <Badge tone="emerald">Thư viện</Badge>;
    case "ai_generated":
      return <Badge tone="violet">AI Gen</Badge>;
    case "mock":
      return <Badge tone="sky">Mock AI Gen</Badge>;
  }
}

export function CoverageBadge({ coverage }: { coverage: string }) {
  if (coverage === "good") return <Badge tone="emerald">Khớp tốt</Badge>;
  if (coverage === "weak") return <Badge tone="amber">Khớp yếu</Badge>;
  return <Badge tone="rose">Thiếu clip</Badge>;
}
