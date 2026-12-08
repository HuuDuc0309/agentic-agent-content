import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Camera,
  CheckCircle2,
  Film,
  History,
  RefreshCw,
  Search,
  Upload,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ApiError,
  api,
  type FootageListParams,
} from "@/api/client";
import type {
  FootageDescriptorV2,
  FootageItemDTO,
  FootageStatus,
  IndexStatus,
  Orientation,
  ReindexRunDTO,
  SearchRequest,
  SearchResult,
} from "@/api/types";
import { Alert } from "@/components/ui/Alert";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { Input } from "@/components/ui/Input";
import { Label } from "@/components/ui/Label";
import { Select } from "@/components/ui/Select";
import { Spinner } from "@/components/ui/Spinner";
import { ClipList, DescriptorEditorForm } from "@/components/footage/DescriptorEditorForm";
import {
  descriptorFromItem,
  itemCompleteness,
} from "@/components/footage/FootageClipCard";
import { CompletenessBar, LintAndCompletenessPanel } from "@/components/footage/LintAndCompletenessPanel";
import { TestQueryPanel } from "@/components/footage/TestQueryPanel";
import { INDEX_STATUS_LABELS } from "@/lib/footageLint";
import { cn, formatDateTime, formatDuration } from "@/lib/utils";

const DRAFT_STORAGE_KEY = "footage-library-v2-draft";
const PAGE_LIMIT = 100;
const REINDEX_POLL_MS = 1500;
const FORCED_POLL_MS = 2000;

type ReviewTab = "" | "needs_review" | "metadata_suspect" | "low_completeness";

interface DraftState {
  itemId: string;
  descriptor: FootageDescriptorV2;
  savedAt: string;
}

function readDraft(): DraftState | null {
  try {
    const raw = window.localStorage.getItem(DRAFT_STORAGE_KEY);
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return null;
    const candidate = parsed as Partial<DraftState>;
    if (typeof candidate.itemId !== "string" || !candidate.descriptor) return null;
    return candidate as DraftState;
  } catch {
    return null;
  }
}

function isPollable(item: FootageItemDTO): boolean {
  return (
    item.status === "processing" ||
    item.index_status === "pending"
  );
}

export function FootageLibraryPage() {
  const queryClient = useQueryClient();

  // Filters & tabs
  const [statusFilter, setStatusFilter] = useState<FootageStatus | "">("");
  const [orientationFilter, setOrientationFilter] = useState<Orientation | "">("");
  const [indexFilter, setIndexFilter] = useState<IndexStatus | "">("");
  const [reviewTab, setReviewTab] = useState<ReviewTab>("");
  const [topicTagFilter, setTopicTagFilter] = useState("");

  // Selection
  const [selectedId, setSelectedId] = useState<string | null>(null);
  // Snapshot of the opened clip so the editor survives filter changes that drop
  // the clip out of the current list (e.g. saving clears "Cần rà soát").
  const [editorItem, setEditorItem] = useState<FootageItemDTO | null>(null);
  const [checkedIds, setCheckedIds] = useState<Set<string>>(new Set());

  // Editor state
  const [descriptor, setDescriptor] = useState<FootageDescriptorV2 | null>(null);
  const [showCanonical, setShowCanonical] = useState(true);
  const [editorError, setEditorError] = useState<string | null>(null);
  const [editorNotice, setEditorNotice] = useState<string | null>(null);
  const [draftSavedAt, setDraftSavedAt] = useState<string | null>(null);
  const [draftRestored, setDraftRestored] = useState(false);
  const [canonicalizePending, setCanonicalizePending] = useState(false);
  const [retryPendingId, setRetryPendingId] = useState<string | null>(null);

  // Upload queue
  const [queue, setQueue] = useState<File[]>([]);
  const [queueBusy, setQueueBusy] = useState(false);
  const [queueNotice, setQueueNotice] = useState<string | null>(null);
  const [queueError, setQueueError] = useState<string | null>(null);

  // Bulk apply
  const [bulkTopicTags, setBulkTopicTags] = useState("");
  const [bulkSetting, setBulkSetting] = useState("");
  const [bulkFacetKey, setBulkFacetKey] = useState("");
  const [bulkFacetValues, setBulkFacetValues] = useState("");
  const [bulkPending, setBulkPending] = useState(false);
  const [bulkNotice, setBulkNotice] = useState<string | null>(null);

  // Reindex
  const [reindexRunId, setReindexRunId] = useState<string | null>(null);
  const [reindexError, setReindexError] = useState<string | null>(null);

  // Test query
  const [showTestQuery, setShowTestQuery] = useState(false);

  const listParams: FootageListParams = useMemo(() => {
    const params: FootageListParams = {
      status: statusFilter,
      orientation: orientationFilter,
      index_status: indexFilter,
      limit: PAGE_LIMIT,
      offset: 0,
    };
    if (reviewTab === "needs_review") params.needs_review = true;
    if (reviewTab === "metadata_suspect") params.metadata_suspect = true;
    if (reviewTab === "low_completeness") params.completeness_lt = 70;
    if (topicTagFilter.trim()) params.topic_tag = topicTagFilter.trim();
    return params;
  }, [statusFilter, orientationFilter, indexFilter, reviewTab, topicTagFilter]);

  const footageQuery = useQuery({
    queryKey: ["footage", listParams],
    queryFn: () => api.listFootage(listParams),
    refetchInterval: (query) => {
      const items = query.state.data?.items ?? [];
      return items.some(isPollable) ? FORCED_POLL_MS : false;
    },
  });

  const items = footageQuery.data?.items ?? [];
  const total = footageQuery.data?.total ?? items.length;
  const selectedItem =
    items.find((item) => item.id === selectedId) ??
    (editorItem?.id === selectedId ? editorItem : null);

  // Restore a local draft once on mount.
  useEffect(() => {
    const draft = readDraft();
    if (draft) {
      setDescriptor(draft.descriptor);
      setDraftRestored(true);
      setDraftSavedAt(draft.savedAt);
    }
  }, []);

  // Fetch the authoritative descriptor when a clip is opened.
  const descriptorQuery = useQuery({
    queryKey: ["footage", selectedId, "descriptor"],
    queryFn: () => api.getDescriptor(selectedId as string),
    enabled: Boolean(selectedId),
    staleTime: 0,
  });

  useEffect(() => {
    if (!descriptorQuery.data || !selectedId) return;
    setDescriptor(descriptorQuery.data);
  }, [descriptorQuery.data, selectedId]);

  // Vietnamese clips always surface the canonical panel; other clips can collapse it.
  const effectiveShowCanonical = showCanonical || (descriptor?.original.lang ?? "vi") === "vi";

  const openItem = useCallback((item: FootageItemDTO) => {
    setSelectedId(item.id);
    setEditorItem(item);
    setEditorError(null);
    setEditorNotice(null);
    setDescriptor(item.descriptor ?? descriptorFromItem(item));
  }, []);

  // localStorage autosave every 5s (wrapped: storage may be blocked).
  useEffect(() => {
    if (!selectedId || !descriptor) return;
    const timer = window.setInterval(() => {
      try {
        const draft: DraftState = {
          itemId: selectedId,
          descriptor,
          savedAt: new Date().toISOString(),
        };
        window.localStorage.setItem(DRAFT_STORAGE_KEY, JSON.stringify(draft));
        setDraftSavedAt(draft.savedAt);
      } catch {
        // Private mode / quota exceeded — drafting is best effort only.
      }
    }, 5000);
    return () => window.clearInterval(timer);
  }, [selectedId, descriptor]);

  const clearDraft = () => {
    try {
      window.localStorage.removeItem(DRAFT_STORAGE_KEY);
    } catch {
      // ignore
    }
    setDraftSavedAt(null);
    setDraftRestored(false);
  };

  const invalidateLibrary = () => {
    queryClient.invalidateQueries({ queryKey: ["footage"] });
  };

  const saveMutation = useMutation({
    mutationFn: (payload: { itemId: string; body: FootageDescriptorV2 }) =>
      api.putDescriptor(payload.itemId, payload.body),
    onSuccess: (updated, payload) => {
      queryClient.setQueryData(["footage", payload.itemId, "descriptor"], updated.descriptor);
      setEditorItem((prev) => (prev?.id === updated.id ? updated : prev));
      if (updated.descriptor) setDescriptor(updated.descriptor);
      invalidateLibrary();
      setEditorError(null);
      setEditorNotice(
        `Đã lưu descriptor cho "${updated.metadata.title}" (index: ${updated.index_status}).`,
      );
      clearDraft();
    },
    onError: (error) => {
      setEditorError(formatError(error));
    },
  });

  const persist = async (): Promise<FootageItemDTO | null> => {
    if (!selectedId || !descriptor) return null;
    try {
      return await saveMutation.mutateAsync({ itemId: selectedId, body: descriptor });
    } catch {
      return null;
    }
  };

  const advanceToNext = (afterId: string | null) => {
    if (items.length === 0) return;
    const currentIndex = afterId ? items.findIndex((item) => item.id === afterId) : -1;
    const next = items[(currentIndex + 1) % items.length];
    if (next) openItem(next);
  };

  const handleSave = () => {
    void persist();
  };

  const handleSaveAndNext = () => {
    if (!selectedId) return;
    const currentId = selectedId;
    void (async () => {
      const saved = await persist();
      if (saved) advanceToNext(currentId);
    })();
  };

  const handleCanonicalize = () => {
    if (!selectedId || !descriptor) return;
    setCanonicalizePending(true);
    setEditorError(null);
    void (async () => {
      try {
        const response = await api.canonicalize(selectedId, {
          original: descriptor.original,
          topic_tags: descriptor.topic_tags,
        });
        setDescriptor((prev) =>
          prev
            ? {
                ...prev,
                canonical: response.canonical,
                canonical_source: response.canonical_source,
                canonical_reviewed: false,
              }
            : prev,
        );
        setEditorNotice(
          response.warnings.length > 0
            ? `Đã tạo bản dịch nháp (${response.warnings.length} cảnh báo). Đọc và tick "Đã duyệt" nếu đúng ý.`
            : 'Đã tạo bản dịch nháp. Đọc và tick "Đã duyệt" nếu đúng ý.',
        );
      } catch (error) {
        setEditorError(formatError(error));
      } finally {
        setCanonicalizePending(false);
      }
    })();
  };

  const handleCopyPrevious = () => {
    if (!selectedId || !descriptor) return;
    const index = items.findIndex((item) => item.id === selectedId);
    const previous = index > 0 ? items[index - 1] : null;
    if (!previous) return;
    const source = previous.descriptor ?? descriptorFromItem(previous);
    setDescriptor({
      ...descriptor,
      canonical: {
        ...descriptor.canonical,
        setting: source.canonical.setting || descriptor.canonical.setting,
      },
      shot_type: source.shot_type !== "unknown" ? source.shot_type : descriptor.shot_type,
      mood: source.mood !== "unknown" ? source.mood : descriptor.mood,
      topic_tags: descriptor.topic_tags.length > 0 ? descriptor.topic_tags : source.topic_tags,
      facets: { ...source.facets, ...descriptor.facets },
    });
    setEditorNotice(`Đã sao chép setting/facets/shot_type/mood/topic_tags từ "${previous.metadata.title}".`);
  };

  const handleRetry = (item: FootageItemDTO) => {
    setRetryPendingId(item.id);
    void (async () => {
      try {
        const run = await api.triggerReindex({ scope: "ids", footage_ids: [item.id] });
        setReindexRunId(run.run_id);
        setEditorNotice(`Đã xếp lại index cho "${item.metadata.title}" (run ${run.run_id}).`);
        invalidateLibrary();
      } catch (error) {
        setEditorError(formatError(error));
      } finally {
        setRetryPendingId(null);
      }
    })();
  };

  // --- Reindex run polling ---
  const reindexQuery = useQuery({
    queryKey: ["reindex", reindexRunId],
    queryFn: () => api.getReindexRun(reindexRunId as string),
    enabled: Boolean(reindexRunId),
    refetchInterval: (query) => {
      const run = query.state.data as ReindexRunDTO | undefined;
      if (!run) return REINDEX_POLL_MS;
      return run.finished_at ? false : REINDEX_POLL_MS;
    },
  });

  useEffect(() => {
    if (reindexQuery.data?.finished_at) {
      invalidateLibrary();
    }
  }, [reindexQuery.data?.finished_at]);

  const triggerReindex = () => {
    setReindexError(null);
    void (async () => {
      try {
        const run = await api.triggerReindex({ scope: "stale", footage_ids: [] });
        setReindexRunId(run.run_id);
      } catch (error) {
        setReindexError(formatError(error));
      }
    })();
  };

  // --- Upload queue ---
  const uploadNextQueued = useCallback(
    async (file: File) => {
      const title = file.name.replace(/\.[^.]+$/, "");
      return api.uploadFootage(file, {
        schema_version: "0.1",
        title: title.length >= 2 ? title.slice(0, 200) : "Clip chưa đặt tên",
        description: `Clip ${file.name}`,
        summary: "",
        tags: [],
        ext: {},
      });
    },
    [],
  );

  const startQueue = () => {
    if (queue.length === 0 || queueBusy) return;
    setQueueBusy(true);
    setQueueError(null);
    setQueueNotice(null);
    void (async () => {
      let done = 0;
      let failed = 0;
      let lastCreated: FootageItemDTO | null = null;
      for (const file of queue) {
        try {
          const created = await uploadNextQueued(file);
          lastCreated = created;
          done += 1;
          setQueue((prev) => prev.filter((candidate) => candidate !== file));
        } catch (error) {
          failed += 1;
          setQueueError(`${file.name}: ${formatError(error)}`);
        }
      }
      invalidateLibrary();
      setQueueNotice(
        `Đã tải ${done} clip${failed > 0 ? `, ${failed} lỗi` : ""}. Sang clip đầu tiên để nhập mô tả.`,
      );
      setQueueBusy(false);
      if (lastCreated) openItem(lastCreated);
    })();
  };

  // --- Bulk apply ---
  const applyBulk = () => {
    if (checkedIds.size === 0) return;
    const topicTags = bulkTopicTags
      .split(",")
      .map((token) => token.trim())
      .filter(Boolean);
    const facetValues = bulkFacetValues
      .split(",")
      .map((token) => token.trim())
      .filter(Boolean);
    const facetKey = bulkFacetKey.trim().toLowerCase().replace(/\s+/g, "_");
    if (topicTags.length === 0 && !bulkSetting.trim() && (!facetKey || facetValues.length === 0)) {
      setBulkNotice("Nhập ít nhất một giá trị để áp dụng.");
      return;
    }
    setBulkPending(true);
    setBulkNotice(null);
    void (async () => {
      let updatedCount = 0;
      const failures: string[] = [];
      for (const id of checkedIds) {
        const item = items.find((candidate) => candidate.id === id);
        if (!item) continue;
        const base = item.descriptor ?? descriptorFromItem(item);
        const next: FootageDescriptorV2 = {
          ...base,
          topic_tags:
            topicTags.length > 0
              ? Array.from(new Set([...base.topic_tags, ...topicTags])).slice(0, 10)
              : base.topic_tags,
          canonical: {
            ...base.canonical,
            setting: bulkSetting.trim() || base.canonical.setting,
          },
          facets:
            facetKey && facetValues.length > 0
              ? {
                  ...base.facets,
                  [facetKey]: Array.from(
                    new Set([...(base.facets[facetKey] ?? []), ...facetValues]),
                  ),
                }
              : base.facets,
        };
        try {
          await api.putDescriptor(id, next);
          updatedCount += 1;
        } catch (error) {
          failures.push(`${item.metadata.title}: ${formatError(error)}`);
        }
      }
      invalidateLibrary();
      setBulkPending(false);
      setBulkNotice(
        `Đã áp dụng cho ${updatedCount}/${checkedIds.size} clip${
          failures.length > 0 ? ` — ${failures.length} lỗi` : ""
        }.`,
      );
    })();
  };

  const toggleChecked = (id: string, next: boolean) => {
    setCheckedIds((prev) => {
      const clone = new Set(prev);
      if (next) clone.add(id);
      else clone.delete(id);
      return clone;
    });
  };

  const runTestQuery = (request: SearchRequest): Promise<SearchResult> =>
    api.searchFootageEngine(request);

  const reindexRun = reindexQuery.data;
  const reindexProgress =
    reindexRun && reindexRun.total > 0
      ? Math.round(((reindexRun.done + reindexRun.failed) / reindexRun.total) * 100)
      : 0;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Footage Library v2</h1>
          <p className="text-xs text-slate-500">
            Nhập metadata nhanh (mục tiêu &lt; 60s/clip), duyệt bản canonical tiếng Anh và test query engine.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {draftSavedAt ? (
            <Badge tone="sky">
              Nháp lưu {formatDateTime(draftSavedAt)}
            </Badge>
          ) : null}
          {items.some(isPollable) ? (
            <Badge tone="amber">Đang poll clip processing/pending (2s)</Badge>
          ) : null}
          <Button
            variant="outline"
            size="sm"
            onClick={() => footageQuery.refetch()}
            disabled={footageQuery.isFetching}
          >
            <RefreshCw className={cn("h-3.5 w-3.5", footageQuery.isFetching && "animate-spin")} />
            Làm mới
          </Button>
        </div>
      </div>

      {draftRestored ? (
        <Alert
          variant="info"
          title="Đã khôi phục bản nháp"
          message="Form đang hiển thị bản nháp cục bộ chưa lưu. Mở lại clip để tải bản từ server nếu muốn bỏ nháp."
          onDismiss={() => setDraftRestored(false)}
        />
      ) : null}

      {/* Review tabs + filters */}
      <div className="flex flex-wrap items-end gap-2">
        <div
          role="tablist"
          aria-label="Lọc nhanh Cần rà soát"
          className="flex flex-wrap gap-1 rounded-lg border border-slate-200 bg-white p-1"
        >
          {[
            { key: "" as ReviewTab, label: "Tất cả" },
            { key: "needs_review" as ReviewTab, label: "Cần rà soát" },
            { key: "metadata_suspect" as ReviewTab, label: "Metadata nghi vấn" },
            { key: "low_completeness" as ReviewTab, label: "Completeness < 70" },
          ].map((tab) => (
            <button
              key={tab.key || "all"}
              type="button"
              role="tab"
              aria-selected={reviewTab === tab.key}
              onClick={() => setReviewTab(tab.key)}
              className={cn(
                "cursor-pointer rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors",
                reviewTab === tab.key
                  ? "bg-indigo-600 text-white"
                  : "text-slate-600 hover:bg-slate-100",
              )}
            >
              {tab.label}
            </button>
          ))}
        </div>

        <Select
          aria-label="Lọc status"
          value={statusFilter}
          onChange={(event) => setStatusFilter(event.target.value as FootageStatus | "")}
          className="h-8 w-32 text-xs"
        >
          <option value="">Mọi status</option>
          <option value="processing">processing</option>
          <option value="ready">ready</option>
          <option value="failed">failed</option>
        </Select>
        <Select
          aria-label="Lọc hướng"
          value={orientationFilter}
          onChange={(event) => setOrientationFilter(event.target.value as Orientation | "")}
          className="h-8 w-32 text-xs"
        >
          <option value="">Mọi hướng</option>
          <option value="vertical">vertical</option>
          <option value="horizontal">horizontal</option>
          <option value="square">square</option>
        </Select>
        <Select
          aria-label="Lọc index status"
          value={indexFilter}
          onChange={(event) => setIndexFilter(event.target.value as IndexStatus | "")}
          className="h-8 w-36 text-xs"
        >
          <option value="">Mọi index</option>
          {(Object.keys(INDEX_STATUS_LABELS) as IndexStatus[]).map((value) => (
            <option key={value} value={value}>
              {INDEX_STATUS_LABELS[value]}
            </option>
          ))}
        </Select>
        <Input
          aria-label="Lọc topic tag"
          value={topicTagFilter}
          onChange={(event) => setTopicTagFilter(event.target.value)}
          placeholder="topic tag"
          className="h-8 w-32 text-xs"
        />
        <Button variant="outline" size="sm" onClick={triggerReindex}>
          <History className="h-3.5 w-3.5" />
          Reindex clip cũ
        </Button>
      </div>

      {reindexError ? <Alert variant="error" message={reindexError} /> : null}
      {reindexRun ? (
        <Card>
          <CardContent className="space-y-1.5 py-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
              <span className="font-semibold text-slate-700">
                Tiến trình reindex (run {reindexRun.run_id})
              </span>
              <span className="text-slate-500">
                {reindexRun.done + reindexRun.failed}/{reindexRun.total} • lỗi {reindexRun.failed}
              </span>
            </div>
            <div
              role="progressbar"
              aria-label="Tiến trình reindex"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={reindexProgress}
              className="h-2 w-full overflow-hidden rounded-full bg-slate-200"
            >
              <div
                className={cn(
                  "h-full rounded-full transition-all",
                  reindexRun.finished_at ? "bg-emerald-500" : "bg-indigo-500",
                )}
                style={{ width: `${reindexProgress}%` }}
              />
            </div>
            <p className="text-[10px] text-slate-500">
              {reindexRun.finished_at ? "Hoàn tất." : "Đang chạy — tự làm mới mỗi 1.5s."}
            </p>
          </CardContent>
        </Card>
      ) : null}

      <div className="grid grid-cols-1 items-start gap-4 xl:grid-cols-12">
        {/* Clip list column */}
        <div className="space-y-3 xl:col-span-4">
          <Card>
            <CardHeader className="py-3">
              <div className="flex items-center justify-between gap-2">
                <CardTitle className="text-sm">Kho clips ({total})</CardTitle>
                {checkedIds.size > 0 ? (
                  <Badge tone="indigo">Đã chọn {checkedIds.size}</Badge>
                ) : null}
              </div>
              <CardDescription>
                Chọn nhiều clip để áp dụng hàng loạt bên dưới.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              <div className="flex flex-wrap gap-1.5">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => setCheckedIds(new Set(items.map((item) => item.id)))}
                  disabled={items.length === 0}
                >
                  Chọn tất cả
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => setCheckedIds(new Set())}
                  disabled={checkedIds.size === 0}
                >
                  Bỏ chọn
                </Button>
              </div>

              {footageQuery.isLoading ? (
                <div className="flex justify-center py-8">
                  <Spinner label="Đang tải thư viện..." />
                </div>
              ) : footageQuery.error ? (
                <Alert error={footageQuery.error} />
              ) : items.length === 0 ? (
                <EmptyState
                  icon={<Film className="h-9 w-9" />}
                  title="Không có clip nào khớp bộ lọc"
                  description="Xóa bộ lọc hoặc tải clip mới bằng hàng đợi upload bên dưới."
                />
              ) : (
                <ClipList
                  items={items}
                  selectedId={selectedId}
                  checkedIds={checkedIds}
                  retryPendingId={retryPendingId}
                  onSelect={openItem}
                  onToggleCheck={toggleChecked}
                  onRetry={handleRetry}
                />
              )}
            </CardContent>
          </Card>

          {/* Bulk apply */}
          <Card>
            <CardHeader className="py-3">
              <CardTitle className="text-sm">Áp dụng hàng loạt</CardTitle>
              <CardDescription>
                Áp cho {checkedIds.size} clip đã chọn: topic_tags, setting, facets.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-2">
              <div>
                <Label htmlFor="bulk-topic">Topic tags (dấu phẩy)</Label>
                <Input
                  id="bulk-topic"
                  value={bulkTopicTags}
                  onChange={(event) => setBulkTopicTags(event.target.value)}
                  placeholder="tech, review"
                />
              </div>
              <div>
                <Label htmlFor="bulk-setting">Setting (canonical EN)</Label>
                <Input
                  id="bulk-setting"
                  lang="en"
                  value={bulkSetting}
                  onChange={(event) => setBulkSetting(event.target.value)}
                  placeholder="modern desk"
                />
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <Label htmlFor="bulk-facet-key">Facet key</Label>
                  <Input
                    id="bulk-facet-key"
                    value={bulkFacetKey}
                    onChange={(event) => setBulkFacetKey(event.target.value)}
                    placeholder="product"
                  />
                </div>
                <div>
                  <Label htmlFor="bulk-facet-values">Facet values</Label>
                  <Input
                    id="bulk-facet-values"
                    value={bulkFacetValues}
                    onChange={(event) => setBulkFacetValues(event.target.value)}
                    placeholder="charger, phone"
                  />
                </div>
              </div>
              {bulkNotice ? (
                <p role="status" className="text-[11px] text-slate-600">
                  {bulkNotice}
                </p>
              ) : null}
              <Button
                type="button"
                size="sm"
                className="w-full"
                disabled={bulkPending || checkedIds.size === 0}
                onClick={applyBulk}
              >
                {bulkPending ? "Đang áp dụng..." : `Áp dụng cho ${checkedIds.size} clip`}
              </Button>
            </CardContent>
          </Card>

          {/* Upload queue */}
          <Card>
            <CardHeader className="py-3">
              <CardTitle className="flex items-center gap-1.5 text-sm">
                <Upload className="h-3.5 w-3.5 text-indigo-600" />
                Hàng đợi upload nhiều file
              </CardTitle>
              <CardDescription>
                Upload xong tự mở clip đầu tiên; lưu &amp; Ctrl+Enter để sang clip kế.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-2">
              <Input
                aria-label="Chọn nhiều file video"
                type="file"
                accept="video/*"
                multiple
                onChange={(event) => {
                  const picked = Array.from(event.target.files ?? []);
                  setQueue((prev) => [...prev, ...picked]);
                  event.target.value = "";
                }}
              />
              {queue.length > 0 ? (
                <ul className="max-h-32 space-y-1 overflow-y-auto text-[11px]">
                  {queue.map((file) => (
                    <li key={`${file.name}-${file.size}`} className="flex items-center justify-between gap-2">
                      <span className="truncate text-slate-600">{file.name}</span>
                      <button
                        type="button"
                        onClick={() => setQueue((prev) => prev.filter((candidate) => candidate !== file))}
                        className="cursor-pointer text-rose-600 hover:underline"
                      >
                        Bỏ
                      </button>
                    </li>
                  ))}
                </ul>
              ) : null}
              {queueError ? <Alert variant="error" message={queueError} /> : null}
              {queueNotice ? <Alert variant="success" message={queueNotice} /> : null}
              <Button
                type="button"
                size="sm"
                className="w-full"
                disabled={queue.length === 0 || queueBusy}
                onClick={startQueue}
              >
                {queueBusy ? "Đang tải lên..." : `Tải ${queue.length} clip`}
              </Button>
            </CardContent>
          </Card>

          <Button
            type="button"
            variant="outline"
            size="sm"
            className="w-full"
            onClick={() => setShowTestQuery((prev) => !prev)}
            aria-expanded={showTestQuery}
          >
            <Search className="h-3.5 w-3.5" />
            {showTestQuery ? "Ẩn panel Test query" : "Mở panel Test query"}
          </Button>
        </div>

        {/* Editor column */}
        <div className="xl:col-span-8">
          {!selectedItem || !descriptor ? (
            <EmptyState
              icon={<Camera className="h-10 w-10" />}
              title="Chọn một clip để nhập metadata"
              description="Form hai cột: proxy + mô tả gốc bên trái, canonical tiếng Anh + lint/completeness bên phải."
            />
          ) : (
            <DescriptorEditorForm
              item={selectedItem}
              descriptor={descriptor}
              loading={descriptorQuery.isLoading}
              saving={saveMutation.isPending}
              error={editorError}
              notice={editorNotice}
              showCanonical={effectiveShowCanonical}
              canonicalLocked={descriptor.original.lang === "vi"}
              onToggleCanonical={setShowCanonical}
              onChange={(next) => {
                setDescriptor(next);
                setEditorNotice(null);
              }}
              onSave={handleSave}
              onSaveAndNext={handleSaveAndNext}
              onCanonicalize={handleCanonicalize}
              canonicalizePending={canonicalizePending}
              onCopyPrevious={handleCopyPrevious}
              canCopyPrevious={items.findIndex((item) => item.id === selectedId) > 0}
              rightSlot={
                <div className="space-y-3">
                  <LintAndCompletenessPanel descriptor={descriptor} />
                  {selectedItem ? (
                    <CompletenessSummary item={selectedItem} descriptor={descriptor} />
                  ) : null}
                </div>
              }
            />
          )}

          {showTestQuery ? (
            <div className="mt-3">
              <TestQueryPanel
                onRun={runTestQuery}
                onOpenCandidate={(footageId) => {
                  const target = items.find((item) => item.id === footageId);
                  if (target) openItem(target);
                }}
              />
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}

function CompletenessSummary({
  item,
  descriptor,
}: {
  item: FootageItemDTO;
  descriptor: FootageDescriptorV2;
}) {
  const score = itemCompleteness(item);
  return (
    <Card>
      <CardContent className="space-y-2 py-3">
        <div className="flex items-center justify-between text-[11px]">
          <span className="flex items-center gap-1 font-semibold text-slate-700">
            <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
            Tình trạng clip
          </span>
          <span className="text-slate-500">{formatDuration(item.duration_s)}</span>
        </div>
        <CompletenessBar score={score} />
        <div className="flex flex-wrap items-center gap-1">
          <Badge tone="neutral">Index: {INDEX_STATUS_LABELS[item.index_status]}</Badge>
          <Badge tone={item.descriptor?.canonical_reviewed ? "emerald" : "amber"}>
            Canonical {descriptor.canonical_reviewed ? "đã duyệt" : "chưa duyệt"}
          </Badge>
          {item.usage_count > 0 ? <Badge tone="sky">Dùng {item.usage_count} lần</Badge> : null}
          {item.metadata_suspect ? (
            <Badge tone="violet">
              <AlertTriangle className="h-3 w-3" /> Metadata nghi vấn
            </Badge>
          ) : null}
        </div>
      </CardContent>
    </Card>
  );
}

function formatError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.details.length > 0) {
      return `${error.message} (${error.details
        .slice(0, 3)
        .map((detail) => [detail.field, detail.reason].filter(Boolean).join(": "))
        .join("; ")})`;
    }
    return error.message;
  }
  return error instanceof Error ? error.message : "Đã xảy ra lỗi không xác định.";
}