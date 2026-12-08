"""Layer 5 weighted Reciprocal Rank Fusion (TDD §8.5).

.. math::

    \\mathrm{RRF}(d) = \\sum_{l \\in L} \\frac{w_l}{k + \\mathrm{rank}_l(d)},
    \\qquad k = 60

Ranks are 1-based.  When a clip has several index rows (segments in Phase 4)
the best-scoring row wins and its segment is carried forward.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from footage_service.search.retrieval import RetrievalHit

DEFAULT_RRF_K = 60
FUSION_TOP_K = 30
DENSE_WEIGHT = 1.0
DENSE_ALT_WEIGHT = 0.6
SPARSE_EN_WEIGHT = 0.5
SPARSE_ORIG_WEIGHT = 0.3


@dataclass(frozen=True)
class WeightedList:
    name: str
    weight: float
    hits: list[RetrievalHit]


@dataclass
class FusedCandidate:
    footage_id: str
    rrf_score: float = 0.0
    best_row: RetrievalHit | None = None
    segment: tuple[float, float] | None = None
    channel_ranks: dict[str, int] = field(default_factory=dict)
    channel_scores: dict[str, float] = field(default_factory=dict)

    def absorb(self, channel: str, rank: int, hit: RetrievalHit) -> None:
        self.channel_ranks[channel] = rank
        self.channel_scores[channel] = hit.score
        if self.best_row is None:
            self.best_row = hit
        elif hit.kind == "primary" and self.best_row.kind != "primary":
            # A primary row always describes the clip better than a segment.
            self.best_row = hit
            self.segment = None
        elif hit.kind == self.best_row.kind and hit.score > self.best_row.score:
            self.best_row = hit
        if self.best_row is not None and self.best_row.kind == "segment":
            self.segment = self.best_row.segment


def fuse(
    lists: list[WeightedList],
    *,
    k: int = DEFAULT_RRF_K,
    top_k: int = FUSION_TOP_K,
) -> list[FusedCandidate]:
    """Fuse weighted retrieval lists into the top ``top_k`` clips by RRF."""

    merged: dict[str, FusedCandidate] = {}
    for weighted in lists:
        for rank, hit in enumerate(weighted.hits, start=1):
            candidate = merged.get(hit.footage_id)
            if candidate is None:
                candidate = FusedCandidate(footage_id=hit.footage_id)
                merged[hit.footage_id] = candidate
            candidate.absorb(weighted.name, rank, hit)
            candidate.rrf_score += weighted.weight / (k + rank)

    ordered = sorted(
        merged.values(),
        key=lambda item: (-item.rrf_score, item.footage_id),
    )
    return ordered[:top_k]


__all__ = [
    "DEFAULT_RRF_K",
    "DENSE_ALT_WEIGHT",
    "DENSE_WEIGHT",
    "FUSION_TOP_K",
    "SPARSE_EN_WEIGHT",
    "SPARSE_ORIG_WEIGHT",
    "FusedCandidate",
    "WeightedList",
    "fuse",
]