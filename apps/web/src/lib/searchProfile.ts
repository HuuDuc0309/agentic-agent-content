/**
 * Helpers for `SearchProfileV1` (TDD §4.6, §11.4).
 *
 * The Python contracts module stays the single source of truth: `TopicConfig`
 * coerces `footage_hints` into `SearchProfileV1` when the payload looks
 * structured and otherwise keeps the legacy free-form dict, while
 * `parse_search_profile` preserves any legacy dict inside `legacy_hints`.
 *
 * Mirroring that rule here lets the Topics form:
 * - load a v0.1 free-form `footage_hints` dict without losing keys,
 * - edit the structured fields, and
 * - send back a valid `SearchProfileV1` whose `legacy_hints` still carries the
 *   original dict.
 */
import type { SearchProfileV1, ShotType } from "@/api/types";
import { SHOT_TYPES } from "@/lib/footageLint";

export const PREFERRED_TERMS_MAX = 40;
export const AVOID_DEFAULT_MAX = 10;
export const BOOST_TOPIC_TAGS_MAX = 10;
export const FACET_KEYS_MAX = 6;

/** Field names owned by `SearchProfileV1` (contracts.models). */
export const SEARCH_PROFILE_KEYS = [
  "schema_version",
  "preferred_terms",
  "avoid_default",
  "boost_topic_tags",
  "default_shot_types",
  "facet_keys",
  "orientation_mode",
  "legacy_hints",
] as const;

const SEARCH_PROFILE_KEY_SET = new Set<string>(SEARCH_PROFILE_KEYS);
const SHOT_TYPE_SET = new Set<string>(SHOT_TYPES);

export type OrientationMode = SearchProfileV1["orientation_mode"];

export interface ParsedFootageHints {
  /** Editable structured fields; defaults when the topic only had legacy hints. */
  profile: SearchProfileV1;
  /** Free-form v0.1 keys that must survive the round-trip. */
  legacyHints: Record<string, unknown>;
  /** True when the stored hints were already a structured `SearchProfileV1`. */
  structured: boolean;
}

export interface SkillPreviewInput {
  topicName: string;
  topicVersion: number | null;
  profile: SearchProfileV1;
  legacyHints?: Record<string, unknown>;
}

export function emptySearchProfile(): SearchProfileV1 {
  return {
    schema_version: "0.2",
    preferred_terms: [],
    avoid_default: [],
    boost_topic_tags: [],
    default_shot_types: [],
    facet_keys: [],
    orientation_mode: "prefer",
    legacy_hints: {},
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function toStringList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  const seen = new Set<string>();
  const result: string[] = [];
  for (const item of value) {
    if (typeof item !== "string") continue;
    const trimmed = item.trim();
    if (!trimmed) continue;
    const key = trimmed.toLocaleLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    result.push(trimmed);
  }
  return result;
}

function toShotTypes(value: unknown): ShotType[] {
  if (!Array.isArray(value)) return [];
  const seen = new Set<string>();
  const result: ShotType[] = [];
  for (const item of value) {
    if (typeof item !== "string" || !SHOT_TYPE_SET.has(item)) continue;
    if (seen.has(item)) continue;
    seen.add(item);
    result.push(item as ShotType);
  }
  return result;
}

function toOrientationMode(value: unknown): OrientationMode {
  return value === "strict" ? "strict" : "prefer";
}

/**
 * Split stored `TopicConfig.footage_hints` into structured fields plus legacy
 * keys. Unknown keys are always preserved so a v0.1 topic never loses hints.
 */
export function parseFootageHints(
  raw: SearchProfileV1 | Record<string, unknown> | null | undefined,
): ParsedFootageHints {
  const profile = emptySearchProfile();
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return { profile, legacyHints: {}, structured: false };
  }

  const data = raw as Record<string, unknown>;
  const keys = Object.keys(data);
  if (keys.length === 0) {
    return { profile, legacyHints: {}, structured: false };
  }

  const looksStructured =
    data.schema_version === "0.2" ||
    keys.every((key) => SEARCH_PROFILE_KEY_SET.has(key));

  if (!looksStructured) {
    // Mirrors `parse_search_profile`: the whole v0.1 dict moves to legacy_hints.
    return { profile, legacyHints: { ...data }, structured: false };
  }

  profile.schema_version = "0.2";
  profile.preferred_terms = toStringList(data.preferred_terms);
  profile.avoid_default = toStringList(data.avoid_default);
  profile.boost_topic_tags = toStringList(data.boost_topic_tags);
  profile.default_shot_types = toShotTypes(data.default_shot_types);
  profile.facet_keys = toStringList(data.facet_keys);
  profile.orientation_mode = toOrientationMode(data.orientation_mode);

  const legacyHints: Record<string, unknown> = isRecord(data.legacy_hints)
    ? { ...data.legacy_hints }
    : {};
  for (const [key, value] of Object.entries(data)) {
    if (SEARCH_PROFILE_KEY_SET.has(key)) continue;
    legacyHints[key] = value;
  }
  profile.legacy_hints = legacyHints;

  return { profile, legacyHints, structured: true };
}

/** True when the user has configured at least one non-default profile field. */
export function hasProfileContent(profile: SearchProfileV1): boolean {
  return (
    profile.preferred_terms.length > 0 ||
    profile.avoid_default.length > 0 ||
    profile.boost_topic_tags.length > 0 ||
    profile.default_shot_types.length > 0 ||
    profile.facet_keys.length > 0 ||
    profile.orientation_mode === "strict"
  );
}

function trimList(values: string[], max: number): string[] {
  const seen = new Set<string>();
  const result: string[] = [];
  for (const value of values) {
    const trimmed = value.trim();
    if (!trimmed) continue;
    const key = trimmed.toLocaleLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    result.push(trimmed);
    if (result.length >= max) break;
  }
  return result;
}

/**
 * Build the JSON payload stored in `TopicConfig.footage_hints`. Mirrors
 * `SearchProfileV1` field names and list limits (`extra="forbid"`).
 */
export function buildSearchProfile(
  profile: SearchProfileV1,
  legacyHints: Record<string, unknown> = {},
): SearchProfileV1 {
  return {
    schema_version: "0.2",
    preferred_terms: trimList(profile.preferred_terms, PREFERRED_TERMS_MAX),
    avoid_default: trimList(profile.avoid_default, AVOID_DEFAULT_MAX),
    boost_topic_tags: trimList(profile.boost_topic_tags, BOOST_TOPIC_TAGS_MAX),
    default_shot_types: toShotTypes(profile.default_shot_types),
    facet_keys: trimList(profile.facet_keys, FACET_KEYS_MAX),
    orientation_mode: toOrientationMode(profile.orientation_mode),
    legacy_hints: { ...legacyHints },
  };
}

function listOrDefault(values: string[]): string {
  return values.length > 0 ? values.join(", ") : "(chưa cấu hình)";
}

function renderExamples(profile: SearchProfileV1): string[] {
  if (profile.preferred_terms.length === 0) {
    return [
      "- (Chưa có `preferred_terms` — thêm từ khóa ưu tiên để sinh 4–6 ví dụ narration → query theo topic.)",
    ];
  }
  const shot = profile.default_shot_types[0];
  const shotHint = shot ? `, shot_type \`${shot}\`` : "";
  return profile.preferred_terms
    .slice(0, 4)
    .map(
      (term) =>
        `- Narration: "Video nhắc tới ${term}." → visual: "Close-up shot showing ${term} in real use, natural light, clean background"${shotHint}.`,
    );
}

/**
 * Render a preview of `.claude/skills/footage-query-guide/SKILL.md` from the
 * current form values. Mirrors the content list in TDD §10.3; the real file is
 * generated by `agent-service` from `TopicConfig` on every turn.
 */
export function renderFootageQueryGuideMd(input: SkillPreviewInput): string {
  const profile = input.profile;
  const versionSuffix =
    input.topicVersion === null ? "" : ` (v${input.topicVersion})`;
  const lines: string[] = [
    "# Skill: footage-query-guide",
    "",
    "> File đích: `.claude/skills/footage-query-guide/SKILL.md` — `agent-service` sinh lại mỗi lượt từ `TopicConfig`, không sửa tay.",
    `> Topic: **${input.topicName || "Topic chưa đặt tên"}**${versionSuffix}`,
    "",
    "## 1. Luật viết `visual`",
    "- Viết bằng tiếng Anh, 8–40 từ (10–400 ký tự).",
    "- Chỉ tả cái camera nhìn thấy: chủ thể, hành động, bối cảnh, ánh sáng.",
    "- Không lời thoại trong ngoặc kép, không khẩu hiệu/CTA, không từ trừu tượng (đẹp, xịn, tuyệt vời...).",
    "- Một `visual` chỉ tả một cảnh hoặc một hành động liên tục; nhiều cảnh thì tách scene.",
    "",
    "## 2. Chuyển narration trừu tượng thành hình ảnh",
    "1. Tìm vật thể hoặc hành động cụ thể đang có trong scene.",
    "2. Nếu không có, nghĩ xem người ta thường quay gì để minh họa ý đó.",
    "3. Đưa một đến hai cách hiện thực hóa khác vào `alt_visuals` (tối đa 2).",
    "",
    "## 3. Dùng từ vựng của kho",
    "- Gọi `footage_vocabulary` trước khi viết scene để lấy `subjects`, `settings`, `keywords` thực có.",
    "- Chỉ dùng từ khớp nghĩa; không bóp méo nội dung scene chỉ để khớp kho.",
    "- Gọi lại `footage_vocabulary` chỉ khi người dùng nói vừa thêm clip.",
    "",
    "## 4. Hồ sơ tìm kiếm của topic (`SearchProfileV1`)",
    `- \`preferred_terms\`: ${listOrDefault(profile.preferred_terms)}`,
    `- \`avoid_default\`: ${listOrDefault(profile.avoid_default)} — nạp sẵn vào \`avoid\` của mọi query.`,
    `- \`boost_topic_tags\`: ${listOrDefault(profile.boost_topic_tags)}`,
    `- \`default_shot_types\`: ${listOrDefault(profile.default_shot_types)}`,
    `- \`facet_keys\`: ${listOrDefault(profile.facet_keys)}`,
    `- \`orientation_mode\`: ${profile.orientation_mode}`,
    "",
    "## 5. Điền các trường của `SceneVisualQueryV2`",
    "- Chỉ điền `shot_type` và `mood` khi narration hoặc `structure_hint` của topic đòi hỏi.",
    "- `must_have` tối đa 3 mục; `avoid` tối đa 5 mục và luôn chứa `avoid_default`.",
    "- `keywords` tối đa 8, lấy từ `footage_vocabulary` sau khi chuẩn hóa.",
    `- Hướng khung hình: ${
      profile.orientation_mode === "strict"
        ? "chỉ nhận clip đúng hướng (strict)."
        : "ưu tiên đúng hướng nhưng vẫn nhận clip gần đúng (prefer)."
    }`,
    "",
    "## 6. Ví dụ narration → query theo topic",
    ...renderExamples(profile),
    "",
    "## 7. Quy tắc gọi `probe_footage`",
    "- Chỉ probe khi: (a) vừa viết xong nháp toàn bộ scene, (b) người dùng bấm *Kiểm tra độ phủ kho*, (c) vừa viết lại query của scene `weak`/`missing`.",
    "- Không probe sau mỗi lượt chat nhỏ.",
    "- Mỗi scene chỉ được viết lại query tối đa một vòng; nếu vẫn `missing`, báo người dùng và giữ query tốt nhất, không bịa cảnh.",
  ];

  const legacyKeys = Object.keys(input.legacyHints ?? {});
  if (legacyKeys.length > 0) {
    lines.push(
      "",
      "## 8. Legacy hints (v0.1)",
      "Giữ nguyên để tham khảo, không dùng để boost tự động:",
      "```json",
      JSON.stringify(input.legacyHints, null, 2),
      "```",
    );
  }

  lines.push("");
  return lines.join("\n");
}
