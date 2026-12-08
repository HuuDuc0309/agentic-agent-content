"""Layer 10 cross-scene Hungarian assignment (T3-FT-02, TDD §8.10, §13).

Covers the checklist behaviours:

* three scenes with the same query over a library holding at least three good
  clips end up with three different top-1 clips;
* three scenes but a single good clip in the library: that clip repeats with a
  ``0.7`` score penalty and the ``reused_in_script`` flag;
* ``assign=False`` leaves the per-scene ordering untouched.

The engine is exercised against the in-memory session from
``test_hybrid_search`` so no live Postgres is required.
"""

from __future__ import annotations

import pytest
from contracts.api import (
    Candidate,
    SearchContext,
    SearchFilters,
    SearchRequest,
    SearchResult,
)
from contracts.enums import CoverageLevel
from test_hybrid_search import (
    QUERY,
    EngineSession,
    _add_clip,
    _engine,
)

from footage_service.search.assignment import REUSE_PENALTY, REUSED_FLAG, assign_results


def _scene_request(scene_id: str, *, top_k: int = 5) -> SearchRequest:
    return SearchRequest(
        mode="structured",
        query=QUERY,
        context=SearchContext(project_id="p1", scene_id=scene_id, est_duration_s=6.0),
        filters=SearchFilters(),
        top_k=top_k,
    )


def _batch(session: EngineSession, scene_ids: list[str]):
    engine, _ = _engine(session)
    reqs = [_scene_request(scene_id) for scene_id in scene_ids]
    return engine, reqs


# --------------------------------------------------------------------------- #
# Library with enough good clips: distinct top-1 per scene
# --------------------------------------------------------------------------- #
async def test_three_scenes_get_distinct_top1_with_three_good_clips() -> None:
    session = EngineSession()
    for footage_id in ("ft_a", "ft_b", "ft_c", "ft_d", "ft_e"):
        _add_clip(session, footage_id)
    engine, reqs = _batch(session, ["s0", "s1", "s2"])

    results = await engine.search_batch(reqs, assign=True)

    assert isinstance(results, list)
    assert len(results) == 3
    top1 = [result.candidates[0].footage_id for result in results]
    assert len(set(top1)) == 3
    # Every scene still carries its full top-5 so users can pick another clip.
    assert all(len(result.candidates) == 5 for result in results)
    # Fresh (non-duplicate) assignments keep the original score and no flag.
    for result in results:
        assert REUSED_FLAG not in result.candidates[0].flags


async def test_assign_false_leaves_ordering_untouched() -> None:
    session = EngineSession()
    for footage_id in ("ft_a", "ft_b", "ft_c", "ft_d", "ft_e"):
        _add_clip(session, footage_id)
    engine, reqs = _batch(session, ["s0", "s1", "s2"])

    with_assign = await engine.search_batch(reqs, assign=True)
    without_assign = await engine.search_batch(reqs, assign=False)

    assert isinstance(with_assign, list) and isinstance(without_assign, list)
    # Without assignment every scene (same query, same fake scores) proposes
    # the same top-1 clip, in the engine's deterministic per-scene order.
    baseline_top1 = {
        tuple(candidate.footage_id for candidate in result.candidates)
        for result in without_assign
    }
    assert len(baseline_top1) == 1  # identical ordering across the three scenes
    assert [result.candidates[0].footage_id for result in without_assign] == [
        without_assign[0].candidates[0].footage_id
    ] * 3
    # With assignment the orderings diverge.
    assert len({result.candidates[0].footage_id for result in with_assign}) == 3


# --------------------------------------------------------------------------- #
# Library with a single good clip: repeat + penalty + flag
# --------------------------------------------------------------------------- #
async def test_single_good_clip_repeats_with_penalty_and_flag() -> None:
    session = EngineSession()
    _add_clip(session, "ft_only")
    engine, reqs = _batch(session, ["s0", "s1", "s2"])

    results = await engine.search_batch(reqs, assign=True)

    assert isinstance(results, list)
    assert all(result.candidates for result in results)
    top = [result.candidates[0] for result in results]
    assert {candidate.footage_id for candidate in top} == {"ft_only"}

    # First scene keeps the full score; later scenes repeat it, penalised.
    assert REUSED_FLAG not in top[0].flags
    for candidate in top[1:]:
        assert REUSED_FLAG in candidate.flags
    assert top[0].score == pytest.approx(1.0)
    for candidate in top[1:]:
        assert candidate.score == pytest.approx(round(1.0 * REUSE_PENALTY, 6))


# --------------------------------------------------------------------------- #
# Pure assignment helper
# --------------------------------------------------------------------------- #
def _result(request_id: str, scores: dict[str, float]) -> SearchResult:
    candidates = [
        Candidate(footage_id=footage_id, score=score)
        for footage_id, score in scores.items()
    ]
    return SearchResult(
        request_id=request_id,
        coverage=CoverageLevel.GOOD,
        candidates=candidates,
        latency_ms=1,
        index_epoch=0,
    )


def test_assign_results_duplicates_shared_clip_across_rows() -> None:
    results = [
        _result("r0", {"ft_x": 0.9, "ft_y": 0.8}),
        _result("r1", {"ft_x": 0.9, "ft_y": 0.8}),
    ]

    assigned = assign_results(results)  # type: ignore[arg-type]

    # Two distinct clips and two scenes -> each scene gets a different top-1.
    top1 = [item.candidates[0].footage_id for item in assigned]
    assert len(set(top1)) == 2
    assert set(top1) == {"ft_x", "ft_y"}
    assert all(REUSED_FLAG not in item.candidates[0].flags for item in assigned)
    # The rest of the ordering is preserved behind the assigned clip.
    assert [c.footage_id for c in assigned[0].candidates[1:]] == [
        c.footage_id for c in assigned[0].candidates if c.footage_id != top1[0]
    ]


def test_assign_results_preserves_remaining_order_and_copy_semantics() -> None:
    original = _result("r0", {"ft_a": 0.5, "ft_b": 0.9, "ft_c": 0.7})

    assigned = assign_results([original])  # type: ignore[arg-type]

    # A single-scene batch is returned unchanged (nothing to choreograph) and
    # input candidates are not mutated.
    assert assigned == [original]
    assert [c.footage_id for c in original.candidates] == ["ft_a", "ft_b", "ft_c"]  # type: ignore[attr-defined]