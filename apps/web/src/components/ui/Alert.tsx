import { AlertCircle, CheckCircle2, Info, X } from "lucide-react";
import { ApiError } from "@/api/client";
import { cn } from "@/lib/utils";

export interface AlertProps {
  variant?: "error" | "success" | "info" | "warning";
  title?: string;
  error?: unknown;
  message?: string;
  onDismiss?: () => void;
  className?: string;
}

const variantStyles = {
  error: "border-rose-200 bg-rose-50 text-rose-900",
  success: "border-emerald-200 bg-emerald-50 text-emerald-900",
  info: "border-sky-200 bg-sky-50 text-sky-900",
  warning: "border-amber-200 bg-amber-50 text-amber-900",
};

export function Alert({
  variant = "error",
  title,
  error,
  message,
  onDismiss,
  className,
}: AlertProps) {
  let displayTitle = title;
  let displayMessage = message;
  let details: Array<{ field?: string | null; reason: string }> = [];
  let requestId = "";

  if (error instanceof ApiError) {
    displayTitle = displayTitle ?? `[${error.code}]`;
    displayMessage = displayMessage ?? error.message;
    details = error.details;
    requestId = error.requestId;
  } else if (error instanceof Error) {
    displayMessage = displayMessage ?? error.message;
  } else if (typeof error === "string") {
    displayMessage = displayMessage ?? error;
  }

  if (!displayMessage && !displayTitle) return null;

  const Icon = variant === "success" ? CheckCircle2 : variant === "info" ? Info : AlertCircle;

  return (
    <div
      role="alert"
      className={cn(
        "flex items-start gap-2.5 rounded-lg border px-3.5 py-2.5 text-xs",
        variantStyles[variant],
        className,
      )}
    >
      <Icon className="mt-0.5 h-4 w-4 shrink-0" />
      <div className="min-w-0 flex-1 space-y-1">
        {displayTitle ? <p className="font-semibold">{displayTitle}</p> : null}
        {displayMessage ? <p className="break-words leading-relaxed">{displayMessage}</p> : null}
        {details.length > 0 ? (
          <ul className="list-disc pl-4 space-y-0.5 opacity-90">
            {details.map((d, idx) => (
              <li key={idx}>
                {d.field ? <code className="font-mono">{d.field}: </code> : null}
                {d.reason}
              </li>
            ))}
          </ul>
        ) : null}
        {requestId ? (
          <p className="font-mono text-[10px] opacity-70">request_id: {requestId}</p>
        ) : null}
      </div>
      {onDismiss ? (
        <button
          type="button"
          onClick={onDismiss}
          className="rounded p-0.5 opacity-60 hover:opacity-100 cursor-pointer"
          aria-label="Đóng thông báo"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      ) : null}
    </div>
  );
}
