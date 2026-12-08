import type { CoverageLevel, SearchResult } from "@/api/types";
import { Badge, type BadgeTone } from "@/components/ui/Badge";

export interface CoverageMeta {
  /** Always carries a word, so the badge is never colour-only (TDD §11.2). */
  label: string;
  tone: BadgeTone;
  hint: string;
}

export function coverageMeta(coverage: CoverageLevel | string): CoverageMeta {
  switch (coverage) {
    case "good":
      return { label: "Good · Đủ tốt", tone: "emerald", hint: "Kho có clip khớp tốt" };
    case "weak":
      return { label: "Weak · Hơi lệch", tone: "amber", hint: "Kho chỉ có clip gần đúng" };
    case "missing":
    default:
      return { label: "Missing · Thiếu clip", tone: "rose", hint: "Kho chưa có clip cho cảnh này" };
  }
}

/**
 * Client-side paraphrase of `agent-service._why_weak` (TDD §10.2) so the Verify
 * page can explain a non-`good` scene without calling `probe_footage`.
 */
export function whyWeak(coverage: CoverageLevel | string, missingTerms: string[]): string {
  if (coverage === "good") return "";
  if (missingTerms.length > 0) {
    return `Kho chưa có clip cho: ${missingTerms.slice(0, 5).join(", ")}.`;
  }
  if (coverage === "missing") {
    return "Kho không có clip nào đủ gần với cảnh này.";
  }
  return "Kho chỉ có clip gần đúng, chưa thật sự khớp với cảnh này.";
}

export function topCandidateTitle(result: SearchResult | null | undefined): string {
  const top = result?.candidates[0];
  if (!top) return "";
  return top.footage?.descriptor?.original?.title || top.footage?.metadata.title || top.footage_id;
}

export interface CoverageStatusBadgeProps {
  coverage: CoverageLevel | string;
  topTitle?: string;
  whyWeakText?: string;
  className?: string;
}

export function CoverageStatusBadge({
  coverage,
  topTitle = "",
  whyWeakText = "",
  className,
}: CoverageStatusBadgeProps) {
  const meta = coverageMeta(coverage);
  const tooltip = [meta.hint, topTitle ? `Top-1: ${topTitle}` : "", whyWeakText]
    .filter(Boolean)
    .join(" • ");
  return (
    <span title={tooltip} aria-label={`Coverage ${coverage}`} className={className}>
      <Badge tone={meta.tone}>{meta.label}</Badge>
    </span>
  );
}