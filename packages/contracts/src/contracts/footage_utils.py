"""Shared pure helpers for the MVP 2 footage engine.

Everything in this module is stateless and dependency-free (standard library +
Pydantic models already shipped by ``contracts``).  Clip descriptors and scene
queries must go through the *same* functions so vector spaces stay comparable
(TDD §4.9) and so every service reports validation problems with the same codes
(TDD §4.10).
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from contracts.enums import MoodType, Orientation, ShotType
from contracts.models import (
    CanonicalText,
    FootageDescriptorV2,
    FootageMetadataV0,
    FootageQueryV0,
    OriginalText,
    SceneVisualQueryV2,
    SearchProfileV1,
    TopicConfig,
)

# Machine readable lint codes (TDD §4.10).  Kept as a frozen collection so
# downstream services can assert coverage without duplicating the list.
LINT_CODES: frozenset[str] = frozenset(
    {
        "ENUM",
        "VISUAL_LEN",
        "NOT_ENGLISH",
        "DIALOGUE_IN_VISUAL",
        "LIMIT_EXCEEDED",
        "ABSTRACT_WORDS",
        "NO_SUBJECT_OR_ACTION",
        "MULTI_SCENE_VISUAL",
        "NORMALIZED",
    }
)

_QUERY_MIN_WORDS = 8
_QUERY_MAX_WORDS = 40
_QUERY_MIN_CHARS = 10
_QUERY_MAX_CHARS = 400
_CLIP_MIN_WORDS = 8

_QUERY_LIMITS: dict[str, int] = {
    "alt_visuals": 2,
    "subjects": 5,
    "actions": 5,
    "keywords": 8,
    "must_have": 3,
    "avoid": 5,
}

_DESCRIPTOR_LIMITS: dict[str, int] = {
    "canonical.subjects": 8,
    "canonical.actions": 8,
    "canonical.keywords": 15,
    "original.keywords": 15,
    "topic_tags": 10,
}

_SHOT_TYPE_VALUES = tuple(item.value for item in ShotType)
_MOOD_VALUES = tuple(item.value for item in MoodType)
_ORIENTATION_VALUES = tuple(item.value for item in Orientation)

# Words that describe an opinion instead of something a camera can see.
_ABSTRACT_WORDS: tuple[str, ...] = (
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
)
_ABSTRACT_PATTERN = re.compile(
    r"(?<!\w)(?:"
    + "|".join(re.escape(word) for word in sorted(_ABSTRACT_WORDS, key=len, reverse=True))
    + r")(?!\w)",
    re.IGNORECASE,
)

# Call-to-action / spoken-dialogue markers that must never appear in ``visual``.
_CTA_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\bbuy\s+now\b",
        r"\bshop\s+now\b",
        r"\border\s+now\b",
        r"\bdownload\s+now\b",
        r"\bclick\s+here\b",
        r"\bsubscribe\b",
        r"\bsign\s+up\b",
        r"\binstall\s+now\b",
        r"\bget\s+yours\s+now\b",
        r"\bbấm\s+(?:vào\s+)?(?:đây|link|nút)\b",
        r"\bnhấn\s+(?:vào\s+)?(?:đây|link|nút)\b",
        r"\bmua\s+ngay\b",
        r"\bđặt\s+hàng\b",
        r"\bđăng\s+ký\b",
        r"\btải\s+ngay\b",
        r"\bliên\s+hệ\s+ngay\b",
        r"\bgọi\s+ngay\b",
    )
)
_QUOTE_PATTERN = re.compile(r'["“”„‟]')

_MULTI_SCENE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\bthen\b",
        r"\band\s+then\b",
        r"\bfollowed\s+by\b",
        r"\bafter\s+that\b",
        r"\bnext\b",
        r"\bfinally\b",
        r"\bmeanwhile\b",
        r"\bsau\s+đó\b",
        r"\btiếp\s+theo\b",
        r"\brồi\b",
        r"\bsau\s+đấy\b",
    )
)
_CLAUSE_SPLIT = re.compile(r"[.;!?]+")

# Vietnamese detection.  Diacritics are the strongest signal; the stopword list
# deliberately avoids short tokens that collide with English words (do, co, la,
# ban, ra, va, de, mot, ...).
_VI_DIACRITICS = re.compile(
    "[ăâđêôơư"
    "àáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩị"
    "òóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]",
    re.IGNORECASE,
)
_VI_STOPWORDS: frozenset[str] = frozenset(
    {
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
    }
)
_NON_LATIN_SCRIPT = re.compile(
    "[぀-ヿ㐀-䶿一-鿿가-힯Ѐ-ӿ؀-ۿ]"
)


# --------------------------------------------------------------------------- #
# Normalization
# --------------------------------------------------------------------------- #
def normalize_text(text: str) -> str:
    """NFC-normalize ``text`` and collapse all whitespace runs to one space."""

    if not text:
        return ""
    normalized = unicodedata.normalize("NFC", str(text))
    return re.sub(r"\s+", " ", normalized).strip()


def normalize_list(
    items: Iterable[str] | None,
    *,
    lowercase: bool = True,
    strip_hash: bool = True,
) -> list[str]:
    """Normalize a list of short strings, dropping empties and duplicates.

    Duplicate detection is case-insensitive while the *first* spelling wins.
    ``lowercase=True`` lowercases the kept entries (keyword normalization);
    ``strip_hash=True`` removes a leading ``#`` before deduplicating.
    """

    if not items:
        return []
    if isinstance(items, str):
        items = [items]
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        if item is None:
            continue
        value = normalize_text(str(item))
        if strip_hash:
            value = value.lstrip("#").strip()
        if not value:
            continue
        key = value.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(value.lower() if lowercase else value)
    return result


def normalize_keywords(items: Iterable[str] | None) -> list[str]:
    """Keyword normalization used by the ``NORMALIZED`` lint code."""

    return normalize_list(items, lowercase=True, strip_hash=True)


def count_words(text: str) -> int:
    """Return the number of whitespace separated tokens after normalization."""

    return len(normalize_text(text).split())


def detect_language(text: str) -> str:
    """Best-effort language probe returning ``"vi"``, ``"en"`` or ``"other"``.

    This is intentionally dependency free.  It is only used to decide whether a
    human written ``canonical``/query needs translating, never for anything
    security sensitive.
    """

    value = normalize_text(text)
    if not value:
        return "other"
    if _VI_DIACRITICS.search(value):
        return "vi"
    if _NON_LATIN_SCRIPT.search(value):
        return "other"
    tokens = set(re.findall(r"[a-z]+", value.lower()))
    if tokens & _VI_STOPWORDS:
        return "vi"
    if re.search(r"[a-z]", value, re.IGNORECASE):
        return "en"
    return "other"


# --------------------------------------------------------------------------- #
# Embedding text rendering (TDD §4.9)
# --------------------------------------------------------------------------- #
def render_embedding_text(
    visual: str,
    subjects: Iterable[str] | None,
    actions: Iterable[str] | None,
    setting: str,
    variant: str = "natural",
) -> str:
    """Render the text that is sent to the embedding model.

    The exact same function is used for clips (``canonical.*``) and queries, so
    both sides of the search live in the same vector space.  ``natural`` returns
    a prose paragraph, ``labeled`` returns bracketed field lines.
    """

    if variant not in {"natural", "labeled"}:
        raise ValueError(f"unknown template variant: {variant!r}")
    visual_text = normalize_text(visual).rstrip(".")
    subject_items = normalize_list(subjects)
    action_items = normalize_list(actions)
    setting_text = normalize_text(setting).rstrip(".")

    if variant == "natural":
        parts: list[str] = []
        if visual_text:
            parts.append(visual_text + ".")
        if subject_items:
            parts.append("Subjects: " + ", ".join(subject_items) + ".")
        if action_items:
            parts.append("Actions: " + ", ".join(action_items) + ".")
        if setting_text:
            parts.append("Setting: " + setting_text + ".")
        return " ".join(parts)

    lines: list[str] = []
    if visual_text:
        lines.append("[VISUAL] " + visual_text)
    if subject_items:
        lines.append("[SUBJECTS] " + ", ".join(subject_items))
    if action_items:
        lines.append("[ACTIONS] " + ", ".join(action_items))
    if setting_text:
        lines.append("[SETTING] " + setting_text)
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Validation / lint (TDD §4.10)
# --------------------------------------------------------------------------- #
def _issue(
    path: str,
    code: str,
    message: str,
    allowed: Iterable[str] | None = None,
) -> dict[str, Any]:
    issue: dict[str, Any] = {"path": path, "code": code, "message": message}
    if allowed is not None:
        issue["allowed"] = list(allowed)
    return issue


def _result(
    errors: list[dict[str, Any]], warnings: list[dict[str, Any]]
) -> dict[str, Any]:
    return {"valid": not errors, "errors": errors, "warnings": warnings}


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _enum_value(value: Any) -> Any:
    return getattr(value, "value", value)


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, (list, tuple)):
        return list(value)
    return []


def _scan_abstract(warnings: list[dict[str, Any]], path: str, text: str) -> None:
    for match in _ABSTRACT_PATTERN.finditer(text):
        word = match.group(0).lower()
        message = f"từ trừu tượng '{word}' không nhìn thấy được, hãy tả chi tiết hình ảnh"
        issue = _issue(path, "ABSTRACT_WORDS", message)
        if issue not in warnings:
            warnings.append(issue)


def _has_dialogue(text: str) -> bool:
    if _QUOTE_PATTERN.search(text):
        return True
    return any(pattern.search(text) for pattern in _CTA_PATTERNS)


def _looks_multi_scene(text: str) -> bool:
    if any(pattern.search(text) for pattern in _MULTI_SCENE_PATTERNS):
        return True
    clauses = [part.strip() for part in _CLAUSE_SPLIT.split(normalize_text(text)) if part.strip()]
    return len(clauses) >= 3


def validate_footage_query(
    query: SceneVisualQueryV2 | Mapping[str, Any],
    *,
    strict_lang: bool = True,
) -> dict[str, Any]:
    """Validate a scene query and return a machine readable report.

    The shape is ``{"valid", "errors", "warnings"}`` where every error/warning
    is ``{"path", "code", "message"}`` plus an optional ``allowed`` list for
    enum failures (``MVP-2-CONTRACT.md`` §4).  ``strict_lang=False`` skips the
    ``NOT_ENGLISH`` check (used by the free-text path before Normalizer).
    """

    if isinstance(query, SceneVisualQueryV2):
        data: dict[str, Any] = query.model_dump()
    elif isinstance(query, Mapping):
        data = dict(query)
    else:
        raise TypeError("validate_footage_query expects SceneVisualQueryV2 or a mapping")

    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    schema_version = data.get("schema_version")
    if schema_version is not None and schema_version != "0.2":
        errors.append(
            _issue(
                "schema_version",
                "ENUM",
                f"{schema_version!r} không hợp lệ",
                ["0.2"],
            )
        )

    # --- visual ----------------------------------------------------------
    raw_visual = data.get("visual")
    visual_text = ""
    if not isinstance(raw_visual, str) or not raw_visual.strip():
        errors.append(_issue("visual", "VISUAL_LEN", "visual là bắt buộc và phải là chuỗi"))
    else:
        visual_text = normalize_text(raw_visual)
        problems: list[str] = []
        if not (_QUERY_MIN_CHARS <= len(raw_visual) <= _QUERY_MAX_CHARS):
            problems.append(
                f"độ dài {len(raw_visual)} ký tự ngoài {_QUERY_MIN_CHARS}–{_QUERY_MAX_CHARS}"
            )
        words = len(visual_text.split())
        if not (_QUERY_MIN_WORDS <= words <= _QUERY_MAX_WORDS):
            problems.append(f"{words} từ ngoài {_QUERY_MIN_WORDS}–{_QUERY_MAX_WORDS}")
        if problems:
            errors.append(_issue("visual", "VISUAL_LEN", "; ".join(problems)))

        if strict_lang and detect_language(visual_text) in {"vi", "other"}:
            errors.append(
                _issue(
                    "visual",
                    "NOT_ENGLISH",
                    "visual phải là tiếng Anh; hãy dịch mô tả hình ảnh sang tiếng Anh",
                )
            )

        if _has_dialogue(visual_text):
            errors.append(
                _issue(
                    "visual",
                    "DIALOGUE_IN_VISUAL",
                    "visual không được chứa lời thoại trong ngoặc kép hoặc câu kêu gọi hành động",
                )
            )

        if _looks_multi_scene(visual_text):
            warnings.append(
                _issue(
                    "visual",
                    "MULTI_SCENE_VISUAL",
                    "visual có dấu hiệu nhiều cảnh nối nhau; hãy tách thành các scene riêng",
                )
            )

    alt_visuals = _as_list(data.get("alt_visuals"))
    for index, alt in enumerate(alt_visuals):
        if not isinstance(alt, str):
            continue
        if _has_dialogue(alt):
            errors.append(
                _issue(
                    f"alt_visuals[{index}]",
                    "DIALOGUE_IN_VISUAL",
                    "alt_visuals không được chứa lời thoại hoặc câu kêu gọi hành động",
                )
            )

    # --- enums -----------------------------------------------------------
    for field, allowed in (
        ("shot_type", _SHOT_TYPE_VALUES),
        ("mood", _MOOD_VALUES),
        ("orientation", _ORIENTATION_VALUES),
    ):
        value = _enum_value(data.get(field)) if field in data else None
        if value is None:
            continue
        if value not in allowed:
            errors.append(_issue(field, "ENUM", f"{value!r} không hợp lệ", allowed))

    # --- list limits -----------------------------------------------------
    for field, maximum in _QUERY_LIMITS.items():
        if field not in data:
            continue
        value = data.get(field)
        if value is None:
            continue
        if not isinstance(value, (list, tuple)):
            errors.append(_issue(field, "LIMIT_EXCEEDED", f"{field} phải là danh sách"))
            continue
        if len(value) > maximum:
            errors.append(
                _issue(
                    field,
                    "LIMIT_EXCEEDED",
                    f"{field} có {len(value)} phần tử, vượt giới hạn {maximum}",
                )
            )

    # --- warnings: abstracts & missing subject/action --------------------
    _scan_abstract(warnings, "visual", visual_text)
    for index, alt in enumerate(alt_visuals):
        if isinstance(alt, str):
            _scan_abstract(warnings, f"alt_visuals[{index}]", alt)
    for field in ("keywords", "subjects", "actions", "must_have", "avoid"):
        for index, item in enumerate(_as_list(data.get(field))):
            if isinstance(item, str):
                _scan_abstract(warnings, f"{field}[{index}]", item)
    setting = data.get("setting")
    if isinstance(setting, str):
        _scan_abstract(warnings, "setting", setting)

    if not _as_list(data.get("subjects")) and not _as_list(data.get("actions")):
        warnings.append(
            _issue(
                "subjects",
                "NO_SUBJECT_OR_ACTION",
                "subjects và actions đều rỗng; nên nêu chủ thể và hành động",
            )
        )

    # --- NORMALIZED (auto-fix preview) -----------------------------------
    raw_keywords = _as_list(data.get("keywords"))
    if raw_keywords:
        normalized = normalize_keywords(raw_keywords)
        if normalized != [str(item) for item in raw_keywords]:
            warnings.append(
                _issue(
                    "keywords",
                    "NORMALIZED",
                    f"keywords đã được chuẩn hóa thành {normalized}",
                )
            )

    return _result(errors, warnings)


def lint_descriptor(
    descriptor: FootageDescriptorV2 | Mapping[str, Any],
) -> dict[str, Any]:
    """Lint a clip descriptor with the same codes used for queries.

    ``VISUAL_LEN`` is only a warning for clips (short descriptions still save),
    and ``NOT_ENGLISH`` asks the canonicalizer to translate rather than blocking
    the write.
    """

    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    if isinstance(descriptor, FootageDescriptorV2):
        model: FootageDescriptorV2 | None = descriptor
        data: dict[str, Any] = descriptor.model_dump()
    elif isinstance(descriptor, Mapping):
        data = dict(descriptor)
        model = None
    else:
        raise TypeError("lint_descriptor expects FootageDescriptorV2 or a mapping")

    canonical = _get(data, "canonical", {})
    original = _get(data, "original", {})
    canonical_visual = _get(canonical, "visual", "")
    original_visual = _get(original, "visual", "")

    # --- enum checks (raw mappings only; models cannot hold invalid enums) --
    for field, allowed in (("shot_type", _SHOT_TYPE_VALUES), ("mood", _MOOD_VALUES)):
        value = _enum_value(data.get(field)) if field in data else None
        if value is not None and value not in allowed:
            errors.append(_issue(field, "ENUM", f"{value!r} không hợp lệ", allowed))

    # --- limits (raw mappings) -------------------------------------------
    for path, maximum in _DESCRIPTOR_LIMITS.items():
        container: Any = data
        for part in path.split("."):
            container = _get(container, part, [])
        target = container
        if not isinstance(target, (list, tuple)):
            continue
        if len(target) > maximum or (path == "canonical.keywords" and target and len(target) < 2):
            errors.append(
                _issue(
                    path,
                    "LIMIT_EXCEEDED",
                    f"{path} có {len(target)} phần tử, giới hạn cho phép là 2–{maximum}",
                )
            )

    # --- canonical visual -------------------------------------------------
    if isinstance(canonical_visual, str) and canonical_visual.strip():
        words = count_words(canonical_visual)
        if words < _CLIP_MIN_WORDS:
            warnings.append(
                _issue(
                    "canonical.visual",
                    "VISUAL_LEN",
                    f"canonical.visual chỉ có {words} từ; nên có ít nhất {_CLIP_MIN_WORDS} từ",
                )
            )
        if detect_language(canonical_visual) in {"vi", "other"}:
            warnings.append(
                _issue(
                    "canonical.visual",
                    "NOT_ENGLISH",
                    "canonical.visual không phải tiếng Anh; cần dịch và duyệt lại",
                )
            )
        _scan_abstract(warnings, "canonical.visual", canonical_visual)
        if _looks_multi_scene(canonical_visual):
            warnings.append(
                _issue(
                    "canonical.visual",
                    "MULTI_SCENE_VISUAL",
                    "một clip nên mô tả một cảnh; các cảnh khác đưa vào original.summary",
                )
            )

    # --- abstract words across the descriptor ----------------------------
    for field in ("subjects", "actions"):
        for index, item in enumerate(_as_list(_get(canonical, field))):
            if isinstance(item, str):
                _scan_abstract(warnings, f"canonical.{field}[{index}]", item)
    for field in ("title", "visual", "summary"):
        value = _get(original, field)
        if isinstance(value, str):
            _scan_abstract(warnings, f"original.{field}", value)
    for index, item in enumerate(_as_list(_get(canonical, "keywords"))):
        if isinstance(item, str):
            _scan_abstract(warnings, f"canonical.keywords[{index}]", item)
    for index, item in enumerate(_as_list(_get(original, "keywords"))):
        if isinstance(item, str):
            _scan_abstract(warnings, f"original.keywords[{index}]", item)

    if not _as_list(_get(canonical, "subjects")) and not _as_list(_get(canonical, "actions")):
        warnings.append(
            _issue(
                "canonical.subjects",
                "NO_SUBJECT_OR_ACTION",
                "canonical.subjects và canonical.actions đều rỗng; nên nêu chủ thể và hành động",
            )
        )

    # --- NORMALIZED ------------------------------------------------------
    for path, raw in (
        ("canonical.keywords", _as_list(_get(canonical, "keywords"))),
        ("original.keywords", _as_list(_get(original, "keywords"))),
        ("topic_tags", _as_list(_get(data, "topic_tags"))),
    ):
        if not raw:
            continue
        normalized = normalize_keywords(raw)
        if normalized != [str(item) for item in raw]:
            warnings.append(
                _issue(
                    path,
                    "NORMALIZED",
                    f"{path} đã được chuẩn hóa thành {normalized}",
                )
            )

    # --- model level structural errors (raw mappings only) ---------------
    if model is None:
        try:
            model = FootageDescriptorV2.model_validate(data)
        except Exception as exc:  # pragma: no cover - depends on pydantic internals
            for item in _map_descriptor_errors(exc):
                if item not in errors:
                    errors.append(item)

    if original_visual and not isinstance(original_visual, str):
        errors.append(_issue("original.visual", "VISUAL_LEN", "original.visual phải là chuỗi"))

    return _result(errors, warnings)


def _map_descriptor_errors(exc: Exception) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    errors = getattr(exc, "errors", None)
    if not callable(errors):
        return issues
    for error in errors():
        loc = ".".join(str(part) for part in error.get("loc", ())) or "descriptor"
        error_type = str(error.get("type", ""))
        field = loc.split(".")[-1]
        if error_type == "enum" and field in {"shot_type", "mood"}:
            allowed = _SHOT_TYPE_VALUES if field == "shot_type" else _MOOD_VALUES
            issues.append(_issue(loc, "ENUM", error.get("msg", "giá trị không hợp lệ"), allowed))
        elif field == "visual":
            issues.append(_issue(loc, "VISUAL_LEN", error.get("msg", "độ dài visual không hợp lệ")))
        elif error_type in {"too_long", "too_short"}:
            issues.append(
                _issue(loc, "LIMIT_EXCEEDED", error.get("msg", "vượt giới hạn cho phép"))
            )
        else:
            issues.append(_issue(loc, "LIMIT_EXCEEDED", error.get("msg", "giá trị không hợp lệ")))
    return issues


# --------------------------------------------------------------------------- #
# Completeness (TDD §4.11)
# --------------------------------------------------------------------------- #
def compute_completeness(descriptor: FootageDescriptorV2) -> tuple[int, list[str]]:
    """Return ``(score, missing_fields)`` on the 100 point rubric."""

    score = 0
    missing: list[str] = []

    if count_words(descriptor.canonical.visual) >= 8:
        score += 30
    else:
        missing.append("canonical.visual")

    if descriptor.canonical_reviewed:
        score += 15
    else:
        missing.append("canonical_reviewed")

    if len(normalize_keywords(descriptor.canonical.keywords)) >= 3:
        score += 15
    else:
        missing.append("canonical.keywords")

    if normalize_list(descriptor.canonical.subjects):
        score += 10
    else:
        missing.append("canonical.subjects")

    if normalize_list(descriptor.canonical.actions):
        score += 10
    else:
        missing.append("canonical.actions")

    if normalize_text(descriptor.canonical.setting):
        score += 5
    else:
        missing.append("canonical.setting")

    if _enum_value(descriptor.shot_type) != ShotType.UNKNOWN.value:
        score += 5
    else:
        missing.append("shot_type")

    if _enum_value(descriptor.mood) != MoodType.UNKNOWN.value:
        score += 5
    else:
        missing.append("mood")

    if normalize_text(descriptor.original.summary):
        score += 5
    else:
        missing.append("original.summary")

    return score, missing


# --------------------------------------------------------------------------- #
# Descriptor hash
# --------------------------------------------------------------------------- #
def _hashable_payload(descriptor: FootageDescriptorV2) -> dict[str, Any]:
    canonical = descriptor.canonical
    facets: dict[str, list[str]] = {}
    for key, values in descriptor.facets.items():
        normalized_key = normalize_text(key).lower()
        if not normalized_key:
            continue
        facets[normalized_key] = normalize_keywords(values)

    return {
        "canonical": {
            "visual": normalize_text(canonical.visual),
            "subjects": normalize_list(
                canonical.subjects, lowercase=False, strip_hash=False
            ),
            "actions": normalize_list(canonical.actions, lowercase=False, strip_hash=False),
            "setting": normalize_text(canonical.setting),
            "keywords": normalize_keywords(canonical.keywords),
        },
        "shot_type": _enum_value(descriptor.shot_type),
        "mood": _enum_value(descriptor.mood),
        "facets": facets,
        "topic_tags": normalize_keywords(descriptor.topic_tags),
    }


def compute_descriptor_hash(descriptor: FootageDescriptorV2) -> str:
    """SHA-256 over the index-affecting, normalized fields of a descriptor."""

    payload = json.dumps(
        _hashable_payload(descriptor),
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
# Migration helpers (TDD §4.12)
# --------------------------------------------------------------------------- #
def _fallback_keywords(tags: Iterable[str] | None, title: str) -> list[str]:
    keywords = normalize_keywords(tags)[:15]
    if len(keywords) < 2:
        for token in re.findall(r"[\w\-]+", normalize_text(title).lower()):
            if len(token) < 2 or token in keywords:
                continue
            keywords.append(token)
            if len(keywords) >= 2:
                break
    for filler in ("footage", "clip"):
        if len(keywords) >= 2:
            break
        if filler not in keywords:
            keywords.append(filler)
    return keywords[:15]


def upgrade_metadata_v0_to_descriptor_v2(
    meta: FootageMetadataV0,
    *,
    lang_detector: Callable[[str], str] | None = None,
) -> FootageDescriptorV2:
    """Build a provisional v0.2 descriptor from a v0.1 metadata record.

    The result keeps the user's original text and uses it as a placeholder
    ``canonical``.  The migration script is expected to run the canonicalizer
    afterwards (``canonical_source='auto_translated'``, ``canonical_reviewed``
    false) before indexing.
    """

    detector = lang_detector or detect_language
    detected = detector(f"{meta.title}. {meta.description}")
    lang = "en" if detected == "en" else "vi"

    title = normalize_text(meta.title) or "Untitled footage"
    description = normalize_text(meta.description)
    summary = normalize_text(meta.summary)
    keywords = normalize_keywords(meta.tags)[:15]
    canonical_keywords = _fallback_keywords(meta.tags, title)

    canonical_visual = description
    if len(canonical_visual) < 15:
        canonical_visual = normalize_text(f"{canonical_visual} clip footage placeholder")
    canonical_visual = canonical_visual[:600]

    canonical = CanonicalText(visual=canonical_visual, keywords=canonical_keywords)
    original = OriginalText(
        lang=lang,
        title=title,
        visual=description,
        summary=summary,
        keywords=keywords,
    )

    if lang == "en":
        return FootageDescriptorV2(
            canonical=canonical,
            original=original,
            canonical_source="user",
            canonical_reviewed=True,
        )
    return FootageDescriptorV2(
        canonical=canonical,
        original=original,
        canonical_source="auto_translated",
        canonical_reviewed=False,
    )


def upgrade_query_v0_to_v2(
    query: FootageQueryV0,
    *,
    translator: Callable[[str], str] | None = None,
) -> SceneVisualQueryV2:
    """Upgrade a v0.1 scene query to v0.2.

    ``translator`` is optional and only used when the visual is not English;
    without it the text is carried over untouched (validation will ask the
    Agent/Normalizer to translate it later).
    """

    visual = normalize_text(query.visual)
    if translator is not None and detect_language(visual) != "en":
        visual = normalize_text(translator(visual))

    if len(visual) < _QUERY_MIN_CHARS:
        visual = normalize_text(f"{visual} scene footage")
    visual = visual[:_QUERY_MAX_CHARS]

    return SceneVisualQueryV2(
        visual=visual,
        keywords=normalize_keywords(query.keywords)[:8],
        min_duration_s=query.min_duration_s,
        orientation=query.orientation,
    )


def parse_search_profile(
    topic_config: TopicConfig | SearchProfileV1 | Mapping[str, Any] | None,
) -> SearchProfileV1:
    """Return the typed ``SearchProfileV1`` for a topic.

    Legacy v0.1 ``footage_hints`` dictionaries are preserved verbatim inside
    ``SearchProfileV1.legacy_hints`` so no information is lost.
    """

    if topic_config is None:
        return SearchProfileV1()
    if isinstance(topic_config, SearchProfileV1):
        return topic_config.model_copy(deep=True)

    if isinstance(topic_config, TopicConfig):
        return parse_search_profile(topic_config.footage_hints)

    if isinstance(topic_config, Mapping):
        data = dict(topic_config)
        if not data:
            return SearchProfileV1()
        if "footage_hints" in data:
            return parse_search_profile(data["footage_hints"])
        if data.get("schema_version") == "0.2" or set(data).issubset(
            set(SearchProfileV1.model_fields)
        ):
            try:
                return SearchProfileV1.model_validate(data)
            except Exception:
                return SearchProfileV1(legacy_hints=data)
        return SearchProfileV1(legacy_hints=data)

    raise TypeError(
        "parse_search_profile expects TopicConfig, SearchProfileV1, mapping or None"
    )


__all__ = [
    "LINT_CODES",
    "compute_completeness",
    "compute_descriptor_hash",
    "count_words",
    "detect_language",
    "lint_descriptor",
    "normalize_keywords",
    "normalize_list",
    "normalize_text",
    "parse_search_profile",
    "render_embedding_text",
    "upgrade_metadata_v0_to_descriptor_v2",
    "upgrade_query_v0_to_v2",
    "validate_footage_query",
]