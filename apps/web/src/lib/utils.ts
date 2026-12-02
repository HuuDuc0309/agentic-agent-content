import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";
import type { ProjectStatus } from "@/api/types";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export const EXTRA_FIELD_KEY_REGEX = /^[a-z][a-z0-9_]*$/;

export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || Number.isNaN(seconds)) {
    return "—";
  }
  if (seconds < 60) {
    return `${seconds.toFixed(1).replace(/\.0$/, "")}s`;
  }
  const mins = Math.floor(seconds / 60);
  const secs = Math.round(seconds % 60);
  return `${mins}m ${secs}s`;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("vi-VN", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function slugifyKey(input: string): string {
  return input
    .toLowerCase()
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^[^a-z]+/, "")
    .replace(/_+$/, "")
    .slice(0, 64);
}

export function getProjectStatusLabel(status: ProjectStatus): string {
  switch (status) {
    case "draft":
      return "Nháp";
    case "scripting":
      return "Đang viết kịch bản";
    case "script_approved":
      return "Đã duyệt kịch bản";
    case "footage_review":
      return "Đang chọn footage";
    case "footage_approved":
      return "Đã duyệt footage";
    case "done":
      return "Hoàn thành";
  }
}

export function getProjectNextRoute(projectId: string, status: ProjectStatus): string {
  switch (status) {
    case "draft":
    case "scripting":
      return `/projects/${projectId}/script`;
    case "script_approved":
    case "footage_review":
      return `/projects/${projectId}/footage`;
    case "footage_approved":
    case "done":
      return `/projects/${projectId}/output`;
  }
}

export function parseTagsInput(raw: string): string[] {
  return raw
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
}
