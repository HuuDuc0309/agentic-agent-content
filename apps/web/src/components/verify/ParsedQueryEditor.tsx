import { Play, RotateCcw } from "lucide-react";
import { useEffect, useState } from "react";
import type { MoodType, SceneVisualQueryV2, ShotType } from "@/api/types";
import { TagInput } from "@/components/footage/TagInput";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Label } from "@/components/ui/Label";
import { Select } from "@/components/ui/Select";
import { Textarea } from "@/components/ui/Textarea";
import { MOODS, SHOT_TYPES } from "@/lib/footageLint";

/**
 * Contract limits of `SceneVisualQueryV2` (packages/contracts models.py) so the
 * operator sees them before the backend 422s (TDD §4.5).
 */
export const PARSED_QUERY_LIMITS = {
  alt_visuals: 2,
  subjects: 5,
  actions: 5,
  keywords: 8,
  must_have: 3,
  avoid: 5,
} as const;

export function emptyV2Query(overrides: Partial<SceneVisualQueryV2> = {}): SceneVisualQueryV2 {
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

export interface ParsedQueryEditorProps {
  /** `SearchResult.parsed_query` returned by the engine. */
  parsedQuery: SceneVisualQueryV2;
  /** Called by *Chạy lại* with the edited query (`mode="structured"`). */
  onRerun: (query: SceneVisualQueryV2) => void;
  disabled?: boolean;
  pending?: boolean;
  /** Optional id prefix so two editors on one page keep unique label targets. */
  idPrefix?: string;
}

/**
 * Panel *Query đã hiểu* (TDD §9.2): `parsed_query` shown as editable chips for
 * `visual`, `subjects`, `must_have`, `avoid`, `shot_type` + *Chạy lại*
 * (`mode="structured"`). Edits stay local until *Chạy lại* so a half-typed chip
 * never fires a request; pass a new `parsedQuery` (or remount via `key`) to reset.
 */
export function ParsedQueryEditor({
  parsedQuery,
  onRerun,
  disabled,
  pending,
  idPrefix = "pq",
}: ParsedQueryEditorProps) {
  const [draft, setDraft] = useState<SceneVisualQueryV2>(parsedQuery);

  useEffect(() => {
    setDraft(parsedQuery);
  }, [parsedQuery]);

  const patch = (next: Partial<SceneVisualQueryV2>) =>
    setDraft((prev) => ({ ...prev, ...next }));

  const visualLength = draft.visual.trim().length;

  return (
    <section
      aria-label="Query đã hiểu"
      className="space-y-3 rounded-lg border border-sky-200 bg-sky-50/60 p-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="flex items-center gap-1.5 text-xs font-semibold text-sky-900">
          Query đã hiểu
          <Badge tone="sky">v{draft.schema_version}</Badge>
        </span>
        <Button
          size="sm"
          disabled={disabled || pending}
          onClick={() => onRerun(draft)}
          aria-label="Chạy lại query đã hiểu"
        >
          <Play className="h-3.5 w-3.5" />
          {pending ? "Đang chạy lại..." : "Chạy lại"}
        </Button>
      </div>

      <div>
        <Label htmlFor={`${idPrefix}-visual`}>visual</Label>
        <Textarea
          id={`${idPrefix}-visual`}
          rows={2}
          lang="en"
          value={draft.visual}
          disabled={disabled}
          onChange={(event) => patch({ visual: event.target.value })}
          placeholder="A hand plugs a charger into a smartphone on a wooden desk"
        />
        <p className="mt-0.5 text-[10px] text-slate-500">
          {visualLength} ký tự (contract yêu cầu 10–400)
          {visualLength < 10 ? (
            <span className="ml-1 font-semibold text-rose-600">quá ngắn</span>
          ) : null}
        </p>
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <Label htmlFor={`${idPrefix}-subjects`}>subjects</Label>
          <TagInput
            id={`${idPrefix}-subjects`}
            value={draft.subjects}
            onChange={(next) => patch({ subjects: next.slice(0, PARSED_QUERY_LIMITS.subjects) })}
            disabled={disabled}
            max={PARSED_QUERY_LIMITS.subjects}
            placeholder="hand, smartphone"
            aria-label="parsed subjects"
          />
        </div>
        <div>
          <Label htmlFor={`${idPrefix}-actions`}>actions</Label>
          <TagInput
            id={`${idPrefix}-actions`}
            value={draft.actions}
            onChange={(next) => patch({ actions: next.slice(0, PARSED_QUERY_LIMITS.actions) })}
            disabled={disabled}
            max={PARSED_QUERY_LIMITS.actions}
            placeholder="plugging in"
            aria-label="parsed actions"
          />
        </div>
        <div>
          <Label htmlFor={`${idPrefix}-must-have`}>must_have</Label>
          <TagInput
            id={`${idPrefix}-must-have`}
            value={draft.must_have}
            onChange={(next) => patch({ must_have: next.slice(0, PARSED_QUERY_LIMITS.must_have) })}
            disabled={disabled}
            max={PARSED_QUERY_LIMITS.must_have}
            placeholder="charger"
            aria-label="parsed must_have"
          />
        </div>
        <div>
          <Label htmlFor={`${idPrefix}-avoid`}>avoid</Label>
          <TagInput
            id={`${idPrefix}-avoid`}
            value={draft.avoid}
            onChange={(next) => patch({ avoid: next.slice(0, PARSED_QUERY_LIMITS.avoid) })}
            disabled={disabled}
            max={PARSED_QUERY_LIMITS.avoid}
            placeholder="blurry, logo"
            aria-label="parsed avoid"
          />
        </div>
        <div>
          <Label htmlFor={`${idPrefix}-shot-type`}>shot_type</Label>
          <Select
            id={`${idPrefix}-shot-type`}
            value={draft.shot_type ?? ""}
            disabled={disabled}
            onChange={(event) =>
              patch({ shot_type: (event.target.value || null) as ShotType | null })
            }
          >
            <option value="">Bất kỳ</option>
            {SHOT_TYPES.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </Select>
        </div>
        <div>
          <Label htmlFor={`${idPrefix}-mood`}>mood</Label>
          <Select
            id={`${idPrefix}-mood`}
            value={draft.mood ?? ""}
            disabled={disabled}
            onChange={(event) =>
              patch({ mood: (event.target.value || null) as MoodType | null })
            }
          >
            <option value="">Bất kỳ</option>
            {MOODS.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </Select>
        </div>
      </div>

      <p className="flex items-center gap-1 text-[10px] text-slate-500">
        <RotateCcw className="h-3 w-3" />
        Sửa chip rồi bấm <strong>Chạy lại</strong> để gửi <code>mode=&quot;structured&quot;</code>.
      </p>
    </section>
  );
}