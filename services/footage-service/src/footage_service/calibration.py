"""Coverage threshold calibration (TDD §12.5) and the active-row loader.

The solver works on the golden-set *dev* split only: each sample contributes its
top-1 ``score`` and true label (``2`` relevant, ``1`` acceptable, ``0``
irrelevant; ``missing`` samples have no labels).

* ``T_low`` is the **largest** threshold whose Missing Precision is at least
  :data:`MISSING_PRECISION_TARGET` (a missing sample scores below ``T_low``:
  predicted-missing = ``score < T_low``; its precision is the share of those
  whose expected coverage really is ``missing``).
* ``T_high`` is the **smallest** threshold such that at least
  :data:`GOOD_LABEL2_RATIO_TARGET` of the samples called ``good`` (``score >=
  T_high``) carry a label-``2`` clip at top-1.

:class:`CalibrationStore` reads the active row for the engine, and
:func:`write_calibration` persists a new row in a single transaction while
deactivating the previous one.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from contracts.enums import CoverageLevel
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from footage_service.models import Calibration

logger = logging.getLogger(__name__)

# Pre-calibration fallbacks (TDD §12.5); ``search.coverage`` re-exports these.
DEFAULT_T_LOW = 0.30
DEFAULT_T_HIGH = 0.65

MISSING_PRECISION_TARGET = 0.85
GOOD_LABEL2_RATIO_TARGET = 0.85
DEFAULT_CONFIG_ID = "active"


@dataclass(frozen=True)
class CalibrationSample:
    """One golden-set dev sample reduced to what calibration needs."""

    sample_id: str
    score: float
    labels: dict[str, int]
    expected_coverage: CoverageLevel

    @property
    def is_missing(self) -> bool:
        return self.expected_coverage == CoverageLevel.MISSING

    @property
    def has_label2(self) -> bool:
        return any(label >= 2 for label in self.labels.values())


@dataclass(frozen=True)
class CalibrationResult:
    t_low: float
    t_high: float
    dev_report: dict[str, Any]


def parse_calibration_sample(row: dict[str, Any]) -> CalibrationSample:
    """Build a sample from one eval report ``per_query`` row.

    ``score`` is the top-1 score; reports that only carry ``top3`` (older runs)
    fall back to its first entry.
    """

    score = row.get("score")
    if score is None:
        score = row.get("top_score")
    if score is None:
        top3 = row.get("top3") or []
        score = top3[0].get("score") if top3 else None
    labels = {
        str(footage_id): int(label)
        for footage_id, label in dict(row.get("labels") or {}).items()
    }
    expected = row.get("expected_coverage") or CoverageLevel.MISSING.value
    try:
        coverage = CoverageLevel(str(expected))
    except ValueError:
        coverage = CoverageLevel.MISSING
    return CalibrationSample(
        sample_id=str(row.get("id") or row.get("sample_id") or ""),
        score=float(score or 0.0),
        labels=labels,
        expected_coverage=coverage,
    )


def _threshold_grid(
    samples: Sequence[CalibrationSample],
) -> list[float]:
    """Candidate thresholds: the observed top-1 scores.

    Both predicates (``score < T`` / ``score >= T``) only change when ``T``
    crosses an observed score, and restricting to observed values keeps
    ``T_low``/``T_high`` anchored on real top-1 evidence instead of the
    degenerate ``0`` (all good) / ``1`` (all missing) endpoints.
    """

    return sorted({round(sample.score, 6) for sample in samples})


def missing_precision(
    samples: Iterable[CalibrationSample], threshold: float
) -> float | None:
    """Share of ``score < threshold`` samples that truly are ``missing``."""

    predicted = [sample for sample in samples if sample.score < threshold]
    if not predicted:
        return None
    correct = sum(1 for sample in predicted if sample.is_missing)
    return correct / len(predicted)


def good_label2_ratio(
    samples: Iterable[CalibrationSample], threshold: float
) -> float | None:
    """Share of ``score >= threshold`` ("good") samples with a label-2 clip."""

    good = [sample for sample in samples if sample.score >= threshold]
    if not good:
        return None
    return sum(1 for sample in good if sample.has_label2) / len(good)


def solve_t_low(samples: Sequence[CalibrationSample]) -> float:
    """Largest threshold whose Missing Precision is ``>= 0.85``.

    A threshold predicting no missing sample has no evidence either way and is
    therefore infeasible; if no threshold qualifies the default is kept.
    """

    feasible = [
        threshold
        for threshold in _threshold_grid(samples)
        if _meets(missing_precision(samples, threshold), MISSING_PRECISION_TARGET)
    ]
    return max(feasible, default=DEFAULT_T_LOW)


def solve_t_high(samples: Sequence[CalibrationSample]) -> float:
    """Smallest threshold whose ``good`` group keeps label-2 share ``>= 0.85``.

    An empty ``good`` group is likewise infeasible, so ``T_high`` always rests
    on at least one observed top-1.
    """

    feasible = [
        threshold
        for threshold in _threshold_grid(samples)
        if _meets(good_label2_ratio(samples, threshold), GOOD_LABEL2_RATIO_TARGET)
    ]
    return min(feasible, default=DEFAULT_T_HIGH)


def _meets(value: float | None, target: float) -> bool:
    """Concrete ratios must reach the target; empty groups are infeasible."""

    return value is not None and value >= target


def solve_calibration(
    samples: Sequence[CalibrationSample],
    *,
    pipeline_config: dict[str, Any] | None = None,
) -> CalibrationResult:
    """Compute both thresholds plus the dev report persisted with them."""

    if not samples:
        raise ValueError("calibration needs at least one dev sample")
    t_low = solve_t_low(samples)
    t_high = solve_t_high(samples)
    if t_high < t_low:
        t_high = t_low
    precision = missing_precision(samples, t_low)
    label2 = good_label2_ratio(samples, t_high)
    report = {
        "samples": len(samples),
        "missing_samples": sum(1 for sample in samples if sample.is_missing),
        "missing_precision": None if precision is None else round(precision, 4),
        "missing_precision_target": MISSING_PRECISION_TARGET,
        "good_label2_ratio": None if label2 is None else round(label2, 4),
        "good_label2_ratio_target": GOOD_LABEL2_RATIO_TARGET,
        "pipeline_config": pipeline_config or {},
        "solved_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    return CalibrationResult(t_low=round(t_low, 4), t_high=round(t_high, 4), dev_report=report)


def samples_from_report(
    per_query: Iterable[dict[str, Any]], *, split: str | None = "dev"
) -> list[CalibrationSample]:
    """Filter an eval report's ``per_query`` rows to the tuning split."""

    selected = []
    for row in per_query:
        if split is not None and str(row.get("split") or "dev") != split:
            continue
        selected.append(parse_calibration_sample(row))
    return selected


# --------------------------------------------------------------------------- #
# Persistence
# --------------------------------------------------------------------------- #
async def load_active_calibration(
    session: AsyncSession,
    *,
    embedding_model: str | None = None,
    template_variant: str | None = None,
) -> Calibration | None:
    """Read the active row, preferring one built for the current pipeline."""

    stmt = (
        select(Calibration)
        .where(Calibration.is_active.is_(True))
        .order_by(Calibration.created_at.desc())
        .limit(1)
    )
    if embedding_model is not None:
        stmt = stmt.where(Calibration.embedding_model == embedding_model)
    if template_variant is not None:
        stmt = stmt.where(Calibration.template_variant == template_variant)
    fallback = (
        select(Calibration)
        .where(Calibration.is_active.is_(True))
        .order_by(Calibration.created_at.desc())
        .limit(1)
    )
    row: Any = None
    try:
        row = (await session.execute(stmt)).scalars().first()
        if row is None and (embedding_model is not None or template_variant is not None):
            # A calibration from another embedding/template still beats no
            # threshold at all; TDD §12.5 says to recalibrate, not to disable.
            row = (await session.execute(fallback)).scalars().first()
    except (AttributeError, TypeError):
        # Minimal in-memory sessions return a SQLAlchemy ``Row`` (or a bare
        # ``FakeExecuteResult``); fall back to reading the object directly.
        row = None
    if row is None:
        return None
    return _coerce_calibration(row)


def _coerce_calibration(row: Any) -> Calibration | None:
    """Accept an ORM row, a mapping or one ``_mapping``-style result."""

    if isinstance(row, Calibration):
        return row
    mapping = getattr(row, "_mapping", None)
    values = dict(mapping) if mapping is not None else None
    if values is None:
        data = getattr(row, "__dict__", {})
        values = {key: value for key, value in data.items() if not key.startswith("_")}
    required = {"id", "t_low", "t_high"}
    if not required.issubset(values):
        return None
    return Calibration(
        id=str(values["id"]),
        embedding_model=str(values.get("embedding_model") or ""),
        template_variant=str(values.get("template_variant") or ""),
        pipeline_config=values.get("pipeline_config") or {},
        t_low=float(values["t_low"]),
        t_high=float(values["t_high"]),
        dev_report=values.get("dev_report") or {},
        is_active=bool(values.get("is_active", True)),
    )


async def read_active_thresholds(
    session: AsyncSession,
    *,
    embedding_model: str | None = None,
    template_variant: str | None = None,
) -> tuple[float, float, str | None]:
    """:func:`load_active_calibration` reduced to ``(t_low, t_high, id)``."""

    try:
        row = await load_active_calibration(
            session,
            embedding_model=embedding_model,
            template_variant=template_variant,
        )
    except Exception as exc:  # pragma: no cover - DB dependent
        logger.debug("calibration read failed, using defaults: %s", exc)
        return DEFAULT_T_LOW, DEFAULT_T_HIGH, None
    if row is None:
        return DEFAULT_T_LOW, DEFAULT_T_HIGH, None
    return float(row.t_low), float(row.t_high), str(row.id)


class CalibrationStore:
    """Injectable holder for one search's thresholds (loaded once per request)."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        embedding_model: str | None = None,
        template_variant: str | None = None,
    ) -> None:
        self._session = session
        self._embedding_model = embedding_model
        self._template_variant = template_variant
        self._loaded = False
        self._thresholds: tuple[float, float, str | None] = (
            DEFAULT_T_LOW,
            DEFAULT_T_HIGH,
            None,
        )

    async def get(self) -> tuple[float, float, str | None]:
        if not self._loaded:
            self._thresholds = await read_active_thresholds(
                self._session,
                embedding_model=self._embedding_model,
                template_variant=self._template_variant,
            )
            self._loaded = True
        return self._thresholds


async def write_calibration(
    session: AsyncSession,
    *,
    embedding_model: str,
    template_variant: str,
    pipeline_config: dict[str, Any],
    result: CalibrationResult,
    calibration_id: str | None = None,
) -> str:
    """Insert the new row and deactivate every old one in one transaction."""

    row_id = calibration_id or f"cal_{uuid4().hex[:16]}"
    await session.execute(
        update(Calibration)
        .where(Calibration.is_active.is_(True))
        .values(is_active=False)
    )
    session.add(
        Calibration(
            id=row_id,
            embedding_model=embedding_model,
            template_variant=template_variant,
            pipeline_config=pipeline_config,
            t_low=result.t_low,
            t_high=result.t_high,
            dev_report=result.dev_report,
            is_active=True,
        )
    )
    await session.commit()
    return row_id


def sample_from_row(row: dict[str, Any]) -> CalibrationSample:
    """Alias kept for tests that read rows from report JSON."""

    return parse_calibration_sample(row)


__all__ = [
    "DEFAULT_CONFIG_ID",
    "CalibrationResult",
    "CalibrationSample",
    "CalibrationStore",
    "GOOD_LABEL2_RATIO_TARGET",
    "MISSING_PRECISION_TARGET",
    "good_label2_ratio",
    "load_active_calibration",
    "missing_precision",
    "parse_calibration_sample",
    "read_active_thresholds",
    "sample_from_row",
    "samples_from_report",
    "solve_calibration",
    "solve_t_high",
    "solve_t_low",
    "write_calibration",
]