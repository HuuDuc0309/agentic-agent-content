import { AlertTriangle, ChevronDown, Search } from "lucide-react";
import { useState } from "react";
import type {
  MoodType,
  SearchMode,
  SearchProfileName,
  SearchRequest,
  SearchResult,
  SceneVisualQueryV2,
  ShotType,
} from "@/api/types";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { Label } from "@/components/ui/Label";
import { Select } from "@/components/ui/Select";
import { Spinner } from "@/components/ui/Spinner";
import { Textarea } from "@/components/ui/Textarea";
import { TagInput } from "@/components/footage/TagInput";
import { MOODS, SHOT_TYPES } from "@/lib/footageLint";
import { cn, formatDuration } from "@/lib/utils";

export interface StructuredQueryInput {
  visual: string;
  keywords: string[];
  shotType: ShotType | "";
  mood: MoodType | "";
  profile: SearchProfileName;
}

/** Build a v0.2 query from the compact structured form (TDD §9.1). */
export function buildStructuredQuery(input: StructuredQueryInput): SceneVisualQueryV2 {
  return {
    schema_version: "0.2",
    visual: input.visual.trim(),
    alt_visuals: [],
    subjects: [],
    actions: [],
    setting: "",
    keywords: input.keywords,
    shot_type: input.shotType || null,
    mood: input.mood || null,
    must_have: [],
    avoid: [],
    min_duration_s: null,
    orientation: null,
  };
}

const modeLabels: Record<SearchMode, string> = {
  free_text: "Câu tự do (free_text)",
  structured: "Query có cấu trúc",
  browse: "Duyệt kho (browse)",
  more_like_this: "Giống clip này (more_like_this)",
};

const profileLabels: Record<SearchProfileName, string> = {
  manual: "manual — tìm tay đầy đủ",
  verify: "verify — màn Verify",
  probe: "probe — kiểm tra độ phủ",
};

const BREAKDOWN_ORDER = ["dense_rank", "sparse_rank", "rrf", "boost", "rerank_a", "final"];

export interface TestQueryPanelProps {
  onRun: (request: SearchRequest) => Promise<SearchResult>;
  defaultMode?: SearchMode;
  initialText?: string;
  onOpenCandidate?: (footageId: string) => void;
}

export function TestQueryPanel({
  onRun,
  defaultMode = "free_text",
  initialText = "",
  onOpenCandidate,
}: TestQueryPanelProps) {
  const [mode, setMode] = useState<SearchMode>(defaultMode);
  const [text, setText] = useState(initialText);
  const [visual, setVisual] = useState("");
  const [keywords, setKeywords] = useState<string[]>([]);
  const [shotType, setShotType] = useState<ShotType | "">("");
  const [mood, setMood] = useState<MoodType | "">("");
  const [profile, setProfile] = useState<SearchProfileName>("manual");
  const [topK, setTopK] = useState(5);
  const [smart, setSmart] = useState(true);
  const [fastRaw, setFastRaw] = useState(false);
  const [result, setResult] = useState<SearchResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [showSkipped, setShowSkipped] = useState(false);

  const run = async () => {
    setError(null);
    if (mode === "free_text" && text.trim().length < 3) {
      setError("Nhập câu tìm tối thiểu 3 ký tự.");
      return;
    }
    if (mode === "structured" && visual.trim().length < 10) {
      setError("Query có cấu trúc cần visual tối thiểu 10 ký tự (tiếng Anh).");
      return;
    }
    const request: SearchRequest = {
      schema_version: "0.2",
      mode,
      text: mode === "free_text" ? text.trim() : null,
      query:
        mode === "structured"
          ? buildStructuredQuery({ visual, keywords, shotType, mood, profile })
          : null,
      seed_footage_id: null,
      context: { narration: "" },
      filters: {
        orientation_strict: false,
        allow_short: false,
        shot_types: [],
        moods: [],
        topic_tags: [],
        facets: {},
        source: [],
        exclude_footage_ids: [],
      },
      profile,
      top_k: topK,
      explain: true,
      fast_raw: fastRaw,
      smart,
    };
    setPending(true);
    try {
      const response = await onRun(request);
      setResult(response);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không chạy được test query.");
    } finally {
      setPending(false);
    }
  };

  const breakdownKeys = (breakdown: Record<string, number>) => {
    const keys = new Set([...BREAKDOWN_ORDER, ...Object.keys(breakdown)]);
    return [...keys].filter((key) => key in breakdown);
  };

  return (
    <Card>
      <CardHeader className="py-3">
        <CardTitle className="text-sm">Test query (POST /api/footage/search)</CardTitle>
        <CardDescription>
          Chạy thử engine và xem các tầng đã chạy, độ trễ và breakdown điểm từng ứng viên.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
          <div>
            <Label htmlFor="tq-mode">Chế độ</Label>
            <Select
              id="tq-mode"
              value={mode}
              onChange={(event) => setMode(event.target.value as SearchMode)}
            >
              {(Object.keys(modeLabels) as SearchMode[]).map((value) => (
                <option key={value} value={value}>
                  {modeLabels[value]}
                </option>
              ))}
            </Select>
          </div>
          <div>
            <Label htmlFor="tq-profile">Profile</Label>
            <Select
              id="tq-profile"
              value={profile}
              onChange={(event) => setProfile(event.target.value as SearchProfileName)}
            >
              {(Object.keys(profileLabels) as SearchProfileName[]).map((value) => (
                <option key={value} value={value}>
                  {profileLabels[value]}
                </option>
              ))}
            </Select>
          </div>
          <div>
            <Label htmlFor="tq-topk">top_k</Label>
            <Input
              id="tq-topk"
              type="number"
              min={1}
              max={20}
              value={topK}
              onChange={(event) =>
                setTopK(Math.max(1, Math.min(20, Number(event.target.value) || 1)))
              }
            />
          </div>
        </div>

        {mode === "free_text" ? (
          <div>
            <Label htmlFor="tq-text">Câu tự do</Label>
            <Textarea
              id="tq-text"
              rows={2}
              value={text}
              onChange={(event) => setText(event.target.value)}
              placeholder="VD: người cắm sạc điện thoại trên bàn gỗ"
            />
          </div>
        ) : null}

        {mode === "structured" ? (
          <div className="space-y-2">
            <div>
              <Label htmlFor="tq-visual">Visual (tiếng Anh)</Label>
              <Textarea
                id="tq-visual"
                rows={2}
                lang="en"
                value={visual}
                onChange={(event) => setVisual(event.target.value)}
                placeholder="Close-up of a hand plugging a charger into a smartphone"
              />
            </div>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
              <div className="sm:col-span-1">
                <Label htmlFor="tq-keywords">Keywords</Label>
                <TagInput
                  id="tq-keywords"
                  value={keywords}
                  onChange={setKeywords}
                  max={8}
                  placeholder="charger, desk"
                  aria-label="Query keywords"
                />
              </div>
              <div>
                <Label htmlFor="tq-shot">shot_type</Label>
                <Select
                  id="tq-shot"
                  value={shotType}
                  onChange={(event) => setShotType(event.target.value as ShotType | "")}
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
                <Label htmlFor="tq-mood">mood</Label>
                <Select
                  id="tq-mood"
                  value={mood}
                  onChange={(event) => setMood(event.target.value as MoodType | "")}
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
          </div>
        ) : null}

        {mode === "browse" || mode === "more_like_this" ? (
          <p className="rounded-md border border-sky-200 bg-sky-50 px-2.5 py-1.5 text-[11px] text-sky-800">
            {mode === "browse"
              ? "Chế độ duyệt kho trả các clip theo bộ lọc, không cần query."
              : "Chế độ giống clip này dùng seed clip đang chọn ở danh sách."}
          </p>
        ) : null}

        <div className="flex flex-wrap items-center gap-4 text-[11px] text-slate-600">
          <label className="flex cursor-pointer items-center gap-1.5">
            <input
              type="checkbox"
              checked={smart}
              onChange={(event) => setSmart(event.target.checked)}
              className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-600"
            />
            Smart (vector + LLM)
          </label>
          <label className="flex cursor-pointer items-center gap-1.5">
            <input
              type="checkbox"
              checked={fastRaw}
              onChange={(event) => setFastRaw(event.target.checked)}
              className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-600"
            />
            fast_raw (bỏ Normalizer &amp; Rerank B)
          </label>
        </div>

        {error ? (
          <div role="alert" className="rounded-md border border-rose-200 bg-rose-50 px-2.5 py-1.5 text-[11px] text-rose-800">
            {error}
          </div>
        ) : null}

        <div className="flex justify-end">
          <Button type="button" variant="outline" size="sm" onClick={run} disabled={pending}>
            {pending ? <Spinner label="" /> : <Search className="h-3.5 w-3.5" />}
            {pending ? "Đang tìm..." : "Chạy test query"}
          </Button>
        </div>

        {result ? (
          <div className="space-y-2 rounded-lg border border-slate-200 bg-slate-50 p-3">
            <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
              <Badge tone="indigo">request_id: {result.request_id}</Badge>
              <Badge tone="sky">{result.latency_ms} ms</Badge>
              <Badge
                tone={
                  result.coverage === "good"
                    ? "emerald"
                    : result.coverage === "weak"
                      ? "amber"
                      : "rose"
                }
              >
                Coverage: {result.coverage}
              </Badge>
              <Badge tone="neutral">index_epoch {result.index_epoch}</Badge>
            </div>

            <div className="text-[11px]">
              <span className="font-semibold text-slate-700">stages_run: </span>
              <span className="font-mono text-slate-600">
                {result.stages_run.length > 0 ? result.stages_run.join(" → ") : "—"}
              </span>
            </div>

            {Object.keys(result.stages_skipped).length > 0 ? (
              <div>
                <button
                  type="button"
                  onClick={() => setShowSkipped((prev) => !prev)}
                  aria-expanded={showSkipped}
                  className="flex cursor-pointer items-center gap-1 text-[11px] font-semibold text-slate-600"
                >
                  <ChevronDown
                    className={cn("h-3 w-3 transition-transform", showSkipped && "rotate-180")}
                  />
                  stages_skipped ({Object.keys(result.stages_skipped).length})
                </button>
                {showSkipped ? (
                  <ul className="mt-1 space-y-0.5 font-mono text-[10px] text-slate-500">
                    {Object.entries(result.stages_skipped).map(([stage, reason]) => (
                      <li key={stage}>
                        {stage}: {reason}
                      </li>
                    ))}
                  </ul>
                ) : null}
              </div>
            ) : null}

            {result.missing_terms.length > 0 ? (
              <p className="flex items-start gap-1 text-[10px] text-amber-700">
                <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
                Thiếu khái niệm: {result.missing_terms.join(", ")}
              </p>
            ) : null}

            <div className="space-y-1.5">
              {result.candidates.length === 0 ? (
                <p className="text-[11px] text-slate-500">Không có ứng viên nào.</p>
              ) : (
                result.candidates.map((candidate, index) => (
                  <div
                    key={candidate.footage_id}
                    className="rounded-md border border-slate-200 bg-white p-2"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <button
                        type="button"
                        onClick={() => onOpenCandidate?.(candidate.footage_id)}
                        disabled={!onOpenCandidate}
                        className="min-w-0 truncate text-left text-[11px] font-medium text-slate-900 enabled:cursor-pointer enabled:hover:text-indigo-700"
                      >
                        #{index + 1} {candidate.footage?.metadata.title ?? candidate.footage_id}
                        {candidate.footage?.duration_s ? (
                          <span className="ml-1 font-normal text-slate-400">
                            ({formatDuration(candidate.footage.duration_s)})
                          </span>
                        ) : null}
                      </button>
                      <Badge tone="indigo">score {candidate.score.toFixed(3)}</Badge>
                    </div>
                    {Object.keys(candidate.breakdown).length > 0 ? (
                      <table
                        aria-label={`Điểm breakdown ${candidate.footage_id}`}
                        className="mt-1.5 w-full text-left text-[10px]"
                      >
                        <thead>
                          <tr className="text-slate-500">
                            {breakdownKeys(candidate.breakdown).map((key) => (
                              <th key={key} className="pr-2 font-mono font-medium">
                                {key}
                              </th>
                            ))}
                          </tr>
                        </thead>
                        <tbody>
                          <tr className="font-mono text-slate-700">
                            {breakdownKeys(candidate.breakdown).map((key) => (
                              <td key={key} className="pr-2">
                                {candidate.breakdown[key]?.toFixed?.(3) ?? "—"}
                              </td>
                            ))}
                          </tr>
                        </tbody>
                      </table>
                    ) : null}
                    {candidate.reasons.length > 0 ? (
                      <p className="mt-1 truncate text-[10px] text-slate-500">
                        {candidate.reasons.join(" • ")}
                      </p>
                    ) : null}
                  </div>
                ))
              )}
            </div>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}