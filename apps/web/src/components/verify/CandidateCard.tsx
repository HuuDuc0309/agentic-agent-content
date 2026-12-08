import { CheckCircle2, ExternalLink, Flag, Sparkles, ThumbsDown, TriangleAlert } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import type { Candidate, FootageDescriptorV2 } from "@/api/types";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Label } from "@/components/ui/Label";
import { cn, formatDuration } from "@/lib/utils";

export const FLAG_LABELS: Record<string, string> = {
  needs_review: "Cần rà soát metadata",
  metadata_suspect: "Metadata nghi sai",
  too_short: "Quá ngắn",
  orientation_mismatch: "Sai hướng khung hình",
};

export const VERDICT_LABELS: Record<string, string> = {
  match: "Khớp",
  partial: "Gần đúng",
  mismatch: "Lệch",
  unverified: "Chưa xác minh",
};

export function verdictLabel(verdict: string | undefined): string {
  return VERDICT_LABELS[verdict ?? "unverified"] ?? "Chưa xác minh";
}

export function candidateTitle(candidate: Candidate): string {
  return (
    candidate.footage?.descriptor?.original?.title ||
    candidate.footage?.metadata.title ||
    candidate.footage_id
  );
}

/** A candidate needs an approve warning when it is weak, unreviewed or too short (TDD §11.2). */
export function candidateNeedsWarning(candidate: Candidate | null | undefined): boolean {
  if (!candidate) return true;
  return (
    candidate.verdict === "partial" ||
    candidate.flags.includes("needs_review") ||
    candidate.flags.includes("too_short")
  );
}

export function defaultTrim(
  candidate: Candidate | null | undefined,
  targetDurationS: number,
): { in_s: number; out_s: number } {
  const segment = candidate?.segment;
  if (segment && segment.length === 2) {
    return { in_s: Number(segment[0].toFixed(1)), out_s: Number(segment[1].toFixed(1)) };
  }
  const duration = candidate?.footage?.duration_s ?? targetDurationS;
  const out = Math.max(0.5, Math.min(targetDurationS, duration));
  return { in_s: 0, out_s: Number(out.toFixed(1)) };
}

export interface CandidateCardProps {
  candidate: Candidate;
  rank: number;
  /** `est_duration_s` of the scene, used for the default trim window. */
  targetDurationS: number;
  selected: boolean;
  selectPending: boolean;
  onSelect: (candidate: Candidate, trim: { in_s: number; out_s: number }) => void;
  onReject: (candidate: Candidate) => void;
  rejectPending?: boolean;
  onMoreLikeThis: (candidate: Candidate) => void;
  onHoverChange?: (hovering: boolean) => void;
  /** Optional link override; defaults to `/footage`. */
  libraryHref?: string;
}

function descriptor(candidate: Candidate): FootageDescriptorV2 | null {
  return candidate.footage?.descriptor ?? null;
}

/**
 * Candidate card (TDD §9.2): thumbnail, original title, duration, orientation,
 * verdict label, `reasons`, `flags`, hover-play proxy and the four actions.
 */
export function CandidateCard({
  candidate,
  rank,
  targetDurationS,
  selected,
  selectPending,
  onSelect,
  onReject,
  rejectPending,
  onMoreLikeThis,
  onHoverChange,
  libraryHref = "/footage",
}: CandidateCardProps) {
  const [trim, setTrim] = useState(() => defaultTrim(candidate, targetDurationS));
  const [hovering, setHovering] = useState(false);
  const videoRef = useRef<HTMLVideoElement | null>(null);

  useEffect(() => {
    setTrim(defaultTrim(candidate, targetDurationS));
  }, [candidate, targetDurationS]);

  const item = candidate.footage;
  const original = descriptor(candidate)?.original;
  const title = candidateTitle(candidate);
  const durationS = item?.duration_s ?? null;
  const maxOut = Math.max(0.5, Math.min(durationS ?? targetDurationS, durationS ?? targetDurationS));
  const clipDuration = durationS ?? targetDurationS;
  const inMax = Math.max(0, Number((clipDuration - 0.1).toFixed(1)));

  const setHoverState = (next: boolean) => {
    if (next === hovering) return;
    setHovering(next);
    onHoverChange?.(next);
    const video = videoRef.current;
    if (!video) return;
    // jsdom (Vitest) has no media pipeline and logs "Not implemented" on every
    // play()/pause(); browsers expose requestVideoFrameCallback, so gate on it.
    if (typeof video.requestVideoFrameCallback !== "function") return;
    if (next) {
      void video.play().catch(() => undefined);
    } else {
      video.pause();
    }
  };

  const trimInvalid = trim.out_s <= trim.in_s;

  return (
    <div
      data-testid={`candidate-${candidate.footage_id}`}
      onMouseEnter={() => setHoverState(true)}
      onMouseLeave={() => setHoverState(false)}
      onFocus={() => setHoverState(true)}
      onBlur={() => setHoverState(false)}
      className={cn(
        "space-y-3 rounded-xl border p-3.5",
        selected
          ? "border-emerald-500 bg-emerald-50/30 ring-1 ring-emerald-500/30"
          : "border-slate-200 bg-white",
      )}
    >
      {/* Hover-play proxy (TDD §9.2) */}
      <div className="relative flex aspect-video items-center justify-center overflow-hidden rounded-lg bg-slate-950">
        {item?.proxy_url ? (
          <video
            ref={videoRef}
            muted
            loop
            playsInline
            preload="metadata"
            poster={item.thumbnail_url ?? undefined}
            src={item.proxy_url}
            aria-label={`Proxy ${title}`}
            className="h-full w-full object-contain"
          />
        ) : item?.thumbnail_url ? (
          <img src={item.thumbnail_url} alt={title} className="h-full w-full object-contain" />
        ) : (
          <span className="text-xs text-slate-400">Không có thumbnail/proxy</span>
        )}
        <span className="absolute left-1.5 top-1.5 rounded bg-slate-900/70 px-1.5 py-0.5 text-[10px] font-semibold text-white">
          #{rank}
        </span>
        {candidate.segment ? (
          <span className="absolute bottom-1.5 right-1.5 rounded bg-sky-600/85 px-1.5 py-0.5 text-[10px] font-medium text-white">
            segment {candidate.segment[0].toFixed(1)}–{candidate.segment[1].toFixed(1)}s
          </span>
        ) : null}
      </div>

      <div className="space-y-1">
        <div className="flex items-start justify-between gap-2">
          <h4 lang="vi" className="min-w-0 truncate text-xs font-semibold text-slate-900">
            {original?.title || title}
          </h4>
          <span title={`verdict=${candidate.verdict}`}>
            <Badge tone={candidate.verdict === "match" ? "emerald" : "amber"}>
              {verdictLabel(candidate.verdict)}
            </Badge>
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-slate-500">
          <span>{formatDuration(durationS)}</span>
          {item?.orientation ? <span>• {item.orientation}</span> : null}
          <span>• score {candidate.score.toFixed(3)}</span>
        </div>

        {original?.visual ? (
          <p className="line-clamp-2 text-[11px] text-slate-500">{original.visual}</p>
        ) : null}

        {candidate.reasons.length > 0 ? (
          <p className="line-clamp-2 text-[10px] text-slate-500">
            <Sparkles className="mr-1 inline h-3 w-3 text-indigo-500" />
            {candidate.reasons.join(" • ")}
          </p>
        ) : null}

        {candidate.flags.length > 0 ? (
          <ul aria-label="Cờ cảnh báo của clip" className="flex flex-wrap gap-1">
            {candidate.flags.map((flag) => (
              <li key={flag}>
                <Badge tone={flag === "too_short" ? "rose" : "amber"}>
                  <TriangleAlert className="h-3 w-3" />
                  {FLAG_LABELS[flag] ?? flag}
                </Badge>
              </li>
            ))}
          </ul>
        ) : null}
      </div>

      {/* in_s / out_s: default 0..min(est_duration_s, duration_s) + slider */}
      <div className="space-y-1.5 rounded-lg border border-slate-200 bg-slate-50/70 p-2">
        <div className="flex items-center justify-between text-[10px] font-medium text-slate-600">
          <Label htmlFor={`trim-in-${candidate.footage_id}`} className="mb-0">
            in_s
          </Label>
          <span className="font-mono">
            {trim.in_s.toFixed(1)}s → {trim.out_s.toFixed(1)}s
          </span>
          <Label htmlFor={`trim-out-${candidate.footage_id}`} className="mb-0">
            out_s
          </Label>
        </div>
        <div className="grid grid-cols-2 gap-2">
          <input
            id={`trim-in-${candidate.footage_id}`}
            type="number"
            step={0.1}
            min={0}
            max={inMax}
            value={trim.in_s}
            aria-label={`in_s cho ${title}`}
            onChange={(event) =>
              setTrim((prev) => ({
                ...prev,
                in_s: Math.max(0, Number(event.target.value) || 0),
              }))
            }
            className="h-7 rounded-md border border-slate-300 px-1.5 text-xs"
          />
          <input
            id={`trim-out-${candidate.footage_id}`}
            type="number"
            step={0.1}
            min={0.5}
            max={maxOut}
            value={trim.out_s}
            aria-label={`out_s cho ${title}`}
            onChange={(event) =>
              setTrim((prev) => ({
                ...prev,
                out_s: Math.max(0, Number(event.target.value) || 0),
              }))
            }
            className="h-7 rounded-md border border-slate-300 px-1.5 text-xs"
          />
        </div>
        <input
          type="range"
          min={0}
          max={maxOut}
          step={0.1}
          value={Math.min(trim.out_s, maxOut)}
          aria-label={`Thanh chọn out_s cho ${title}`}
          onChange={(event) => {
            const nextOut = Number(event.target.value);
            setTrim((prev) => ({
              in_s: Math.min(prev.in_s, Math.max(0, nextOut - 0.1)),
              out_s: nextOut,
            }));
          }}
          className="w-full accent-indigo-600"
        />
        {trimInvalid ? (
          <p className="text-[10px] font-medium text-rose-600">
            out_s phải lớn hơn in_s.
          </p>
        ) : null}
      </div>

      <div className="grid grid-cols-2 gap-1.5">
        <Button
          size="sm"
          variant={selected ? "success" : "default"}
          disabled={selectPending || trimInvalid}
          onClick={() => onSelect(candidate, trim)}
          aria-label={selected ? `Cập nhật trim cho ${title}` : `Chọn ${title}`}
        >
          <CheckCircle2 className="h-3.5 w-3.5" />
          {selected ? "Đã chọn — cập nhật trim" : "Chọn"}
        </Button>
        <Button
          size="sm"
          variant="outline"
          disabled={rejectPending}
          onClick={() => onReject(candidate)}
          aria-label={`Không phù hợp với ${title}`}
        >
          <ThumbsDown className="h-3.5 w-3.5" />
          Không phù hợp
        </Button>
        <Button
          size="sm"
          variant="outline"
          onClick={() => onMoreLikeThis(candidate)}
          aria-label={`Tìm clip giống ${title}`}
        >
          <Sparkles className="h-3.5 w-3.5" />
          More like this
        </Button>
        <Link
          to={libraryHref}
          className="inline-flex h-8 items-center justify-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 text-xs font-medium text-slate-700 hover:bg-slate-50"
          aria-label={`Mở ${title} ở Library`}
        >
          <ExternalLink className="h-3.5 w-3.5" />
          Mở ở Library
        </Link>
      </div>

      {candidate.flags.includes("needs_review") ? (
        <p className="flex items-center gap-1 text-[10px] text-amber-700">
          <Flag className="h-3 w-3" /> Cần duyệt lại metadata trước khi xuất bản.
        </p>
      ) : null}
    </div>
  );
}