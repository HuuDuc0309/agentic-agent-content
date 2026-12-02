import { useQuery } from "@tanstack/react-query";
import { ArrowRight, FolderKanban, Plus, Search } from "lucide-react";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "@/api/client";
import type { ProjectStatus } from "@/api/types";
import { ProjectStatusBadge } from "@/components/StatusBadge";
import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { Card, CardContent } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { Input } from "@/components/ui/Input";
import { Select } from "@/components/ui/Select";
import { Spinner } from "@/components/ui/Spinner";
import { formatDateTime, formatDuration, getProjectNextRoute } from "@/lib/utils";

function getActionLabel(status: ProjectStatus): string {
  switch (status) {
    case "draft":
    case "scripting":
      return "Viết kịch bản";
    case "script_approved":
    case "footage_review":
      return "Verify Footage";
    case "footage_approved":
    case "done":
      return "Xem Manifest";
  }
}

export function ProjectsPage() {
  const [searchTerm, setSearchTerm] = useState("");
  const [statusFilter, setStatusFilter] = useState<ProjectStatus | "">("");

  const projectsQuery = useQuery({
    queryKey: ["projects"],
    queryFn: api.listProjects,
  });

  const topicsQuery = useQuery({
    queryKey: ["topics"],
    queryFn: api.listTopics,
  });

  const topicMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const t of topicsQuery.data ?? []) {
      map.set(t.id, t.name);
    }
    return map;
  }, [topicsQuery.data]);

  const filteredProjects = useMemo(() => {
    const list = projectsQuery.data ?? [];
    return list.filter((p) => {
      if (statusFilter && p.status !== statusFilter) return false;
      if (searchTerm.trim()) {
        const q = searchTerm.trim().toLowerCase();
        const topicName = (topicMap.get(p.topic_id) ?? "").toLowerCase();
        if (!p.name.toLowerCase().includes(q) && !topicName.includes(q)) {
          return false;
        }
      }
      return true;
    });
  }, [projectsQuery.data, searchTerm, statusFilter, topicMap]);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Danh sách Projects</h1>
          <p className="text-xs text-slate-500">
            Quản lý toàn bộ luồng sản xuất nội dung: Scripting → Verify Footage → Output Manifest.
          </p>
        </div>
        <Link to="/projects/new">
          <Button>
            <Plus className="h-4 w-4" />
            Tạo Project mới
          </Button>
        </Link>
      </div>

      {/* Filters */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
        <div className="relative flex-1 max-w-sm">
          <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
          <Input
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            placeholder="Tìm theo tên project hoặc topic..."
            className="pl-9"
          />
        </div>
        <div className="w-full sm:w-52">
          <Select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value as ProjectStatus | "")}
          >
            <option value="">Tất cả trạng thái</option>
            <option value="scripting">Đang viết kịch bản</option>
            <option value="script_approved">Đã duyệt kịch bản</option>
            <option value="footage_review">Đang chọn footage</option>
            <option value="footage_approved">Đã duyệt footage</option>
            <option value="done">Hoàn thành</option>
          </Select>
        </div>
      </div>

      {projectsQuery.isLoading ? (
        <div className="py-12 flex justify-center">
          <Spinner label="Đang tải danh sách projects..." />
        </div>
      ) : projectsQuery.error ? (
        <Alert error={projectsQuery.error} />
      ) : filteredProjects.length === 0 ? (
        <EmptyState
          icon={<FolderKanban className="h-10 w-10" />}
          title="Chưa có project phù hợp"
          description="Hãy tạo Topic và khởi tạo Project đầu tiên để bắt đầu brainstorm kịch bản với AI Agent."
          action={
            <div className="flex gap-2">
              <Link to="/topics">
                <Button variant="outline">Quản lý Topics</Button>
              </Link>
              <Link to="/projects/new">
                <Button>
                  <Plus className="h-4 w-4" />
                  Tạo Project mới
                </Button>
              </Link>
            </div>
          }
        />
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
          {filteredProjects.map((project) => {
            const topicName = topicMap.get(project.topic_id) ?? project.topic_id;
            const nextRoute = getProjectNextRoute(project.id, project.status);

            return (
              <Card key={project.id} className="flex flex-col justify-between hover:border-indigo-300 transition-colors">
                <CardContent className="space-y-3">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <h3 className="font-semibold text-sm text-slate-900 truncate">
                        {project.name}
                      </h3>
                      <p className="text-xs text-slate-500 truncate mt-0.5">
                        Topic: {topicName} (v{project.topic_version})
                      </p>
                    </div>
                    <ProjectStatusBadge status={project.status} />
                  </div>

                  <div className="grid grid-cols-3 gap-2 rounded-lg bg-slate-50 p-2.5 text-[11px] text-slate-600">
                    <div>
                      <div className="text-slate-400">Thời lượng</div>
                      <div className="font-medium text-slate-800">
                        {formatDuration(project.params.target_duration_s)}
                      </div>
                    </div>
                    <div>
                      <div className="text-slate-400">Tỷ lệ</div>
                      <div className="font-medium text-slate-800">{project.params.aspect_ratio}</div>
                    </div>
                    <div>
                      <div className="text-slate-400">Script</div>
                      <div className="font-medium text-slate-800">v{project.current_script_version}</div>
                    </div>
                  </div>

                  <div className="flex items-center justify-between text-[11px] text-slate-400">
                    <span>
                      Ngôn ngữ: <strong className="text-slate-600">{project.params.output_language.toUpperCase()}</strong>
                    </span>
                    <span>Cập nhật: {formatDateTime(project.updated_at)}</span>
                  </div>
                </CardContent>

                <div className="flex items-center justify-between border-t border-slate-100 px-5 py-3 bg-slate-50/50 rounded-b-xl">
                  <div className="flex items-center gap-2 text-xs">
                    <Link
                      to={`/projects/${project.id}/script`}
                      className="text-slate-500 hover:text-indigo-600"
                    >
                      Script
                    </Link>
                    <span className="text-slate-300">·</span>
                    <Link
                      to={`/projects/${project.id}/footage`}
                      className="text-slate-500 hover:text-indigo-600"
                    >
                      Footage
                    </Link>
                  </div>
                  <Link to={nextRoute}>
                    <Button size="sm" variant="outline">
                      <span>{getActionLabel(project.status)}</span>
                      <ArrowRight className="h-3.5 w-3.5" />
                    </Button>
                  </Link>
                </div>
              </Card>
            );
          })}
        </div>
      )}
    </div>
  );
}
