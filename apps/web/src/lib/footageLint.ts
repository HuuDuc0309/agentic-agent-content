/**
 * Client-side mirror of `packages/contracts/src/contracts/footage_utils.py` for
 * the Library form (TDD §4.10 lint codes + §4.11 completeness rubric).
 *
 * The Python implementation remains the single source of truth: the API lints
 * again on save. This module only gives the operator instant feedback while
 * typing, so it intentionally ports just the checks the form needs and follows
 * the same codes/messages.
 */
import type {
  FootageDescriptorV2,
  IndexStatus,
  MoodType,
  ShotType,
} from "@/api/types";

export const SHOT_TYPES: ShotType[] = [
  "extreme_close_up",
  "close_up",
  "medium",
  "wide",
  "aerial",
  "pov",
  "screen_capture",
  "unknown",
];

export const MOODS: MoodType[] = [
  "calm",
  "energetic",
  "warm",
  "serious",
  "playful",
  "dramatic",
  "neutral",
  "unknown",
];

export const LINT_CODES = [
  "ENUM",
  "VISUAL_LEN",
  "NOT_ENGLISH",
  "DIALOGUE_IN_VISUAL",
  "LIMIT_EXCEEDED",
  "ABSTRACT_WORDS",
  "NO_SUBJECT_OR_ACTION",
  "MULTI_SCENE_VISUAL",
  "NORMALIZED",
] as const;

export type LintCode = (typeof LINT_CODES)[number];

export interface LintIssue {
  path: string;
  code: LintCode;
  message: string;
  allowed?: string[];
}

export interface LintReport {
  valid: boolean;
  errors: LintIssue[];
  warnings: LintIssue[];
}

const CLIP_MIN_WORDS = 8;
const DESCRIPTOR_LIMITS: Record<string, number> = {
  "canonical.subjects": 8,
  "canonical.actions": 8,
  "canonical.keywords": 15,
  "original.keywords": 15,
  topic_tags: 10,
};

// Same word list as the Python `_ABSTRACT_WORDS` (subset reason: UI feedback).
const ABSTRACT_WORDS: string[] = [
  "amazing",
  "awesome",
  "beautiful",
  "best",
  "breathtaking",
  "charming",
  "cinematic",
  "cool",
  "creative",
  "elegant",
  "epic",
  "excellent",
  "fabulous",
  "fantastic",
  "gorgeous",
  "great",
  "high quality",
  "high-quality",
  "impressive",
  "incredible",
  "lovely",
  "modern",
  "perfect",
  "premium",
  "professional",
  "stunning",
  "stylish",
  "superb",
  "wonderful",
  "ấn tượng",
  "cao cấp",
  "chuyên nghiệp",
  "đẳng cấp",
  "đẹp",
  "hiện đại",
  "hoàn hảo",
  "nổi bật",
  "sang trọng",
  "tinh tế",
  "tuyệt vời",
  "xịn",
];

const ABSTRACT_PATTERN = new RegExp(
  `(?<!\\w)(?:${[...ABSTRACT_WORDS]
    .sort((a, b) => b.length - a.length)
    .map(escapeRegExp)
    .join("|")})(?!\\w)`,
  "giu",
);

const CTA_PATTERNS: RegExp[] = [
  /\bbuy\s+now\b/i,
  /\bshop\s+now\b/i,
  /\border\s+now\b/i,
  /\bdownload\s+now\b/i,
  /\bclick\s+here\b/i,
  /\bsubscribe\b/i,
  /\bsign\s+up\b/i,
  /\binstall\s+now\b/i,
  /\bget\s+yours\s+now\b/i,
  /\bbấm\s+(?:vào\s+)?(?:đây|link|nút)\b/iu,
  /\bnhấn\s+(?:vào\s+)?(?:đây|link|nút)\b/iu,
  /\bmua\s+ngay\b/iu,
  /\bđặt\s+hàng\b/iu,
  /\bđăng\s+ký\b/iu,
  /\btải\s+ngay\b/iu,
  /\bliên\s+hệ\s+ngay\b/iu,
  /\bgọi\s+ngay\b/iu,
];

const QUOTE_PATTERN = /["“”„‟]/;

const MULTI_SCENE_PATTERNS: RegExp[] = [
  /\bthen\b/i,
  /\band\s+then\b/i,
  /\bfollowed\s+by\b/i,
  /\bafter\s+that\b/i,
  /\bnext\b/i,
  /\bfinally\b/i,
  /\bmeanwhile\b/i,
  /\bsau\s+đó\b/iu,
  /\btiếp\s+theo\b/iu,
  /\brồi\b/iu,
  /\bsau\s+đấy\b/iu,
];

const CLAUSE_SPLIT = /[.;!?]+/;

const VI_DIACRITICS =
  /[ăâđêôơưàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]/iu;
const VI_STOPWORDS = new Set([
  "khong",
  "nguoi",
  "dien",
  "thoai",
  "duoc",
  "nhung",
  "trong",
  "ngoai",
  "truoc",
  "dang",
  "cung",
  "canh",
  "quay",
  "chup",
  "phong",
  "truong",
  "nhieu",
]);
const NON_LATIN_SCRIPT = /[぀-ヿ㐀-䶿一-鿿가-힯Ѐ-ӿ؀-ۿ]/u;

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

export function normalizeText(text: string): string {
  return (text ?? "").normalize("NFC").replace(/\s+/g, " ").trim();
}

export function countWords(text: string): number {
  const normalized = normalizeText(text);
  return normalized ? normalized.split(" ").length : 0;
}

export function normalizeKeywords(items: string[] | null | undefined): string[] {
  if (!items) return [];
  const result: string[] = [];
  const seen = new Set<string>();
  for (const raw of items) {
    const value = normalizeText(String(raw ?? "")).replace(/^#+/, "").trim();
    if (!value) continue;
    const key = value.toLocaleLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    result.push(key);
  }
  return result;
}

export function detectLanguage(text: string): "vi" | "en" | "other" {
  const value = normalizeText(text);
  if (!value) return "other";
  if (VI_DIACRITICS.test(value)) return "vi";
  if (NON_LATIN_SCRIPT.test(value)) return "other";
  const tokens = new Set((value.toLowerCase().match(/[a-z]+/g) ?? []).map(String));
  if ([...tokens].some((token) => VI_STOPWORDS.has(token))) return "vi";
  if (/[a-z]/i.test(value)) return "en";
  return "other";
}

function scanAbstract(issues: LintIssue[], path: string, text: string): void {
  if (!text) return;
  ABSTRACT_PATTERN.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = ABSTRACT_PATTERN.exec(text)) !== null) {
    const word = match[0].toLowerCase();
    const issue: LintIssue = {
      path,
      code: "ABSTRACT_WORDS",
      message: `từ trừu tượng '${word}' không nhìn thấy được, hãy tả chi tiết hình ảnh`,
    };
    if (!issues.some((i) => i.path === issue.path && i.code === issue.code && i.message === issue.message)) {
      issues.push(issue);
    }
  }
}

function hasDialogue(text: string): boolean {
  if (QUOTE_PATTERN.test(text)) return true;
  return CTA_PATTERNS.some((pattern) => pattern.test(text));
}

function looksMultiScene(text: string): boolean {
  if (MULTI_SCENE_PATTERNS.some((pattern) => pattern.test(text))) return true;
  const clauses = normalizeText(text)
    .split(CLAUSE_SPLIT)
    .map((part) => part.trim())
    .filter(Boolean);
  return clauses.length >= 3;
}

function getPath(source: unknown, path: string): unknown {
  return path.split(".").reduce<unknown>((acc, part) => {
    if (acc && typeof acc === "object") {
      return (acc as Record<string, unknown>)[part];
    }
    return undefined;
  }, source);
}

function asStringList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
}

/**
 * Port of `contracts.footage_utils.lint_descriptor` — clip descriptors treat
 * `VISUAL_LEN` / `NOT_ENGLISH` as warnings (auto-translate path), enums/limits
 * as errors.
 */
export function lintDescriptor(descriptor: FootageDescriptorV2): LintReport {
  const errors: LintIssue[] = [];
  const warnings: LintIssue[] = [];

  for (const field of ["shot_type", "mood"] as const) {
    if (!SHOT_TYPES.includes(descriptor.shot_type) && field === "shot_type") {
      errors.push({
        path: field,
        code: "ENUM",
        message: `'${descriptor.shot_type}' không hợp lệ`,
        allowed: SHOT_TYPES,
      });
    }
    if (!MOODS.includes(descriptor.mood) && field === "mood") {
      errors.push({
        path: field,
        code: "ENUM",
        message: `'${descriptor.mood}' không hợp lệ`,
        allowed: MOODS,
      });
    }
  }

  for (const [path, maximum] of Object.entries(DESCRIPTOR_LIMITS)) {
    const target = getPath(descriptor, path);
    if (!Array.isArray(target)) continue;
    const isCanonicalKeywords = path === "canonical.keywords";
    if (target.length > maximum || (isCanonicalKeywords && target.length > 0 && target.length < 2)) {
      errors.push({
        path,
        code: "LIMIT_EXCEEDED",
        message: `${path} có ${target.length} phần tử, giới hạn cho phép là 2–${maximum}`,
      });
    }
  }

  const canonicalVisual = descriptor.canonical.visual;
  if (normalizeText(canonicalVisual)) {
    const words = countWords(canonicalVisual);
    if (words < CLIP_MIN_WORDS) {
      warnings.push({
        path: "canonical.visual",
        code: "VISUAL_LEN",
        message: `canonical.visual chỉ có ${words} từ; nên có ít nhất ${CLIP_MIN_WORDS} từ`,
      });
    }
    if (detectLanguage(canonicalVisual) !== "en") {
      warnings.push({
        path: "canonical.visual",
        code: "NOT_ENGLISH",
        message: "canonical.visual không phải tiếng Anh; cần dịch và duyệt lại",
      });
    }
    scanAbstract(warnings, "canonical.visual", canonicalVisual);
    if (looksMultiScene(canonicalVisual)) {
      warnings.push({
        path: "canonical.visual",
        code: "MULTI_SCENE_VISUAL",
        message: "một clip nên mô tả một cảnh; các cảnh khác đưa vào original.summary",
      });
    }
  }

  for (const field of ["subjects", "actions"] as const) {
    descriptor.canonical[field].forEach((item, index) => {
      scanAbstract(warnings, `canonical.${field}[${index}]`, item);
    });
  }
  for (const field of ["title", "visual", "summary"] as const) {
    scanAbstract(warnings, `original.${field}`, descriptor.original[field]);
  }
  descriptor.canonical.keywords.forEach((item, index) => {
    scanAbstract(warnings, `canonical.keywords[${index}]`, item);
  });
  descriptor.original.keywords.forEach((item, index) => {
    scanAbstract(warnings, `original.keywords[${index}]`, item);
  });

  if (descriptor.canonical.subjects.length === 0 && descriptor.canonical.actions.length === 0) {
    warnings.push({
      path: "canonical.subjects",
      code: "NO_SUBJECT_OR_ACTION",
      message: "canonical.subjects và canonical.actions đều rỗng; nên nêu chủ thể và hành động",
    });
  }

  for (const path of ["canonical.keywords", "original.keywords", "topic_tags"] as const) {
    const raw = asStringList(getPath(descriptor, path));
    if (raw.length === 0) continue;
    const normalized = normalizeKeywords(raw);
    if (normalized.join("\u0000") !== raw.map(String).join("\u0000")) {
      warnings.push({
        path,
        code: "NORMALIZED",
        message: `${path} đã được chuẩn hóa thành ${normalized.join(", ")}`,
      });
    }
  }

  if (hasDialogue(canonicalVisual)) {
    warnings.push({
      path: "canonical.visual",
      code: "DIALOGUE_IN_VISUAL",
      message: "canonical.visual không nên chứa lời thoại trong ngoặc kép hoặc câu kêu gọi hành động",
    });
  }

  return { valid: errors.length === 0, errors, warnings };
}

export interface CompletenessResult {
  score: number;
  missing: string[];
}

/** Port of `contracts.footage_utils.compute_completeness` (TDD §4.11). */
export function computeCompleteness(descriptor: FootageDescriptorV2): CompletenessResult {
  let score = 0;
  const missing: string[] = [];

  if (countWords(descriptor.canonical.visual) >= 8) score += 30;
  else missing.push("canonical.visual");

  if (descriptor.canonical_reviewed) score += 15;
  else missing.push("canonical_reviewed");

  if (normalizeKeywords(descriptor.canonical.keywords).length >= 3) score += 15;
  else missing.push("canonical.keywords");

  if (descriptor.canonical.subjects.length > 0) score += 10;
  else missing.push("canonical.subjects");

  if (descriptor.canonical.actions.length > 0) score += 10;
  else missing.push("canonical.actions");

  if (normalizeText(descriptor.canonical.setting)) score += 5;
  else missing.push("canonical.setting");

  if (descriptor.shot_type !== "unknown") score += 5;
  else missing.push("shot_type");

  if (descriptor.mood !== "unknown") score += 5;
  else missing.push("mood");

  if (normalizeText(descriptor.original.summary)) score += 5;
  else missing.push("original.summary");

  return { score, missing };
}

export const COMPLETENESS_FIELD_LABELS: Record<string, string> = {
  "canonical.visual": "Canonical visual (≥ 8 từ)",
  canonical_reviewed: "Đã duyệt bản canonical",
  "canonical.keywords": "Canonical keywords (≥ 3)",
  "canonical.subjects": "Chủ thể (subjects)",
  "canonical.actions": "Hành động (actions)",
  "canonical.setting": "Bối cảnh (setting)",
  shot_type: "Loại cảnh (shot_type)",
  mood: "Cảm xúc (mood)",
  "original.summary": "Tóm tắt gốc (summary)",
};

export const INDEX_STATUS_LABELS: Record<IndexStatus, string> = {
  none: "Chưa index",
  pending: "Đang chờ index",
  indexed: "Đã index",
  stale: "Index cũ",
  failed: "Index lỗi",
};

/** Build an empty v0.2 descriptor for a clip while the real one loads. */
export function emptyDescriptor(overrides?: Partial<FootageDescriptorV2>): FootageDescriptorV2 {
  return {
    schema_version: "0.2",
    canonical: { visual: "", subjects: [], actions: [], setting: "", keywords: [] },
    original: { lang: "vi", title: "", visual: "", summary: "", keywords: [] },
    shot_type: "unknown",
    mood: "unknown",
    on_screen_text: "",
    topic_tags: [],
    facets: {},
    canonical_source: "user",
    canonical_reviewed: false,
    segments: [],
    ...overrides,
  };
}