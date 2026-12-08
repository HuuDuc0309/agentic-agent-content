"""Unit tests for the hybrid search core (T1-FT-04): layers 2, 5 and 6."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from contracts.api import (
    FootageBatchSearchRequest,
    SearchContext,
    SearchFilters,
    SearchRequest,
)
from contracts.enums import MoodType, Orientation, ShotType
from contracts.models import FootageMetadataV0, SceneVisualQueryV2, SearchProfileV1

from footage_service.models import FootageItem, IndexRow
from footage_service.search import (
    FootageSearchEngine,
    SearchV0Adapter,
    build_engine,
    classify_coverage,
    extract_tokens,
)
from footage_service.search import boost as boost_mod
from footage_service.search import filters as filter_mod
from footage_service.search.fusion import WeightedList, fuse
from footage_service.search.retrieval import RetrievalHit

QUERY = SceneVisualQueryV2(
    visual="Close-up of a hand plugging a charger into a smartphone.",
    subjects=["hand", "smartphone"],
    actions=["plugging in"],
    keywords=["charger", "phone"],
)


def _request(**overrides) -> SearchRequest:
    base = {
        "mode": "structured",
        "query": QUERY,
        "context": SearchContext(project_id="p1", scene_id="s1", est_duration_s=6.0),
    }
    base.update(overrides)
    return SearchRequest(**base)


# --------------------------------------------------------------------------- #
# Layer 2: filters
# --------------------------------------------------------------------------- #
def test_auto_fit_min_duration_and_overrides() -> None:
    resolved = filter_mod.resolve_filters(_request())
    assert resolved.min_duration_s == pytest.approx(4.5)  # 0.75 * 6.0

    # allow_short disables the auto-fit rule
    short_ok = filter_mod.resolve_filters(
        _request(filters=SearchFilters(allow_short=True))
    )
    assert short_ok.min_duration_s is None

    # explicit min_duration_s wins over the auto-fit rule
    explicit = filter_mod.resolve_filters(
        _request(filters=SearchFilters(min_duration_s=9.0))
    )
    assert explicit.min_duration_s == 9.0


def test_orientation_is_soft_unless_strict_or_profile() -> None:
    soft = filter_mod.resolve_filters(
        _request(filters=SearchFilters(orientation=Orientation.VERTICAL))
    )
    assert soft.target_orientation is Orientation.VERTICAL
    assert soft.strict_orientation is None

    strict = filter_mod.resolve_filters(
        _request(
            filters=SearchFilters(
                orientation=Orientation.VERTICAL, orientation_strict=True
            )
        )
    )
    assert strict.strict_orientation is Orientation.VERTICAL

    profile = SearchProfileV1(orientation_mode="strict")
    via_profile = filter_mod.resolve_filters(
        _request(filters=SearchFilters(orientation=Orientation.HORIZONTAL)),
        profile,
    )
    assert via_profile.strict_orientation is Orientation.HORIZONTAL


def test_aspect_ratio_supplies_target_orientation() -> None:
    resolved = filter_mod.resolve_filters(
        _request(context=SearchContext(aspect_ratio="9:16"))
    )
    assert resolved.target_orientation is Orientation.VERTICAL
    assert resolved.strict_orientation is None


def test_chip_and_exclusion_clauses() -> None:
    resolved = filter_mod.resolve_filters(
        _request(
            filters=SearchFilters(
                shot_types=[ShotType.CLOSE_UP],
                moods=[MoodType.CALM],
                topic_tags=["tech"],
                facets={"color": ["black"]},
                source=["library"],
                exclude_footage_ids=["ft_bad"],
                restrict_to_footage_ids=["ft_a", "ft_b"],
            )
        )
    )
    assert resolved.shot_types == ("close_up",)
    assert resolved.moods == ("calm",)
    assert resolved.exclude_footage_ids == ("ft_bad",)
    assert resolved.restrict_to_footage_ids == ("ft_a", "ft_b")
    assert resolved.is_filtered is True

    # SQL is always baseline-filtered on readiness/activity.
    index_sql = " ".join(
        str(clause.compile(compile_kwargs={"literal_binds": False}))
        for clause in filter_mod.index_filter_clauses(resolved)
    )
    item_sql = " ".join(
        str(clause.compile(compile_kwargs={"literal_binds": False}))
        for clause in filter_mod.item_filter_clauses(resolved)
    )
    assert "index_rows.is_active IS true" in index_sql
    assert "index_rows.duration_s >=" in index_sql
    assert "index_rows.shot_type IN" in index_sql
    assert "index_rows.mood IN" in index_sql
    assert "index_rows.topic_tags &&" in index_sql
    assert "index_rows.facets @>" in index_sql
    assert "index_rows.source IN" in index_sql
    assert "index_rows.footage_id NOT IN" in index_sql
    assert "index_rows.footage_id IN" in index_sql
    assert "items.status =" in item_sql
    assert "items.is_active IS true" in item_sql


def test_allow_short_with_explicit_min_duration_still_filters() -> None:
    resolved = filter_mod.resolve_filters(
        _request(filters=SearchFilters(allow_short=True, min_duration_s=3.0))
    )
    assert resolved.min_duration_s == 3.0


# --------------------------------------------------------------------------- #
# Layer 5: RRF
# --------------------------------------------------------------------------- #
def test_weighted_rrf_formula_and_tie_break() -> None:
    dense = WeightedList(
        name="dense",
        weight=1.0,
        hits=[
            RetrievalHit("ft_a", 0.9, row_id="r1"),
            RetrievalHit("ft_b", 0.8, row_id="r2"),
        ],
    )
    sparse = WeightedList(
        name="sparse_en",
        weight=0.5,
        hits=[
            RetrievalHit("ft_b", 0.4, row_id="r2"),
            RetrievalHit("ft_c", 0.3, row_id="r3"),
        ],
    )

    fused = fuse([dense, sparse], k=60)
    by_id = {item.footage_id: item for item in fused}

    assert by_id["ft_a"].rrf_score == pytest.approx(1.0 / 61)
    assert by_id["ft_b"].rrf_score == pytest.approx(1.0 / 62 + 0.5 / 61)
    assert by_id["ft_c"].rrf_score == pytest.approx(0.5 / 62)
    assert [item.footage_id for item in fused] == ["ft_b", "ft_a", "ft_c"]
    assert by_id["ft_b"].channel_ranks == {"dense": 2, "sparse_en": 1}


def test_fuse_keeps_best_row_and_segment() -> None:
    primary = WeightedList(
        "dense", 1.0, [RetrievalHit("ft_a", 0.5, row_id="p", kind="primary")]
    )
    segment = WeightedList(
        "sparse_en",
        0.5,
        [
            RetrievalHit(
                "ft_a",
                0.9,
                row_id="s",
                kind="segment",
                segment_start_s=1.0,
                segment_end_s=3.0,
            )
        ],
    )
    fused = fuse([primary, segment])
    assert fused[0].best_row is not None
    assert fused[0].best_row.kind == "primary"
    assert fused[0].segment is None


# --------------------------------------------------------------------------- #
# Layer 6: boost / penalty
# --------------------------------------------------------------------------- #
def _facts(**overrides) -> boost_mod.ClipFacts:
    base = {
        "footage_id": "ft_a",
        "shot_type": "close_up",
        "mood": "calm",
        "orientation": "vertical",
        "duration_s": 10.0,
        "topic_tags": ("tech",),
        "embedding_text": "hand plugging charger into smartphone",
    }
    base.update(overrides)
    return boost_mod.ClipFacts(**base)


def test_boost_all_factors_match() -> None:
    query = boost_mod.BoostQuery(
        shot_type=ShotType.CLOSE_UP,
        mood=MoodType.CALM,
        boost_topic_tags=("tech",),
        must_have=("charger", "smartphone"),
        avoid=("car",),
        target_orientation=Orientation.VERTICAL,
        est_duration_s=6.0,
    )
    boosted = boost_mod.boost_candidate(0.1, _facts(), query)
    expected = (
        0.1
        * boost_mod.SHOT_TYPE_MATCH
        * boost_mod.MOOD_MATCH
        * boost_mod.BOOST_TOPIC_TAGS
        * boost_mod.MUST_HAVE_MATCH
        * boost_mod.ORIENTATION_MATCH
        * boost_mod.DURATION_MATCH
    )
    assert boosted.raw == pytest.approx(expected)
    assert boosted.breakdown["avoid"] == 1.0
    assert "must_have đủ" in boosted.reasons


def test_must_have_penalty_has_floor_and_avoid_halves() -> None:
    query = boost_mod.BoostQuery(must_have=("charger", "smartphone", "outdoor"), avoid=("car",))
    boosted = boost_mod.boost_candidate(
        1.0, _facts(embedding_text="charger and a car appear"), query
    )
    # 2 missing -> 0.85^2 = 0.7225 (above the 0.6 floor); avoid halves it.
    assert boosted.breakdown["must_have"] == pytest.approx(0.7225)
    assert boosted.breakdown["avoid"] == 0.5
    assert boosted.raw == pytest.approx(0.7225 * 0.5)

    floor = boost_mod.boost_candidate(
        1.0,
        _facts(embedding_text="nothing"),
        boost_mod.BoostQuery(must_have=("a", "b", "c", "d")),
    )
    assert floor.breakdown["must_have"] == pytest.approx(0.6)
    assert floor.breakdown["must_have"] == boost_mod.MUST_HAVE_MISS_FLOOR


def test_shot_type_mismatch_unknown_gets_no_penalty() -> None:
    query = boost_mod.BoostQuery(shot_type=ShotType.WIDE)
    mismatch = boost_mod.boost_candidate(1.0, _facts(shot_type="close_up"), query)
    unknown = boost_mod.boost_candidate(1.0, _facts(shot_type="unknown"), query)
    assert mismatch.breakdown["shot_type"] == boost_mod.SHOT_TYPE_MISMATCH
    assert unknown.breakdown["shot_type"] == 1.0


def test_orientation_prefer_flags_and_duration_flags() -> None:
    query = boost_mod.BoostQuery(
        target_orientation=Orientation.VERTICAL, est_duration_s=6.0
    )
    boosted = boost_mod.boost_candidate(
        1.0, _facts(orientation="horizontal", duration_s=3.0), query
    )
    assert boosted.breakdown["orientation"] == boost_mod.ORIENTATION_MISMATCH
    assert "orientation_mismatch" in boosted.flags
    assert "too_short" in boosted.flags

    # Strict orientation is a hard filter, so boost is not applied for it.
    strict_query = boost_mod.BoostQuery(
        target_orientation=Orientation.VERTICAL, apply_orientation_boost=False
    )
    assert (
        boost_mod.boost_candidate(1.0, _facts(orientation="horizontal"), strict_query).breakdown[
            "orientation"
        ]
        == 1.0
    )


def test_needs_review_is_a_flag_not_a_penalty() -> None:
    boosted = boost_mod.boost_candidate(1.0, _facts(needs_review=True), boost_mod.BoostQuery())
    assert "needs_review" in boosted.flags
    assert boosted.raw == pytest.approx(1.0)


def test_normalize_candidates_scales_to_one() -> None:
    from contracts.api import Candidate

    candidates = [
        Candidate(footage_id="a", score=2.0),
        Candidate(footage_id="b", score=1.0),
    ]
    boost_mod.normalize_candidates(candidates)
    assert candidates[0].score == 1.0
    assert candidates[1].score == 0.5


# --------------------------------------------------------------------------- #
# v0 adapter / factory compatibility
# --------------------------------------------------------------------------- #
def test_footage_search_engine_alias_is_v0_adapter() -> None:
    assert FootageSearchEngine is SearchV0Adapter
    assert extract_tokens("close-up shot") == ["close", "up", "shot"]


def test_build_engine_selects_by_engine_impl() -> None:
    from footage_service.config import Settings

    session = object()  # only stored, never used during construction
    s3 = object()
    v0 = build_engine(
        session=session,
        s3=s3,
        settings=Settings(engine_impl="v0"),  # type: ignore[arg-type]
    )
    assert isinstance(v0, SearchV0Adapter)

    hybrid = build_engine(
        session=session,
        s3=s3,
        settings=Settings(engine_impl="hybrid"),  # type: ignore[arg-type]
    )
    assert not isinstance(hybrid, SearchV0Adapter)


def test_v0_adapter_keeps_batch_contract() -> None:
    # Structural check only; behaviour is covered by the legacy test_search.py.
    assert hasattr(SearchV0Adapter, "search_batch")
    assert FootageBatchSearchRequest(queries=[]).queries == []
    assert classify_coverage([]) == "missing"


def _ready_item(footage_id: str) -> FootageItem:
    return FootageItem(
        id=footage_id,
        status="ready",
        raw_key=f"{footage_id}/raw.mp4",
        metadata_json=FootageMetadataV0(
            title="Charging a phone",
            description="Close-up of a hand plugging a charger into a smartphone.",
        ).model_dump(),
        is_active=True,
        created_at=datetime.now(UTC),
    )


def _primary_row(footage_id: str) -> IndexRow:
    return IndexRow(
        row_id=f"ir_{footage_id}",
        footage_id=footage_id,
        kind="primary",
        contract_version="0.2",
        embedding_model="gemini/gemini-embedding-001",
        template_variant="natural",
        embedding_text="hand plugging charger into smartphone",
        embedding=[0.1] * 4,
        tsv_en="hand plugging charger smartphone",
        tsv_orig="hand plugging charger smartphone",
        shot_type="close_up",
        mood="calm",
        orientation="vertical",
        duration_s=10.0,
        topic_tags=["tech"],
        facets={},
        source="library",
        is_active=True,
    )