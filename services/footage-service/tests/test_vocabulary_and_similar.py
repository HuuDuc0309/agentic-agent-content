"""T2-FT-01: corpus vocabulary and more-like-this (``similar``) search.

Both surfaces are asserted directly on the product code:

* ``footage_service.vocabulary.build_vocabulary`` / ``HybridFootageEngine.vocabulary``
  against an in-memory session (aggregation, top-N slicing, ``vocab_version``).
* ``HybridFootageEngine.similar`` and ``mode='more_like_this'`` through the real
  retrieval layer: seed embedding/keywords are used, the seed is excluded, and
  the embedding provider is never called (zero LLM/embedding round-trips).
* ``GET /internal/footage/vocabulary`` and ``POST /internal/footage/search``
  round-trips through the FastAPI app.
"""

from __future__ import annotations

import re
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from conftest import FakeAsyncSession
from contracts.api import SearchContext, SearchFilters, SearchRequest
from contracts.enums import IndexStatus
from contracts.models import FootageDescriptorV2, FootageMetadataV0
from sqlalchemy.sql.elements import TextClause

from footage_service.config import Settings
from footage_service.models import FootageItem, FootageSetting, IndexRow
from footage_service.search import HybridFootageEngine, HybridSearchDependencies
from footage_service.search.hybrid_engine import seed_query
from footage_service.vocabulary import build_vocabulary

EMBEDDING_MODEL = "gemini/gemini-embedding-001"


# --------------------------------------------------------------------------- #
# Fixtures / builders
# --------------------------------------------------------------------------- #
def _descriptor(
    *,
    visual: str = "Close-up of a hand plugging a charger into a smartphone.",
    subjects: list[str] | None = None,
    setting: str = "indoor desk",
    keywords: list[str] | None = None,
    shot_type: str = "close_up",
    mood: str = "calm",
    topic_tags: list[str] | None = None,
    reviewed: bool = True,
) -> FootageDescriptorV2:
    return FootageDescriptorV2.model_validate(
        {
            "canonical": {
                "visual": visual,
                "subjects": subjects if subjects is not None else ["hand", "smartphone"],
                "actions": ["plugging in"],
                "setting": setting,
                "keywords": keywords if keywords is not None else ["charger", "smartphone"],
            },
            "original": {
                "lang": "en",
                "title": "Charging a phone",
                "visual": visual,
                "keywords": ["charger", "smartphone"],
            },
            "shot_type": shot_type,
            "mood": mood,
            "topic_tags": topic_tags if topic_tags is not None else ["tech"],
            "canonical_source": "user",
            "canonical_reviewed": reviewed,
        }
    )


def _item(
    footage_id: str,
    descriptor: FootageDescriptorV2 | None,
    *,
    index_status: str = IndexStatus.INDEXED.value,
    is_active: bool = True,
    orientation: str = "vertical",
    duration_s: float = 10.0,
) -> FootageItem:
    return FootageItem(
        id=footage_id,
        status="ready",
        raw_key=f"{footage_id}/raw.mp4",
        duration_s=duration_s,
        orientation=orientation,
        metadata_json=FootageMetadataV0(
            title="Charging a phone",
            description="Close-up of a hand plugging a charger into a smartphone.",
        ).model_dump(),
        descriptor=descriptor.model_dump(mode="json") if descriptor else None,
        index_status=index_status,
        is_active=is_active,
        created_at=datetime.now(UTC),
    )


def _index_row(
    footage_id: str,
    *,
    embedding: list[float] | None = None,
    embedding_text: str = "hand plugging charger into smartphone",
    shot_type: str = "close_up",
    mood: str = "calm",
    orientation: str = "vertical",
    duration_s: float = 10.0,
    kind: str = "primary",
) -> IndexRow:
    return IndexRow(
        row_id=f"ir_{footage_id}_{kind}",
        footage_id=footage_id,
        kind=kind,
        contract_version="0.2",
        embedding_model=EMBEDDING_MODEL,
        template_variant="natural",
        embedding_text=embedding_text,
        embedding=embedding or [0.1] * 4,
        tsv_en=embedding_text,
        tsv_orig=embedding_text,
        shot_type=shot_type,
        mood=mood,
        orientation=orientation,
        duration_s=duration_s,
        topic_tags=["tech"],
        facets={},
        source="library",
        is_active=True,
    )


def _settings() -> Settings:
    return Settings(
        app_env="test",
        embedding_dim=4,
        embedding_model=EMBEDDING_MODEL,
        template_variant="natural",
        engine_impl="hybrid",
    )


# --------------------------------------------------------------------------- #
# In-memory session covering both the seed read and retrieval
# --------------------------------------------------------------------------- #
class _Result:
    def __init__(self, rows: list[Any] | None = None) -> None:
        self._rows = list(rows or [])

    def all(self) -> list[Any]:
        return self._rows

    def first(self) -> Any:
        return self._rows[0] if self._rows else None

    def scalar_one_or_none(self) -> Any:
        return self._rows[0] if self._rows else None

    def scalars(self) -> _Result:
        return self

    def __iter__(self) -> Any:
        return iter(self._rows)


class _MappedRow:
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
    """Minimal ``AsyncSession`` for vocabulary, seed load and retrieval."""

    def __init__(self) -> None:
        self.items: dict[str, FootageItem] = {}
        self.index_rows: list[IndexRow] = []
        self.events: list[Any] = []
        self.settings: dict[str, FootageSetting] = {}
        self.get_calls: list[tuple[type[Any], str]] = []
        self.executed_sql: list[str] = []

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
        self.get_calls.append((model, ident))
        if model is FootageItem:
            return self.items.get(ident)
        if model is FootageSetting:
            return self.settings.get(ident)
        return None

    async def execute(self, stmt: Any) -> _Result:
        if isinstance(stmt, TextClause):
            return _Result()
        sql = str(stmt)
        self.executed_sql.append(sql)
        params = dict(stmt.compile().params)

        if "footage.settings" in sql:
            return _Result([self.settings.get("index_epoch")])

        if "footage.items.descriptor" in sql and "JOIN footage.items" in sql:
            # Seed read: selected columns include the item descriptor.
            wanted = self._param_value(params, "footage_id")
            matches = [
                row for row in self.index_rows if row.footage_id == wanted
            ]
            if not matches:
                return _Result()
            row = matches[0]
            item = self.items.get(row.footage_id)
            return _Result(
                [
                    _MappedRow(
                        {
                            "footage_id": row.footage_id,
                            "embedding": row.embedding,
                            "tsv_en": row.tsv_en,
                            "embedding_text": row.embedding_text,
                            "shot_type": row.shot_type,
                            "mood": row.mood,
                            "descriptor": item.descriptor if item else None,
                        }
                    )
                ]
            )

        if "JOIN footage.items" in sql:
            return _Result(
                [self._retrieval_tuple(row, sql) for row in self._matching(sql, params)]
            )

        if "footage.index_rows.embedding_text" in sql:
            return _Result(
                [_MappedRow(self._facts(row)) for row in self._matching(sql, params)]
            )

        if "FROM footage.items" in sql:
            wanted = self._param_list(sql, params, _ITEMS_IN)
            items = list(self.items.values())
            if wanted is not None:
                items = [item for item in items if item.id in wanted]
            # Vocabulary predicates: keep the fake faithful to the interface.
            if "footage.items.index_status" in sql:
                index_status = next(
                    (value for name, value in params.items() if name.startswith("index_status")),
                    None,
                )
                items = [
                    item for item in items if item.index_status == index_status
                ]
                items = [item for item in items if item.is_active]
                items = [item for item in items if item.descriptor is not None]
            return _Result(items)

        # ``_index_exists``: LIMIT 1 over index_rows.
        return _Result([self.index_rows[0]] if self.index_rows else [])

    @staticmethod
    def _param_value(params: dict[str, Any], prefix: str) -> Any:
        for name, value in params.items():
            if name.startswith(prefix):
                return value
        return None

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

    @staticmethod
    def _retrieval_tuple(row: IndexRow, sql: str) -> tuple[Any, ...]:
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


class CountingEmbedding:
    """Fails loudly if more-like-this ever borrows the query embedding path."""

    def __init__(self) -> None:
        self.calls = 0

    async def embed_query(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        return [[0.1] * 4 for _ in texts]

    async def embed_passage(self, texts: list[str]) -> list[list[float]]:
        return await self.embed_query(texts)


def _engine(
    session: EngineSession, *, embedding: CountingEmbedding | None = None
) -> tuple[HybridFootageEngine, CountingEmbedding]:
    provider = embedding or CountingEmbedding()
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


def _similar_request(
    seed_id: str = "ft_seed",
    *,
    top_k: int = 8,
    filters: SearchFilters | None = None,
) -> SearchRequest:
    return SearchRequest(
        mode="more_like_this",
        seed_footage_id=seed_id,
        context=SearchContext(project_id="p1", scene_id="s1", est_duration_s=None),
        filters=filters or SearchFilters(),
        top_k=top_k,
    )


# --------------------------------------------------------------------------- #
# vocabulary: aggregation, ordering, top-N slicing, vocab_version
# --------------------------------------------------------------------------- #
async def test_vocabulary_aggregates_active_indexed_clips_only() -> None:
    session = EngineSession()
    session.add(
        _item(
            "ft_a",
            _descriptor(
                subjects=["hand", "smartphone"],
                setting="indoor desk",
                keywords=["charger", "smartphone"],
                shot_type="close_up",
                mood="calm",
                topic_tags=["tech", "mobile"],
            ),
        )
    )
    session.add(
        _item(
            "ft_b",
            _descriptor(
                subjects=["hand", "laptop"],
                setting="indoor desk",
                keywords=["charger", "laptop"],
                shot_type="wide",
                mood="energetic",
                topic_tags=["tech"],
            ),
        )
    )
    # Excluded: inactive, not indexed, or still processing without a descriptor.
    session.add(_item("ft_inactive", _descriptor(), is_active=False))
    session.add(_item("ft_stale", _descriptor(), index_status=IndexStatus.STALE.value))
    session.add(_item("ft_none", None, index_status=IndexStatus.NONE.value))
    session.settings["vocab_version"] = FootageSetting(key="vocab_version", value=7)

    vocab = await build_vocabulary(session)

    assert vocab.vocab_version == "7"
    assert vocab.clip_count == 2
    # Subjects: hand appears twice, so it ranks ahead of the singletons.
    assert vocab.subjects == [("hand", 2), ("laptop", 1), ("smartphone", 1)]
    assert vocab.settings == [("indoor desk", 2)]
    assert vocab.keywords == [("charger", 2), ("laptop", 1), ("smartphone", 1)]
    assert vocab.shot_types == {"close_up": 1, "wide": 1}
    assert vocab.moods == {"calm": 1, "energetic": 1}
    assert vocab.topic_tags == [("tech", 2), ("mobile", 1)]


async def test_vocabulary_slices_each_group_to_limit_per_group() -> None:
    session = EngineSession()
    for idx in range(5):
        session.add(
            _item(
                f"ft_{idx}",
                _descriptor(
                    subjects=[f"subject_{idx}", "shared"],
                    keywords=[f"keyword_{idx}", "shared"],
                    topic_tags=[f"tag_{idx}", "common"],
                ),
            )
        )

    vocab = await build_vocabulary(session, limit_per_group=2)

    # "shared"/"common" repeat, so they win the tie-break slot.
    assert vocab.subjects == [("shared", 5), ("subject_0", 1)]
    assert vocab.keywords == [("shared", 5), ("keyword_0", 1)]
    assert vocab.topic_tags == [("common", 5), ("tag_0", 1)]
    # Distributions are not sliced by limit_per_group.
    assert vocab.shot_types == {"close_up": 5}


async def test_vocabulary_uses_zero_when_version_setting_absent() -> None:
    session = EngineSession()
    session.add(_item("ft_a", _descriptor()))

    vocab = await build_vocabulary(session)

    assert vocab.vocab_version == "0"
    assert vocab.clip_count == 1


async def test_vocabulary_engine_method_delegates_to_aggregation() -> None:
    session = EngineSession()
    session.add(_item("ft_a", _descriptor()))
    engine, _ = _engine(session)

    vocab = await engine.vocabulary(limit_per_group=10)

    assert vocab.clip_count == 1
    assert vocab.subjects[0] == ("hand", 1)


# --------------------------------------------------------------------------- #
# similar / more_like_this: engine behaviour
# --------------------------------------------------------------------------- #
def _seed_and_candidates(session: EngineSession) -> None:
    session.add(_item("ft_seed", _descriptor()))
    session.add(_item("ft_near", _descriptor(setting="outdoor street")))
    session.add(_item("ft_far", _descriptor(setting="kitchen")))
    session.add(_index_row("ft_seed", embedding=[0.2] * 4))
    session.add(_index_row("ft_near", embedding=[0.3] * 4))
    session.add(_index_row("ft_far", embedding=[0.4] * 4))


async def test_similar_happy_path_uses_seed_vector_and_keywords_without_llm() -> None:
    session = EngineSession()
    _seed_and_candidates(session)
    engine, embedding = _engine(session)

    result = await engine.similar("ft_seed", SearchFilters(), top_k=8)

    assert [candidate.footage_id for candidate in result.candidates] == [
        "ft_near",
        "ft_far",
    ]
    assert "seed" in result.stages_run
    assert "dense" not in result.stages_skipped
    assert result.parsed_query is not None
    assert result.parsed_query.keywords == ["charger", "smartphone"]
    # Zero LLM/embedding calls: the seed vector is reused verbatim.
    assert embedding.calls == 0
    # Search events store the request for eval with the seed id.
    assert session.events[-1].mode == "more_like_this"
    assert session.events[-1].request["seed_footage_id"] == "ft_seed"


async def test_similar_excludes_seed_from_candidates() -> None:
    session = EngineSession()
    _seed_and_candidates(session)
    engine, _ = _engine(session)

    result = await engine.similar("ft_seed", SearchFilters())

    ids = {candidate.footage_id for candidate in result.candidates}
    assert "ft_seed" not in ids
    assert ids == {"ft_near", "ft_far"}
    # The exclusion is a hard filter on index_rows, not just a post-filter.
    assert any(
        "footage.index_rows.footage_id NOT IN" in sql for sql in session.executed_sql
    )


async def test_similar_merges_seed_into_caller_exclusions() -> None:
    session = EngineSession()
    _seed_and_candidates(session)
    engine, _ = _engine(session)

    result = await engine.similar(
        "ft_seed", SearchFilters(exclude_footage_ids=["ft_far"])
    )

    assert {candidate.footage_id for candidate in result.candidates} == {"ft_near"}


async def test_similar_missing_seed_returns_404() -> None:
    session = EngineSession()
    _seed_and_candidates(session)
    engine, _ = _engine(session)

    from footage_service.errors import AppError

    with pytest.raises(AppError) as exc_info:
        await engine.similar("ft_missing", SearchFilters())

    assert exc_info.value.status_code == 404
    assert exc_info.value.code.value == "NOT_FOUND"


async def test_similar_without_seed_footage_id_is_a_validation_error() -> None:
    session = EngineSession()
    _seed_and_candidates(session)
    engine, _ = _engine(session)

    from footage_service.errors import AppError

    with pytest.raises(AppError) as exc_info:
        await engine.similar("", SearchFilters())

    assert exc_info.value.status_code == 422


async def test_more_like_this_mode_through_search_matches_similar() -> None:
    session = EngineSession()
    _seed_and_candidates(session)
    engine, embedding = _engine(session)

    result = await engine.search(_similar_request("ft_seed", top_k=5))

    assert [candidate.footage_id for candidate in result.candidates] == [
        "ft_near",
        "ft_far",
    ]
    assert embedding.calls == 0


async def test_more_like_this_sparse_stage_ranks_on_seed_keywords() -> None:
    session = EngineSession()
    _seed_and_candidates(session)
    engine, _ = _engine(session)

    result = await engine.search(_similar_request("ft_seed"))

    top = result.candidates[0]
    # The sparse English channel is present in the fused breakdown when explain.
    assert "rank_sparse_en" in top.breakdown


# --------------------------------------------------------------------------- #
# seed_query helper
# --------------------------------------------------------------------------- #
def test_seed_query_derives_query_from_seed_descriptor() -> None:
    from footage_service.search.hybrid_engine import _Seed

    seed = _Seed(
        footage_id="ft_seed",
        embedding=[0.2] * 4,
        keywords=("charger", "smartphone"),
        embedding_text="hand plugging charger into smartphone",
        shot_type="close_up",
        mood="calm",
    )
    query = seed_query(seed)
    assert query.visual == "hand plugging charger into smartphone"
    assert query.keywords == ["charger", "smartphone"]
    assert query.shot_type is not None
    assert query.mood is not None


# --------------------------------------------------------------------------- #
# HTTP round-trips
# --------------------------------------------------------------------------- #
async def test_vocabulary_route_roundtrip(
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    fake_db: FakeAsyncSession,
) -> None:
    item = _item(
        "ft_a",
        _descriptor(
            subjects=["hand"], keywords=["charger", "phone"], topic_tags=["tech"]
        ),
    )
    fake_db.items[item.id] = item
    fake_db.settings_values["vocab_version"] = 3

    resp = await client.get(
        "/internal/footage/vocabulary?limit_per_group=5", headers=auth_headers
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["vocab_version"] == "3"
    assert body["clip_count"] == 1
    assert body["subjects"] == [["hand", 1]]
    assert body["keywords"] == [["charger", 1], ["phone", 1]]


async def test_vocabulary_route_requires_internal_token(client: httpx.AsyncClient) -> None:
    resp = await client.get("/internal/footage/vocabulary")
    assert resp.status_code == 401


async def test_more_like_this_route_roundtrip(
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The route builds its engine with the real HTTP embedding provider; inject
    # a seed-backed engine over the in-memory session so the request exercises
    # the real dispatch, filters, fusion and response serialization.
    session = EngineSession()
    _seed_and_candidates(session)
    engine, embedding = _engine(session)
    monkeypatch.setattr(
        "footage_service.routers.footage.build_engine",
        lambda **_kwargs: engine,
    )

    resp = await client.post(
        "/internal/footage/search",
        headers=auth_headers,
        json={
            "mode": "more_like_this",
            "seed_footage_id": "ft_seed",
            "top_k": 5,
        },
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["schema_version"] == "0.2"
    assert [candidate["footage_id"] for candidate in body["candidates"]] == [
        "ft_near",
        "ft_far",
    ]
    assert body["parsed_query"]["keywords"] == ["charger", "smartphone"]
    assert embedding.calls == 0


async def test_more_like_this_route_missing_seed_returns_404(
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = EngineSession()
    _seed_and_candidates(session)
    engine, _ = _engine(session)
    monkeypatch.setattr(
        "footage_service.routers.footage.build_engine",
        lambda **_kwargs: engine,
    )

    resp = await client.post(
        "/internal/footage/search",
        headers=auth_headers,
        json={"mode": "more_like_this", "seed_footage_id": "ft_missing", "top_k": 5},
    )

    assert resp.status_code == 404, resp.text
    assert resp.json()["error"]["code"] == "NOT_FOUND"