import { RotateCcw, Search, Sparkles, ToggleLeft, ToggleRight } from "lucide-react";
import { useState } from "react";
import type { SceneVisualQueryV2, SearchFilters, SearchResult } from "@/api/types";
import { TagInput } from "@/components/footage/TagInput";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { Label } from "@/components/ui/Label";
import { Select } from "@/components/ui/Select";
import { Spinner } from "@/components/ui/Spinner";
import { Textarea } from "@/components/ui/Textarea";
import { ChipFilterPanel } from "@/components/verify/ChipFilterPanel";
import { topCandidateTitle } from "@/components/verify/CoverageStatusBadge";
import {
  PARSED_QUERY_LIMITS,
  ParsedQueryEditor,
  emptyV2Query,
} from "@/components/verify/ParsedQueryEditor";
import { MOODS, SHOT_TYPES } from "@/lib/footageLint";
import { cn } from "@/lib/utils";

export interface ManualSearchPanelProps {
  sceneId: string;
  visual: string;
  keywords: string[];
  filters: SearchFilters;
  smart: boolean;
  topK: number;
  onSmartChange: (next: boolean) => void;
  onFiltersChange: (next: SearchFilters) => void;
  onTopKChange: (next: number) => void;
  onVisualChange: (next: string) => void;
  onKeywordsChange: (next: string[]) => void;
  /** Executes one manual search round-trip (abort wiring lives in the page). */
  onSearch: (request: ManualSearchInput) => void;
  searchPending: boolean;
  rawPending: boolean;
  /** Latest full (`fast_raw=false`) result for the panel header. */
  result: SearchResult | null;
  /** Edited `parsed_query` rerun (`mode="structured"`). */
  onRerunStructured: (query: SceneVisualQueryV2) => void;
  rerunPending: boolean;
}

export interface ManualSearchInput {
  level: "simple" | "advanced";
  visual: string;
  keywords: string[];
  filters: SearchFilters;
  smart: boolean;
  topK: number;
  queryOverride?: SceneVisualQueryV2 | null;
}

/**
 * Left-of-candidates query area of the Verify page (TDD §9.1, §9.2, §11.2):
 * simple/advanced tabs, free-text prompt, Smart toggle, chip filters,
 * *Query đã hiểu* panel and the manual search action.
 */
export function ManualSearchPanel({
  sceneId,
  visual,
  keywords,
  filters,
  smart,
  topK,
  onSmartChange,
  onFiltersChange,
  onTopKChange,
  onVisualChange,
  onKeywordsChange,
  onSearch,
  searchPending,
  rawPending,
  result,
  onRerunStructured,
  rerunPending,
}: ManualSearchPanelProps) {
  const [level, setLevel] = useState<"simple" | "advanced">("simple");
  const [advanced, setAdvanced] = useState<SceneVisualQueryV2>(() =>
    emptyV2Query({ visual, keywords }),
  );

  const parsed = result?.parsed_query ?? null;
  const topTitle = topCandidateTitle(result);

  return (
    <Card>
      <CardHeader className="py-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle className="flex items-center gap-2 text-sm">
              <Search className="h-4 w-4 text-indigo-600" />
              Tìm tay cho scene
            </CardTitle>
            <CardDescription>
              Gõ câu tự do bằng tiếng Việt rồi Enter, hoặc lọc bằng chip. Smart bật = vector + LLM.
            </CardDescription>
          </div>
          <div
            role="group"
            aria-label="Tầng query"
            className="inline-flex rounded-lg border border-slate-200 p-0.5"
          >
            {(["simple", "advanced"] as const).map((tab) => (
              <button
                key={tab}
                type="button"
                aria-pressed={level === tab}
                onClick={() => {
                  setLevel(tab);
                  if (tab === "advanced" && advanced.visual !== visual) {
                    setAdvanced((prev) => ({ ...prev, visual, keywords }));
                  }
                }}
                className={cn(
                  "cursor-pointer rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors",
                  level === tab
                    ? "bg-indigo-600 text-white"
                    : "text-slate-600 hover:bg-slate-100",
                )}
              >
                {tab === "simple" ? "Đơn giản" : "Nâng cao"}
              </button>
            ))}
          </div>
        </div>
      </CardHeader>

      <CardContent className="space-y-3">
        {level === "simple" ? (
          <div className="space-y-2">
            <div>
              <Label htmlFor={`verify-visual-${sceneId}`}>visual (mô tả cảnh)</Label>
              <Textarea
                id={`verify-visual-${sceneId}`}
                rows={2}
                lang="vi"
                value={visual}
                onChange={(event) => onVisualChange(event.target.value)}
                onKeyDown={(event) => {
                  // Enter runs the two-stage free-text search; Shift+Enter keeps a newline.
                  if (event.key !== "Enter" || event.shiftKey) return;
                  event.preventDefault();
                  onSearch({
                    level,
                    visual,
                    keywords,
                    filters,
                    smart,
                    topK,
                    queryOverride: null,
                  });
                }}
                placeholder="VD: người cắm sạc điện thoại trên bàn gỗ (Enter để tìm)"
              />
            </div>
            <div>
              <Label htmlFor={`verify-keywords-${sceneId}`}>keywords (chip)</Label>
              <TagInput
                id={`verify-keywords-${sceneId}`}
                value={keywords}
                onChange={onKeywordsChange}
                max={PARSED_QUERY_LIMITS.keywords}
                placeholder="sạc, điện thoại, bàn gỗ"
                aria-label="keywords của scene"
              />
            </div>
          </div>
        ) : (
          <div className="space-y-2">
            <div>
              <Label htmlFor={`verify-advanced-visual-${sceneId}`}>visual (tiếng Anh, 10–400 ký tự)</Label>
              <Textarea
                id={`verify-advanced-visual-${sceneId}`}
                rows={2}
                lang="en"
                value={advanced.visual}
                onChange={(event) => setAdvanced((prev) => ({ ...prev, visual: event.target.value }))}
              />
            </div>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <div>
                <Label htmlFor={`verify-alt-visuals-${sceneId}`}>alt_visuals</Label>
                <TagInput
                  id={`verify-alt-visuals-${sceneId}`}
                  value={advanced.alt_visuals}
                  max={PARSED_QUERY_LIMITS.alt_visuals}
                  onChange={(next) =>
                    setAdvanced((prev) => ({ ...prev, alt_visuals: next.slice(0, PARSED_QUERY_LIMITS.alt_visuals) }))
                  }
                  placeholder="mô tả thay thế"
                  aria-label="alt_visuals"
                />
              </div>
              <div>
                <Label htmlFor={`verify-subjects-${sceneId}`}>subjects</Label>
                <TagInput
                  id={`verify-subjects-${sceneId}`}
                  value={advanced.subjects}
                  max={PARSED_QUERY_LIMITS.subjects}
                  onChange={(next) =>
                    setAdvanced((prev) => ({ ...prev, subjects: next.slice(0, PARSED_QUERY_LIMITS.subjects) }))
                  }
                  placeholder="hand, smartphone"
                  aria-label="subjects"
                />
              </div>
              <div>
                <Label htmlFor={`verify-actions-${sceneId}`}>actions</Label>
                <TagInput
                  id={`verify-actions-${sceneId}`}
                  value={advanced.actions}
                  max={PARSED_QUERY_LIMITS.actions}
                  onChange={(next) =>
                    setAdvanced((prev) => ({ ...prev, actions: next.slice(0, PARSED_QUERY_LIMITS.actions) }))
                  }
                  placeholder="plugging in"
                  aria-label="actions"
                />
              </div>
              <div>
                <Label htmlFor={`verify-setting-${sceneId}`}>setting</Label>
                <Input
                  id={`verify-setting-${sceneId}`}
                  value={advanced.setting}
                  onChange={(event) => setAdvanced((prev) => ({ ...prev, setting: event.target.value }))}
                  placeholder="wooden desk"
                />
              </div>
              <div>
                <Label htmlFor={`verify-must-have-${sceneId}`}>must_have</Label>
                <TagInput
                  id={`verify-must-have-${sceneId}`}
                  value={advanced.must_have}
                  max={PARSED_QUERY_LIMITS.must_have}
                  onChange={(next) =>
                    setAdvanced((prev) => ({ ...prev, must_have: next.slice(0, PARSED_QUERY_LIMITS.must_have) }))
                  }
                  aria-label="must_have"
                />
              </div>
              <div>
                <Label htmlFor={`verify-avoid-${sceneId}`}>avoid</Label>
                <TagInput
                  id={`verify-avoid-${sceneId}`}
                  value={advanced.avoid}
                  max={PARSED_QUERY_LIMITS.avoid}
                  onChange={(next) =>
                    setAdvanced((prev) => ({ ...prev, avoid: next.slice(0, PARSED_QUERY_LIMITS.avoid) }))
                  }
                  aria-label="avoid"
                />
              </div>
              <div>
                <Label htmlFor={`verify-shot-${sceneId}`}>shot_type</Label>
                <Select
                  id={`verify-shot-${sceneId}`}
                  value={advanced.shot_type ?? ""}
                  onChange={(event) =>
                    setAdvanced((prev) => ({ ...prev, shot_type: (event.target.value || null) as SceneVisualQueryV2["shot_type"] }))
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
                <Label htmlFor={`verify-mood-${sceneId}`}>mood</Label>
                <Select
                  id={`verify-mood-${sceneId}`}
                  value={advanced.mood ?? ""}
                  onChange={(event) =>
                    setAdvanced((prev) => ({ ...prev, mood: (event.target.value || null) as SceneVisualQueryV2["mood"] }))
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
              <div>
                <Label htmlFor={`verify-min-duration-${sceneId}`}>min_duration_s</Label>
                <Input
                  id={`verify-min-duration-${sceneId}`}
                  type="number"
                  min={0}
                  step={0.5}
                  value={advanced.min_duration_s ?? ""}
                  onChange={(event) =>
                    setAdvanced((prev) => ({
                      ...prev,
                      min_duration_s: event.target.value ? Number(event.target.value) : null,
                    }))
                  }
                />
              </div>
              <div>
                <Label htmlFor={`verify-orientation-${sceneId}`}>orientation</Label>
                <Select
                  id={`verify-orientation-${sceneId}`}
                  value={advanced.orientation ?? ""}
                  onChange={(event) =>
                    setAdvanced((prev) => ({ ...prev, orientation: (event.target.value || null) as SceneVisualQueryV2["orientation"] }))
                  }
                >
                  <option value="">Bất kỳ</option>
                  <option value="vertical">Dọc</option>
                  <option value="horizontal">Ngang</option>
                  <option value="square">Vuông</option>
                </Select>
              </div>
            </div>
          </div>
        )}

        <ChipFilterPanel
          filters={filters}
          onChange={onFiltersChange}
          disabled={searchPending || rawPending}
        />

        <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-600">
          <button
            type="button"
            role="switch"
            aria-checked={smart}
            aria-label="Công tắc Smart"
            onClick={() => onSmartChange(!smart)}
            className={cn(
              "inline-flex cursor-pointer items-center gap-1.5 rounded-full px-1 py-0.5",
              smart ? "text-indigo-700" : "text-slate-500",
            )}
          >
            {smart ? <ToggleRight className="h-5 w-5" /> : <ToggleLeft className="h-5 w-5" />}
            Smart (vector + LLM)
          </button>
          <span className="text-slate-400">
            {smart
              ? "Bật: Normalizer + rerank theo ngữ nghĩa."
              : "Tắt: chỉ sparse từ khóa, tìm sau 800ms."}
          </span>
          <div className="ml-auto flex items-center gap-1.5">
            <Label htmlFor={`verify-top-k-${sceneId}`} className="mb-0">
              top_k
            </Label>
            <Input
              id={`verify-top-k-${sceneId}`}
              type="number"
              min={1}
              max={20}
              value={topK}
              onChange={(event) =>
                onTopKChange(Math.max(1, Math.min(20, Number(event.target.value) || 1)))
              }
              className="h-7 w-16 text-xs"
            />
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1 text-[10px] text-slate-500">
            <Badge tone="neutral">Enter để tìm</Badge>
            {smart ? <Badge tone="emerald">smart=true</Badge> : <Badge tone="amber">smart=false</Badge>}
            <Badge tone="sky">profile=manual</Badge>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            {level === "advanced" ? (
              <Button
                variant="outline"
                size="sm"
                onClick={() => setAdvanced(emptyV2Query({ visual, keywords }))}
              >
                <RotateCcw className="h-3.5 w-3.5" />
                Đặt lại nâng cao
              </Button>
            ) : null}
            <Button
              size="sm"
              disabled={searchPending || rawPending}
              onClick={() =>
                onSearch({
                  level,
                  visual: level === "simple" ? visual : advanced.visual,
                  keywords: level === "simple" ? keywords : advanced.keywords,
                  filters,
                  smart,
                  topK,
                  queryOverride: level === "advanced" ? advanced : null,
                })
              }
              aria-label="Tìm thủ công cho scene"
            >
              {searchPending || rawPending ? <Spinner label="" /> : <Search className="h-3.5 w-3.5" />}
              {searchPending || rawPending ? "Đang tìm..." : "Tìm"}
            </Button>
          </div>
        </div>

        {rawPending ? (
          <p className="flex items-center gap-1.5 rounded-md border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-900">
            <Sparkles className="h-3.5 w-3.5 animate-pulse" />
            Đang hiểu câu của bạn — kết quả thô hiện trước, danh sách sẽ cập nhật khi engine hiểu xong.
          </p>
        ) : null}

        {topTitle ? (
          <p className="text-[10px] text-slate-500">
            <Sparkles className="mr-1 inline h-3 w-3 text-indigo-500" />
            Top-1 hiện tại: <strong>{topTitle}</strong>
          </p>
        ) : null}

        {parsed ? (
          <ParsedQueryEditor
            key={`${sceneId}:${result?.request_id ?? "none"}`}
            idPrefix={`pq-${sceneId}`}
            parsedQuery={parsed}
            onRerun={onRerunStructured}
            pending={rerunPending}
            disabled={searchPending || rawPending}
          />
        ) : null}
      </CardContent>
    </Card>
  );
}