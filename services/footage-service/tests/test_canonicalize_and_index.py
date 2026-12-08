"""Phase 1 canonicalize + single-path indexing behaviour (T1-FT-05, TDD §7.4 §7.5).

Complements ``test_indexing.py`` (which owns the route/reindex wiring) by
pinning the acceptance checklist directly:

* English input never calls the LLM and is marked reviewed.
* Vietnamese input is translated once, keeps bilingual terms, and reuses
  ``footage.llm_cache`` on the second call.
* An ``EmbeddingProvider`` outage leaves the previous index row untouched,
  flips ``index_status`` to ``pending`` and re-enqueues a ``FootageIndexJob``.
* ``index`` is idempotent; ``index_epoch`` only moves when the descriptor hash
  changes.
* The ``index-status`` callback persists ``failed``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
from conftest import FakeAsyncSession
from contracts.enums import FootageStatus, IndexStatus, Orientation
from contracts.events import FootageIndexJob
from contracts.footage_utils import compute_descriptor_hash
from contracts.models import (
    CanonicalText,
    FootageDescriptorV2,
    FootageMetadataV0,
    OriginalText,
)

from footage_service.canonicalize import Canonicalizer
from footage_service.config import Settings
from footage_service.indexing import IndexingDependencies, IndexingService
from footage_service.models import FootageItem, FootageSetting, IndexRow
from footage_service.providers.embedding import EmbeddingUnavailableError
from footage_service.providers.llm import LLMJsonResult
from footage_service.routers.footage import get_indexing_service

BILINGUAL_VISUAL = "A hand plugging a charger into a motorbike (xe máy) on a city street."


class CountingLLM:
    """Records calls and returns a deterministic canonical payload."""

    def __init__(self) -> None:
        self.calls = 0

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
        self.calls += 1
        data = CanonicalText(
            visual=BILINGUAL_VISUAL,
            subjects=["hand", "motorbike (xe máy)"],
            actions=["plugging in"],
            setting="city street",
            keywords=["motorbike (xe máy)", "charger"],
        )
        return LLMJsonResult(data=data, input_tokens=12, output_tokens=8, cost_usd=0.0)


class FakeEmbedding:
    def __init__(self, *, fail: bool = False) -> None:
        self.calls = 0
        self.fail = fail

    async def embed_passage(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        if self.fail:
            raise EmbeddingUnavailableError("inference-service down")
        return [[0.1, 0.2, 0.3, 0.4] for _ in texts]

    async def embed_query(self, texts: list[str]) -> list[list[float]]:
        return await self.embed_passage(texts)


class SettingsTrackingSession(FakeAsyncSession):
    """Keeps ``FootageSetting`` instances so repeated increments are visible."""

    def __init__(self) -> None:
        super().__init__()
        self.setting_objects: dict[str, FootageSetting] = {}

    def add(self, obj: Any) -> None:
        super().add(obj)
        if isinstance(obj, FootageSetting):
            self.setting_objects[obj.key] = obj

    async def get(self, model: type[Any], ident: str) -> Any:
        if model is FootageSetting:
            return self.setting_objects.get(ident)
        return await super().get(model, ident)


def _settings() -> Settings:
    return Settings(
        app_env="test",
        embedding_dim=4,
        embedding_model="gemini/gemini-embedding-001",
        template_variant="natural",
        llm_fast_model="high",
    )


def _descriptor(*, visual: str | None = None) -> FootageDescriptorV2:
    canonical_visual = visual or "Close-up of a hand plugging a charger into a smartphone."
    assert len(canonical_visual) >= 15
    return FootageDescriptorV2(
        canonical=CanonicalText(
            visual=canonical_visual,
            subjects=["hand", "smartphone"],
            actions=["plugging in"],
            keywords=["charger", "smartphone"],
        ),
        original=OriginalText(
            lang="en",
            title="Charging a phone",
            visual=canonical_visual,
            keywords=["charger", "smartphone"],
        ),
        canonical_source="user",
        canonical_reviewed=True,
    )


def _ready_item(
    session: FakeAsyncSession,
    footage_id: str = "ft_1",
    *,
    descriptor: FootageDescriptorV2 | None = None,
) -> FootageItem:
    item = FootageItem(
        id=footage_id,
        status=FootageStatus.READY.value,
        raw_key=f"{footage_id}/raw.mp4",
        duration_s=8.0,
        orientation=Orientation.VERTICAL.value,
        metadata_json=FootageMetadataV0(
            title="Charging a phone",
            description="Close-up of a hand plugging a charger into a smartphone.",
        ).model_dump(),
        descriptor=(descriptor or _descriptor()).model_dump(mode="json"),
        is_active=True,
        created_at=datetime.now(UTC),
    )
    session.add(item)
    return item


def _service(
    session: FakeAsyncSession,
    *,
    embedding: FakeEmbedding | None = None,
    published: list[Any] | None = None,
) -> IndexingService:
    jobs = published if published is not None else []

    async def publish(job: Any) -> None:
        jobs.append(job)

    return IndexingService(
        IndexingDependencies(
            session=session,
            settings=_settings(),
            embedding=embedding or FakeEmbedding(),
            publish_index_job=publish,
            publish_reindex_job=publish,
        )
    )


# --------------------------------------------------------------------------- #
# Canonicalization
# --------------------------------------------------------------------------- #
async def test_english_input_skips_llm_and_is_reviewed() -> None:
    session = FakeAsyncSession()
    llm = CountingLLM()
    canonicalizer = Canonicalizer(_settings(), llm, session)  # type: ignore[arg-type]

    result = await canonicalizer.canonicalize(
        OriginalText(
            lang="en",
            title="Charging a phone",
            visual="Close-up of a hand plugging a charger into a smartphone.",
            keywords=["charger", "phone"],
        ),
        topic_tags=["tech"],
        top_keywords=[],
    )

    assert llm.calls == 0
    assert session.llm_cache == {}
    assert result.canonical_source == "user"
    assert result.canonical_reviewed is True


async def test_vietnamese_input_calls_llm_keeps_bilingual_and_caches() -> None:
    session = FakeAsyncSession()
    llm = CountingLLM()
    original = OriginalText(
        lang="vi",
        title="Cắm sạc xe máy",
        visual="cận cảnh tay cắm sạc vào xe máy trên phố",
        keywords=["xe máy", "sạc"],
    )

    first = await Canonicalizer(_settings(), llm, session).canonicalize(  # type: ignore[arg-type]
        original, topic_tags=["tech"], top_keywords=[]
    )
    # A second, fresh Canonicalizer must hit footage.llm_cache instead of the LLM.
    second = await Canonicalizer(_settings(), llm, session).canonicalize(  # type: ignore[arg-type]
        original, topic_tags=["tech"], top_keywords=[]
    )

    assert llm.calls == 1
    assert len(session.llm_cache) == 1
    assert first.canonical_reviewed is False
    assert first.canonical_source == "auto_translated"
    assert "motorbike (xe máy)" in first.canonical.keywords
    assert "motorbike (xe máy)" in first.canonical.subjects
    assert second.canonical.model_dump() == first.canonical.model_dump()


# --------------------------------------------------------------------------- #
# Indexing
# --------------------------------------------------------------------------- #
async def test_embedding_failure_marks_pending_keeps_old_row_and_enqueues() -> None:
    session = FakeAsyncSession()
    descriptor = _descriptor()
    _ready_item(session, descriptor=descriptor)
    old_row = IndexRow(
        row_id="old",
        footage_id="ft_1",
        kind="primary",
        contract_version="0.1",
        embedding_model="old-model",
        template_variant="natural",
        embedding_text="old embedding text",
        embedding=[0.0],
        tsv_en="old",
        tsv_orig="old",
        shot_type="unknown",
        mood="unknown",
        orientation="vertical",
        duration_s=1.0,
        source="library",
    )
    session.index_rows["old"] = old_row
    published: list[Any] = []
    service = _service(session, embedding=FakeEmbedding(fail=True), published=published)

    result = await service.index("ft_1")

    assert result.index_status == IndexStatus.PENDING
    assert session.items["ft_1"].index_status == IndexStatus.PENDING.value
    # The previous row is untouched: no delete/replace happened on failure.
    assert session.index_rows["old"] is old_row
    assert old_row.embedding == [0.0]
    assert old_row.embedding_text == "old embedding text"
    assert len(published) == 1
    job = published[0]
    assert isinstance(job, FootageIndexJob)
    assert job.footage_id == "ft_1"
    assert job.descriptor_hash == compute_descriptor_hash(descriptor)
    assert job.template_variant == "natural"


async def test_index_is_idempotent_and_epoch_moves_only_on_hash_change() -> None:
    session = SettingsTrackingSession()
    item = _ready_item(session)
    created_at = item.created_at
    embedding = FakeEmbedding()
    service = _service(session, embedding=embedding)

    first = await service.index("ft_1")
    second = await service.index("ft_1")

    assert first.skipped is False
    assert second.skipped is True
    assert embedding.calls == 1
    assert len(session.index_rows) == 1
    assert session.setting_objects["index_epoch"].value == 1
    assert session.setting_objects["vocab_version"].value == 1
    first_row_id = next(iter(session.index_rows))

    # Changing the descriptor hash is the only thing that forces a re-index.
    item.descriptor["canonical"]["visual"] = (
        "A wide shot of a red motorbike parked on a busy city street."
    )
    third = await service.index("ft_1")

    assert third.skipped is False
    assert embedding.calls == 2
    assert len(session.index_rows) == 1
    assert session.setting_objects["index_epoch"].value == 2
    assert next(iter(session.index_rows)) != first_row_id
    assert item.descriptor_hash == compute_descriptor_hash(
        FootageDescriptorV2.model_validate(item.descriptor)
    )
    assert item.created_at == created_at


async def test_index_status_callback_sets_failed(
    client: httpx.AsyncClient,
    app: Any,
    auth_headers: dict[str, str],
    fake_db: FakeAsyncSession,
) -> None:
    _ready_item(fake_db)
    service = _service(fake_db)
    app.dependency_overrides[get_indexing_service] = lambda: service

    response = await client.patch(
        "/internal/footage/ft_1/index-status",
        headers=auth_headers,
        json={"footage_id": "ft_1", "index_status": "failed", "error": "embedding down"},
    )

    assert response.status_code == 200
    assert response.json()["index_status"] == "failed"
    assert fake_db.items["ft_1"].index_status == IndexStatus.FAILED.value
    assert fake_db.committed is True