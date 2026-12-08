import { AlertTriangle, Film, Loader2, RefreshCw, RotateCcw } from "lucide-react";
import type { FootageDescriptorV2, FootageItemDTO, IndexStatus } from "@/api/types";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import {
  CompletenessBar,
  completenessTone,
} from "@/components/footage/LintAndCompletenessPanel";
import { INDEX_STATUS_LABELS, computeCompleteness } from "@/lib/footageLint";
import { cn, formatDuration } from "@/lib/utils";

export function descriptorFromItem(item: FootageItemDTO): FootageDescriptorV2 {
  if (item.descriptor) return item.descriptor;
  // Provisional view built from v0.1 metadata while the real descriptor is fetched.
  const lang = /[ăâđêôơư]/i.test(`${item.metadata.title} ${item.metadata.description}`)
    ? "vi"
    : "en";
  const keywords = item.metadata.tags.slice(0, 15);
  return {
    schema_version: "0.2",
    canonical: {
      visual: item.metadata.description.slice(0, 600),
      subjects: [],
      actions: [],
      setting: "",
      keywords: keywords.length >= 2 ? keywords : [item.metadata.title.slice(0, 40), "footage"],
    },
    original: {
      lang,
      title: item.metadata.title,
      visual: item.metadata.description,
      summary: item.metadata.summary,
      keywords,
    },
    shot_type: "unknown",
    mood: "unknown",
    on_screen_text: "",
    topic_tags: [],
    facets: {},
    canonical_source: "user",
    canonical_reviewed: false,
    segments: [],
  };
}

export function itemCompleteness(item: FootageItemDTO): number {
  if (typeof item.completeness === "number") return item.completeness;
  return computeCompleteness(descriptorFromItem(item)).score;
}

const indexStatusTone: Record<IndexStatus, "neutral" | "amber" | "emerald" | "sky" | "rose"> = {
  none: "neutral",
  pending: "amber",
  indexed: "emerald",
  stale: "sky",
  failed: "rose",
};

export function IndexStatusBadge({ status }: { status: IndexStatus }) {
  return (
    <Badge tone={indexStatusTone[status]}>
      {status === "pending" ? <Loader2 className="h-3 w-3 animate-spin" /> : null}
      Index: {INDEX_STATUS_LABELS[status]}
    </Badge>
  );
}

export interface FootageClipCardProps {
  item: FootageItemDTO;
  selected: boolean;
  checked: boolean;
  onSelect: () => void;
  onToggleCheck: (next: boolean) => void;
  onRetry: () => void;
  retryPending?: boolean;
}

export function FootageClipCard({
  item,
  selected,
  checked,
  onSelect,
  onToggleCheck,
  onRetry,
  retryPending,
}: FootageClipCardProps) {
  const completeness = itemCompleteness(item);
  const needsReview =
    item.needs_review || item.metadata_suspect || completeness < 70;
  const retryable = item.index_status === "failed";

  return (
    <div
      className={cn(
        "group relative overflow-hidden rounded-xl border bg-white transition-colors",
        selected
          ? "border-indigo-500 ring-2 ring-indigo-500/20"
          : "border-slate-200 hover:border-indigo-300",
      )}
    >
      <div className="flex items-start gap-3 p-2.5">
        <label
          className="mt-1 flex cursor-pointer items-center"
          onClick={(event) => event.stopPropagation()}
        >
          <input
            type="checkbox"
            checked={checked}
            onChange={(event) => onToggleCheck(event.target.checked)}
            aria-label={`Chọn clip ${item.metadata.title}`}
            className="h-4 w-4 rounded border-slate-300 text-indigo-600"
          />
        </label>

        <button
          type="button"
          onClick={onSelect}
          aria-pressed={selected}
          className="flex min-w-0 flex-1 cursor-pointer items-start gap-3 text-left"
        >
          <div className="relative h-16 w-24 shrink-0 overflow-hidden rounded-md bg-slate-900">
            {item.thumbnail_url ? (
              <img
                src={item.thumbnail_url}
                alt={`Thumbnail ${item.metadata.title}`}
                className="h-full w-full object-cover"
                loading="lazy"
              />
            ) : (
              <div className="flex h-full w-full items-center justify-center">
                <Film className="h-6 w-6 text-slate-600" />
              </div>
            )}
            <span className="absolute bottom-1 right-1 rounded bg-black/75 px-1 py-0.5 text-[9px] font-medium text-white">
              {formatDuration(item.duration_s)}
            </span>
          </div>

          <div className="min-w-0 flex-1 space-y-1.5">
            <div className="flex items-start justify-between gap-2">
              <h3 className="line-clamp-1 text-xs font-semibold text-slate-900">
                {item.metadata.title}
              </h3>
              <span className="shrink-0 text-[10px] uppercase tracking-wide text-slate-500">
                {item.orientation ?? "—"}
              </span>
            </div>
            <CompletenessBar score={completeness} />
            <div className="flex flex-wrap items-center gap-1">
              <Badge tone={item.status === "ready" ? "emerald" : item.status === "failed" ? "rose" : "amber"}>
                {item.status === "ready"
                  ? "Sẵn sàng"
                  : item.status === "failed"
                    ? "Lỗi ingest"
                    : "Đang xử lý"}
              </Badge>
              <IndexStatusBadge status={item.index_status} />
              {item.needs_review ? <Badge tone="amber">Cần rà soát</Badge> : null}
              {item.metadata_suspect ? <Badge tone="violet">Metadata nghi vấn</Badge> : null}
              {item.descriptor && !item.descriptor.canonical_reviewed ? (
                <Badge tone="sky">Canonical chưa duyệt</Badge>
              ) : null}
            </div>
            {needsReview ? (
              <p className="flex items-center gap-1 text-[10px] font-medium text-amber-700">
                <AlertTriangle className="h-3 w-3" />
                Cần rà soát ({completeness < 70 ? `completeness ${completeness} < 70` : "cờ rà soát"})
              </p>
            ) : null}
          </div>
        </button>
      </div>

      {retryable ? (
        <div className="flex items-center justify-between gap-2 border-t border-slate-100 px-2.5 py-1.5">
          <span className="text-[10px] text-rose-700">Index lỗi — thử lại worker</span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={retryPending}
            onClick={onRetry}
          >
            {retryPending ? (
              <RefreshCw className="h-3 w-3 animate-spin" />
            ) : (
              <RotateCcw className="h-3 w-3" />
            )}
            {retryPending ? "Đang thử lại..." : "Thử lại"}
          </Button>
        </div>
      ) : null}
      {item.status === "failed" && !retryable ? (
        <div className="border-t border-slate-100 px-2.5 py-1.5 text-[10px] text-rose-700">
          Ingest lỗi — tải lại file gốc để Media Worker xử lý lại.
        </div>
      ) : null}
    </div>
  );
}

export { completenessTone };