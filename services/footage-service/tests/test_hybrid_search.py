"""Phase 1 hybrid search behaviour end-to-end (T1-FT-05, TDD §8).

The layer-level unit tests live in ``test_search_layers.py``.  This module pins
the checklist behaviours through the engineering surface they belong to:

* Layer 2 auto-fit duration, orientation prefer vs strict, exclusions/restrict.
* Layer 5 weighted RRF arithmetic over two fixed ranked lists.
* Layer 6 ``must_have`` / ``avoid`` multipliers with the documented floor.
* Layer 4/5 graceful degradation to sparse-only when the embedding provider is
  unavailable (``stages_skipped['dense']``).
* ``ENGINE_IMPL=v0`` routing in :func:`build_engine`.

Retrieval is exercised through the real :class:`HybridFootageEngine` against a
small in-memory session rather than a live Postgres.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from contracts.api import SearchContext, SearchFilters, SearchRequest
from contracts.enums import Orientation
from contracts.models import (
    FootageDescriptorV2,
    FootageMetadataV0,
    SceneVisualQueryV2,
)
from sqlalchemy.sql.elements import TextClause

from footage_service.config import Settings
from footage_service.models import FootageItem, FootageSetting, IndexRow
from footage_service.providers.embedding import EmbeddingUnavailableError
from footage_service.search import (
    HybridFootageEngine,
    HybridSearchDependencies,
    SearchV0Adapter,
    build_engine,
)
from footage_service.search import filters as filter_layer
from footage_service.search import retrieval as retrieval_layer
from footage_service.search.fusion import WeightedList, fuse
from footage_service.search.retrieval import RetrievalHit

QUERY = SceneVisualQueryV2(
    visual="Close-up of a hand plugging a charger into a smartphone.",
    subjects=["hand", "smartphone"],
    actions=["plugging in"],
    keywords=["charger", "phone"],
)


# --------------------------------------------------------------------------- #
# In-memory session for engine run-throughs
# --------------------------------------------------------------------------- #
class _Result:
    def __init__(self, rows: Sequence[Any] | None = None, *, first: Any = None) -> None:
        self._rows = list(rows or [])
        self._first = first

    def all(self) -> list[Any]:
        return self._rows

    def first(self) -> Any:
        if self._first is not None:
            return self._first
        return self._rows[0] if self._rows else None

    def scalar_one_or_none(self) -> Any:
        return self._rows[0] if self._rows else None

    def scalars(self) -> _Result:
        return self

    def __iter__(self) -> Any:
        return iter(self._rows)


class _MappedRow:
    """Stands in for a SQLAlchemy ``Row`` exposing ``_mapping``."""

    def __init__(self, values: dict[str, Any]) -> None:
        self._mapping = values

    def __getitem__(self, index: int) -> Any:  # pragma: no cover - defensive
        return list(self._mapping.values())[index]


_POSTCOMPILE_NOT_IN = re.compile(
    r"footage\.index_rows\.footage_id NOT IN \(__\[POSTCOMPILE_(\w+)\]\)"
)
_POSTCOMPILE_IN = re.compile(
    r"footage\.index_rows\.footage_id IN \(__\[POSTCOMPILE_(\w+)\]\)"
)
_ITEMS_IN = re.compile(r"footage\.items\.id IN \(__\[POSTCOMPILE_(\w+)\]\)")


class EngineSession:
    """Just enough of ``AsyncSession`` for hybrid retrieval and event logging.

    The fake honours the hard-filter params compiled into the statement
    (duration, strict orientation, exclude/restrict ids) so engine behaviour is
    observable without a live Postgres.
    """

    def __init__(self) -> None:
        self.items: dict[str, FootageItem] = {}
        self.index_rows: list[IndexRow] = []
        self.events: list[Any] = []
        self.settings: dict[str, FootageSetting] = {}

    def add(self, obj: Any) -> None:
        if isinstance(obj, FootageItem):
            self.items[obj.id] = obj
        elif isinstance(obj, IndexRow):
            self.index_rows.append(obj)
        elif isinstance(obj, FootageSetting):
            self.settings[obj.key] = obj
        else:
            self.events.append(obj)

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None

    def begin_nested(self) -> Any:
        @asynccontextmanager
        async def _noop() -> Any:
            yield None

        return _noop()

    async def get(self, model: type[Any], ident: str) -> Any:
        if model is FootageItem:
            return self.items.get(ident)
        if model is FootageSetting:
            return self.settings.get(ident)
        return None

    async def execute(self, stmt: Any) -> _Result:
        if isinstance(stmt, TextClause):
            return _Result()
        sql = str(stmt)
        params = dict(stmt.compile().params)

        if "footage.settings" in sql:
            return _Result([self.settings.get("index_epoch")])

        if "JOIN footage.items" in sql:
            return _Result(
                [self._retrieval_tuple(row, sql) for row in self._matching(sql, params)]
            )

        if "footage.index_rows.embedding_text" in sql:
            return _Result(
                [
                    _MappedRow(self._facts(row))
                    for row in self._matching(sql, params)
                ]
            )

        if "FROM footage.items" in sql:
            wanted = self._param_list(sql, params, _ITEMS_IN)
            items = list(self.items.values())
            if wanted is not None:
                items = [item for item in items if item.id in wanted]
            return _Result(items)

        # ``_index_exists``: LIMIT 1 over index_rows.
        return _Result(first=self.index_rows[0] if self.index_rows else None)

    # -- filter emulation ------------------------------------------------ #
    @staticmethod
    def _param_list(
        sql: str, params: dict[str, Any], pattern: re.Pattern[str]
    ) -> list[Any] | None:
        match = pattern.search(sql)
        if match is None:
            return None
        value = params.get(match.group(1))
        return list(value) if isinstance(value, (list, tuple)) else None

    def _matching(self, sql: str, params: dict[str, Any]) -> list[IndexRow]:
        rows = list(self.index_rows)
        for name, value in params.items():
            if name.startswith("duration_s"):
                rows = [row for row in rows if row.duration_s >= float(value)]
            elif name.startswith("orientation"):
                rows = [row for row in rows if row.orientation == value]
        excluded = self._param_list(sql, params, _POSTCOMPILE_NOT_IN)
        if excluded is not None:
            rows = [row for row in rows if row.footage_id not in excluded]
        restricted = self._param_list(sql, params, _POSTCOMPILE_IN)
        if restricted is not None:
            rows = [row for row in rows if row.footage_id in restricted]
        return rows

    # -- row shapes ------------------------------------------------------ #
    @staticmethod
    def _retrieval_tuple(row: IndexRow, sql: str) -> tuple[Any, ...]:
        # All clips fake the same dense cosine so hard filters alone decide.
        score = 0.99 if " <=> " in sql else 0.1
        return (
            row.row_id,
            row.footage_id,
            row.kind,
            row.segment_start_s,
            row.segment_end_s,
            score,
        )

    @staticmethod
    def _facts(row: IndexRow) -> dict[str, Any]:
        return {
            "footage_id": row.footage_id,
            "embedding_text": row.embedding_text,
            "shot_type": row.shot_type,
            "mood": row.mood,
            "orientation": row.orientation,
            "duration_s": row.duration_s,
            "topic_tags": row.topic_tags,
            "needs_review": row.needs_review,
        }


class StubEmbedding:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0

    async def embed_query(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        if self.fail:
            raise EmbeddingUnavailableError("inference-service down")
        return [[0.1] * 4 for _ in texts]

    async def embed_passage(self, texts: list[str]) -> list[list[float]]:
        return await self.embed_query(texts)


def _settings() -> Settings:
    return Settings(
        app_env="test",
        embedding_dim=4,
        embedding_model="gemini/gemini-embedding-001",
        template_variant="natural",
        engine_impl="hybrid",
    )


def _descriptor() -> FootageDescriptorV2:
    return FootageDescriptorV2.model_validate(
        {
            "canonical": {
                "visual": "Close-up of a hand plugging a charger into a smartphone.",
                "subjects": ["hand", "smartphone"],
                "actions": ["plugging in"],
                "keywords": ["charger", "smartphone"],
            },
            "original": {
                "lang": "en",
                "title": "Charging a phone",
                "visual": "Close-up of a hand plugging a charger into a smartphone.",
                "keywords": ["charger", "smartphone"],
            },
            "canonical_source": "user",
            "canonical_reviewed": True,
        }
    )


def _add_clip(
    session: EngineSession,
    footage_id: str,
    *,
    duration_s: float = 10.0,
    orientation: str = "vertical",
    embedding_text: str = "hand plugging charger into smartphone",
    shot_type: str = "close_up",
) -> None:
    item = FootageItem(
        id=footage_id,
        status="ready",
        raw_key=f"{footage_id}/raw.mp4",
        duration_s=duration_s,
        orientation=orientation,
        metadata_json=FootageMetadataV0(
            title="Charging a phone",
            description="Close-up of a hand plugging a charger into a smartphone.",
        ).model_dump(),
        descriptor=_descriptor().model_dump(mode="json"),
        is_active=True,
        created_at=datetime.now(UTC),
    )
    session.add(item)
    session.add(
        IndexRow(
            row_id=f"ir_{footage_id}",
            footage_id=footage_id,
            kind="primary",
            contract_version="0.2",
            embedding_model="gemini/gemini-embedding-001",
            template_variant="natural",
            embedding_text=embedding_text,
            embedding=[0.1] * 4,
            tsv_en=embedding_text,
            tsv_orig=embedding_text,
            shot_type=shot_type,
            mood="calm",
            orientation=orientation,
            duration_s=duration_s,
            topic_tags=["tech"],
            facets={},
            source="library",
            is_active=True,
        )
    )


def _engine(
    session: EngineSession, *, embedding: StubEmbedding | None = None
) -> tuple[HybridFootageEngine, StubEmbedding]:
    provider = embedding or StubEmbedding()
    return (
        HybridFootageEngine(
            HybridSearchDependencies(
                session=session,  # type: ignore[arg-type]
                settings=_settings(),
                embedding=provider,
            )
        ),
        provider,
    )


def _request(
    *, est_duration_s: float | None = 6.0, filters: SearchFilters | None = None
) -> SearchRequest:
    return SearchRequest(
        mode="structured",
        query=QUERY,
        context=SearchContext(project_id="p1", scene_id="s1", est_duration_s=est_duration_s),
        filters=filters or SearchFilters(),
        top_k=20,
    )


# --------------------------------------------------------------------------- #
# Layer 2: auto-fit duration / orientation / id filters through the engine
# --------------------------------------------------------------------------- #
async def test_auto_fit_duration_drops_three_second_clip_unless_allow_short() -> None:
    session = EngineSession()
    _add_clip(session, "ft_long", duration_s=8.0)
    _add_clip(session, "ft_short", duration_s=3.0)
    engine, _ = _engine(session)

    # 0.75 * 6.0 = 4.5s hard floor; ft_short is excluded even though the fake
    # dense channel scores every clip at cosine 0.99.
    filtered = await engine.search(_request(est_duration_s=6.0))
    assert [c.footage_id for c in filtered.candidates] == ["ft_long"]

    allowed = await engine.search(
        _request(est_duration_s=6.0, filters=SearchFilters(allow_short=True))
    )
    assert {c.footage_id for c in allowed.candidates} == {"ft_long", "ft_short"}
    assert filter_layer.resolve_filters(
        _request(est_duration_s=6.0, filters=SearchFilters(allow_short=True))
    ).min_duration_s is None

    # Ground the fake in the real clause: 0.75 * est is compiled as a hard
    # ``duration_s >=`` filter on ``footage.index_rows``.
    resolved = filter_layer.resolve_filters(_request(est_duration_s=6.0))
    assert resolved.min_duration_s == 4.5
    clauses = " ".join(
        str(clause.compile(compile_kwargs={"literal_binds": True}))
        for clause in filter_layer.index_filter_clauses(resolved)
    )
    assert "footage.index_rows.duration_s >= 4.5" in clauses


async def test_orientation_prefer_keeps_clip_but_strict_filters_it() -> None:
    session = EngineSession()
    _add_clip(session, "ft_vertical", orientation="vertical")
    _add_clip(session, "ft_horizontal", orientation="horizontal")
    engine, _ = _engine(session)

    prefer = await engine.search(
        _request(filters=SearchFilters(orientation=Orientation.VERTICAL))
    )
    prefer_ids = {c.footage_id for c in prefer.candidates}
    assert prefer_ids == {"ft_vertical", "ft_horizontal"}
    horizontal = next(c for c in prefer.candidates if c.footage_id == "ft_horizontal")
    assert horizontal.breakdown["orientation"] < 1.0
    assert "orientation_mismatch" in horizontal.flags

    strict = await engine.search(
        _request(
            filters=SearchFilters(
                orientation=Orientation.VERTICAL, orientation_strict=True
            )
        )
    )
    assert [c.footage_id for c in strict.candidates] == ["ft_vertical"]
    # Strict orientation is a hard filter, so the orientation boost is off.
    assert strict.candidates[0].breakdown["orientation"] == 1.0

    strict_clauses = " ".join(
        str(clause.compile(compile_kwargs={"literal_binds": True}))
        for clause in filter_layer.index_filter_clauses(
            filter_layer.resolve_filters(
                _request(
                    filters=SearchFilters(
                        orientation=Orientation.VERTICAL, orientation_strict=True
                    )
                )
            )
        )
    )
    assert "footage.index_rows.orientation = 'vertical'" in strict_clauses


async def test_exclude_and_restrict_footage_ids() -> None:
    session = EngineSession()
    for footage_id in ("ft_a", "ft_b", "ft_c"):
        _add_clip(session, footage_id)
    engine, _ = _engine(session)

    excluded = await engine.search(
        _request(filters=SearchFilters(exclude_footage_ids=["ft_b"]))
    )
    assert {c.footage_id for c in excluded.candidates} == {"ft_a", "ft_c"}

    restricted = await engine.search(
        _request(filters=SearchFilters(restrict_to_footage_ids=["ft_a", "ft_c"]))
    )
    assert {c.footage_id for c in restricted.candidates} == {"ft_a", "ft_c"}

    resolved = filter_layer.resolve_filters(
        _request(filters=SearchFilters(exclude_footage_ids=["ft_b"]))
    )
    assert resolved.exclude_footage_ids == ("ft_b",)
    assert resolved.is_filtered is True


# --------------------------------------------------------------------------- #
# Layer 5: exact weighted RRF
# --------------------------------------------------------------------------- #
def test_rrf_exact_formula_over_two_fixed_lists() -> None:
    dense = WeightedList(
        name="dense",
        weight=1.0,
        hits=[
            RetrievalHit("ft_a", 0.9, row_id="r1"),
            RetrievalHit("ft_b", 0.7, row_id="r2"),
            RetrievalHit("ft_c", 0.5, row_id="r3"),
        ],
    )
    sparse = WeightedList(
        name="sparse_en",
        weight=0.5,
        hits=[
            RetrievalHit("ft_c", 0.4, row_id="r3"),
            RetrievalHit("ft_a", 0.2, row_id="r1"),
        ],
    )

    fused = {item.footage_id: item for item in fuse([dense, sparse], k=60)}

    # RRF(d) = sum_l w_l / (60 + rank_l(d)), ranks are 1-based.
    assert fused["ft_a"].rrf_score == (1.0 / 61) + (0.5 / 62)
    assert fused["ft_b"].rrf_score == 1.0 / 62
    assert fused["ft_c"].rrf_score == (1.0 / 63) + (0.5 / 61)
    assert fused["ft_a"].channel_ranks == {"dense": 1, "sparse_en": 2}
    assert fused["ft_c"].channel_ranks == {"dense": 3, "sparse_en": 1}
    ordered = [item.footage_id for item in fuse([dense, sparse], k=60)]
    assert ordered == ["ft_a", "ft_c", "ft_b"]


def test_rrf_is_weight_and_k_sensitive() -> None:
    a = WeightedList("dense", 1.0, [RetrievalHit("ft_a", 0.9, row_id="r1")])
    b = WeightedList("sparse_en", 0.5, [RetrievalHit("ft_b", 0.9, row_id="r2")])
    fused = {item.footage_id: item for item in fuse([a, b], k=10)}
    assert fused["ft_a"].rrf_score == 1.0 / 11
    assert fused["ft_b"].rrf_score == 0.5 / 11


# --------------------------------------------------------------------------- #
# Layer 6: must_have / avoid multipliers
# --------------------------------------------------------------------------- #
async def test_must_have_and_avoid_multipliers_hit_the_fused_score() -> None:
    session = EngineSession()
    _add_clip(
        session,
        "ft_match",
        embedding_text="hand plugging a charger into a smartphone",
    )
    _add_clip(
        session,
        "ft_missing",
        embedding_text="hand plugging a kettle into a wall socket",
    )
    _add_clip(
        session,
        "ft_avoid",
        embedding_text="hand plugging a charger into a car dashboard",
    )
    engine, _ = _engine(session)

    query = SceneVisualQueryV2(
        visual="Close-up of a hand plugging a charger into a smartphone.",
        keywords=["plugging"],
        must_have=["charger into"],
        avoid=["car"],
    )
    request = SearchRequest(
        mode="structured",
        query=query,
        context=SearchContext(scene_id="s1", est_duration_s=None),
        top_k=20,
    )

    result = await engine.search(request)
    by_id = {candidate.footage_id: candidate for candidate in result.candidates}

    assert by_id["ft_match"].breakdown["must_have"] == 1.10
    assert by_id["ft_match"].breakdown["avoid"] == 1.0
    assert by_id["ft_missing"].breakdown["must_have"] == 0.85
    assert by_id["ft_avoid"].breakdown["avoid"] == 0.5

    # The full clip outranks the penalized ones; ft_avoid carries a flag-free
    # but clearly lower score because avoid halves the RRF contribution.
    assert result.candidates[0].footage_id == "ft_match"
    assert by_id["ft_match"].score > by_id["ft_missing"].score
    assert by_id["ft_match"].score > by_id["ft_avoid"].score


def test_must_have_miss_is_floored_at_060() -> None:
    from footage_service.search import boost as boost_layer

    facts = boost_layer.ClipFacts(
        footage_id="ft_a",
        embedding_text="nothing relevant appears here",
    )
    boosted = boost_layer.boost_candidate(
        1.0,
        facts,
        boost_layer.BoostQuery(must_have=("charger", "smartphone", "motorbike", "skyscraper")),
    )
    # 0.85^4 = 0.522 < 0.6, so the documented floor applies.
    assert boosted.breakdown["must_have"] == boost_layer.MUST_HAVE_MISS_FLOOR == 0.6
    assert boosted.raw == boost_layer.MUST_HAVE_MISS_FLOOR

    reset_clip = boost_layer.boost_candidate(
        1.0,
        boost_layer.ClipFacts(footage_id="ft_b", embedding_text="only charger"),
        boost_layer.BoostQuery(must_have=("charger", "smartphone")),
    )
    assert reset_clip.breakdown["must_have"] == 0.85
    assert 0.85 > boost_layer.MUST_HAVE_MISS_FLOOR


# --------------------------------------------------------------------------- #
# Degradation: embedding provider down -> sparse-only
# --------------------------------------------------------------------------- #
async def test_embedding_down_falls_back_to_sparse_only_and_records_skip() -> None:
    session = EngineSession()
    _add_clip(session, "ft_a")
    embedding = StubEmbedding(fail=True)
    engine, _ = _engine(session, embedding=embedding)

    result = await engine.search(_request())

    assert embedding.calls == 1
    assert "dense" in result.stages_skipped
    assert "inference-service down" in result.stages_skipped["dense"]
    assert "dense" not in result.stages_run
    assert [c.footage_id for c in result.candidates] == ["ft_a"]
    assert result.stages_run[:2] == ["validate", "filter"]
    assert "retrieval" in result.stages_run


async def test_smart_false_skips_dense_without_calling_provider() -> None:
    session = EngineSession()
    _add_clip(session, "ft_a")
    embedding = StubEmbedding()
    engine, _ = _engine(session, embedding=embedding)

    result = await engine.search(_request().model_copy(update={"smart": False}))

    assert embedding.calls == 0
    assert result.stages_skipped["dense"] == "smart=false: sparse only"
    assert [c.footage_id for c in result.candidates] == ["ft_a"]


async def test_dense_channel_uses_cosine_hits_through_retrieval() -> None:
    # Guard the retrieval tuple format the fake session relies on so the test
    # above cannot silently pass because all channels return empty.
    hits = retrieval_layer._hits(
        [("r1", "ft_a", "primary", None, None, 0.99)]
    )
    assert hits == [RetrievalHit("ft_a", 0.99, row_id="r1")]


# --------------------------------------------------------------------------- #
# Factory: ENGINE_IMPL=v0 routes to SearchV0Adapter
# --------------------------------------------------------------------------- #
def test_engine_impl_v0_routes_to_search_v0_adapter() -> None:
    session = object()
    s3 = object()

    v0 = build_engine(
        session=session,  # type: ignore[arg-type]
        s3=s3,  # type: ignore[arg-type]
        settings=Settings(engine_impl="v0"),
    )
    hybrid = build_engine(
        session=session,  # type: ignore[arg-type]
        s3=s3,  # type: ignore[arg-type]
        settings=Settings(engine_impl="hybrid"),
    )

    assert isinstance(v0, SearchV0Adapter)
    assert not isinstance(hybrid, SearchV0Adapter)
    assert isinstance(hybrid, HybridFootageEngine)