"""Layer 10 cross-scene assignment (TDD §8.10).

Only batch paths (``search_batch(assign=True)`` — probe and script prefetch)
run this layer.  Without it, several scenes that share a query all propose the
same clip as top-1 even when the library holds other clips that are just as
good.

The solver builds a cost matrix of ``-score`` over the union of each scene's
top-5 candidates and solves it with
:func:`scipy.optimize.linear_sum_assignment`.  When there are fewer unique
candidates than scenes (or a single clip is the only good match), every
candidate is duplicated into extra columns; the 2nd+ copy costs
:data:`REUSE_PENALTY` × its score so the solver only repeats a clip when it is
still better than the alternatives.

After solving, a clip assigned to more than one scene keeps its full score in
the earliest scene (script order); later scenes get ``score × 0.7`` and the
``reused_in_script`` flag.  The assigned clip is moved to index ``0`` of its
scene's list; the remaining candidates keep their relative order so the user
can still pick something else (TDD §8.10).
"""

from __future__ import annotations

from contracts.api import Candidate, SearchResult
from scipy.optimize import linear_sum_assignment

ASSIGN_TOP_K = 5
REUSE_PENALTY = 0.7
REUSED_FLAG = "reused_in_script"
# Any real candidate cost is in [-1, 0]; this marks "not in the scene's top-k".
_INFEASIBLE = 1e6


def _unique_candidate_ids(results: list[SearchResult], top_k: int) -> list[str]:
    """Union of each scene's top-``top_k`` footage ids, first-seen order."""

    unique: list[str] = []
    seen: set[str] = set()
    for result in results:
        for candidate in result.candidates[:top_k]:
            if candidate.footage_id not in seen:
                seen.add(candidate.footage_id)
                unique.append(candidate.footage_id)
    return unique


def _assign_rows(results: list[SearchResult], top_k: int) -> dict[int, str]:
    """Solve the linear assignment and map scene row -> footage id."""

    unique_ids = _unique_candidate_ids(results, top_k)
    if not unique_ids:
        return {}

    # Every unique clip is duplicated once per scene so a scene can always be
    # matched even when only one clip is good (TDD §8.10).
    copies = len(results)
    columns: list[tuple[str, int]] = [
        (footage_id, copy)
        for footage_id in unique_ids
        for copy in range(copies)
    ]

    cost: list[list[float]] = [[_INFEASIBLE] * len(columns) for _ in results]
    for row, result in enumerate(results):
        scores = {
            candidate.footage_id: float(candidate.score)
            for candidate in result.candidates[:top_k]
        }
        for column, (footage_id, copy) in enumerate(columns):
            score = scores.get(footage_id)
            if score is None:
                continue
            factor = 1.0 if copy == 0 else REUSE_PENALTY
            cost[row][column] = -(score * factor)

    row_indices, column_indices = linear_sum_assignment(cost)
    return {
        int(row): columns[int(column)][0]
        for row, column in zip(row_indices, column_indices, strict=True)
    }


def _move_to_front(candidates: list[Candidate], footage_id: str) -> Candidate | None:
    """Remove the assigned candidate from ``candidates`` and return it."""

    for index, candidate in enumerate(candidates):
        if candidate.footage_id == footage_id:
            return candidates.pop(index)
    return None


def _mark_reused(candidate: Candidate) -> Candidate:
    flags = list(candidate.flags)
    if REUSED_FLAG not in flags:
        flags.append(REUSED_FLAG)
    return candidate.model_copy(
        update={
            "score": round(candidate.score * REUSE_PENALTY, 6),
            "flags": flags,
        }
    )


def assign_results(
    results: list[SearchResult], *, top_k: int = ASSIGN_TOP_K
) -> list[SearchResult]:
    """Apply cross-scene assignment to a batch of per-scene results.

    Returns new :class:`SearchResult` objects; input results are not mutated.
    A single-scene batch is returned unchanged (nothing to choreograph).
    """

    if len(results) < 2:
        return list(results)

    assigned = _assign_rows(results, top_k)
    if not assigned:
        return list(results)

    reused_ids: set[str] = set()
    updated: list[SearchResult] = []
    for row, result in enumerate(results):
        footage_id = assigned.get(row)
        candidates = list(result.candidates)
        moved = _move_to_front(candidates, footage_id) if footage_id is not None else None
        if moved is None:
            updated.append(result)
            continue
        candidate = moved
        if footage_id in reused_ids:
            candidate = _mark_reused(candidate)
        reused_ids.add(footage_id)
        candidates.insert(0, candidate)
        updated.append(result.model_copy(update={"candidates": candidates}))
    return updated


__all__ = [
    "ASSIGN_TOP_K",
    "REUSE_PENALTY",
    "REUSED_FLAG",
    "assign_results",
]