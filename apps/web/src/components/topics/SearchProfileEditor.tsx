import { ScrollText, Sparkles } from "lucide-react";
import { useId } from "react";
import type { SearchProfileV1, ShotType } from "@/api/types";
import { Badge } from "@/components/ui/Badge";
import { Label } from "@/components/ui/Label";
import { Select } from "@/components/ui/Select";
import { TagInput } from "@/components/footage/TagInput";
import { SHOT_TYPES } from "@/lib/footageLint";
import {
  AVOID_DEFAULT_MAX,
  BOOST_TOPIC_TAGS_MAX,
  FACET_KEYS_MAX,
  PREFERRED_TERMS_MAX,
  hasProfileContent,
  renderFootageQueryGuideMd,
  type OrientationMode,
} from "@/lib/searchProfile";

const SHOT_TYPE_LABEL: Record<ShotType, string> = {
  extreme_close_up: "Extreme close-up",
  close_up: "Close-up",
  medium: "Medium",
  wide: "Wide",
  aerial: "Aerial",
  pov: "POV",
  screen_capture: "Screen capture",
  unknown: "Không xác định",
};

export interface SearchProfileEditorProps {
  profile: SearchProfileV1;
  onChange: (next: SearchProfileV1) => void;
  legacyHints: Record<string, unknown>;
  topicName: string;
  topicVersion: number | null;
}

/**
 * Tab *Tìm footage* of the Topic form: edits every `SearchProfileV1` field
 * (TDD §4.6) and renders a live preview of the `footage-query-guide/SKILL.md`
 * that `agent-service` will generate for this topic (TDD §10.3, §11.4).
 */
export function SearchProfileEditor({
  profile,
  onChange,
  legacyHints,
  topicName,
  topicVersion,
}: SearchProfileEditorProps) {
  const shotGroupId = useId();
  const previewId = useId();
  const legacyKeys = Object.keys(legacyHints);

  const patch = (fields: Partial<SearchProfileV1>) => {
    onChange({ ...profile, ...fields });
  };

  const toggleShotType = (shot: ShotType) => {
    const next = profile.default_shot_types.includes(shot)
      ? profile.default_shot_types.filter((item) => item !== shot)
      : [...profile.default_shot_types, shot];
    patch({ default_shot_types: next });
  };

  const preview = renderFootageQueryGuideMd({
    topicName,
    topicVersion,
    profile,
    legacyHints,
  });

  return (
    <div className="space-y-5" data-testid="search-profile-editor">
      <div className="rounded-lg border border-slate-200 bg-slate-50/60 p-4 space-y-4">
        <div>
          <h4 className="text-xs font-semibold text-slate-800">
            Hồ sơ tìm footage (SearchProfileV1)
          </h4>
          <p className="text-[11px] text-slate-500">
            Cấu hình cách Agent ưu tiên từ khóa và boost clip cho Topic này. Giá
            trị được lưu trong{" "}
            <code className="font-mono">TopicConfig.footage_hints</code>.
          </p>
        </div>

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <div>
            <div className="flex items-center justify-between">
              <Label htmlFor={`${shotGroupId}-preferred`}>
                Preferred terms
              </Label>
              <span className="text-[10px] text-slate-500">
                {profile.preferred_terms.length}/{PREFERRED_TERMS_MAX}
              </span>
            </div>
            <TagInput
              id={`${shotGroupId}-preferred`}
              aria-label="Preferred terms"
              value={profile.preferred_terms}
              max={PREFERRED_TERMS_MAX}
              onChange={(preferred_terms) => patch({ preferred_terms })}
              placeholder="VD: close-up, natural light, wooden desk"
            />
            <p className="mt-1 text-[10px] text-slate-500">
              Từ khóa nạp vào skill hướng dẫn query và prompt của Normalizer.
            </p>
          </div>

          <div>
            <div className="flex items-center justify-between">
              <Label htmlFor={`${shotGroupId}-avoid`}>Avoid by default</Label>
              <span className="text-[10px] text-slate-500">
                {profile.avoid_default.length}/{AVOID_DEFAULT_MAX}
              </span>
            </div>
            <TagInput
              id={`${shotGroupId}-avoid`}
              aria-label="Avoid by default"
              value={profile.avoid_default}
              max={AVOID_DEFAULT_MAX}
              onChange={(avoid_default) => patch({ avoid_default })}
              placeholder="VD: competitor logo, blurry footage"
            />
            <p className="mt-1 text-[10px] text-slate-500">
              Gộp vào <code className="font-mono">avoid</code> của mọi query
              thuộc topic.
            </p>
          </div>

          <div>
            <div className="flex items-center justify-between">
              <Label htmlFor={`${shotGroupId}-boost`}>Boost topic tags</Label>
              <span className="text-[10px] text-slate-500">
                {profile.boost_topic_tags.length}/{BOOST_TOPIC_TAGS_MAX}
              </span>
            </div>
            <TagInput
              id={`${shotGroupId}-boost`}
              aria-label="Boost topic tags"
              value={profile.boost_topic_tags}
              max={BOOST_TOPIC_TAGS_MAX}
              onChange={(boost_topic_tags) => patch({ boost_topic_tags })}
              placeholder="VD: tech, review, smartphone"
            />
            <p className="mt-1 text-[10px] text-slate-500">
              Tăng điểm clip có <code className="font-mono">topic_tags</code>{" "}
              trùng.
            </p>
          </div>

          <div>
            <div className="flex items-center justify-between">
              <Label htmlFor={`${shotGroupId}-facets`}>Facet keys</Label>
              <span className="text-[10px] text-slate-500">
                {profile.facet_keys.length}/{FACET_KEYS_MAX}
              </span>
            </div>
            <TagInput
              id={`${shotGroupId}-facets`}
              aria-label="Facet keys"
              value={profile.facet_keys}
              max={FACET_KEYS_MAX}
              onChange={(facet_keys) => patch({ facet_keys })}
              placeholder="VD: product, platform"
            />
            <p className="mt-1 text-[10px] text-slate-500">
              Quyết định form Library hiện thêm trường facet nào cho topic này.
            </p>
          </div>
        </div>

        <fieldset className="space-y-2">
          <legend className="text-xs font-medium text-slate-700 mb-1">
            Default shot types (chỉ điền khi topic cần)
          </legend>
          <div className="flex flex-wrap gap-2">
            {SHOT_TYPES.map((shot) => {
              const checked = profile.default_shot_types.includes(shot);
              return (
                <label
                  key={shot}
                  className={`inline-flex cursor-pointer items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs ${
                    checked
                      ? "border-indigo-300 bg-indigo-50 text-indigo-700"
                      : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                  }`}
                >
                  <input
                    type="checkbox"
                    className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-600"
                    checked={checked}
                    onChange={() => toggleShotType(shot)}
                    aria-label={`Shot type ${SHOT_TYPE_LABEL[shot]}`}
                  />
                  <span>{SHOT_TYPE_LABEL[shot]}</span>
                </label>
              );
            })}
          </div>
          <p className="text-[10px] text-slate-500">
            Đã chọn {profile.default_shot_types.length} shot type.
          </p>
        </fieldset>

        <div className="sm:max-w-xs">
          <Label htmlFor={`${shotGroupId}-orientation`}>Orientation mode</Label>
          <Select
            id={`${shotGroupId}-orientation`}
            aria-label="Orientation mode"
            value={profile.orientation_mode}
            onChange={(event) =>
              patch({ orientation_mode: event.target.value as OrientationMode })
            }
          >
            <option value="prefer">prefer — ưu tiên đúng hướng</option>
            <option value="strict">strict — chỉ nhận đúng hướng</option>
          </Select>
        </div>

        <div className="flex items-center gap-2 text-[11px] text-slate-600">
          <Badge tone={hasProfileContent(profile) ? "indigo" : "neutral"}>
            {hasProfileContent(profile)
              ? "Profile đã cấu hình"
              : "Profile mặc định"}
          </Badge>
          <span>
            {profile.legacy_hints &&
            Object.keys(profile.legacy_hints).length > 0
              ? `${Object.keys(profile.legacy_hints).length} legacy hint được giữ nguyên`
              : "Không có legacy hints"}
          </span>
        </div>

        {legacyKeys.length > 0 ? (
          <div
            className="rounded-lg border border-amber-200 bg-amber-50 p-3"
            data-testid="legacy-hints-panel"
          >
            <p className="text-[11px] font-semibold text-amber-900">
              Legacy footage_hints (v0.1) được giữ nguyên trong{" "}
              <code className="font-mono">legacy_hints</code>
            </p>
            <p className="mt-1 text-[11px] text-amber-800">
              Các khóa tự do: {legacyKeys.map((key) => `“${key}”`).join(", ")}
            </p>
            <pre className="mt-2 max-h-32 overflow-auto rounded bg-white/70 p-2 font-mono text-[10px] text-amber-900">
              {JSON.stringify(legacyHints, null, 2)}
            </pre>
          </div>
        ) : null}
      </div>

      <div className="rounded-lg border border-slate-200">
        <div className="flex items-center gap-2 border-b border-slate-100 px-4 py-3">
          <ScrollText className="h-4 w-4 text-indigo-600" />
          <div>
            <h4 className="text-xs font-semibold text-slate-800">
              Xem trước Skill hướng dẫn Agent
            </h4>
            <p className="text-[11px] text-slate-500">
              Mô phỏng{" "}
              <code className="font-mono">footage-query-guide/SKILL.md</code> —
              cập nhật trực tiếp theo form.
            </p>
          </div>
          <Badge tone="sky" className="ml-auto">
            <Sparkles className="h-3 w-3" />
            live
          </Badge>
        </div>
        <pre
          id={previewId}
          aria-label="Xem trước SKILL.md"
          className="max-h-96 overflow-auto whitespace-pre-wrap px-4 py-3 font-mono text-[11px] leading-relaxed text-slate-800"
        >
          {preview}
        </pre>
      </div>
    </div>
  );
}
