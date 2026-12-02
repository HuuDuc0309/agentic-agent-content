import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Film, RefreshCw, Save, Search, Upload, Video } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "@/api/client";
import type { FootageItemDTO, FootageStatus, Orientation, SceneSearchResult } from "@/api/types";
import { CoverageBadge, FootageStatusBadge } from "@/components/StatusBadge";
import { Alert } from "@/components/ui/Alert";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { Input } from "@/components/ui/Input";
import { Label } from "@/components/ui/Label";
import { Select } from "@/components/ui/Select";
import { Spinner } from "@/components/ui/Spinner";
import { Textarea } from "@/components/ui/Textarea";
import { formatDateTime, formatDuration, parseTagsInput } from "@/lib/utils";

export function FootageLibraryPage() {
  const queryClient = useQueryClient();

  // Filters
  const [statusFilter, setStatusFilter] = useState<FootageStatus | "">("");
  const [orientationFilter, setOrientationFilter] = useState<Orientation | "">("");

  // Upload form state
  const [file, setFile] = useState<File | null>(null);
  const [upTitle, setUpTitle] = useState("");
  const [upDesc, setUpDesc] = useState("");
  const [upSummary, setUpSummary] = useState("");
  const [upTags, setUpTags] = useState("");
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploadSuccess, setUploadSuccess] = useState<string | null>(null);

  // Selected item for proxy player + metadata edit
  const [selectedItem, setSelectedItem] = useState<FootageItemDTO | null>(null);
  const [editTitle, setEditTitle] = useState("");
  const [editDesc, setEditDesc] = useState("");
  const [editSummary, setEditSummary] = useState("");
  const [editTags, setEditTags] = useState("");
  const [editActive, setEditActive] = useState(true);
  const [editNotice, setEditNotice] = useState<string | null>(null);

  // Test Search v0 state
  const [searchVisual, setSearchVisual] = useState("");
  const [searchKeywords, setSearchKeywords] = useState("");
  const [searchOrientation, setSearchOrientation] = useState<Orientation | "">("");
  const [searchResult, setSearchResult] = useState<SceneSearchResult | null>(null);
  const [searchValidationError, setSearchValidationError] = useState<string | null>(null);

  const footageQuery = useQuery({
    queryKey: ["footage-library", statusFilter, orientationFilter],
    queryFn: () =>
      api.listFootage({
        status: statusFilter,
        orientation: orientationFilter,
        limit: 50,
        offset: 0,
      }),
    refetchInterval: (query) => {
      const items = query.state.data?.items ?? [];
      const hasProcessing = items.some((item) => item.status === "processing");
      return hasProcessing ? 2500 : false;
    },
  });

  // Keep selectedItem synced with latest polled data
  useEffect(() => {
    if (!selectedItem || !footageQuery.data) return;
    const fresh = footageQuery.data.items.find((i) => i.id === selectedItem.id);
    if (fresh) {
      setSelectedItem(fresh);
    }
  }, [footageQuery.data, selectedItem]);

  const openInspector = (item: FootageItemDTO) => {
    setSelectedItem(item);
    setEditTitle(item.metadata.title);
    setEditDesc(item.metadata.description);
    setEditSummary(item.metadata.summary);
    setEditTags(item.metadata.tags.join(", "));
    setEditActive(item.is_active);
    setEditNotice(null);
  };

  const uploadMutation = useMutation({
    mutationFn: async () => {
      if (!file) throw new Error("Vui lòng chọn file video.");
      return api.uploadFootage(file, {
        schema_version: "0.1",
        title: upTitle.trim(),
        description: upDesc.trim(),
        summary: upSummary.trim(),
        tags: parseTagsInput(upTags).slice(0, 30),
        ext: {},
      });
    },
    onSuccess: (created) => {
      queryClient.invalidateQueries({ queryKey: ["footage-library"] });
      setFile(null);
      setUpTitle("");
      setUpDesc("");
      setUpSummary("");
      setUpTags("");
      setUploadError(null);
      setUploadSuccess(
        `Đã nhận clip "${created.metadata.title}" (status: ${created.status}). Hệ thống đang auto-poll tiến trình FFmpeg...`,
      );
      openInspector(created);
    },
  });

  const patchMutation = useMutation({
    mutationFn: () => {
      if (!selectedItem) throw new Error("Chưa chọn footage");
      return api.patchFootageMetadata(selectedItem.id, {
        title: editTitle.trim(),
        description: editDesc.trim(),
        summary: editSummary.trim(),
        tags: parseTagsInput(editTags).slice(0, 30),
        is_active: editActive,
      });
    },
    onSuccess: (updated) => {
      queryClient.invalidateQueries({ queryKey: ["footage-library"] });
      setSelectedItem(updated);
      setEditNotice("Đã cập nhật metadata & đánh lại search index.");
    },
  });

  const testSearchMutation = useMutation({
    mutationFn: () =>
      api.searchLibraryFootage({
        query: {
          schema_version: "0.1",
          visual: searchVisual.trim(),
          keywords: parseTagsInput(searchKeywords).slice(0, 10),
          min_duration_s: null,
          orientation: searchOrientation || null,
          ext: {},
        },
        top_k: 6,
      }),
    onSuccess: (res) => {
      setSearchResult(res);
      setSearchValidationError(null);
    },
  });

  const handleUpload = (e: React.FormEvent) => {
    e.preventDefault();
    setUploadSuccess(null);
    if (!file) {
      setUploadError("Vui lòng chọn file video (.mp4, .mov...).");
      return;
    }
    if (upTitle.trim().length < 2) {
      setUploadError("Tiêu đề (title) phải có ít nhất 2 ký tự.");
      return;
    }
    if (upDesc.trim().length < 5) {
      setUploadError("Mô tả (description) phải có ít nhất 5 ký tự.");
      return;
    }
    setUploadError(null);
    uploadMutation.mutate();
  };

  const handleTestSearch = (e: React.FormEvent) => {
    e.preventDefault();
    if (searchVisual.trim().length < 5) {
      setSearchValidationError("Mô tả visual phải có ít nhất 5 ký tự.");
      return;
    }
    setSearchValidationError(null);
    testSearchMutation.mutate();
  };

  const items = footageQuery.data?.items ?? [];
  const hasProcessing = items.some((i) => i.status === "processing");

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Footage Library (C4 &amp; Search v0)</h1>
          <p className="text-xs text-slate-500">
            Upload video gốc (RabbitMQ → FFmpeg worker tạo proxy &amp; thumbnail), quản lý metadata và test Search v0.
          </p>
        </div>
        <div className="flex items-center gap-2">
          {hasProcessing ? (
            <Badge tone="amber">Đang auto-poll clip processing...</Badge>
          ) : null}
          <Button
            variant="outline"
            size="sm"
            onClick={() => footageQuery.refetch()}
            disabled={footageQuery.isFetching}
          >
            <RefreshCw className={`h-3.5 w-3.5 ${footageQuery.isFetching ? "animate-spin" : ""}`} />
            Làm mới
          </Button>
        </div>
      </div>

      {/* Top row: Upload + Test Search */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        {/* Upload Card */}
        <Card className="lg:col-span-6">
          <CardHeader className="py-3">
            <CardTitle className="text-sm flex items-center gap-2">
              <Upload className="h-4 w-4 text-indigo-600" />
              <span>Upload Footage Clip (POST /api/footage)</span>
            </CardTitle>
            <CardDescription>
              Gửi multipart file + JSON FootageMetadataV0; worker xử lý bất đồng bộ.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleUpload} className="space-y-3">
              {uploadError ? (
                <Alert
                  variant="error"
                  message={uploadError}
                  onDismiss={() => setUploadError(null)}
                />
              ) : null}
              {uploadMutation.error ? <Alert error={uploadMutation.error} /> : null}
              {uploadSuccess ? (
                <Alert
                  variant="success"
                  message={uploadSuccess}
                  onDismiss={() => setUploadSuccess(null)}
                />
              ) : null}

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <Label htmlFor="up-file" required>
                    Video file
                  </Label>
                  <Input
                    id="up-file"
                    type="file"
                    accept="video/*"
                    onChange={(e) => {
                      const picked = e.target.files?.[0] ?? null;
                      setFile(picked);
                      if (picked && !upTitle) {
                        setUpTitle(picked.name.replace(/\.[^.]+$/, ""));
                      }
                    }}
                  />
                </div>
                <div>
                  <Label htmlFor="up-title" required>
                    Tiêu đề (Title)
                  </Label>
                  <Input
                    id="up-title"
                    value={upTitle}
                    onChange={(e) => setUpTitle(e.target.value)}
                    placeholder="VD: Người dùng mở hộp tai nghe trên bàn làm việc"
                  />
                </div>
              </div>

              <div>
                <Label htmlFor="up-desc" required>
                  Mô tả chi tiết (Description, &ge; 5 ký tự)
                </Label>
                <Textarea
                  id="up-desc"
                  rows={2}
                  value={upDesc}
                  onChange={(e) => setUpDesc(e.target.value)}
                  placeholder="Mô tả bối cảnh, hành động, ánh sáng để phục vụ full-text search..."
                />
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <Label htmlFor="up-summary">Tóm tắt ngắn (Summary)</Label>
                  <Input
                    id="up-summary"
                    value={upSummary}
                    onChange={(e) => setUpSummary(e.target.value)}
                    placeholder="Cảnh cận bàn làm việc sáng"
                  />
                </div>
                <div>
                  <Label htmlFor="up-tags">Tags (phân tách dấu phẩy)</Label>
                  <Input
                    id="up-tags"
                    value={upTags}
                    onChange={(e) => setUpTags(e.target.value)}
                    placeholder="unboxing, tech, desk, vietnam"
                  />
                </div>
              </div>

              <div className="flex justify-end">
                <Button type="submit" disabled={uploadMutation.isPending}>
                  <Upload className="h-3.5 w-3.5" />
                  {uploadMutation.isPending ? "Đang tải lên..." : "Upload Clip"}
                </Button>
              </div>
            </form>
          </CardContent>
        </Card>

        {/* Test Search v0 Card */}
        <Card className="lg:col-span-6">
          <CardHeader className="py-3">
            <CardTitle className="text-sm flex items-center gap-2">
              <Search className="h-4 w-4 text-indigo-600" />
              <span>Test Search v0 (POST /api/footage/search)</span>
            </CardTitle>
            <CardDescription>
              Kiểm tra độ khớp giữa FootageQueryV0 và tsvector/metadata trong thư viện.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <form onSubmit={handleTestSearch} className="space-y-3">
              {searchValidationError ? (
                <Alert
                  variant="error"
                  message={searchValidationError}
                  onDismiss={() => setSearchValidationError(null)}
                />
              ) : null}
              {testSearchMutation.error ? <Alert error={testSearchMutation.error} /> : null}

              <div>
                <Label htmlFor="s-visual" required>
                  Mô tả hình ảnh (visual)
                </Label>
                <Input
                  id="s-visual"
                  value={searchVisual}
                  onChange={(e) => setSearchVisual(e.target.value)}
                  placeholder="VD: Cận cảnh bàn làm việc hiện đại với laptop"
                />
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <div className="sm:col-span-2">
                  <Label htmlFor="s-keywords">Keywords</Label>
                  <Input
                    id="s-keywords"
                    value={searchKeywords}
                    onChange={(e) => setSearchKeywords(e.target.value)}
                    placeholder="desk, laptop, tech"
                  />
                </div>
                <div>
                  <Label htmlFor="s-orient">Orientation</Label>
                  <Select
                    id="s-orient"
                    value={searchOrientation}
                    onChange={(e) => setSearchOrientation(e.target.value as Orientation | "")}
                  >
                    <option value="">Bất kỳ</option>
                    <option value="vertical">vertical</option>
                    <option value="horizontal">horizontal</option>
                    <option value="square">square</option>
                  </Select>
                </div>
              </div>

              <div className="flex justify-end">
                <Button type="submit" variant="outline" disabled={testSearchMutation.isPending}>
                  <Search className="h-3.5 w-3.5" />
                  {testSearchMutation.isPending ? "Đang tìm..." : "Chạy Test Search"}
                </Button>
              </div>
            </form>

            {searchResult ? (
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 space-y-2 max-h-48 overflow-y-auto">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-semibold text-slate-700">
                    Tìm thấy {searchResult.candidates.length} kết quả
                  </span>
                  <CoverageBadge coverage={searchResult.coverage} />
                </div>
                {searchResult.candidates.map((c) => (
                  <button
                    key={c.footage.id}
                    type="button"
                    onClick={() => openInspector(c.footage)}
                    className="w-full rounded-md border border-slate-200 bg-white px-2.5 py-2 text-left text-xs hover:border-indigo-300 cursor-pointer flex items-center justify-between gap-2"
                  >
                    <div className="min-w-0">
                      <div className="font-medium text-slate-900 truncate">
                        {c.footage.metadata.title}
                      </div>
                      <div className="text-[10px] text-slate-500 truncate">
                        {c.match_reasons.join(" • ") || c.footage.metadata.description}
                      </div>
                    </div>
                    <Badge tone="indigo">Score {c.score.toFixed(2)}</Badge>
                  </button>
                ))}
              </div>
            ) : null}
          </CardContent>
        </Card>
      </div>

      {/* Bottom row: Library Grid + Inspector */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12 items-start">
        {/* Library Grid */}
        <div className="lg:col-span-7 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-slate-800">
              Danh sách Clips ({footageQuery.data?.total ?? items.length})
            </h2>
            <div className="flex items-center gap-2">
              <Select
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value as FootageStatus | "")}
                className="h-8 w-36 text-xs"
              >
                <option value="">Tất cả status</option>
                <option value="processing">processing</option>
                <option value="ready">ready</option>
                <option value="failed">failed</option>
              </Select>
              <Select
                value={orientationFilter}
                onChange={(e) => setOrientationFilter(e.target.value as Orientation | "")}
                className="h-8 w-36 text-xs"
              >
                <option value="">Tất cả hướng</option>
                <option value="vertical">vertical</option>
                <option value="horizontal">horizontal</option>
                <option value="square">square</option>
              </Select>
            </div>
          </div>

          {footageQuery.isLoading ? (
            <div className="py-12 flex justify-center">
              <Spinner label="Đang tải thư viện footage..." />
            </div>
          ) : footageQuery.error ? (
            <Alert error={footageQuery.error} />
          ) : items.length === 0 ? (
            <EmptyState
              icon={<Film className="h-10 w-10" />}
              title="Thư viện chưa có clip nào"
              description="Upload một vài video MP4 ở khung phía trên để Media Worker xử lý proxy và sẵn sàng ghép kịch bản."
            />
          ) : (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {items.map((item) => {
                const isSelected = selectedItem?.id === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => openInspector(item)}
                    className={`rounded-xl border bg-white text-left overflow-hidden transition-colors cursor-pointer ${
                      isSelected
                        ? "border-indigo-500 ring-2 ring-indigo-500/20"
                        : "border-slate-200 hover:border-indigo-300"
                    }`}
                  >
                    <div className="relative aspect-video bg-slate-900 flex items-center justify-center overflow-hidden">
                      {item.thumbnail_url ? (
                        <img
                          src={item.thumbnail_url}
                          alt={item.metadata.title}
                          className="h-full w-full object-cover"
                        />
                      ) : (
                        <Video className="h-8 w-8 text-slate-600" />
                      )}
                      <div className="absolute top-2 right-2">
                        <FootageStatusBadge status={item.status} />
                      </div>
                      {item.duration_s ? (
                        <span className="absolute bottom-2 right-2 rounded bg-black/75 px-1.5 py-0.5 text-[10px] font-medium text-white">
                          {formatDuration(item.duration_s)}
                        </span>
                      ) : null}
                    </div>

                    <div className="p-3 space-y-1.5">
                      <div className="flex items-start justify-between gap-2">
                        <h3 className="text-xs font-semibold text-slate-900 line-clamp-1">
                          {item.metadata.title}
                        </h3>
                        {!item.is_active ? <Badge tone="neutral">Ẩn</Badge> : null}
                      </div>
                      <p className="text-[11px] text-slate-500 line-clamp-2">
                        {item.metadata.description}
                      </p>
                      <div className="flex flex-wrap items-center gap-1 pt-0.5 text-[10px] text-slate-400">
                        {item.orientation ? <span>{item.orientation}</span> : null}
                        {item.width && item.height ? (
                          <span>
                            • {item.width}x{item.height}
                          </span>
                        ) : null}
                        <span>• {formatDateTime(item.created_at)}</span>
                      </div>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        {/* Inspector: Proxy Player + Patch Metadata */}
        <Card className="lg:col-span-5 sticky top-20">
          <CardHeader className="py-3">
            <CardTitle className="text-sm">Chi tiết Clip &amp; Sửa Metadata</CardTitle>
            <CardDescription>
              {selectedItem ? `ID: ${selectedItem.id}` : "Chọn một clip bên trái để xem proxy và chỉnh sửa"}
            </CardDescription>
          </CardHeader>

          <CardContent className="space-y-4">
            {!selectedItem ? (
              <p className="py-8 text-center text-xs text-slate-400">
                Chưa chọn clip nào.
              </p>
            ) : (
              <>
                <div className="overflow-hidden rounded-lg bg-slate-950 aspect-video flex items-center justify-center">
                  {selectedItem.proxy_url ? (
                    <video
                      key={selectedItem.proxy_url}
                      controls
                      preload="metadata"
                      poster={selectedItem.thumbnail_url ?? undefined}
                      src={selectedItem.proxy_url}
                      className="h-full w-full object-contain"
                    />
                  ) : (
                    <div className="text-center px-4 text-xs text-slate-400">
                      {selectedItem.status === "processing"
                        ? "Clip đang được Media Worker xử lý proxy..."
                        : "Không có proxy video."}
                    </div>
                  )}
                </div>

                {patchMutation.error ? <Alert error={patchMutation.error} /> : null}
                {editNotice ? (
                  <Alert
                    variant="success"
                    message={editNotice}
                    onDismiss={() => setEditNotice(null)}
                  />
                ) : null}

                <div className="space-y-3">
                  <div>
                    <Label>Title</Label>
                    <Input value={editTitle} onChange={(e) => setEditTitle(e.target.value)} />
                  </div>
                  <div>
                    <Label>Description</Label>
                    <Textarea
                      rows={3}
                      value={editDesc}
                      onChange={(e) => setEditDesc(e.target.value)}
                    />
                  </div>
                  <div>
                    <Label>Summary</Label>
                    <Input value={editSummary} onChange={(e) => setEditSummary(e.target.value)} />
                  </div>
                  <div>
                    <Label>Tags (dấu phẩy)</Label>
                    <Input value={editTags} onChange={(e) => setEditTags(e.target.value)} />
                  </div>
                  <label className="inline-flex items-center gap-2 text-xs text-slate-700 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={editActive}
                      onChange={(e) => setEditActive(e.target.checked)}
                      className="h-4 w-4 rounded border-slate-300 text-indigo-600"
                    />
                    <span>Hiển thị trong tìm kiếm (is_active)</span>
                  </label>
                </div>

                <Button
                  className="w-full"
                  disabled={patchMutation.isPending}
                  onClick={() => patchMutation.mutate()}
                >
                  <Save className="h-3.5 w-3.5" />
                  {patchMutation.isPending ? "Đang lưu..." : "Lưu Metadata (PATCH)"}
                </Button>
              </>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
