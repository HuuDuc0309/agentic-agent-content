import { useQuery } from "@tanstack/react-query";
import { Clapperboard, Film, FolderKanban, Layers, Plus } from "lucide-react";
import { Link, NavLink, Outlet } from "react-router-dom";
import { api } from "@/api/client";
import { Button } from "@/components/ui/Button";
import { cn } from "@/lib/utils";

const navItems = [
  { to: "/projects", label: "Projects", icon: FolderKanban },
  { to: "/topics", label: "Topics", icon: Layers },
  { to: "/footage", label: "Footage Library", icon: Film },
];

export function Layout() {
  const healthQuery = useQuery({
    queryKey: ["health"],
    queryFn: api.getHealth,
    retry: false,
    refetchInterval: 30_000,
  });

  const isHealthy = healthQuery.data?.status === "ok";

  return (
    <div className="min-h-screen flex flex-col bg-slate-50 text-slate-900">
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur-sm">
        <div className="mx-auto flex h-14 max-w-7xl items-center justify-between gap-4 px-4 sm:px-6">
          <div className="flex items-center gap-6">
            <Link to="/projects" className="flex items-center gap-2 font-semibold text-slate-900">
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-600 text-white">
                <Clapperboard className="h-4 w-4" />
              </span>
              <span className="hidden sm:inline text-sm tracking-tight">
                AI Content Studio
                <span className="ml-1.5 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-600">
                  MVP 1
                </span>
              </span>
            </Link>

            <nav className="flex items-center gap-1">
              {navItems.map((item) => {
                const Icon = item.icon;
                return (
                  <NavLink
                    key={item.to}
                    to={item.to}
                    className={({ isActive }) =>
                      cn(
                        "inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors",
                        isActive
                          ? "bg-indigo-50 text-indigo-700"
                          : "text-slate-600 hover:bg-slate-100 hover:text-slate-900",
                      )
                    }
                  >
                    <Icon className="h-3.5 w-3.5" />
                    <span>{item.label}</span>
                  </NavLink>
                );
              })}
            </nav>
          </div>

          <div className="flex items-center gap-3">
            <div
              className="hidden md:flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] text-slate-600"
              title={
                isHealthy
                  ? "core-api đang hoạt động"
                  : "Chưa kết nối được core-api (http://localhost:8000)"
              }
            >
              <span
                className={cn(
                  "h-2 w-2 rounded-full",
                  healthQuery.isLoading
                    ? "bg-amber-400"
                    : isHealthy
                      ? "bg-emerald-500"
                      : "bg-rose-500",
                )}
              />
              <span>{healthQuery.isLoading ? "API..." : isHealthy ? "API Online" : "API Offline"}</span>
            </div>

            <Link to="/projects/new">
              <Button size="sm">
                <Plus className="h-3.5 w-3.5" />
                <span>Tạo Project</span>
              </Button>
            </Link>
          </div>
        </div>
      </header>

      <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-5 sm:px-6">
        <Outlet />
      </main>
    </div>
  );
}
