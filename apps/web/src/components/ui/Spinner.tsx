import { Loader2 } from "lucide-react";
import { cn } from "@/lib/utils";

export function Spinner({ className, label }: { className?: string; label?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-2 text-xs text-slate-500", className)}>
      <Loader2 className="h-4 w-4 animate-spin text-indigo-600" />
      {label ? <span>{label}</span> : null}
    </span>
  );
}
