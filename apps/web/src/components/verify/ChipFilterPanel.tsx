import { useMemo, useState } from "react";
import { Filter } from "lucide-react";
import type {
  MoodType,
  Orientation,
  SearchFilters,
  ShotType,
} from "@/api/types";
import { TagInput } from "@/components/footage/TagInput";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Label } from "@/components/ui/Label";
import { Select } from "@/components/ui/Select";
import { MOODS, SHOT_TYPES } from "@/lib/footageLint";
import { cn } from "@/lib/utils";

export function emptyFilters(): SearchFilters {
  return {
    orientation: null,
    orientation_strict: false,
    min_duration_s: null,
    allow_short: false,
    shot_types: [],
    moods: [],
    topic_tags: [],
    facets: {},
    source: [],
    exclude_footage_ids: [],
    restrict_to_footage_ids: null,
    needs_review: null,
    metadata_suspect: null,
  };
}

function toggle<T>(list: T[], value: T): T[] {
  return list.includes(value) ? list.filter((item) => item !== value) : [...list, value];
}

function facetsToText(facets: Record<string, string[]>): string {
  return Object.entries(facets)
    .map(([key, values]) => `${key}=${values.join("|")}`)
    .join(", ");
}

export function parseFacetsInput(raw: string): Record<string, string[]> {
  const result: Record<string, string[]> = {};
  for (const part of raw.split(",")) {
    const [rawKey, rawValues = ""] = part.split("=");
    const key = (rawKey ?? "").trim();
    if (!key) continue;
    const values = rawValues
      .split("|")
      .map((value) => value.trim())
      .filter(Boolean);
    if (values.length > 0) result[key] = values;
  }
  return result;
}

export interface ChipFilterPanelProps {
  filters: SearchFilters;
  onChange: (next: SearchFilters) => void;
  /** Footer slot: Smart toggle and the manual search button live in the parent. */
  disabled?: boolean;
}

/**
 * Chip filters of the manual search (TDD §9.1): `shot_types`, `moods`,
 * `orientation`, `min_duration_s`, `topic_tags`, `facets`. Chips combine with
 * free text into the same `SearchRequest.filters`.
 */
export function ChipFilterPanel({ filters, onChange, disabled }: ChipFilterPanelProps) {
  const [facetDraft, setFacetDraft] = useState<string>(() => facetsToText(filters.facets));

  const activeCount = useMemo(
    () =>
      filters.shot_types.length +
      filters.moods.length +
      filters.topic_tags.length +
      Object.keys(filters.facets).length +
      (filters.orientation ? 1 : 0) +
      (filters.min_duration_s ? 1 : 0),
    [filters],
  );

  return (
    <div className="space-y-3 rounded-lg border border-slate-200 bg-slate-50/70 p-3">
      <div className="flex items-center justify-between">
        <span className="flex items-center gap-1.5 text-xs font-semibold text-slate-800">
          <Filter className="h-3.5 w-3.5" />
          Chip lọc
          {activeCount > 0 ? <Badge tone="indigo">{activeCount} đang bật</Badge> : null}
        </span>
        {activeCount > 0 ? (
          <Button
            variant="ghost"
            size="sm"
            disabled={disabled}
            onClick={() => {
              setFacetDraft("");
              onChange({ ...emptyFilters(), exclude_footage_ids: filters.exclude_footage_ids });
            }}
          >
            Xóa chip
          </Button>
        ) : null}
      </div>

      <div>
        <Label>shot_types</Label>
        <div className="flex flex-wrap gap-1">
          {SHOT_TYPES.map((shotType) => {
            const active = filters.shot_types.includes(shotType);
            return (
              <button
                key={shotType}
                type="button"
                disabled={disabled}
                aria-pressed={active}
                onClick={() =>
                  onChange({
                    ...filters,
                    shot_types: toggle(filters.shot_types, shotType) as ShotType[],
                  })
                }
                className={cn(
                  "cursor-pointer rounded-full border px-2 py-0.5 text-[11px] transition-colors disabled:cursor-not-allowed",
                  active
                    ? "border-indigo-300 bg-indigo-100 text-indigo-800"
                    : "border-slate-200 bg-white text-slate-600 hover:bg-slate-100",
                )}
              >
                {shotType}
              </button>
            );
          })}
        </div>
      </div>

      <div>
        <Label>moods</Label>
        <div className="flex flex-wrap gap-1">
          {MOODS.map((mood) => {
            const active = filters.moods.includes(mood);
            return (
              <button
                key={mood}
                type="button"
                disabled={disabled}
                aria-pressed={active}
                onClick={() =>
                  onChange({ ...filters, moods: toggle(filters.moods, mood) as MoodType[] })
                }
                className={cn(
                  "cursor-pointer rounded-full border px-2 py-0.5 text-[11px] transition-colors disabled:cursor-not-allowed",
                  active
                    ? "border-violet-300 bg-violet-100 text-violet-800"
                    : "border-slate-200 bg-white text-slate-600 hover:bg-slate-100",
                )}
              >
                {mood}
              </button>
            );
          })}
        </div>
      </div>

      <div className="grid grid-cols-2 gap-2">
        <div>
          <Label htmlFor="verify-filter-orientation">orientation</Label>
          <Select
            id="verify-filter-orientation"
            value={filters.orientation ?? ""}
            disabled={disabled}
            onChange={(event) =>
              onChange({
                ...filters,
                orientation: (event.target.value || null) as Orientation | null,
              })
            }
          >
            <option value="">Bất kỳ</option>
            <option value="vertical">Dọc (vertical)</option>
            <option value="horizontal">Ngang (horizontal)</option>
            <option value="square">Vuông (square)</option>
          </Select>
        </div>
        <div>
          <Label htmlFor="verify-filter-min-duration">min_duration_s</Label>
          <input
            id="verify-filter-min-duration"
            type="number"
            min={0}
            step={0.5}
            disabled={disabled}
            value={filters.min_duration_s ?? ""}
            placeholder="Không giới hạn"
            onChange={(event) =>
              onChange({
                ...filters,
                min_duration_s: event.target.value ? Number(event.target.value) : null,
              })
            }
            className="h-9 w-full rounded-lg border border-slate-300 bg-white px-2 text-xs focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
          />
        </div>
      </div>

      <div>
        <Label htmlFor="verify-filter-topic-tags">topic_tags</Label>
        <TagInput
          id="verify-filter-topic-tags"
          value={filters.topic_tags}
          onChange={(next) => onChange({ ...filters, topic_tags: next })}
          disabled={disabled}
          max={10}
          placeholder="VD: công nghệ, gia đình"
          aria-label="topic_tags"
        />
      </div>

      <div>
        <Label htmlFor="verify-filter-facets">facets (dạng key=value1|value2, cách nhau bằng dấu phẩy)</Label>
        <input
          id="verify-filter-facets"
          value={facetDraft}
          disabled={disabled}
          placeholder="VD: setting=outdoor|indoor, product=phone"
          onChange={(event) => setFacetDraft(event.target.value)}
          onBlur={() => onChange({ ...filters, facets: parseFacetsInput(facetDraft) })}
          className="h-9 w-full rounded-lg border border-slate-300 bg-white px-2 text-xs focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
        />
      </div>
    </div>
  );
}