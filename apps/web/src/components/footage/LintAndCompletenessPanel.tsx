import { AlertTriangle, CheckCircle2, ChevronDown, Info, XCircle } from "lucide-react";
import { useId, useMemo, useState } from "react";
import type { FootageDescriptorV2 } from "@/api/types";
import { Badge } from "@/components/ui/Badge";
import {
  COMPLETENESS_FIELD_LABELS,
  computeCompleteness,
  lintDescriptor,
} from "@/lib/footageLint";
import { cn } from "@/lib/utils";

export function completenessTone(score: number): "emerald" | "amber" | "rose" {
  if (score >= 85) return "emerald";
  if (score >= 70) return "amber";
  return "rose";
}

const barToneClasses = {
  emerald: "bg-emerald-500",
  amber: "bg-amber-500",
  rose: "bg-rose-500",
} as const;

export function CompletenessBar({
  score,
  className,
}: {
  score: number;
  className?: string;
}) {
  const clamped = Math.max(0, Math.min(100, Math.round(score)));
  const tone = completenessTone(clamped);
  return (
    <div className={cn("space-y-1", className)}>
      <div
        role="progressbar"
        aria-label="Điểm đầy đủ của descriptor"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={clamped}
        className="h-1.5 w-full overflow-hidden rounded-full bg-slate-200"
      >
        <div
          className={cn("h-full rounded-full transition-all", barToneClasses[tone])}
          style={{ width: `${clamped}%` }}
        />
      </div>
      <p className="text-[10px] text-slate-500">
        Completeness <span className="font-semibold text-slate-700">{clamped}/100</span>
        {clamped < 70 ? " — dưới ngưỡng 70, nên bổ sung" : ""}
      </p>
    </div>
  );
}

const METADATA_GUIDE: Array<{ title: string; body: string }> = [
  {
    title: "Tả cái camera thấy (8–40 từ)",
    body: "Nêu chủ thể, hành động và bối cảnh trong 1–2 câu. Một clip, một ý chính.",
  },
  {
    title: "Cụ thể hơn là nhiều tính từ",
    body: 'Viết "tay đặt cốc cà phê đá lên bàn gỗ cạnh laptop", không viết "cảnh quán cà phê rất đẹp".',
  },
  {
    title: "Không đánh giá, không quảng cáo",
    body: 'Tránh "chuyên nghiệp", "ấn tượng", "đẳng cấp", "beautiful", "modern" — camera không nhìn thấy các từ này.',
  },
  {
    title: "Keywords là từ người khác sẽ gõ",
    body: 'Danh từ vật thể, hành động, thương hiệu, gồm cách gọi khác nhau ("sạc", "cắm sạc", "charger"). 3–10 từ.',
  },
  {
    title: "shot_type và mood chỉ chọn khi chắc",
    body: "Không chắc thì để unknown — đoán sai làm lệch bộ lọc.",
  },
  {
    title: "Chữ hiện trên màn hình",
    body: "Tên app, giá, nhãn hiển thị: ghi nguyên văn vào on_screen_text.",
  },
];

const BAD_GOOD_EXAMPLES: Array<{ bad: string; good: string }> = [
  {
    bad: "Cảnh quán cà phê đẹp, rất chill",
    good: "Cận cảnh cốc cà phê đá trên bàn gỗ cạnh laptop, nắng chiếu qua cửa sổ",
  },
  {
    bad: "Review tai nghe",
    good: "Người đeo tai nghe chụp tai màu đen đi bộ trên vỉa hè đông người",
  },
  {
    bad: "Sạc nhanh siêu đỉnh",
    good: "Cận cảnh tay cắm cáp sạc vào điện thoại, màn hình hiện phần trăm pin",
  },
];

export function MetadataGuide({ defaultOpen = false }: { defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  const bodyId = useId();
  return (
    <div className="rounded-lg border border-slate-200 bg-slate-50/60">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-expanded={open}
        aria-controls={bodyId}
        className="flex w-full cursor-pointer items-center justify-between gap-2 px-3 py-2 text-left"
      >
        <span className="flex items-center gap-1.5 text-xs font-semibold text-slate-700">
          <Info className="h-3.5 w-3.5 text-indigo-600" />
          Hướng dẫn nhập metadata (TDD §5)
        </span>
        <ChevronDown
          className={cn("h-3.5 w-3.5 text-slate-500 transition-transform", open && "rotate-180")}
        />
      </button>
      {open ? (
        <div id={bodyId} className="space-y-3 border-t border-slate-200 px-3 py-3">
          <ol className="list-decimal space-y-1.5 pl-4 text-[11px] leading-relaxed text-slate-600">
            {METADATA_GUIDE.map((item) => (
              <li key={item.title}>
                <span className="font-semibold text-slate-800">{item.title}.</span> {item.body}
              </li>
            ))}
          </ol>
          <div className="overflow-hidden rounded-md border border-slate-200">
            <table className="w-full text-left text-[10px]">
              <thead className="bg-slate-100 text-slate-600">
                <tr>
                  <th className="px-2 py-1 font-semibold">Mô tả tệ</th>
                  <th className="px-2 py-1 font-semibold">Mô tả tốt</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {BAD_GOOD_EXAMPLES.map((row) => (
                  <tr key={row.bad}>
                    <td className="px-2 py-1 text-rose-700">{row.bad}</td>
                    <td className="px-2 py-1 text-emerald-700">{row.good}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div>
            <p className="mb-1 text-[11px] font-semibold text-slate-800">
              Năm câu tự kiểm trước khi lưu
            </p>
            <ul className="list-disc space-y-0.5 pl-4 text-[11px] text-slate-600">
              <li>Người chưa xem clip có hình dung ra khung hình không?</li>
              <li>Có chủ thể và một hành động hoặc trạng thái rõ ràng không?</li>
              <li>Còn từ nào chỉ là cảm nhận không?</li>
              <li>Keywords có chứa từ mình sẽ gõ khi cần đúng clip này không?</li>
              <li>Bản canonical tiếng Anh bên phải có đúng ý không?</li>
            </ul>
          </div>
        </div>
      ) : null}
    </div>
  );
}

export interface LintAndCompletenessPanelProps {
  descriptor: FootageDescriptorV2;
  defaultGuideOpen?: boolean;
}

/**
 * Live client-side lint (TDD §4.10) + Completeness (TDD §4.11). Never blocks
 * saving — it only surfaces the exact codes the backend will also report.
 */
export function LintAndCompletenessPanel({
  descriptor,
  defaultGuideOpen = false,
}: LintAndCompletenessPanelProps) {
  const lint = useMemo(() => lintDescriptor(descriptor), [descriptor]);
  const completeness = useMemo(() => computeCompleteness(descriptor), [descriptor]);
  const tone = completenessTone(completeness.score);

  return (
    <section
      aria-label="Lint và completeness"
      className="space-y-3 rounded-xl border border-slate-200 bg-white p-3"
    >
      <div className="space-y-1">
        <div className="flex items-center justify-between gap-2">
          <h4 className="text-xs font-semibold text-slate-800">Điểm đầy đủ (Completeness)</h4>
          <Badge tone={tone}>
            {completeness.score}/100
          </Badge>
        </div>
        <CompletenessBar score={completeness.score} />
        {completeness.missing.length > 0 ? (
          <div className="text-[10px] text-slate-500">
            <span className="font-semibold text-slate-600">Còn thiếu: </span>
            {completeness.missing
              .map((field) => COMPLETENESS_FIELD_LABELS[field] ?? field)
              .join(" • ")}
          </div>
        ) : (
          <p className="flex items-center gap-1 text-[10px] text-emerald-700">
            <CheckCircle2 className="h-3 w-3" /> Descriptor đầy đủ.
          </p>
        )}
        {completeness.score < 70 ? (
          <p className="flex items-start gap-1 rounded-md border border-amber-200 bg-amber-50 px-2 py-1.5 text-[10px] text-amber-800">
            <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
            Dưới 70 điểm: vẫn lưu được nhưng clip sẽ vào tab <em>Cần rà soát</em>.
          </p>
        ) : null}
      </div>

      <div className="space-y-1.5">
        <div className="flex items-center justify-between">
          <h4 className="text-xs font-semibold text-slate-800">Lint trực tiếp</h4>
          {lint.errors.length === 0 && lint.warnings.length === 0 ? (
            <Badge tone="emerald">
              <CheckCircle2 className="h-3 w-3" /> Không có cảnh báo
            </Badge>
          ) : (
            <Badge tone={lint.errors.length > 0 ? "rose" : "amber"}>
              {lint.errors.length} lỗi • {lint.warnings.length} cảnh báo
            </Badge>
          )}
        </div>
        {lint.errors.length === 0 && lint.warnings.length === 0 ? (
          <p className="text-[11px] text-slate-500">
            Mô tả đạt các quy tắc lint. Kiểm tra lại bằng mắt trước khi lưu.
          </p>
        ) : (
          <ul className="space-y-1" aria-label="Danh sách lỗi lint">
            {lint.errors.map((issue, index) => (
              <li
                key={`error-${issue.path}-${issue.code}-${index}`}
                className="flex items-start gap-1.5 rounded-md border border-rose-200 bg-rose-50 px-2 py-1 text-[10px] text-rose-800"
              >
                <XCircle className="mt-0.5 h-3 w-3 shrink-0" />
                <span>
                  <code className="font-mono font-semibold">{issue.code}</code>{" "}
                  <span className="font-mono text-rose-700">{issue.path}</span> — {issue.message}
                </span>
              </li>
            ))}
            {lint.warnings.map((issue, index) => (
              <li
                key={`warning-${issue.path}-${issue.code}-${index}`}
                className="flex items-start gap-1.5 rounded-md border border-amber-200 bg-amber-50 px-2 py-1 text-[10px] text-amber-800"
              >
                <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
                <span>
                  <code className="font-mono font-semibold">{issue.code}</code>{" "}
                  <span className="font-mono text-amber-700">{issue.path}</span> — {issue.message}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>

      <MetadataGuide defaultOpen={defaultGuideOpen} />
    </section>
  );
}