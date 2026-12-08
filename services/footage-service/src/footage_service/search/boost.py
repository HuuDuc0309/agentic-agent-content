"""Layer 6 boost / penalty factors (TDD §8.6).

Each condition is a multiplier over the fused RRF score.  After every
candidate is boosted the scores are divided by the maximum so
``Candidate.score`` is in ``[0, 1]``; the individual factors are recorded in
``Candidate.breakdown`` so the eval harness can replay/tune them (TDD §12.4).

Flags are informational only (``needs_review``, ``metadata_suspect``) or explain
a ranking decision (``too_short``, ``orientation_mismatch``); the UI renders
them, nothing is dropped because of a flag.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from contracts.api import Candidate
from contracts.enums import MoodType, Orientation, ShotType
from contracts.models import SearchProfileV1

from footage_service.search.filters import AUTO_FIT_RATIO, ResolvedFilters

# TDD §8.6 default multipliers (also used by the eval grid search).
SHOT_TYPE_MATCH = 1.08
SHOT_TYPE_MISMATCH = 0.95
MOOD_MATCH = 1.04
BOOST_TOPIC_TAGS = 1.05
MUST_HAVE_MATCH = 1.10
MUST_HAVE_MISS = 0.85
MUST_HAVE_MISS_FLOOR = 0.6
AVOID = 0.5
ORIENTATION_MATCH = 1.05
ORIENTATION_MISMATCH = 0.92
DURATION_MATCH = 1.03


@dataclass(frozen=True)
class BoostQuery:
    shot_type: ShotType | None = None
    mood: MoodType | None = None
    boost_topic_tags: tuple[str, ...] = ()
    must_have: tuple[str, ...] = ()
    avoid: tuple[str, ...] = ()
    target_orientation: Orientation | None = None
    apply_orientation_boost: bool = True
    est_duration_s: float | None = None


@dataclass(frozen=True)
class ClipFacts:
    footage_id: str
    shot_type: str = ShotType.UNKNOWN.value
    mood: str = MoodType.UNKNOWN.value
    orientation: str | None = None
    duration_s: float | None = None
    topic_tags: tuple[str, ...] = ()
    embedding_text: str = ""
    needs_review: bool = False
    metadata_suspect: bool = False


@dataclass
class BoostedScore:
    raw: float
    score: float
    breakdown: dict[str, float] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)


def build_boost_query(
    *,
    shot_type: ShotType | None,
    mood: MoodType | None,
    must_have: list[str] | tuple[str, ...],
    avoid: list[str] | tuple[str, ...],
    resolved: ResolvedFilters,
    est_duration_s: float | None,
    search_profile: SearchProfileV1 | None = None,
) -> BoostQuery:
    """Assemble the Layer 6 query side from contract inputs.

    ``boost_topic_tags`` comes from the topic's :class:`SearchProfileV1`; the
    orientation boost is disabled when the query is already strict-filtered so
    the same decision is not applied twice.
    """

    profile_tags = tuple(search_profile.boost_topic_tags) if search_profile else ()
    return BoostQuery(
        shot_type=shot_type,
        mood=mood,
        boost_topic_tags=profile_tags,
        must_have=tuple(must_have),
        avoid=tuple(avoid),
        target_orientation=resolved.target_orientation,
        apply_orientation_boost=resolved.strict_orientation is None,
        est_duration_s=est_duration_s,
    )


def _contains(haystack: str, needle: str) -> bool:
    needle = needle.strip().casefold()
    return bool(needle) and needle in haystack


def boost_candidate(
    rrf_score: float,
    facts: ClipFacts,
    query: BoostQuery,
) -> BoostedScore:
    """Apply all nine TDD §8.6 multipliers to one fused candidate."""

    score = float(rrf_score)
    breakdown: dict[str, float] = {"rrf": round(score, 6)}
    reasons: list[str] = []
    flags: list[str] = []

    if facts.needs_review:
        flags.append("needs_review")
    if facts.metadata_suspect:
        flags.append("metadata_suspect")

    # --- shot_type: match 1.08 / mismatch (non-unknown) 0.95 ---
    shot_factor = 1.0
    if query.shot_type is not None and query.shot_type != ShotType.UNKNOWN:
        if facts.shot_type == query.shot_type.value:
            shot_factor = SHOT_TYPE_MATCH
            reasons.append(f"khớp shot_type: {facts.shot_type}")
        elif facts.shot_type not in {ShotType.UNKNOWN.value, ""}:
            shot_factor = SHOT_TYPE_MISMATCH
    score *= shot_factor
    breakdown["shot_type"] = shot_factor

    # --- mood ---
    mood_factor = 1.0
    if (
        query.mood is not None
        and query.mood != MoodType.UNKNOWN
        and facts.mood == query.mood.value
    ):
        mood_factor = MOOD_MATCH
        reasons.append(f"khớp mood: {facts.mood}")
    score *= mood_factor
    breakdown["mood"] = mood_factor

    # --- topic tags from the topic profile ---
    tag_factor = 1.0
    if query.boost_topic_tags:
        matched_tags = sorted(
            {tag.casefold() for tag in query.boost_topic_tags}
            & {tag.casefold() for tag in facts.topic_tags}
        )
        if matched_tags:
            tag_factor = BOOST_TOPIC_TAGS
            reasons.append(f"topic_tags: {', '.join(matched_tags)}")
    score *= tag_factor
    breakdown["topic_tags"] = tag_factor

    # --- must_have: all 1.10 / each missing 0.85, floor 0.6 ---
    must_factor = 1.0
    if query.must_have:
        haystack = facts.embedding_text.casefold()
        missing = [term for term in query.must_have if not _contains(haystack, term)]
        if not missing:
            must_factor = MUST_HAVE_MATCH
            reasons.append("must_have đủ")
        else:
            must_factor = max(MUST_HAVE_MISS_FLOOR, MUST_HAVE_MISS ** len(missing))
            reasons.append("thiếu must_have: " + ", ".join(missing))
    score *= must_factor
    breakdown["must_have"] = round(must_factor, 6)

    # --- avoid (one penalty even when several terms appear) ---
    avoid_factor = 1.0
    if query.avoid:
        haystack = facts.embedding_text.casefold()
        hits = [term for term in query.avoid if _contains(haystack, term)]
        if hits:
            avoid_factor = AVOID
            reasons.append("avoid: " + ", ".join(hits))
    score *= avoid_factor
    breakdown["avoid"] = avoid_factor

    # --- orientation (prefer mode only; strict is a hard filter) ---
    orientation_factor = 1.0
    if (
        query.apply_orientation_boost
        and query.target_orientation is not None
        and facts.orientation is not None
    ):
        if facts.orientation == query.target_orientation.value:
            orientation_factor = ORIENTATION_MATCH
            reasons.append("hướng khớp")
        else:
            orientation_factor = ORIENTATION_MISMATCH
            flags.append("orientation_mismatch")
    score *= orientation_factor
    breakdown["orientation"] = orientation_factor

    # --- duration ---
    duration_factor = 1.0
    if query.est_duration_s is not None and facts.duration_s is not None:
        if facts.duration_s >= query.est_duration_s:
            duration_factor = DURATION_MATCH
            reasons.append("đủ độ dài")
        elif facts.duration_s < AUTO_FIT_RATIO * query.est_duration_s:
            flags.append("too_short")
    score *= duration_factor
    breakdown["duration"] = duration_factor

    return BoostedScore(
        raw=score,
        score=score,
        breakdown=breakdown,
        reasons=reasons,
        flags=flags,
    )


def normalize_candidates(candidates: list[Candidate]) -> list[Candidate]:
    """Normalize boosted scores to [0, 1] by dividing by the largest score."""

    max_score = max((candidate.score for candidate in candidates), default=0.0)
    if max_score <= 0.0:
        return candidates
    for candidate in candidates:
        candidate.score = round(candidate.score / max_score, 6)
        if candidate.breakdown:
            candidate.breakdown["final"] = candidate.score
    return candidates


__all__ = [
    "AVOID",
    "BOOST_TOPIC_TAGS",
    "BoostQuery",
    "BoostedScore",
    "ClipFacts",
    "DURATION_MATCH",
    "MOOD_MATCH",
    "MUST_HAVE_MATCH",
    "MUST_HAVE_MISS",
    "MUST_HAVE_MISS_FLOOR",
    "ORIENTATION_MATCH",
    "ORIENTATION_MISMATCH",
    "SHOT_TYPE_MATCH",
    "SHOT_TYPE_MISMATCH",
    "boost_candidate",
    "build_boost_query",
    "normalize_candidates",
]