import { Copy, Loader2, Save, Sparkles } from "lucide-react";
import { useEffect, useMemo, useRef } from "react";
import type {
  FootageDescriptorV2,
  FootageItemDTO,
  Lang,
  MoodType,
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
import { FootageClipCard, IndexStatusBadge } from "@/components/footage/FootageClipCard";
import { MetadataGuide } from "@/components/footage/LintAndCompletenessPanel";
import { TagInput } from "@/components/footage/TagInput";
import { MOODS, SHOT_TYPES } from "@/lib/footageLint";
import { cn } from "@/lib/utils";

const FACET_KEYS = ["setting", "product", "brand", "topic", "location"] as const;

export interface DescriptorEditorFormProps {
  item: FootageItemDTO;
  descriptor: FootageDescriptorV2 | null;
  loading: boolean;
  saving: boolean;
  error: string | null;
  notice: string | null;
  showCanonical: boolean;
  /** Vietnamese originals must be reviewed against the EN draft, so the panel cannot be hidden. */
  canonicalLocked?: boolean;
  onToggleCanonical: (next: boolean) => void;
  onChange: (next: FootageDescriptorV2) => void;
  onSave: () => void;
  onSaveAndNext: () => void;
  onCanonicalize: () => void;
  canonicalizePending: boolean;
  onCopyPrevious: () => void;
  canCopyPrevious: boolean;
  /** Optional right-column slot rendered after the lint panel. */
  rightSlot?: React.ReactNode;
}

function Section({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="space-y-2">
      <div>
        <h4 className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">{title}</h4>
        {hint ? <p className="text-[10px] text-slate-400">{hint}</p> : null}
      </div>
      <div className="space-y-2.5">{children}</div>
    </div>
  );
}

export function DescriptorEditorForm({
  item,
  descriptor,
  loading,
  saving,
  error,
  notice,
  showCanonical,
  canonicalLocked = false,
  onToggleCanonical,
  onChange,
  onSave,
  onSaveAndNext,
  onCanonicalize,
  canonicalizePending,
  onCopyPrevious,
  canCopyPrevious,
  rightSlot,
}: DescriptorEditorFormProps) {
  const formRef = useRef<HTMLFormElement>(null);

  // Ctrl+Enter saves & advances wherever the operator is focused inside the form.
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
        event.preventDefault();
        onSaveAndNext();
      }
    };
    const node = formRef.current;
    node?.addEventListener("keydown", handler);
    return () => node?.removeEventListener("keydown", handler);
  }, [onSaveAndNext]);

  const facetKeys = useMemo(() => {
    const declared = descriptor ? Object.keys(descriptor.facets) : [];
    return Array.from(new Set([...FACET_KEYS, ...declared]));
  }, [descriptor]);

  if (loading && !descriptor) {
    return (
      <Card>
        <CardContent className="flex items-center justify-center py-12">
          <Spinner label="Đang tải descriptor..." />
        </CardContent>
      </Card>
    );
  }

  if (!descriptor) {
    return (
      <Card>
        <CardContent className="py-10 text-center text-xs text-slate-500">
          Chọn một clip để xem trình soạn descriptor.
        </CardContent>
      </Card>
    );
  }

  const setCanonical = (patch: Partial<FootageDescriptorV2["canonical"]>) =>
    onChange({ ...descriptor, canonical: { ...descriptor.canonical, ...patch } });
  const setOriginal = (patch: Partial<FootageDescriptorV2["original"]>) =>
    onChange({ ...descriptor, original: { ...descriptor.original, ...patch } });

  const addFacetKey = (key: string) => {
    const normalized = key.trim().toLowerCase().replace(/\s+/g, "_");
    if (!normalized) return;
    if (descriptor.facets[normalized]) return;
    onChange({ ...descriptor, facets: { ...descriptor.facets, [normalized]: [] } });
  };

  return (
    <form
      ref={formRef}
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        onSaveAndNext();
      }}
    >
      {/* Header: selected clip summary + actions */}
      <Card>
        <CardHeader className="flex-row items-center justify-between gap-3 py-3">
          <div className="min-w-0">
            <CardTitle className="truncate text-sm">
              {descriptor.original.title || item.metadata.title}
            </CardTitle>
            <CardDescription className="flex flex-wrap items-center gap-1.5 pt-1">
              <span className="font-mono text-[10px]">{item.id}</span>
              <IndexStatusBadge status={item.index_status} />
              {item.needs_review ? <Badge tone="amber">Cần rà soát</Badge> : null}
              {item.metadata_suspect ? <Badge tone="violet">Metadata nghi vấn</Badge> : null}
            </CardDescription>
          </div>
          <div className="flex shrink-0 flex-wrap items-center gap-1.5">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={onCopyPrevious}
              disabled={!canCopyPrevious}
              title="Sao chép setting, facets, shot_type, mood & topic_tags từ clip trước"
            >
              <Copy className="h-3 w-3" /> Sao chép từ clip trước
            </Button>
            <Button type="button" variant="outline" size="sm" onClick={onSave} disabled={saving}>
              {saving ? <Loader2 className="h-3 w-3 animate-spin" /> : <Save className="h-3 w-3" />}
              Lưu
            </Button>
            <Button type="submit" size="sm" disabled={saving}>
              Lưu &amp; clip kế tiếp
              <kbd className="ml-1 rounded border border-white/30 bg-white/10 px-1 text-[9px]">
                Ctrl+↵
              </kbd>
            </Button>
          </div>
        </CardHeader>
      </Card>

      {error ? (
        <div role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
          {error}
        </div>
      ) : null}
      {notice ? (
        <div role="status" className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">
          {notice}
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
        {/* ---------- LEFT: proxy + original (source language) ---------- */}
        <Card>
          <CardHeader className="py-3">
            <CardTitle className="text-sm">Video proxy &amp; mô tả gốc</CardTitle>
            <CardDescription>
              Nhập bằng ngôn ngữ của bạn; bản tiếng Anh nằm ở cột phải.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="flex aspect-video items-center justify-center overflow-hidden rounded-lg bg-slate-950">
              {item.proxy_url ? (
                <video
                  key={item.proxy_url}
                  controls
                  preload="metadata"
                  poster={item.thumbnail_url ?? undefined}
                  src={item.proxy_url}
                  className="h-full w-full object-contain"
                />
              ) : (
                <p className="px-4 text-center text-xs text-slate-400">
                  {item.status === "processing"
                    ? "Clip đang được Media Worker xử lý proxy..."
                    : "Chưa có proxy video."}
                </p>
              )}
            </div>

            <Section title="Bản gốc (original)">
              <div className="grid grid-cols-3 gap-2">
                <div className="col-span-2">
                  <Label htmlFor="desc-title" required>
                    Tiêu đề
                  </Label>
                  <Input
                    id="desc-title"
                    value={descriptor.original.title}
                    onChange={(event) => setOriginal({ title: event.target.value })}
                  />
                </div>
                <div>
                  <Label htmlFor="desc-lang">Ngôn ngữ</Label>
                  <Select
                    id="desc-lang"
                    value={descriptor.original.lang}
                    onChange={(event) => setOriginal({ lang: event.target.value as Lang })}
                  >
                    <option value="vi">Tiếng Việt (vi)</option>
                    <option value="en">English (en)</option>
                  </Select>
                </div>
              </div>
              <div>
                <Label htmlFor="desc-visual">Mô tả hình ảnh gốc</Label>
                <Textarea
                  id="desc-visual"
                  rows={3}
                  value={descriptor.original.visual}
                  onChange={(event) => setOriginal({ visual: event.target.value })}
                  placeholder="Tả cái camera thấy: chủ thể, hành động, bối cảnh..."
                />
              </div>
              <div>
                <Label htmlFor="desc-summary">Tóm tắt ngắn</Label>
                <Input
                  id="desc-summary"
                  value={descriptor.original.summary}
                  onChange={(event) => setOriginal({ summary: event.target.value })}
                />
              </div>
              <div>
                <Label htmlFor="desc-keywords">Keywords gốc (Enter hoặc dấu phẩy)</Label>
                <TagInput
                  id="desc-keywords"
                  value={descriptor.original.keywords}
                  onChange={(keywords) => setOriginal({ keywords })}
                  max={15}
                  placeholder="sạc, cắm sạc, charger"
                  aria-label="Keywords gốc"
                />
              </div>
            </Section>

            <Section title="Thuộc tính clip">
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <Label htmlFor="desc-shot">Loại cảnh (shot_type)</Label>
                  <Select
                    id="desc-shot"
                    value={descriptor.shot_type}
                    onChange={(event) =>
                      onChange({ ...descriptor, shot_type: event.target.value as ShotType })
                    }
                  >
                    {SHOT_TYPES.map((value) => (
                      <option key={value} value={value}>
                        {value}
                      </option>
                    ))}
                  </Select>
                </div>
                <div>
                  <Label htmlFor="desc-mood">Cảm xúc (mood)</Label>
                  <Select
                    id="desc-mood"
                    value={descriptor.mood}
                    onChange={(event) =>
                      onChange({ ...descriptor, mood: event.target.value as MoodType })
                    }
                  >
                    {MOODS.map((value) => (
                      <option key={value} value={value}>
                        {value}
                      </option>
                    ))}
                  </Select>
                </div>
              </div>
              <div>
                <Label htmlFor="desc-ost">Chữ trên màn hình (on_screen_text)</Label>
                <Input
                  id="desc-ost"
                  value={descriptor.on_screen_text}
                  onChange={(event) => onChange({ ...descriptor, on_screen_text: event.target.value })}
                  placeholder="Tên app, giá, nhãn — ghi nguyên văn"
                />
              </div>
              <div>
                <Label htmlFor="desc-topic-tags">Topic tags (tối đa 10)</Label>
                <TagInput
                  id="desc-topic-tags"
                  value={descriptor.topic_tags}
                  onChange={(topic_tags) => onChange({ ...descriptor, topic_tags })}
                  max={10}
                  placeholder="tech, review"
                  aria-label="Topic tags"
                />
              </div>
            </Section>

            <Section title="Facets (thuộc tính động theo topic)" hint="Mỗi facet là một danh sách giá trị.">
              <div className="flex items-end gap-2">
                <div className="flex-1">
                  <Label htmlFor="facet-key">Thêm facet key</Label>
                  <Input
                    id="facet-key"
                    placeholder="product, brand, setting..."
                    onKeyDown={(event) => {
                      if (event.key === "Enter") {
                        event.preventDefault();
                        addFacetKey((event.target as HTMLInputElement).value);
                        (event.target as HTMLInputElement).value = "";
                      }
                    }}
                  />
                </div>
              </div>
              <div className="flex flex-wrap gap-1">
                {facetKeys.map((key) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => addFacetKey(key)}
                    className="cursor-pointer rounded-full border border-slate-200 bg-slate-50 px-2 py-0.5 text-[10px] text-slate-600 hover:border-indigo-300 hover:text-indigo-700"
                  >
                    + {key}
                  </button>
                ))}
              </div>
              {Object.keys(descriptor.facets).length === 0 ? (
                <p className="text-[10px] text-slate-400">Chưa có facet nào.</p>
              ) : (
                <div className="space-y-2">
                  {Object.entries(descriptor.facets).map(([key, values]) => (
                    <div key={key} className="rounded-md border border-slate-200 p-2">
                      <div className="mb-1 flex items-center justify-between">
                        <Label className="mb-0 font-mono text-[10px] text-slate-600">{key}</Label>
                        <button
                          type="button"
                          onClick={() => {
                            const next = { ...descriptor.facets };
                            delete next[key];
                            onChange({ ...descriptor, facets: next });
                          }}
                          className="cursor-pointer text-[10px] text-rose-600 hover:underline"
                        >
                          Xóa facet
                        </button>
                      </div>
                      <TagInput
                        value={values}
                        onChange={(nextValues) =>
                          onChange({
                            ...descriptor,
                            facets: { ...descriptor.facets, [key]: nextValues },
                          })
                        }
                        placeholder={`Giá trị cho ${key}`}
                        aria-label={`Facet ${key}`}
                      />
                    </div>
                  ))}
                </div>
              )}
            </Section>
          </CardContent>
        </Card>

        {/* ---------- RIGHT: canonical EN + lint/completeness + guide ---------- */}
        <div className="space-y-3">
          <Card>
            <CardHeader className="flex-row items-center justify-between gap-2 py-3">
              <div>
                <CardTitle className="text-sm">Bản canonical tiếng Anh</CardTitle>
                <CardDescription>
                  {descriptor.original.lang === "vi"
                    ? "Bắt buộc duyệt bản dịch trước khi index."
                    : "Có thể chỉnh trực tiếp nếu cần."}
                </CardDescription>
              </div>
              <label className="flex cursor-pointer items-center gap-1.5 text-[11px] text-slate-600">
                <input
                  type="checkbox"
                  checked={showCanonical}
                  disabled={canonicalLocked}
                  onChange={(event) => onToggleCanonical(event.target.checked)}
                  className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-600 disabled:opacity-50"
                  aria-label="Hiện panel canonical"
                />
                {canonicalLocked ? "Bắt buộc với clip tiếng Việt" : "Hiện panel"}
              </label>
            </CardHeader>
            {showCanonical ? (
              <CardContent className="space-y-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={onCanonicalize}
                    disabled={canonicalizePending || !descriptor.original.visual.trim()}
                    title="Dịch nháp sang tiếng Anh (không lưu DB)"
                  >
                    {canonicalizePending ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <Sparkles className="h-3 w-3" />
                    )}
                    Xem trước bản dịch (canonicalize)
                  </Button>
                  <Badge tone={descriptor.canonical_source === "user" ? "emerald" : "sky"}>
                    Nguồn: {descriptor.canonical_source}
                  </Badge>
                </div>

                <div>
                  <Label htmlFor="canon-visual" required>
                    Canonical visual (tiếng Anh, 8–40 từ)
                  </Label>
                  <Textarea
                    id="canon-visual"
                    rows={3}
                    lang="en"
                    value={descriptor.canonical.visual}
                    onChange={(event) => setCanonical({ visual: event.target.value })}
                  />
                  <p className="mt-0.5 text-[10px] text-slate-400">
                    {descriptor.canonical.visual.trim().split(/\s+/).filter(Boolean).length} từ
                  </p>
                </div>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  <div>
                    <Label htmlFor="canon-subjects">Subjects</Label>
                    <TagInput
                      id="canon-subjects"
                      value={descriptor.canonical.subjects}
                      onChange={(subjects) => setCanonical({ subjects })}
                      max={8}
                      placeholder="hand, smartphone"
                      aria-label="Canonical subjects"
                    />
                  </div>
                  <div>
                    <Label htmlFor="canon-actions">Actions</Label>
                    <TagInput
                      id="canon-actions"
                      value={descriptor.canonical.actions}
                      onChange={(actions) => setCanonical({ actions })}
                      max={8}
                      placeholder="plugging in"
                      aria-label="Canonical actions"
                    />
                  </div>
                </div>
                <div>
                  <Label htmlFor="canon-setting">Setting</Label>
                  <Input
                    id="canon-setting"
                    lang="en"
                    value={descriptor.canonical.setting}
                    onChange={(event) => setCanonical({ setting: event.target.value })}
                  />
                </div>
                <div>
                  <Label htmlFor="canon-keywords">Canonical keywords (2–15)</Label>
                  <TagInput
                    id="canon-keywords"
                    value={descriptor.canonical.keywords}
                    onChange={(keywords) => setCanonical({ keywords })}
                    max={15}
                    placeholder="charging, battery"
                    aria-label="Canonical keywords"
                  />
                </div>

                <label
                  className={cn(
                    "flex cursor-pointer items-start gap-2 rounded-lg border px-3 py-2 text-xs",
                    descriptor.canonical_reviewed
                      ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                      : "border-slate-200 bg-slate-50 text-slate-700",
                  )}
                >
                  <input
                    type="checkbox"
                    checked={descriptor.canonical_reviewed}
                    onChange={(event) =>
                      onChange({ ...descriptor, canonical_reviewed: event.target.checked })
                    }
                    className="mt-0.5 h-4 w-4 rounded border-slate-300 text-emerald-600"
                    aria-label="Đã duyệt canonical"
                  />
                  <span>
                    <span className="font-semibold">Đã duyệt</span> — tôi đã đọc và xác nhận bản
                    tiếng Anh đúng ý (đặt <code className="font-mono">canonical_reviewed=true</code>).
                  </span>
                </label>
              </CardContent>
            ) : (
              <CardContent className="py-3 text-[11px] text-slate-500">
                Panel canonical đang ẩn. Bật lại để duyệt bản dịch trước khi index.
              </CardContent>
            )}
          </Card>

          {rightSlot}

          <Card>
            <CardContent className="pt-3">
              <MetadataGuide />
            </CardContent>
          </Card>
        </div>
      </div>
    </form>
  );
}

export interface ClipListProps {
  items: FootageItemDTO[];
  selectedId: string | null;
  checkedIds: Set<string>;
  retryPendingId: string | null;
  onSelect: (item: FootageItemDTO) => void;
  onToggleCheck: (id: string, next: boolean) => void;
  onRetry: (item: FootageItemDTO) => void;
}

export function ClipList({
  items,
  selectedId,
  checkedIds,
  retryPendingId,
  onSelect,
  onToggleCheck,
  onRetry,
}: ClipListProps) {
  return (
    <div className="grid grid-cols-1 gap-2">
      {items.map((item) => (
        <FootageClipCard
          key={item.id}
          item={item}
          selected={selectedId === item.id}
          checked={checkedIds.has(item.id)}
          onSelect={() => onSelect(item)}
          onToggleCheck={(next) => onToggleCheck(item.id, next)}
          onRetry={() => onRetry(item)}
          retryPending={retryPendingId === item.id}
        />
      ))}
    </div>
  );
}