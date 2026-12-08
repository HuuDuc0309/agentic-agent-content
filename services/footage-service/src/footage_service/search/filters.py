"""Layer 2 hard filters for the hybrid footage engine (TDD §8.3).

Every retrieval query starts from the same baseline: the clip must be active,
``items.status='ready'`` and not excluded for this scene.  User chips (shot
types, moods, topic tags, facets, source), strict orientation and the
``0.75 x est_duration_s`` auto-fit rule are layered on top.

Orientation is only a *hard* filter when the caller asks for it explicitly
(``orientation_strict=True`` or a ``strict`` search profile).  Otherwise it is
left to Layer 6 (see :mod:`footage_service.search.boost`) so Edit can still fall
back to crop/fit-blur.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from contracts.api import SearchFilters, SearchRequest
from contracts.enums import FootageStatus, Orientation
from contracts.footage_utils import normalize_text
from contracts.models import SearchProfileV1
from sqlalchemy import ColumnElement, or_

from footage_service.models import FootageItem, IndexRow

AUTO_FIT_RATIO = 0.75
ASPECT_RATIO_ORIENTATION: dict[str, Orientation] = {
    "9:16": Orientation.VERTICAL,
    "16:9": Orientation.HORIZONTAL,
    "1:1": Orientation.SQUARE,
}


@dataclass(frozen=True)
class ResolvedFilters:
    """Normalized filter values shared by retrieval, boost and logging."""

    min_duration_s: float | None
    target_orientation: Orientation | None
    strict_orientation: Orientation | None
    exclude_footage_ids: tuple[str, ...]
    restrict_to_footage_ids: tuple[str, ...] | None
    shot_types: tuple[str, ...]
    moods: tuple[str, ...]
    topic_tags: tuple[str, ...]
    facets: dict[str, tuple[str, ...]]
    source: tuple[str, ...]
    needs_review: bool | None
    metadata_suspect: bool | None

    @property
    def is_filtered(self) -> bool:
        """True when anything beyond the always-on baseline is applied.

        pgvector's iterative scan only needs enabling when the query is
        selective; baseline ``is_active/status`` alone does not count as a
        filter for that decision.
        """

        return bool(
            self.min_duration_s is not None
            or self.strict_orientation is not None
            or self.exclude_footage_ids
            or self.restrict_to_footage_ids is not None
            or self.shot_types
            or self.moods
            or self.topic_tags
            or self.facets
            or self.source
            or self.needs_review is not None
            or self.metadata_suspect is not None
        )

    def as_event_payload(self) -> dict[str, Any]:
        """JSON-safe summary persisted in ``footage.search_events``."""

        return {
            "min_duration_s": self.min_duration_s,
            "target_orientation": _value(self.target_orientation),
            "strict_orientation": _value(self.strict_orientation),
            "exclude_footage_ids": list(self.exclude_footage_ids),
            "restrict_to_footage_ids": (
                None
                if self.restrict_to_footage_ids is None
                else list(self.restrict_to_footage_ids)
            ),
            "shot_types": list(self.shot_types),
            "moods": list(self.moods),
            "topic_tags": list(self.topic_tags),
            "facets": {key: list(values) for key, values in self.facets.items()},
            "source": list(self.source),
            "needs_review": self.needs_review,
            "metadata_suspect": self.metadata_suspect,
        }


def _value(orientation: Orientation | None) -> str | None:
    return orientation.value if orientation is not None else None


def _clean(items: list[Any] | tuple[Any, ...] | None) -> tuple[str, ...]:
    result: list[str] = []
    seen: set[str] = set()
    for item in items or ():
        value = normalize_text(getattr(item, "value", item))
        if not value or value in seen:
            continue
        seen.add(value)
        result.append(value)
    return tuple(result)


def _resolve_min_duration(
    filters: SearchFilters, est_duration_s: float | None
) -> float | None:
    if filters.min_duration_s is not None:
        return filters.min_duration_s
    if filters.allow_short or est_duration_s is None:
        return None
    return round(AUTO_FIT_RATIO * est_duration_s, 6)


def resolve_filters(
    req: SearchRequest,
    search_profile: SearchProfileV1 | None = None,
) -> ResolvedFilters:
    """Resolve a :class:`SearchRequest` into SQL- and boost-ready filters."""

    filters = req.filters

    target = filters.orientation
    if target is None and req.context.aspect_ratio is not None:
        target = ASPECT_RATIO_ORIENTATION.get(req.context.aspect_ratio)

    strict = filters.orientation_strict
    if not strict and search_profile is not None:
        # ``profile='strict'`` in the task maps to the typed, per-topic
        # ``SearchProfileV1.orientation_mode`` field (SearchRequest.profile is
        # probe|verify|manual, so strictness must come from the topic profile).
        strict = search_profile.orientation_mode == "strict"

    facets: dict[str, tuple[str, ...]] = {}
    for key, values in filters.facets.items():
        cleaned_key = normalize_text(key).lower()
        cleaned_values = _clean(values)
        if cleaned_key and cleaned_values:
            facets[cleaned_key] = cleaned_values

    restrict = (
        None
        if filters.restrict_to_footage_ids is None
        else tuple(str(item) for item in filters.restrict_to_footage_ids)
    )

    return ResolvedFilters(
        min_duration_s=_resolve_min_duration(filters, req.context.est_duration_s),
        target_orientation=target,
        strict_orientation=target if strict else None,
        exclude_footage_ids=tuple(str(item) for item in filters.exclude_footage_ids),
        restrict_to_footage_ids=restrict,
        shot_types=_clean(filters.shot_types),
        moods=_clean(filters.moods),
        topic_tags=_clean(filters.topic_tags),
        facets=facets,
        source=_clean(filters.source),
        needs_review=filters.needs_review,
        metadata_suspect=filters.metadata_suspect,
    )


def index_filter_clauses(resolved: ResolvedFilters) -> list[ColumnElement[bool]]:
    """Clauses applied to ``footage.index_rows`` (denormalized columns)."""

    clauses: list[ColumnElement[bool]] = [IndexRow.is_active.is_(True)]
    if resolved.min_duration_s is not None:
        clauses.append(IndexRow.duration_s >= resolved.min_duration_s)
    if resolved.strict_orientation is not None:
        clauses.append(IndexRow.orientation == resolved.strict_orientation.value)
    if resolved.shot_types:
        clauses.append(IndexRow.shot_type.in_(list(resolved.shot_types)))
    if resolved.moods:
        clauses.append(IndexRow.mood.in_(list(resolved.moods)))
    if resolved.topic_tags:
        clauses.append(IndexRow.topic_tags.op("&&")(list(resolved.topic_tags)))
    for key, values in resolved.facets.items():
        clauses.append(
            or_(*(IndexRow.facets.contains({key: [value]}) for value in values))
        )
    if resolved.source:
        clauses.append(IndexRow.source.in_(list(resolved.source)))
    if resolved.exclude_footage_ids:
        clauses.append(IndexRow.footage_id.notin_(list(resolved.exclude_footage_ids)))
    if resolved.restrict_to_footage_ids is not None:
        clauses.append(IndexRow.footage_id.in_(list(resolved.restrict_to_footage_ids)))
    if resolved.needs_review is not None:
        clauses.append(IndexRow.needs_review.is_(resolved.needs_review))
    return clauses


def item_filter_clauses(resolved: ResolvedFilters) -> list[ColumnElement[bool]]:
    """Clauses applied to ``footage.items`` (joined on ``footage_id``)."""

    clauses: list[ColumnElement[bool]] = [
        FootageItem.status == FootageStatus.READY.value,
        FootageItem.is_active.is_(True),
    ]
    if resolved.metadata_suspect is not None:
        clauses.append(FootageItem.metadata_suspect.is_(resolved.metadata_suspect))
    return clauses


def where_clauses(resolved: ResolvedFilters) -> list[ColumnElement[bool]]:
    return [*index_filter_clauses(resolved), *item_filter_clauses(resolved)]


__all__ = [
    "ASPECT_RATIO_ORIENTATION",
    "AUTO_FIT_RATIO",
    "ResolvedFilters",
    "index_filter_clauses",
    "item_filter_clauses",
    "resolve_filters",
    "where_clauses",
]