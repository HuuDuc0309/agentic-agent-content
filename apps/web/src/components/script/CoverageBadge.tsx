/**
 * Script Editor coverage badges (MVP 2, TDD §11.3).
 *
 * Source of truth for the badge is the `['coverage', projectId]` query. That
 * cache is seeded by:
 *   - `GET /api/projects/{id}/footage/candidates` (prefetch written by `verify`), and
 *   - the synchronous `POST /api/projects/{id}/footage/prefetch` `probe` response.
 *
 * Probe results are NOT persisted into `footage.prefetch_results` by the footage
 * service, so this module keeps a normalised `CoverageSnapshot` in the cache and
 * merges fresh candidate status over it (probe entries are never dropped).
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2, Search } from "lucide-react";
import { useState } from "react";
import { api } from "@/api/client";
import type {
  CoverageLevel,
  PrefetchStatusResponse,
  SearchBatchV2Response,
  SearchResult,
} from "@/api/types";
import { Badge, type BadgeTone } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";

export interface SceneCoverageInfo {
  sceneId: string;
  coverage: CoverageLevel;
  topTitle: string | null;
  whyWeak: string;
  missingTerms: string[];
}

export interface CoverageSnapshot {
  results: Record<string, SceneCoverageInfo>;
}

/** Badge text is intentionally the contract vocabulary (English). */
export const COVERAGE_LABELS: Record<CoverageLevel, string> = {
  good: "Good",
  weak: "Weak",
  missing: "Missing",
};

const COVERAGE_TONES: Record<CoverageLevel, BadgeTone> = {
  good: "emerald",
  weak: "amber",
  missing: "rose",
};

export function coverageQueryKey(projectId: string) {
  return ["coverage", projectId] as const;
}

function emptySnapshot(): CoverageSnapshot {
  return { results: {} };
}

/**
 * Structural subset of `SearchResult` this module consumes. Both
 * `SearchResult` (prefetch probe) and `PrefetchStatusResponseSceneSearchResult`
 * (candidates) satisfy it, so no cast is needed either side of the API.
 */
export type CoverageResultLike = {
  coverage: CoverageLevel;
  candidates: Array<{ footage?: { metadata?: { title?: string | null } } | null }>;
  missing_terms: string[];
  scene_id?: string;
};

/** Mirror of `agent_service.mcp_tools._why_weak` for results returned by core-api. */
export function whyWeakForResult(result: CoverageResultLike): string {
  if (result.coverage === "good") return "";
  if (result.missing_terms.length > 0) {
    return `Kho chưa có clip cho: ${result.missing_terms.slice(0, 5).join(", ")}.`;
  }
  if (result.coverage === "missing") {
    return "Kho không có clip nào đủ gần với cảnh này.";
  }
  return "Kho chỉ có clip gần đúng, chưa thật sự khớp với cảnh này.";
}

export function coverageFromSearchResult(
  sceneId: string,
  result: CoverageResultLike,
): SceneCoverageInfo {
  const top = result.candidates.find((candidate) => candidate.footage?.metadata?.title);
  return {
    sceneId,
    coverage: result.coverage,
    topTitle: top?.footage?.metadata?.title ?? null,
    whyWeak: whyWeakForResult(result),
    missingTerms: [...result.missing_terms],
  };
}

/** Result plus the optional scene id carried by some endpoints. */
export type ScoredSearchResult = CoverageResultLike & { scene_id?: string };

export function coverageSnapshotFromResults(results: ScoredSearchResult[]): CoverageSnapshot {
  const snapshot = emptySnapshot();
  for (const result of results) {
    const sceneId = (result as SearchResult & { scene_id?: string }).scene_id;
    if (!sceneId) continue;
    snapshot.results[sceneId] = coverageFromSearchResult(sceneId, result);
  }
  return snapshot;
}

/**
 * `POST /footage/prefetch` returns one `SearchResult` per request in request
 * order, but `SearchResult` itself has no `scene_id` field. When the caller
 * knows the script layout, backfill the id by position so the probe response can
 * seed the `['coverage', projectId]` cache.
 */
export function assignSceneIds(
  results: ScoredSearchResult[],
  sceneIds: string[],
): ScoredSearchResult[] {
  return results.map((result, index) => {
    if ((result as SearchResult & { scene_id?: string }).scene_id) return result;
    const sceneId = sceneIds[index];
    return sceneId ? { ...result, scene_id: sceneId } : result;
  });
}

export function coverageSnapshotFromProbe(
  response: SearchBatchV2Response,
  sceneIds: string[] = [],
): CoverageSnapshot {
  return coverageSnapshotFromResults(
    assignSceneIds(response.results as ScoredSearchResult[], sceneIds),
  );
}

export function coverageSnapshotFromStatus(status: PrefetchStatusResponse): CoverageSnapshot {
  const snapshot = emptySnapshot();
  for (const [sceneId, result] of Object.entries(status.results ?? {})) {
    snapshot.results[sceneId] = coverageFromSearchResult(sceneId, result);
  }
  return snapshot;
}

/**
 * Merge two snapshots, with `next` winning per scene. Scenes only present in
 * `prev` (e.g. last probe response) are preserved so a candidates refetch never
 * erases the coverage the user just asked for.
 */
export function mergeCoverage(
  prev: CoverageSnapshot | undefined,
  next: CoverageSnapshot,
): CoverageSnapshot {
  return {
    results: { ...(prev?.results ?? {}), ...next.results },
  };
}

function badgeTooltip(info: SceneCoverageInfo): string {
  const parts: string[] = [];
  if (info.topTitle) parts.push(`Top-1: ${info.topTitle}`);
  if (info.whyWeak) parts.push(info.whyWeak);
  if (parts.length === 0) {
    return info.coverage === "good" ? "Kho có clip khớp tốt cho scene này." : "Chưa có giải thích.";
  }
  return parts.join(" — ");
}

export interface ScriptCoverageBadgeProps {
  info?: SceneCoverageInfo | null;
  className?: string;
}

/**
 * One badge per scene card: `Good` / `Weak` / `Missing` (text + colour).
 * Hovering reveals the top-1 clip title and the Vietnamese `why_weak` reason.
 */
export function ScriptCoverageBadge({ info, className }: ScriptCoverageBadgeProps) {
  if (!info) {
    return (
      <Badge
        tone="neutral"
        className={className}
        title="Chưa kiểm tra độ phủ kho cho scene này."
      >
        Chưa kiểm tra
      </Badge>
    );
  }
  return (
    <Badge
      tone={COVERAGE_TONES[info.coverage]}
      className={className}
      title={badgeTooltip(info)}
      aria-label={`Coverage: ${COVERAGE_LABELS[info.coverage]}`}
    >
      {COVERAGE_LABELS[info.coverage]}
    </Badge>
  );
}

export interface ProbeCoverageButtonProps {
  projectId: string;
  /** Saved script order; used to backfill `scene_id` on positional probe results. */
  sceneIds?: string[];
  onProbed?: (response: SearchBatchV2Response) => void;
  className?: string;
}

/**
 * *Kiểm tra độ phủ kho* — synchronous `profile="probe"` coverage check.
 * Seeds the returned results into the coverage cache, then invalidates so the
 * candidates query refreshes without dropping the probe entries.
 */
export function ProbeCoverageButton({
  projectId,
  sceneIds = [],
  onProbed,
  className,
}: ProbeCoverageButtonProps) {
  const queryClient = useQueryClient();
  const [error, setError] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: () => api.prefetchProjectFootage(projectId, "probe"),
    onSuccess: (response) => {
      setError(null);
      const snapshot = coverageSnapshotFromProbe(response, sceneIds);
      queryClient.setQueryData<CoverageSnapshot>(coverageQueryKey(projectId), (prev) =>
        mergeCoverage(prev, snapshot),
      );
      onProbed?.(response);
      void queryClient.invalidateQueries({ queryKey: coverageQueryKey(projectId) });
    },
    onError: (err) => {
      setError(err instanceof Error ? err.message : "Không kiểm tra được độ phủ kho.");
    },
  });

  return (
    <>
      <Button
        variant="outline"
        size="sm"
        className={className}
        onClick={() => mutation.mutate()}
        disabled={!projectId || mutation.isPending}
        title='Chạy probe_footage (profile="probe") để kiểm tra kho có clip phù hợp'
      >
        {mutation.isPending ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
        ) : (
          <Search className="h-3.5 w-3.5" />
        )}
        {mutation.isPending ? "Đang kiểm tra..." : "Kiểm tra độ phủ kho"}
      </Button>
      {error ? (
        <span role="alert" className="text-[11px] text-rose-600">
          {error}
        </span>
      ) : null}
    </>
  );
}