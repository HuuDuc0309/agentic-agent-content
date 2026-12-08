"""Hybrid footage search package (MVP 2, TDD §8) and engine factory.

Layers:
    2. :mod:`footage_service.search.filters`      hard-filter clauses
    4. :mod:`footage_service.search.retrieval`    dense + sparse candidates
    5. :mod:`footage_service.search.fusion`       weighted RRF
    6. :mod:`footage_service.search.boost`        boost / penalty factors
    engine: :mod:`footage_service.search.hybrid_engine` with the legacy
    :mod:`footage_service.search.v0_adapter` kept as the safe fallback.

``footage_service.search`` is also the compatibility surface for the MVP 1
module of the same name: :data:`FootageSearchEngine` aliases
:class:`SearchV0Adapter` and :func:`build_engine` selects the implementation
from ``ENGINE_IMPL=v0|hybrid``.
"""

from __future__ import annotations

from contracts.api import FootageBatchSearchRequest
from sqlalchemy.ext.asyncio import AsyncSession

from footage_service.config import Settings, get_settings
from footage_service.providers.embedding import HttpEmbeddingProvider
from footage_service.s3 import S3Storage
from footage_service.search.filters import ResolvedFilters, resolve_filters
from footage_service.search.fusion import WeightedList, fuse
from footage_service.search.hybrid_engine import (
    HybridFootageEngine,
    HybridSearchDependencies,
)
from footage_service.search.v0_adapter import (
    GOOD_COVERAGE_THRESHOLD,
    SearchV0Adapter,
    classify_coverage,
    compute_candidate_score,
    extract_query_tokens,
    extract_tokens,
)

# Backward-compatible alias for the MVP 1 class name.
FootageSearchEngine = SearchV0Adapter
EngineLike = SearchV0Adapter | HybridFootageEngine


def build_engine(
    *,
    session: AsyncSession,
    s3: S3Storage,
    settings: Settings | None = None,
) -> EngineLike:
    """Build the engine selected by ``ENGINE_IMPL`` (default ``hybrid``)."""

    resolved_settings = settings or get_settings()
    if resolved_settings.engine_impl.strip().lower() == "v0":
        return SearchV0Adapter(session=session, s3=s3)
    return HybridFootageEngine(
        HybridSearchDependencies(
            session=session,
            settings=resolved_settings,
            embedding=HttpEmbeddingProvider(resolved_settings),
            s3=s3,
        )
    )


def is_v0_request(payload: object) -> bool:
    """True when a search payload is the v0.1 batch shape."""

    return isinstance(payload, FootageBatchSearchRequest)


__all__ = [
    "GOOD_COVERAGE_THRESHOLD",
    "EngineLike",
    "FootageSearchEngine",
    "HybridFootageEngine",
    "ResolvedFilters",
    "SearchV0Adapter",
    "WeightedList",
    "build_engine",
    "classify_coverage",
    "compute_candidate_score",
    "extract_query_tokens",
    "extract_tokens",
    "fuse",
    "is_v0_request",
    "resolve_filters",
]