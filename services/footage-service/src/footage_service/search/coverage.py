"""Layer 11 coverage, ``missing_terms`` and the Vietnamese ``why_weak`` (TDD §8.11).

Two calibrated thresholds decide whether the library really holds a clip for a
scene:

* with verdicts (Rerank B / Visual verify ran): top-1 ``match`` is ``good``;
  every top-5 candidate ``mismatch`` *and* a top-1 score below ``T_high`` is
  ``missing``; anything else is ``weak``.
* without verdicts (``probe`` or ``ENABLE_RERANK_B=false``): a top-1 score at
  or above ``T_high`` is ``good``, below ``T_low`` is ``missing``, the rest is
  ``weak``.  An empty candidate list is always ``missing``.

``missing_terms`` answers "which query concepts does the library not contain at
all?" with exactly one SQL statement over ``footage.index_rows.tsv_en``; no LLM
is involved (TDD §8.11).  :func:`format_why_weak_vi` turns that list into the
short Vietnamese sentence consumed by ``probe_footage`` (TDD §10.2).

``T_low``/``T_high`` are read from ``footage.calibration`` by the engine; the
defaults live in :mod:`footage_service.calibration` and only apply before the
first ``make calibrate-footage`` run.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from contracts.api import Candidate
from contracts.enums import CoverageLevel, VerdictType
from contracts.footage_utils import normalize_list, normalize_text
from contracts.models import SceneVisualQueryV2
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from footage_service.calibration import DEFAULT_T_HIGH, DEFAULT_T_LOW
from footage_service.text_prep import tokenize

logger = logging.getLogger(__name__)

# TDD §8.11 reads verdicts from the top-5 only.
VERDICT_TOP_N = 5
# ``why_weak`` stays a single short sentence; five concepts is already long.
WHY_WEAK_TERM_LIMIT = 5

# One statement for every term: ``jsonb_array_elements_text`` yields
# ``(term, ordinality)`` and ``NOT EXISTS`` checks the active primary rows.
_MISSING_TERMS_SQL = text(
    """
    SELECT t.term
    FROM jsonb_array_elements_text(CAST(CAST(:terms AS text) AS jsonb))
         WITH ORDINALITY AS t(term, ord)
    WHERE NOT EXISTS (
        SELECT 1
        FROM footage.index_rows AS ir
        WHERE ir.is_active IS TRUE
          AND ir.kind = 'primary'
          AND ir.tsv_en @@ plainto_tsquery('english', t.term)
          AND (
              CAST(:has_restrict AS boolean) = FALSE
              OR ir.footage_id IN (
                  SELECT jsonb_array_elements_text(
                      CAST(CAST(:restrict_ids AS text) AS jsonb)
                  )
              )
          )
    )
    ORDER BY t.ord
    """
)


def _has_verdicts(candidates: list[Candidate]) -> bool:
    """True when a verdict stage (Layer 8/9) actually labeled a top-5 clip."""

    return any(
        candidate.verdict != VerdictType.UNVERIFIED
        for candidate in candidates[:VERDICT_TOP_N]
    )


def classify_coverage(
    candidates: list[Candidate],
    t_low: float = DEFAULT_T_LOW,
    t_high: float = DEFAULT_T_HIGH,
) -> CoverageLevel:
    """Layer 11 coverage exactly as the TDD §8.11 table defines it."""

    if not candidates:
        return CoverageLevel.MISSING

    top1 = candidates[0]
    if _has_verdicts(candidates):
        if top1.verdict == VerdictType.MATCH:
            return CoverageLevel.GOOD
        head = candidates[:VERDICT_TOP_N]
        if (
            all(candidate.verdict == VerdictType.MISMATCH for candidate in head)
            and top1.score < t_high
        ):
            return CoverageLevel.MISSING
        return CoverageLevel.WEAK

    if top1.score >= t_high:
        return CoverageLevel.GOOD
    if top1.score < t_low:
        return CoverageLevel.MISSING
    return CoverageLevel.WEAK


def query_terms(parsed_query: SceneVisualQueryV2) -> list[str]:
    """``subjects + must_have + keywords`` in contract order, de-duplicated."""

    combined = normalize_list(
        [*parsed_query.subjects, *parsed_query.must_have, *parsed_query.keywords],
        lowercase=False,
    )
    return [term for term in combined if tokenize(term)]


def _row_value(row: Any, index: int = 0) -> Any:
    if isinstance(row, (tuple, list)):
        return row[index] if index < len(row) else None
    mapping = getattr(row, "_mapping", None)
    if mapping is not None:
        try:
            return mapping["term"]
        except (KeyError, TypeError):  # pragma: no cover - defensive
            return None
    return getattr(row, "term", None)


async def compute_missing_terms(
    session: AsyncSession,
    parsed_query: SceneVisualQueryV2,
    restrict_to_footage_ids: list[str] | tuple[str, ...] | None = None,
) -> list[str]:
    """Terms of ``parsed_query`` that zero active clips match (one SQL, no LLM).

    ``restrict_to_footage_ids`` mirrors the golden-set snapshot filter: when it
    is set, only those clips count towards "the library has this concept".
    """

    terms = query_terms(parsed_query)
    if not terms:
        return []
    restrict = [str(item) for item in restrict_to_footage_ids or () if str(item)]
    result = await session.execute(
        _MISSING_TERMS_SQL,
        {
            "terms": json.dumps(terms, ensure_ascii=False),
            "has_restrict": bool(restrict),
            "restrict_ids": json.dumps(restrict, ensure_ascii=False),
        },
    )
    missing: list[str] = []
    seen: set[str] = set()
    for row in _rows(result):
        term = _row_value(row)
        value = normalize_text(term or "")
        if not value or value.casefold() in seen:
            continue
        seen.add(value.casefold())
        missing.append(value)
    return missing


def _rows(result: Any) -> list[Any]:
    """Materialize an execute result, tolerating ``AsyncResult``/``Row`` shapes."""

    all_rows = getattr(result, "all", None)
    return list(all_rows()) if callable(all_rows) else list(result or ())


def _join_terms(terms: list[str]) -> str:
    return ", ".join(terms[:WHY_WEAK_TERM_LIMIT])


def _normalized_terms(items: list[str]) -> list[str]:
    """Trim, drop empties and de-duplicate case-insensitively, keeping order."""

    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        value = normalize_text(item)
        if not value or value.casefold() in seen:
            continue
        seen.add(value.casefold())
        result.append(value)
    return result


def format_why_weak_vi(
    missing_terms: list[str],
    parsed_query: SceneVisualQueryV2 | None,
    coverage: CoverageLevel,
) -> str:
    """One short Vietnamese sentence naming what the library does/does not hold."""

    if coverage == CoverageLevel.GOOD:
        return ""

    missing = _normalized_terms(list(missing_terms))
    missing_keys = {term.casefold() for term in missing}

    present = _normalized_terms(
        [
            term
            for term in (query_terms(parsed_query) if parsed_query is not None else [])
            if term.casefold() not in missing_keys
        ]
    )

    if missing and present:
        return (
            f"Kho có clip cho {_join_terms(present)} "
            f"nhưng chưa có clip cho {_join_terms(missing)}."
        )
    if missing:
        return f"Kho chưa có clip nào cho {_join_terms(missing)}."
    if parsed_query is not None and present:
        return (
            f"Kho có clip cho {_join_terms(present)} nhưng chưa có clip thật sự khớp "
            "với cảnh này."
        )
    if coverage == CoverageLevel.MISSING:
        return "Kho không có clip nào đủ gần với cảnh này."
    return "Kho chỉ có clip gần đúng, chưa thật sự khớp với cảnh này."


__all__ = [
    "DEFAULT_T_HIGH",
    "DEFAULT_T_LOW",
    "VERDICT_TOP_N",
    "WHY_WEAK_TERM_LIMIT",
    "classify_coverage",
    "compute_missing_terms",
    "format_why_weak_vi",
    "query_terms",
]