import { X } from "lucide-react";
import { useId, useState } from "react";
import { Input } from "@/components/ui/Input";
import { cn } from "@/lib/utils";

export interface TagInputProps {
  value: string[];
  onChange: (next: string[]) => void;
  placeholder?: string;
  max?: number;
  disabled?: boolean;
  id?: string;
  className?: string;
  "aria-label"?: string;
}

/**
 * Comma/Enter driven tag editor used for keywords, subjects, actions, topic_tags
 * and facet values. Duplicates are ignored (case-insensitive); `max` mirrors the
 * contract list limits so the operator sees the limit before the backend 422s.
 */
export function TagInput({
  value,
  onChange,
  placeholder,
  max,
  disabled,
  id,
  className,
  "aria-label": ariaLabel,
}: TagInputProps) {
  const [draft, setDraft] = useState("");
  const generatedId = useId();
  const inputId = id ?? generatedId;
  const limitReached = max !== undefined && value.length >= max;

  const commit = (raw: string) => {
    const tokens = raw
      .split(",")
      .map((token) => token.trim())
      .filter(Boolean);
    if (tokens.length === 0) {
      setDraft("");
      return;
    }
    const next = [...value];
    const seen = new Set(next.map((item) => item.toLocaleLowerCase()));
    for (const token of tokens) {
      if (max !== undefined && next.length >= max) break;
      const key = token.toLocaleLowerCase();
      if (seen.has(key)) continue;
      seen.add(key);
      next.push(token);
    }
    setDraft("");
    if (next.length !== value.length) onChange(next);
  };

  return (
    <div
      className={cn(
        "rounded-lg border border-slate-300 bg-white px-2 py-1.5 focus-within:border-indigo-500 focus-within:ring-2 focus-within:ring-indigo-500/20",
        disabled && "bg-slate-50",
        className,
      )}
    >
      {value.length > 0 ? (
        <ul className="mb-1 flex flex-wrap gap-1" aria-label={ariaLabel ? `${ariaLabel} đã chọn` : undefined}>
          {value.map((tag) => (
            <li key={tag}>
              <span className="inline-flex items-center gap-1 rounded-full border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-xs text-indigo-700">
                {tag}
                <button
                  type="button"
                  disabled={disabled}
                  onClick={() => onChange(value.filter((item) => item !== tag))}
                  aria-label={`Xóa ${tag}`}
                  className="cursor-pointer rounded-full p-0.5 hover:bg-indigo-100 disabled:cursor-not-allowed"
                >
                  <X className="h-3 w-3" />
                </button>
              </span>
            </li>
          ))}
        </ul>
      ) : null}
      <Input
        id={inputId}
        aria-label={ariaLabel}
        value={draft}
        disabled={disabled || limitReached}
        placeholder={limitReached ? `Đã đạt tối đa ${max} mục` : placeholder}
        onChange={(event) => setDraft(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" || event.key === ",") {
            event.preventDefault();
            commit(draft);
          } else if (event.key === "Backspace" && draft === "" && value.length > 0) {
            onChange(value.slice(0, -1));
          }
        }}
        onBlur={() => commit(draft)}
        className="h-7 border-0 px-1 py-0 text-xs shadow-none focus:ring-0"
      />
    </div>
  );
}