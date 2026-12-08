"""T2-FT-02: Layer 0 Normalizer, Layer 1 lint/profile, Layer 3 multi-query.

Covers the TDD §13 cases for this task:

* short phrases (``<= 3`` words) never invent ``shot_type``/``mood``
* long phrases receive ``preferred_terms`` + the top-60 vocabulary, and a
  repeated call is served from ``footage.llm_cache`` without a second LLM call
* LLM timeout/error falls back to the raw path without a ``500``
* ``fast_raw=True`` skips the Normalizer and embeds the raw sentence once
* ``smart=False`` runs sparse-only with no LLM and no embedding call
* ``mode='structured'`` invalid query raises ``422`` in ``ErrorResponse`` shape
* ``SearchProfileV1.avoid_default`` merges into ``avoid`` up to 5, query wins
* ``mode='browse'`` orders by ``created_at DESC`` without vector/RRF
* multi-query embeds ``[visual] + alt_visuals`` once and fuses at 1.0/0.6/0.6
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from contracts.api import (
    FootageVocabulary,
    SearchContext,
    SearchRequest,
)
from contracts.enums import MoodType, ShotType
from contracts.models import FootageMetadataV0, SceneVisualQueryV2, SearchProfileV1
from sqlalchemy.sql.elements import TextClause

from footage_service.config import Settings
from footage_service.models import FootageItem, FootageSetting, IndexRow, LlmCache
from footage_service.providers.llm import LLMJsonResult, LLMUnavailableError
from footage_service.search import HybridFootageEngine, HybridSearchDependencies
from footage_service.search.fusion import DENSE_ALT_WEIGHT, DENSE_WEIGHT
from footage_service.search.hybrid_engine import (
    MULTI_QUERY_WEIGHTS,
    _merge_avoid_default,
)
from footage_service.search.normalizer import (
    Normalizer,
    ShortNormalizeOutput,
    top_vocabulary_terms,
)

LONG_VISUAL = "A hand plugs a charger cable into a smartphone on a desk."
SHORT_TEXT = "sạc pin nhanh"  # 3 whitespace tokens -> short-phrase branch
LONG_TEXT = "Một bàn tay cắm sạc nhanh vào điện thoại thông minh đặt trên bàn làm việc."


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "app_env": "test",
        "embedding_dim": 4,
        "embedding_model": "gemini/gemini-embedding-001",
        "template_variant": "natural",
        "engine_impl": "hybrid",
        "llm_fast_model": "high",
        "normalize_timeout_ms": 1500,
    }
    base.update(overrides)
    return Settings(**base)


# --------------------------------------------------------------------------- #
# In-memory session (retrieval + llm_cache aware)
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

    def scalar_one(self) -> Any:
        return self._rows[0]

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


class Session:
    """Just enough ``AsyncSession`` for engine and normalizer run-throughs."""

    def __init__(self) -> None:
        self.items: dict[str, FootageItem] = {}
        self.index_rows: list[IndexRow] = []
        self.events: list[Any] = []
        self.settings: dict[str, FootageSetting] = {}
        self.llm_cache: dict[str, LlmCache] = {}
        # ``vector literal -> ordered footage ids`` for the dense channel.
        self.dense_hits: dict[str, list[str]] = {}
        self.default_dense: list[str] = []
        self.sparse_en_hits: list[str] = []
        self.sparse_orig_hits: list[str] = []

    # -- writes ---------------------------------------------------------- #
    def add(self, obj: Any) -> None:
        if isinstance(obj, FootageItem):
            if obj.created_at is None:
                obj.created_at = datetime.now(UTC)
            self.items[obj.id] = obj
        elif isinstance(obj, IndexRow):
            self.index_rows.append(obj)
        elif isinstance(obj, FootageSetting):
            self.settings[obj.key] = obj
        elif isinstance(obj, LlmCache):
            self.llm_cache[obj.cache_key] = obj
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
        if model is LlmCache:
            return self.llm_cache.get(ident)
        return None

    # -- reads ----------------------------------------------------------- #
    async def execute(self, stmt: Any) -> _Result:
        if isinstance(stmt, TextClause):
            return _Result()
        sql = str(stmt)
        params = dict(stmt.compile().params)

        if "footage.llm_cache" in sql:
            key = _first_param(params, "cache_key")
            row = self.llm_cache.get(key) if key is not None else None
            return _Result([row] if row is not None else [])

        if "footage.settings" in sql:
            return _Result([self.settings.get("index_epoch")])

        if "JOIN footage.items" in sql:
            ids = self._retrieved_ids(sql, params)
            return _Result([self._retrieval_tuple(index, fid) for index, fid in enumerate(ids)])

        if "footage.index_rows.embedding_text" in sql:
            ids = self._param_list(sql, params, _ITEMS_IN) or list(self.items)
            return _Result(
                [_MappedRow(self._facts(row)) for row in self._matching_ids(ids)]
            )

        if "FROM footage.items" in sql:
            wanted = self._param_list(sql, params, _ITEMS_IN)
            items = list(self.items.values())
            if wanted is not None:
                items = [item for item in items if item.id in wanted]
            items.sort(key=lambda item: item.created_at, reverse=True)
            return _Result(items)

        # ``_index_exists``: LIMIT 1 over index_rows.
        return _Result(first=self.index_rows[0] if self.index_rows else None)

    # -- helpers --------------------------------------------------------- #
    def _retrieved_ids(self, sql: str, params: dict[str, Any]) -> list[str]:
        if " <=> " in sql:
            literal = _first_param(params, "qvec")
            if literal is None:
                return self.default_dense
            return self.dense_hits.get(str(literal), self.default_dense)
        if "sparse_query_orig" in params:
            return self.sparse_orig_hits
        if "sparse_query_en" in params:
            return self.sparse_en_hits
        return []

    def _matching_ids(self, ids: list[str]) -> list[str]:
        return [footage_id for footage_id in ids if footage_id in self.items]

    @staticmethod
    def _retrieval_tuple(index: int, footage_id: str) -> tuple[Any, ...]:
        return (f"r_{footage_id}_{index}", footage_id, "primary", None, None, 0.9 - index * 0.01)

    def _facts(self, footage_id: str) -> dict[str, Any]:
        row = next(row for row in self.index_rows if row.footage_id == footage_id)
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

    @staticmethod
    def _param_list(
        sql: str, params: dict[str, Any], pattern: re.Pattern[str]
    ) -> list[Any] | None:
        match = pattern.search(sql)
        if match is None:
            return None
        value = params.get(match.group(1))
        return list(value) if isinstance(value, (list, tuple)) else None


def _first_param(params: dict[str, Any], prefix: str) -> Any:
    for key, value in params.items():
        if key.startswith(prefix):
            return value
    return None


# --------------------------------------------------------------------------- #
# Stubs
# --------------------------------------------------------------------------- #
class StubLLM:
    def __init__(
        self,
        *,
        data: Any = None,
        fail: Exception | None = None,
        delay_s: float = 0.0,
    ) -> None:
        self.data = data
        self.fail = fail
        self.delay_s = delay_s
        self.calls = 0
        self.payloads: list[dict[str, Any]] = []
        self.schemas: list[Any] = []

    async def complete_json(
        self,
        kind: str,
        system_prompt: str,
        user_payload: dict[str, Any],
        schema_cls: Any,
        *,
        model: str,
        timeout_s: float,
    ) -> LLMJsonResult[Any]:
        self.calls += 1
        self.payloads.append(user_payload)
        self.schemas.append(schema_cls)
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        if self.fail is not None:
            raise self.fail
        data = self.data
        if isinstance(data, type):
            data = data
        return LLMJsonResult(
            data=data, input_tokens=100, output_tokens=40, cost_usd=0.0001
        )


class StubEmbedding:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self._next = 0

    async def embed_query(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        vectors = []
        for _ in texts:
            self._next += 1
            vectors.append([float(self._next)] * 4)
        return vectors

    async def embed_passage(self, texts: list[str]) -> list[list[float]]:
        return await self.embed_query(texts)

    @property
    def call_count(self) -> int:
        return len(self.calls)


# --------------------------------------------------------------------------- #
# Clip builders
# --------------------------------------------------------------------------- #
def _descriptor_dict() -> dict[str, Any]:
    return {
        "canonical": {
            "visual": LONG_VISUAL,
            "subjects": ["hand", "smartphone"],
            "actions": ["plugging in"],
            "keywords": ["charger", "smartphone"],
        },
        "original": {
            "lang": "en",
            "title": "Charging a phone",
            "visual": LONG_VISUAL,
            "keywords": ["charger", "smartphone"],
        },
        "canonical_source": "user",
        "canonical_reviewed": True,
    }


def add_clip(
    session: Session,
    footage_id: str,
    *,
    created_at: datetime | None = None,
    embedding: list[float] | None = None,
) -> None:
    item = FootageItem(
        id=footage_id,
        status="ready",
        raw_key=f"{footage_id}/raw.mp4",
        duration_s=10.0,
        orientation="vertical",
        source="library",
        metadata_json=FootageMetadataV0(
            title="Charging a phone",
            description=LONG_VISUAL,
        ).model_dump(),
        descriptor=_descriptor_dict(),
        is_active=True,
        created_at=created_at or datetime.now(UTC),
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
            embedding_text="hand plugging charger into smartphone",
            embedding=embedding or [0.1] * 4,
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
    )


def engine_for(
    session: Session,
    *,
    embedding: StubEmbedding | None = None,
    llm: StubLLM | None = None,
    settings: Settings | None = None,
) -> tuple[HybridFootageEngine, StubEmbedding]:
    provider = embedding or StubEmbedding()
    engine = HybridFootageEngine(
        HybridSearchDependencies(
            session=session,  # type: ignore[arg-type]
            settings=settings or _settings(),
            embedding=provider,
            llm=llm,  # type: ignore[arg-type]
        )
    )
    return engine, provider


def _free_text_request(text: str = SHORT_TEXT, **overrides: Any) -> SearchRequest:
    base: dict[str, Any] = {
        "mode": "free_text",
        "text": text,
        "context": SearchContext(project_id="p1", scene_id="s1"),
        "top_k": 20,
    }
    base.update(overrides)
    return SearchRequest(**base)


def _valid_query(**updates: Any) -> SceneVisualQueryV2:
    base = {
        "visual": LONG_VISUAL,
        "subjects": ["hand", "smartphone"],
        "actions": ["plugging in"],
        "keywords": ["charger", "phone"],
    }
    base.update(updates)
    return SceneVisualQueryV2(**base)


# --------------------------------------------------------------------------- #
# Layer 0: short phrase
# --------------------------------------------------------------------------- #
async def test_short_phrase_does_not_invent_shot_type_or_mood() -> None:
    session = Session()
    stub = StubLLM(
        data=ShortNormalizeOutput(
            visual=LONG_VISUAL,
            keywords=["charger", "pin"],
            subjects=["hand"],
            actions=["plugging in"],
        )
    )
    normalizer = Normalizer(session, _settings(), llm=stub)  # type: ignore[arg-type]

    result = await normalizer.normalize(SHORT_TEXT)

    assert result.parsed_query is not None
    assert result.parsed_query.shot_type == ShotType.UNKNOWN
    assert result.parsed_query.mood == MoodType.UNKNOWN
    assert result.parsed_query.visual == LONG_VISUAL
    # The short phrase path never offers shot_type/mood to the model.
    assert "shot_type" not in ShortNormalizeOutput.model_fields
    assert "mood" not in ShortNormalizeOutput.model_fields
    assert result.stages_run == ["normalize"]
    # Prompt payload carries the phrase and no vocabulary terms.
    assert stub.payloads[0]["text"] == SHORT_TEXT
    assert stub.payloads[0]["vocabulary_terms"] == []


# --------------------------------------------------------------------------- #
# Layer 0: long phrase, preferred terms, vocabulary, cache
# --------------------------------------------------------------------------- #
async def test_long_phrase_uses_preferred_terms_vocabulary_and_cache() -> None:
    session = Session()
    stub = StubLLM(
        data=_valid_query(shot_type=ShotType.CLOSE_UP, mood=MoodType.CALM)
    )
    vocab = [f"term{index}" for index in range(70)]
    profile = SearchProfileV1(preferred_terms=["charger", "pin"])
    normalizer = Normalizer(
        session,  # type: ignore[arg-type]
        _settings(),
        llm=stub,
        vocabulary_loader=_async_return(vocab),
    )

    first = await normalizer.normalize(LONG_TEXT, profile=profile, topic_id="t1")
    second = await normalizer.normalize(LONG_TEXT, profile=profile, topic_id="t1")

    assert first.parsed_query is not None
    assert first.parsed_query.shot_type == ShotType.CLOSE_UP
    assert stub.calls == 1  # second call served from footage.llm_cache
    assert second.parsed_query is not None
    assert stub.payloads[0]["topic_preferred_terms"] == ["charger", "pin"]
    assert len(stub.payloads[0]["vocabulary_terms"]) == 60
    assert stub.schemas[0] is SceneVisualQueryV2
    assert session.llm_cache  # cache row written


async def test_top_vocabulary_terms_merges_groups_and_caps() -> None:
    vocab = FootageVocabulary(
        vocab_version="7",
        clip_count=4,
        subjects=[("hand", 3), ("phone", 2)],
        settings=[("desk", 4)],
        keywords=[("smartphone", 2), ("phone", 1)],
        shot_types={"close_up": 4},
        moods={"calm": 4},
        topic_tags=[("tech", 5)],
    )
    terms = top_vocabulary_terms(vocab, limit=3)
    assert terms == ["tech", "desk", "hand"]
    assert len(top_vocabulary_terms(vocab, limit=60)) == 5


# --------------------------------------------------------------------------- #
# Layer 0: timeout / LLM error fallback never raises
# --------------------------------------------------------------------------- #
async def test_llm_error_falls_back_to_raw_path_without_500() -> None:
    session = Session()
    add_clip(session, "ft_a")
    session.default_dense = ["ft_a"]
    session.sparse_orig_hits = ["ft_a"]
    stub = StubLLM(fail=LLMUnavailableError("gateway down"))
    engine, embedding = engine_for(session, llm=stub)

    result = await engine.search(_free_text_request(LONG_TEXT))

    assert [c.footage_id for c in result.candidates] == ["ft_a"]
    assert "normalize" in result.stages_skipped
    assert "gateway down" in result.stages_skipped["normalize"]
    assert result.parsed_query is None  # raw path: UI shows no parsed query
    assert embedding.call_count == 1  # raw sentence still embedded
    assert session.events[-1].stages_skipped == result.stages_skipped


async def test_normalizer_timeout_falls_back_to_raw_path() -> None:
    session = Session()
    add_clip(session, "ft_a")
    session.default_dense = ["ft_a"]
    stub = StubLLM(data=_valid_query(), delay_s=1.0)
    engine, _ = engine_for(
        session, llm=stub, settings=_settings(normalize_timeout_ms=20)
    )

    result = await engine.search(_free_text_request(LONG_TEXT))

    assert "normalize" in result.stages_skipped
    assert result.candidates


async def test_invalid_normalizer_output_is_repaired_then_falls_back() -> None:
    session = Session()
    add_clip(session, "ft_a")
    session.default_dense = ["ft_a"]
    # ``visual`` is too short, so validation fails on every attempt.
    stub = StubLLM(data=_valid_query(visual="Tiny clip."))
    engine, _ = engine_for(session, llm=stub)

    result = await engine.search(_free_text_request(LONG_TEXT))

    assert stub.calls == 2  # one repair attempt
    assert "normalize" in result.stages_skipped
    assert result.candidates


# --------------------------------------------------------------------------- #
# Layer 0: fast_raw and smart=False
# --------------------------------------------------------------------------- #
async def test_fast_raw_skips_normalizer_and_embeds_raw_text() -> None:
    session = Session()
    add_clip(session, "ft_a")
    session.default_dense = ["ft_a"]
    session.sparse_orig_hits = ["ft_a"]
    stub = StubLLM(data=_valid_query())
    engine, embedding = engine_for(session, llm=stub)

    result = await engine.search(_free_text_request(SHORT_TEXT, fast_raw=True))

    assert stub.calls == 0
    assert embedding.call_count == 1
    assert embedding.calls[0] == [SHORT_TEXT]
    assert result.parsed_query is None
    assert "normalize" in result.stages_skipped
    assert "rerank_b" in result.stages_skipped
    assert [c.footage_id for c in result.candidates] == ["ft_a"]


async def test_smart_false_runs_sparse_only_without_llm_or_embedding() -> None:
    session = Session()
    add_clip(session, "ft_a")
    session.sparse_orig_hits = ["ft_a"]
    stub = StubLLM(data=_valid_query())
    engine, embedding = engine_for(session, llm=stub)

    result = await engine.search(_free_text_request(SHORT_TEXT, smart=False))

    assert stub.calls == 0
    assert embedding.call_count == 0
    assert result.stages_skipped["normalize"] == "smart=false: sparse only"
    assert result.stages_skipped["dense"] == "smart=false: sparse only"
    assert [c.footage_id for c in result.candidates] == ["ft_a"]


# --------------------------------------------------------------------------- #
# Layer 1: structured lint -> 422
# --------------------------------------------------------------------------- #
async def test_structured_invalid_query_raises_422() -> None:
    session = Session()
    engine, _ = engine_for(session)
    query = SceneVisualQueryV2(visual="Close-up of hand")
    request = SearchRequest(
        mode="structured",
        query=query,
        context=SearchContext(scene_id="s1"),
    )

    from footage_service.errors import AppError

    with pytest.raises(AppError) as exc_info:
        await engine.search(request)

    error = exc_info.value
    assert error.status_code == 422
    assert error.code.value == "VALIDATION_ERROR"
    assert error.details[0].field == "visual"
    assert error.details[0].reason == "VISUAL_LEN"


async def test_structured_invalid_query_route_returns_error_response(
    client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> None:
    resp = await client.post(
        "/internal/footage/search",
        headers=auth_headers,
        json={
            "mode": "structured",
            "query": {"visual": "Close-up of hand"},
            "top_k": 5,
        },
    )

    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    detail = body["error"]["details"][0]
    assert detail["field"] == "visual"
    assert detail["reason"] == "VISUAL_LEN"


# --------------------------------------------------------------------------- #
# Layer 1: avoid_default merge + keyword normalization
# --------------------------------------------------------------------------- #
def test_avoid_default_merges_query_first_up_to_five() -> None:
    query = _valid_query(avoid=["competitor"], keywords=["#Charger", "PHONE", "phone"])
    profile = SearchProfileV1(
        avoid_default=["logo", "text", "car", "sky", "brand", "extra"]
    )

    merged = _merge_avoid_default(query, profile)

    assert merged.avoid == ["competitor", "logo", "text", "car", "sky"]
    assert merged.keywords == ["charger", "phone"]
    # The original model is untouched.
    assert query.avoid == ["competitor"]


def test_avoid_default_empty_profile_keeps_query_but_normalizes_keywords() -> None:
    query = _valid_query(keywords=["#Charger", "PHONE"])
    merged = _merge_avoid_default(query, SearchProfileV1())
    assert merged.avoid == []
    assert merged.keywords == ["charger", "phone"]


async def test_structured_search_returns_merged_parsed_query() -> None:
    session = Session()
    add_clip(session, "ft_a")
    session.default_dense = ["ft_a"]
    engine, _ = engine_for(session)
    profile = SearchProfileV1(avoid_default=["logo"], boost_topic_tags=["tech"])

    result = await engine.search(
        SearchRequest(
            mode="structured",
            query=_valid_query(keywords=["#Charger", "PHONE"], avoid=["car"]),
            context=SearchContext(scene_id="s1", est_duration_s=None),
            top_k=20,
        ),
        search_profile=profile,
    )

    assert result.parsed_query is not None
    assert result.parsed_query.avoid == ["car", "logo"]
    assert result.parsed_query.keywords == ["charger", "phone"]
    assert "lint" in result.stages_run


# --------------------------------------------------------------------------- #
# browse mode
# --------------------------------------------------------------------------- #
async def test_browse_orders_by_created_at_without_vector_or_rrf() -> None:
    session = Session()
    now = datetime.now(UTC)
    add_clip(session, "ft_old", created_at=now - timedelta(hours=2))
    add_clip(session, "ft_mid", created_at=now - timedelta(hours=1))
    add_clip(session, "ft_new", created_at=now)
    engine, embedding = engine_for(session)

    result = await engine.search(
        SearchRequest(mode="browse", context=SearchContext(), top_k=2)
    )

    assert [c.footage_id for c in result.candidates] == ["ft_new", "ft_mid"]
    assert embedding.call_count == 0
    assert "browse" in result.stages_run
    assert "retrieval" not in result.stages_run
    assert "fusion" not in result.stages_run
    assert result.candidates[0].score == 1.0


# --------------------------------------------------------------------------- #
# Layer 3: multi-query
# --------------------------------------------------------------------------- #
async def test_multi_query_embeds_once_and_fuses_with_weights() -> None:
    session = Session()
    for footage_id in ("ft_a", "ft_b", "ft_c"):
        add_clip(session, footage_id)
    # Vectors come back as [1.0]*4, [2.0]*4, [3.0]*4 from StubEmbedding.
    session.dense_hits = {
        "[1.0,1.0,1.0,1.0]": ["ft_a", "ft_b", "ft_c"],
        "[2.0,2.0,2.0,2.0]": ["ft_b", "ft_a"],
        "[3.0,3.0,3.0,3.0]": ["ft_c", "ft_a"],
    }
    engine, embedding = engine_for(
        session, settings=_settings(enable_multi_query=True)
    )
    query = _valid_query(
        alt_visuals=[
            "Phone screen showing battery percentage rising on a desk.",
            "Person checking a phone outdoors in daylight.",
        ],
        keywords=["charger"],
    )

    result = await engine.search(
        SearchRequest(
            mode="structured",
            query=query,
            context=SearchContext(scene_id="s1", est_duration_s=None),
            top_k=20,
        )
    )

    # One batch call covering ``[visual] + alt_visuals``.
    assert embedding.call_count == 1
    assert len(embedding.calls[0]) == 3
    assert query.visual in embedding.calls[0][0]
    assert query.alt_visuals[0] in embedding.calls[0][1]
    assert query.alt_visuals[1] in embedding.calls[0][2]
    assert MULTI_QUERY_WEIGHTS == (DENSE_WEIGHT, DENSE_ALT_WEIGHT, DENSE_ALT_WEIGHT)

    ids = [candidate.footage_id for candidate in result.candidates]
    assert ids == ["ft_a", "ft_b", "ft_c"]
    assert len(ids) == len(set(ids))  # de-duplicated clips

    # ft_a gets 1.0 + 0.6 + 0.6 contributions and must out-rank the others.
    top = result.candidates[0]
    assert top.score == 1.0
    assert set(top.breakdown) >= {"rank_dense", "rank_dense_alt_1", "rank_dense_alt_2"}
    assert top.breakdown["rank_dense"] == 1.0


async def test_multi_query_target_weights_are_primary_one_and_alts_point_six() -> None:
    session = Session()
    engine, _ = engine_for(session, settings=_settings(enable_multi_query=True))
    query = _valid_query(
        alt_visuals=["Phone screen showing a battery chart.", "Person outdoors at noon."]
    )
    request = SearchRequest(
        mode="structured",
        query=query,
        context=SearchContext(scene_id="s1", est_duration_s=None),
    )

    prepared = await engine._prepare(request, None, [])
    target = engine._text_target(prepared)

    assert target.weights == (DENSE_WEIGHT, DENSE_ALT_WEIGHT, DENSE_ALT_WEIGHT)
    assert target.weights == (1.0, 0.6, 0.6)
    assert len(target.embedding_texts) == 3
    assert query.visual in target.embedding_texts[0]
    assert query.alt_visuals[0] in target.embedding_texts[1]


async def test_multi_query_flag_off_embeds_only_the_visual() -> None:
    session = Session()
    add_clip(session, "ft_a")
    session.default_dense = ["ft_a"]
    engine, embedding = engine_for(session)
    query = _valid_query(alt_visuals=["Phone screen showing a battery chart."])

    await engine.search(
        SearchRequest(
            mode="structured",
            query=query,
            context=SearchContext(scene_id="s1", est_duration_s=None),
            top_k=20,
        )
    )

    assert embedding.call_count == 1
    assert len(embedding.calls[0]) == 1


async def test_multi_query_caps_variants_at_three() -> None:
    session = Session()
    add_clip(session, "ft_a")
    session.default_dense = ["ft_a"]
    engine, embedding = engine_for(
        session, settings=_settings(enable_multi_query=True)
    )
    query = _valid_query(
        alt_visuals=["Alt visual number one here.", "Alt visual number two here."]
    )

    await engine.search(
        SearchRequest(
            mode="structured",
            query=query,
            context=SearchContext(scene_id="s1", est_duration_s=None),
            top_k=20,
        )
    )

    assert embedding.call_count == 1
    assert len(embedding.calls[0]) == 3
    assert len(embedding.calls[0]) <= 3  # visual + 2 alt visuals


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _async_return(value: Any) -> Any:
    async def _loader() -> Any:
        return value

    return _loader