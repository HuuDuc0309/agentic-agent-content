/**
 * Script Editor footage-query shape helpers (MVP 2, TDD §11.3 / C5).
 *
 * The backend accepts both `FootageQueryV0` (v0.1) and `SceneVisualQueryV2`
 * (v0.2); `packages/contracts` coerces either shape on save. The editor must
 * therefore:
 *   - render legacy v0.1 scenes with their shared fields (visual/keywords/
 *     min_duration_s/orientation) untouched, and
 *   - expose every v0.2 field (`alt_visuals`, `shot_type`, `mood`, `must_have`,
 *     `avoid`) once a scene is upgraded.
 *
 * Core-field edits preserve the stored version so old scripts are never
 * silently upgraded; touching a v0.2-only field (or pressing the upgrade
 * button) explicitly converts the query to v0.2.
 */
import type { FootageQueryV0, Orientation, SceneVisualQueryV2, ShotType, MoodType } from "@/api/types";

export type SceneQuery = FootageQueryV0 | SceneVisualQueryV2;

export function isSceneVisualQueryV2(query: SceneQuery): query is SceneVisualQueryV2 {
  return query.schema_version === "0.2";
}

export function emptyV2Query(
  overrides: Partial<SceneVisualQueryV2> = {},
): SceneVisualQueryV2 {
  return {
    schema_version: "0.2",
    visual: "",
    alt_visuals: [],
    subjects: [],
    actions: [],
    setting: "",
    keywords: [],
    shot_type: null,
    mood: null,
    must_have: [],
    avoid: [],
    min_duration_s: null,
    orientation: null,
    ...overrides,
  };
}

/** Read any stored query as v0.2 without mutating the stored version. */
export function toV2Query(query: SceneQuery): SceneVisualQueryV2 {
  if (isSceneVisualQueryV2(query)) {
    return { ...query };
  }
  return emptyV2Query({
    visual: query.visual,
    keywords: [...query.keywords],
    min_duration_s: query.min_duration_s,
    orientation: query.orientation,
  });
}

export interface QueryCorePatch {
  visual?: string;
  keywords?: string[];
  min_duration_s?: number | null;
  orientation?: Orientation | null;
}

/** Edit the fields shared by v0.1 and v0.2; keeps the stored schema_version. */
export function patchCoreQuery(query: SceneQuery, patch: QueryCorePatch): SceneQuery {
  if (isSceneVisualQueryV2(query)) {
    return { ...query, ...patch, schema_version: "0.2" };
  }
  return { ...query, ...patch, schema_version: "0.1" };
}

/** Edit any v0.2 field; a legacy query is upgraded to v0.2 on first edit. */
export function patchV2Query(
  query: SceneQuery,
  patch: Partial<SceneVisualQueryV2>,
): SceneVisualQueryV2 {
  return { ...toV2Query(query), ...patch, schema_version: "0.2" };
}

export function upgradeToV2Query(query: SceneQuery): SceneVisualQueryV2 {
  return toV2Query(query);
}

/** Minimum `visual` length enforced by the contracts for each version. */
export function minVisualLength(query: SceneQuery): number {
  return isSceneVisualQueryV2(query) ? 10 : 5;
}

/** Maximum keyword count enforced by the contracts for each version. */
export function maxKeywords(query: SceneQuery): number {
  return isSceneVisualQueryV2(query) ? 8 : 10;
}

export const QUERY_SHOT_TYPES: ShotType[] = [
  "extreme_close_up",
  "close_up",
  "medium",
  "wide",
  "aerial",
  "pov",
  "screen_capture",
];

export const QUERY_MOODS: MoodType[] = [
  "calm",
  "energetic",
  "warm",
  "serious",
  "playful",
  "dramatic",
  "neutral",
];