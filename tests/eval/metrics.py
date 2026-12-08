"""Pure-Python retrieval metrics for the footage eval harness (TDD §12.3).

Label convention (TDD §12.2): ``2`` relevant, ``1`` acceptable, ``0`` irrelevant.
A clip is "correct" when its label is ``>= 1``. Queries whose
``expected_coverage`` is ``missing`` are excluded from the ranking metrics
(Hit@k, MRR@5, nDCG@5) because they have no correct clip by definition.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

COVERAGE_LEVELS: tuple[str, ...] = ("good", "weak", "missing")

MISSING = "missing"


def _is_scored(expected_coverage: str) -> bool:
    return expected_coverage != MISSING


def _label(labels: Mapping[str, int], footage_id: str) -> int:
    return int(labels.get(footage_id, 0))


def hit_at_k(
    ranked_ids: Sequence[str],
    labels: Mapping[str, int],
    k: int,
    *,
    expected_coverage: str = "good",
) -> float | None:
    """1.0 when a clip labeled ``>= 1`` appears in the top ``k``, else 0.0.

    Returns ``None`` for ``missing`` samples, which are excluded from Hit@k.
    """
    if not _is_scored(expected_coverage):
        return None
    if k <= 0:
        return 0.0
    return 1.0 if any(_label(labels, fid) >= 1 for fid in ranked_ids[:k]) else 0.0


def mrr_at_5(
    ranked_ids: Sequence[str],
    labels: Mapping[str, int],
    *,
    expected_coverage: str = "good",
) -> float | None:
    """Reciprocal rank of the first clip labeled ``>= 1`` within the top 5.

    0.0 when none qualifies. ``None`` for ``missing`` samples.
    """
    if not _is_scored(expected_coverage):
        return None
    for rank, footage_id in enumerate(ranked_ids[:5], start=1):
        if _label(labels, footage_id) >= 1:
            return 1.0 / rank
    return 0.0


def ndcg_at_5(
    ranked_ids: Sequence[str],
    labels: Mapping[str, int],
    *,
    expected_coverage: str = "good",
) -> float | None:
    """nDCG@5 with gain equal to the raw label (0, 1 or 2).

    Discount is ``1 / log2(rank + 1)``. ``None`` for ``missing`` samples and
    for samples whose ideal DCG is 0 (nothing relevant to rank).
    """
    if not _is_scored(expected_coverage):
        return None

    def dcg(gains: Sequence[int]) -> float:
        return sum(gain / math.log2(rank + 1) for rank, gain in enumerate(gains, start=1))

    actual = dcg([_label(labels, fid) for fid in ranked_ids[:5]])
    ideal_gains = sorted((g for g in labels.values() if g > 0), reverse=True)[:5]
    ideal = dcg(ideal_gains)
    if ideal == 0.0:
        return None
    return actual / ideal


def missing_recall_precision(
    preds: Sequence[str],
    expected: Sequence[str],
) -> dict[str, float | None]:
    """Missing Recall and Missing Precision (TDD §1).

    Recall: of the queries truly ``missing``, the fraction predicted
    ``missing``. Precision: of the queries predicted ``missing``, the fraction
    truly ``missing``. Either is ``None`` when its denominator is 0.
    """
    if len(preds) != len(expected):
        raise ValueError(
            f"preds and expected must have the same length, got {len(preds)} and {len(expected)}"
        )
    true_missing = [pred for pred, exp in zip(preds, expected, strict=True) if exp == MISSING]
    predicted_missing = [exp for pred, exp in zip(preds, expected, strict=True) if pred == MISSING]

    recall = (
        sum(pred == MISSING for pred in true_missing) / len(true_missing)
        if true_missing
        else None
    )
    precision = (
        sum(exp == MISSING for exp in predicted_missing) / len(predicted_missing)
        if predicted_missing
        else None
    )
    return {"recall": recall, "precision": precision}


def coverage_confusion_matrix(
    preds: Sequence[str],
    expected: Sequence[str],
) -> dict[str, dict[str, int]]:
    """3x3 confusion matrix over ``good``, ``weak``, ``missing``.

    Rows are the expected coverage, columns the predicted coverage.
    Predictions outside the three levels are counted in an ``other`` column.
    """
    if len(preds) != len(expected):
        raise ValueError(
            f"preds and expected must have the same length, got {len(preds)} and {len(expected)}"
        )
    columns = (*COVERAGE_LEVELS, "other")
    matrix = {level: dict.fromkeys(columns, 0) for level in COVERAGE_LEVELS}
    for pred, exp in zip(preds, expected, strict=True):
        if exp not in matrix:
            raise ValueError(f"expected coverage must be one of {COVERAGE_LEVELS}, got {exp!r}")
        column = pred if pred in COVERAGE_LEVELS else "other"
        matrix[exp][column] += 1
    return matrix


def percentile(latencies_ms: Sequence[float], p: float) -> float | None:
    """Linear-interpolated percentile of latencies, ``p`` in ``[0, 100]``.

    ``None`` for an empty sample. ``p=50`` and ``p=95`` are the p50/p95 the
    harness reports per profile (TDD §12.3).
    """
    if not 0.0 <= p <= 100.0:
        raise ValueError(f"p must be between 0 and 100, got {p}")
    if not latencies_ms:
        return None
    ordered = sorted(float(value) for value in latencies_ms)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * (p / 100.0)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return ordered[low]
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def mean(values: Sequence[float | None]) -> float | None:
    """Mean of the non-``None`` values, or ``None`` when none qualify."""
    present = [value for value in values if value is not None]
    if not present:
        return None
    return sum(present) / len(present)
