"""Tests for ``footage_service.scripts.migrate_v1_to_v2`` (T1-FT-06).

The fake session is local to this module so ``conftest.py`` stays untouched.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

import pytest
from contracts.enums import FootageStatus, IndexStatus, Orientation
from contracts.footage_utils import compute_descriptor_hash
from contracts.models import FootageDescriptorV2, FootageMetadataV0
from sqlalchemy.dialects import postgresql

from footage_service.config import Settings
from footage_service.models import (
    FootageItem,
    FootageSetting,
    IndexRow,
    LlmCache,
)
from footage_service.providers.llm import LLMJsonResult, LLMUnavailableError
from footage_service.scripts.migrate_v1_to_v2 import (
    _RateLimiter,
    _top_keywords,
    migrate_v1_to_v2,
)


class FakeExecuteResult:
    def __init__(self, rows: list[Any] | None = None) -> None:
        self._rows = rows or []

    def scalar_one_or_none(self) -> Any:
        return self._rows[0] if self._rows else None

    def scalars(self) -> FakeExecuteResult:
        return self

    def all(self) -> list[Any]:
        return self._rows


class FakeSession:
    """Minimal in-memory session covering the queries the migration issues."""

    def __init__(self) -> None:
        self.items: dict[str, FootageItem] = {}
        self.index_rows: dict[str, IndexRow] = {}
        self.settings_values: dict[str, int] = {}
        self.llm_cache: dict[str, LlmCache] = {}
        self.added: list[Any] = []
        self.commit_count = 0
        self.rolled_back = False

    def add(self, obj: Any) -> None:
        self.added.append(obj)
        if isinstance(obj, FootageItem):
            self.items[obj.id] = obj
        elif isinstance(obj, IndexRow):
            self.index_rows[obj.row_id] = obj
        elif isinstance(obj, FootageSetting):
            self.settings_values[obj.key] = int(obj.value)
        elif isinstance(obj, LlmCache):
            self.llm_cache[obj.cache_key] = obj

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        self.commit_count += 1

    async def rollback(self) -> None:
        self.rolled_back = True

    async def delete(self, obj: Any) -> None:
        if isinstance(obj, IndexRow):
            self.index_rows.pop(obj.row_id, None)

    async def get(self, model: type[Any], ident: str) -> Any:
        if model is FootageItem:
            return self.items.get(ident)
        if model is IndexRow:
            return self.index_rows.get(ident)
        if model is FootageSetting:
            if ident in self.settings_values:
                return FootageSetting(key=ident, value=self.settings_values[ident])
        if model is LlmCache:
            return self.llm_cache.get(ident)
        return None

    async def execute(self, stmt: Any) -> FakeExecuteResult:
        compiled = str(
            stmt.compile(
                dialect=postgresql.dialect(),
                compile_kwargs={"literal_binds": False},
            )
        )
        params = stmt.compile(dialect=postgresql.dialect()).params

        if "llm_cache" in compiled:
            key = next((v for k, v in params.items() if k.startswith("cache_key")), None)
            row = self.llm_cache.get(key)
            return FakeExecuteResult([row] if row is not None else [])

        if "index_rows" in compiled:
            rows = list(self.index_rows.values())
            footage_id = next(
                (v for k, v in params.items() if k.startswith("footage_id")), None
            )
            if footage_id is not None:
                rows = [r for r in rows if r.footage_id == footage_id]
            kind = next((v for k, v in params.items() if k.startswith("kind")), None)
            if kind is not None:
                rows = [r for r in rows if r.kind == kind]
            return FakeExecuteResult(rows)

        if "descriptor IS NULL" in compiled:
            rows = [r for r in self.items.values() if r.descriptor is None]
            limit = next(
                (
                    v
                    for k, v in params.items()
                    if k.startswith("param_1") or k.startswith("limit")
                ),
                None,
            )
            if isinstance(limit, int):
                rows = rows[:limit]
            return FakeExecuteResult(rows)

        return FakeExecuteResult([])


class FakeEmbedding:
    def __init__(self) -> None:
        self.calls = 0

    async def embed_query(self, texts: list[str]) -> list[list[float]]:
        return await self.embed_passage(texts)

    async def embed_passage(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        return [[0.1, 0.2, 0.3, 0.4] for _ in texts]


class CountingLLM:
    """Returns English canonical text and records call count / concurrency."""

    def __init__(self, *, delay_s: float = 0.0, fail_titles: set[str] | None = None) -> None:
        self.calls = 0
        self.in_flight = 0
        self.max_in_flight = 0
        self.delay_s = delay_s
        self.fail_titles = fail_titles or set()

    async def complete_json(
        self,
        kind: str,
        system_prompt: str,
        user_payload: dict[str, Any],
        schema_cls: type[Any],
        *,
        model: str,
        timeout_s: float,
    ) -> LLMJsonResult[Any]:
        title = str(user_payload.get("original", {}).get("title", ""))
        self.calls += 1
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            if self.delay_s:
                await asyncio.sleep(self.delay_s)
            if title in self.fail_titles:
                raise LLMUnavailableError(f"forced failure for {title!r}")
            data = schema_cls(
                visual="Close-up of a hand plugging a charger into a smartphone.",
                subjects=["hand", "smartphone"],
                actions=["plugging in"],
                setting="indoor desk",
                keywords=["charger", "smartphone"],
            )
            return LLMJsonResult(data=data, input_tokens=10, output_tokens=5, cost_usd=0.0)
        finally:
            self.in_flight -= 1


def _settings() -> Settings:
    return Settings(
        app_env="test",
        embedding_dim=4,
        embedding_model="gemini/gemini-embedding-001",
        template_variant="natural",
        llm_fast_model="high",
    )


def _vi_item(footage_id: str, title: str = "Cắm sạc điện thoại") -> FootageItem:
    metadata = FootageMetadataV0(
        title=title,
        description="cận cảnh tay cắm sạc vào điện thoại",
        summary="quay ở bàn làm việc",
        tags=["sạc", "điện thoại"],
    )
    return FootageItem(
        id=footage_id,
        status=FootageStatus.READY.value,
        raw_key=f"{footage_id}/raw.mp4",
        duration_s=8.0,
        orientation=Orientation.VERTICAL.value,
        metadata_json=metadata.model_dump(mode="json"),
        descriptor=None,
        is_active=True,
        created_at=datetime.now(UTC),
    )


def _en_item(footage_id: str) -> FootageItem:
    metadata = FootageMetadataV0(
        title="Charging a phone",
        description="Close-up of a hand plugging a charger into a smartphone.",
        tags=["charger", "smartphone"],
    )
    return FootageItem(
        id=footage_id,
        status=FootageStatus.READY.value,
        raw_key=f"{footage_id}/raw.mp4",
        duration_s=8.0,
        orientation=Orientation.VERTICAL.value,
        metadata_json=metadata.model_dump(mode="json"),
        descriptor=None,
        is_active=True,
        created_at=datetime.now(UTC),
    )


async def _noop_publish(job: Any) -> None:
    return None


async def _run(
    session: FakeSession,
    llm: CountingLLM,
    *,
    limit: int | None = None,
    max_concurrency: int = 4,
) -> Any:
    published: list[Any] = []

    async def publish(job: Any) -> None:
        published.append(job)

    report = await migrate_v1_to_v2(
        session=session,
        settings=_settings(),
        llm=llm,
        embedding=FakeEmbedding(),
        publish_index_job=publish,
        publish_reindex_job=_noop_publish,
        limit=limit,
        max_concurrency=max_concurrency,
        rate_limit_per_second=None,
        batch_size=64,
        progress_every=1,
    )
    report.published = published  # type: ignore[attr-defined]
    return report


@pytest.mark.asyncio
async def test_legacy_clip_is_migrated_with_required_fields() -> None:
    session = FakeSession()
    item = _vi_item("ft_vi")
    session.add(item)
    original_metadata = dict(item.metadata_json)
    llm = CountingLLM()

    report = await _run(session, llm)

    assert report.selected == 1
    assert report.migrated == 1
    assert report.canonical_failed == 0
    assert report.indexed == 1
    assert llm.calls == 1

    descriptor = FootageDescriptorV2.model_validate(item.descriptor)
    assert descriptor.original.lang == "vi"
    assert descriptor.original.title == "Cắm sạc điện thoại"
    assert descriptor.canonical.visual.startswith("Close-up")
    assert descriptor.canonical_source == "auto_translated"
    assert descriptor.canonical_reviewed is False
    assert descriptor.shot_type.value == "unknown"
    assert descriptor.mood.value == "unknown"

    assert item.needs_review is True
    assert item.completeness is not None
    assert item.descriptor_hash == compute_descriptor_hash(descriptor)
    assert item.index_status == IndexStatus.INDEXED.value

    # Legacy v0.1 data is preserved verbatim for the SearchV0Adapter.
    assert item.metadata_json == original_metadata

    assert len(session.index_rows) == 1
    index_row = next(iter(session.index_rows.values()))
    assert index_row.footage_id == "ft_vi"
    assert index_row.needs_review is True
    assert index_row.shot_type == "unknown"
    assert index_row.mood == "unknown"


@pytest.mark.asyncio
async def test_english_clip_skips_llm_and_uses_user_source() -> None:
    session = FakeSession()
    item = _en_item("ft_en")
    session.add(item)
    llm = CountingLLM()

    report = await _run(session, llm)

    assert report.migrated == 1
    assert llm.calls == 0
    descriptor = FootageDescriptorV2.model_validate(item.descriptor)
    assert descriptor.canonical_source == "user"
    # Migration always requires review even for English input.
    assert descriptor.canonical_reviewed is False
    assert item.needs_review is True


@pytest.mark.asyncio
async def test_second_run_is_a_noop() -> None:
    session = FakeSession()
    session.add(_vi_item("ft_a", title="Cắm sạc điện thoại"))
    session.add(_en_item("ft_b"))
    llm = CountingLLM()

    first = await _run(session, llm)
    assert first.migrated == 2
    assert llm.calls == 1
    commits_after_first = session.commit_count
    llm_calls_after_first = llm.calls
    embedding_calls_after_first = len(session.index_rows)

    second = await _run(session, llm)

    assert second.selected == 0
    assert second.migrated == 0
    assert llm.calls == llm_calls_after_first
    assert session.commit_count == commits_after_first
    assert len(session.index_rows) == embedding_calls_after_first
    assert all(item.descriptor is not None for item in session.items.values())


@pytest.mark.asyncio
async def test_concurrency_is_bounded_to_four() -> None:
    session = FakeSession()
    for i in range(12):
        session.add(_vi_item(f"ft_{i:02d}", title=f"Cắm sạc {i}"))
    llm = CountingLLM(delay_s=0.02)

    report = await _run(session, llm, max_concurrency=4)

    assert report.migrated == 12
    assert llm.calls == 12
    assert 1 < llm.max_in_flight <= 4


@pytest.mark.asyncio
async def test_llm_failure_isolated_to_one_clip() -> None:
    session = FakeSession()
    failing = _vi_item("ft_bad", title="Cắm sạc hỏng")
    healthy = _vi_item("ft_good", title="Cắm sạc tốt")
    session.add(failing)
    session.add(healthy)
    llm = CountingLLM(fail_titles={"Cắm sạc hỏng"})

    report = await _run(session, llm, max_concurrency=2)

    assert report.migrated == 2
    assert report.canonical_failed == 1

    # Both descriptors are saved; the failing clip retries indexing asynchronously.
    assert failing.descriptor is not None
    assert healthy.descriptor is not None
    assert failing.index_status == IndexStatus.PENDING.value
    assert healthy.index_status == IndexStatus.INDEXED.value
    assert failing.needs_review is True
    failed_descriptor = FootageDescriptorV2.model_validate(failing.descriptor)
    assert failed_descriptor.canonical_source == "auto_translated"
    published_ids = [job.footage_id for job in report.published]
    assert published_ids == ["ft_bad"]


@pytest.mark.asyncio
async def test_non_ready_clip_saves_descriptor_without_indexing() -> None:
    session = FakeSession()
    item = _en_item("ft_processing")
    item.status = FootageStatus.PROCESSING.value
    session.add(item)
    llm = CountingLLM()

    report = await _run(session, llm)

    assert report.migrated == 1
    assert report.indexed == 0
    assert item.descriptor is not None
    assert session.index_rows == {}
    assert report.published == []


@pytest.mark.asyncio
async def test_dry_run_writes_nothing() -> None:
    session = FakeSession()
    item = _en_item("ft_dry")
    session.add(item)
    llm = CountingLLM()

    report = await migrate_v1_to_v2(
        session=session,
        settings=_settings(),
        llm=llm,
        embedding=FakeEmbedding(),
        publish_index_job=_noop_publish,
        publish_reindex_job=_noop_publish,
        dry_run=True,
        progress_every=0,
    )

    assert report.dry_run is True
    assert report.migrated == 1
    assert item.descriptor is None
    assert session.commit_count == 0
    assert session.index_rows == {}


@pytest.mark.asyncio
async def test_rate_limiter_enforces_min_interval() -> None:
    limiter = _RateLimiter(0.05)
    loop = asyncio.get_running_loop()
    await limiter.wait()
    start = loop.time()
    await limiter.wait()
    assert loop.time() - start >= 0.04


def test_top_keywords_are_aggregated_and_ranked() -> None:
    result = _top_keywords(
        [["charger", "phone"], ["charger", "battery"], ["charger", "phone"]],
        limit=2,
    )
    assert result[0] == "charger"
    assert len(result) == 2