import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from conftest import FakeAsyncSession
from contracts.enums import FootageStatus, IndexStatus, Orientation
from contracts.models import CanonicalText, FootageDescriptorV2, FootageMetadataV0, OriginalText

from footage_service.config import Settings
from footage_service.indexing import IndexingDependencies, IndexingService
from footage_service.models import FootageItem, IndexRow, ReindexRun
from footage_service.providers.llm import LLMJsonResult
from footage_service.routers.footage import get_indexing_service
from footage_service.text_prep import (
    build_tsquery_en,
    build_tsquery_orig,
    prepare_orig_sparse_text,
)


def test_prepare_orig_sparse_text_adds_stable_bigrams() -> None:
    assert prepare_orig_sparse_text("Tai nghe Bluetooth") == (
        "tai nghe bluetooth tai_nghe nghe_bluetooth"
    )
    assert prepare_orig_sparse_text("  ") == ""
    assert prepare_orig_sparse_text("một") == "một"


def test_tsquery_builders_strip_operators() -> None:
    assert build_tsquery_en(["fast charging", "battery & charger", "battery"]) == (
        "fast <-> charging | battery <-> charger | battery"
    )
    assert build_tsquery_en(["&|!:()*", ""]) == ""
    query = build_tsquery_orig("tai nghe (bluetooth)!")
    assert "tai_nghe" in query
    assert "(" not in query
    assert "!" not in query


class FakeEmbedding:
    def __init__(self) -> None:
        self.calls = 0
        self.fail = False

    async def embed_passage(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        if self.fail:
            from footage_service.providers.embedding import EmbeddingUnavailableError

            raise EmbeddingUnavailableError("down")
        return [[0.1, 0.2, 0.3, 0.4] for _ in texts]


class FakeLLM:
    async def complete_json(
        self, kind, system_prompt, user_payload, schema_cls, *, model, timeout_s
    ):
        data = schema_cls(
            visual="Close-up of a hand plugging a charger into a smartphone.",
            subjects=["hand", "smartphone"],
            actions=["plugging in"],
            setting="indoor desk",
            keywords=["charger", "smartphone"],
        )
        return LLMJsonResult(data=data, input_tokens=10, output_tokens=5, cost_usd=0.0)


def _settings() -> Settings:
    return Settings(
        app_env="test",
        embedding_dim=4,
        embedding_model="gemini/gemini-embedding-001",
        template_variant="natural",
        llm_fast_model="high",
    )


def _descriptor() -> FootageDescriptorV2:
    return FootageDescriptorV2(
        canonical=CanonicalText(
            visual="Close-up of a hand plugging a charger into a smartphone.",
            subjects=["hand", "smartphone"],
            actions=["plugging in"],
            keywords=["charger", "smartphone"],
        ),
        original=OriginalText(
            lang="en",
            title="Charging a phone",
            visual="Close-up of a hand plugging a charger into a smartphone.",
            keywords=["charger", "smartphone"],
        ),
        canonical_source="user",
        canonical_reviewed=True,
    )


@pytest.mark.asyncio
async def test_index_twice_does_not_duplicate_or_bump_epoch() -> None:
    session = FakeAsyncSession()
    descriptor = _descriptor()
    session.add(
        FootageItem(
            id="ft_1",
            status=FootageStatus.READY.value,
            raw_key="ft_1/raw.mp4",
            duration_s=8.0,
            orientation=Orientation.VERTICAL.value,
            metadata_json=FootageMetadataV0(
                title="Charging a phone",
                description="Close-up of a hand plugging a charger into a smartphone.",
            ).model_dump(),
            descriptor=descriptor.model_dump(mode="json"),
            is_active=True,
            created_at=datetime.now(UTC),
        )
    )
    published: list[Any] = []

    async def publish(job: Any) -> None:
        published.append(job)

    embedding = FakeEmbedding()
    service = IndexingService(
        IndexingDependencies(
            session=session,
            settings=_settings(),
            embedding=embedding,
            publish_index_job=publish,
            publish_reindex_job=publish,
        )
    )

    first = await service.index("ft_1")
    second = await service.index("ft_1")

    assert first.skipped is False
    assert first.index_status == IndexStatus.INDEXED
    assert second.skipped is True
    assert embedding.calls == 1
    assert len(session.index_rows) == 1
    assert session.settings_values["index_epoch"] == 1
    assert session.settings_values["vocab_version"] == 1


@pytest.mark.asyncio
async def test_embedding_failure_keeps_old_row_and_publishes_retry() -> None:
    session = FakeAsyncSession()
    descriptor = _descriptor()
    session.add(
        FootageItem(
            id="ft_1",
            status=FootageStatus.READY.value,
            raw_key="ft_1/raw.mp4",
            metadata_json={
                "schema_version": "0.1",
                "title": "Charging a phone",
                "description": "x",
            },
            descriptor=descriptor.model_dump(mode="json"),
            is_active=True,
            created_at=datetime.now(UTC),
        )
    )
    session.index_rows["old"] = IndexRow(
        row_id="old",
        footage_id="ft_1",
        kind="primary",
        contract_version="0.1",
        embedding_model="old",
        template_variant="natural",
        embedding_text="old",
        embedding=[0.0],
        tsv_en="old",
        tsv_orig="old",
        shot_type="unknown",
        mood="unknown",
        orientation="vertical",
        duration_s=1.0,
        source="library",
    )
    published: list[Any] = []

    async def publish(job: Any) -> None:
        published.append(job)

    embedding = FakeEmbedding()
    embedding.fail = True
    service = IndexingService(
        IndexingDependencies(
            session=session,
            settings=_settings(),
            embedding=embedding,
            publish_index_job=publish,
            publish_reindex_job=publish,
        )
    )

    result = await service.index("ft_1")
    assert result.index_status == IndexStatus.PENDING
    assert "old" in session.index_rows
    assert published[0].footage_id == "ft_1"


@pytest.mark.asyncio
async def test_canonicalize_english_skips_llm_and_vietnamese_uses_cache(
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    fake_db: FakeAsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"n": 0}

    class CountingLLM(FakeLLM):
        async def complete_json(self, *args, **kwargs):
            calls["n"] += 1
            return await super().complete_json(*args, **kwargs)

    monkeypatch.setattr(
        "footage_service.routers.footage.AnthropicLLMProvider",
        lambda settings: CountingLLM(),
    )
    english = await client.post(
        "/internal/footage/ft_missing/canonicalize",
        headers=auth_headers,
        json={
            "original": {
                "lang": "en",
                "title": "Charging a phone",
                "visual": "Close-up of a hand plugging a charger into a smartphone.",
                "keywords": ["charger", "phone"],
            },
            "topic_tags": [],
        },
    )
    assert english.status_code == 200
    assert english.json()["canonical_source"] == "user"
    assert english.json()["canonical_reviewed"] is True
    assert calls["n"] == 0

    body = {
        "original": {
            "lang": "vi",
            "title": "Cắm sạc điện thoại",
            "visual": "cận cảnh tay cắm sạc vào điện thoại",
            "keywords": ["sạc", "điện thoại"],
        },
        "topic_tags": ["tech"],
    }
    first = await client.post(
        "/internal/footage/ft_missing/canonicalize", headers=auth_headers, json=body
    )
    second = await client.post(
        "/internal/footage/ft_missing/canonicalize", headers=auth_headers, json=body
    )
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["canonical"]["visual"].startswith("Close-up")
    assert calls["n"] == 1
    assert json.dumps(second.json()["canonical"]) == json.dumps(first.json()["canonical"])

def _ready_item(session: FakeAsyncSession, footage_id: str = "ft_1") -> FootageItem:
    descriptor = _descriptor()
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
        descriptor=descriptor.model_dump(mode="json"),
        is_active=True,
        created_at=datetime.now(UTC),
    )
    session.add(item)
    return item


def _fake_app(app, session: FakeAsyncSession, embedding: FakeEmbedding):
    service = IndexingService(
        IndexingDependencies(
            session=session,
            settings=_settings(),
            embedding=embedding,
            publish_index_job=_noop_publish,
            publish_reindex_job=_noop_publish,
        )
    )
    app.dependency_overrides[get_indexing_service] = lambda: service
    return service


async def _noop_publish(job: Any) -> None:
    return None


@pytest.mark.asyncio
async def test_index_route_forwards_run_id_and_updates_reindex_run(
    client: httpx.AsyncClient,
    app,
    auth_headers: dict[str, str],
    fake_db: FakeAsyncSession,
) -> None:
    _ready_item(fake_db)
    fake_db.reindex_runs["re_1"] = ReindexRun(
        run_id="re_1",
        scope={"scope": "stale", "footage_ids": []},
        total=1,
        done=0,
        failed=0,
        started_at=datetime.now(UTC),
    )
    _fake_app(app, fake_db, FakeEmbedding())

    resp = await client.post(
        "/internal/footage/ft_1/index?force=true&run_id=re_1",
        headers=auth_headers,
    )

    assert resp.status_code == 200
    assert resp.json()["index_status"] == "indexed"
    run = fake_db.reindex_runs["re_1"]
    assert run.done == 1
    assert run.finished_at is not None
    assert fake_db.committed is True


@pytest.mark.asyncio
async def test_index_status_route_records_failure_for_run(
    client: httpx.AsyncClient,
    app,
    auth_headers: dict[str, str],
    fake_db: FakeAsyncSession,
) -> None:
    _ready_item(fake_db)
    fake_db.reindex_runs["re_1"] = ReindexRun(
        run_id="re_1",
        scope={"scope": "stale", "footage_ids": []},
        total=2,
        done=1,
        failed=0,
        started_at=datetime.now(UTC),
    )
    _fake_app(app, fake_db, FakeEmbedding())

    resp = await client.patch(
        "/internal/footage/ft_1/index-status?run_id=re_1",
        headers=auth_headers,
        json={"footage_id": "ft_1", "index_status": "failed", "error": "embedding down"},
    )

    assert resp.status_code == 200
    assert fake_db.items["ft_1"].index_status == "failed"
    run = fake_db.reindex_runs["re_1"]
    assert run.failed == 1
    assert run.finished_at is not None


@pytest.mark.asyncio
async def test_index_status_route_without_run_id_does_not_touch_runs(
    client: httpx.AsyncClient,
    app,
    auth_headers: dict[str, str],
    fake_db: FakeAsyncSession,
) -> None:
    _ready_item(fake_db)
    fake_db.reindex_runs["re_1"] = ReindexRun(
        run_id="re_1",
        scope={"scope": "stale", "footage_ids": []},
        total=5,
        done=0,
        failed=0,
        started_at=datetime.now(UTC),
    )
    _fake_app(app, fake_db, FakeEmbedding())

    resp = await client.patch(
        "/internal/footage/ft_1/index-status",
        headers=auth_headers,
        json={"footage_id": "ft_1", "index_status": "failed"},
    )

    assert resp.status_code == 200
    assert fake_db.items["ft_1"].index_status == "failed"
    assert fake_db.reindex_runs["re_1"].failed == 0


@pytest.mark.asyncio
async def test_reindex_start_and_get_roundtrip(
    client: httpx.AsyncClient,
    app,
    auth_headers: dict[str, str],
    fake_db: FakeAsyncSession,
) -> None:
    _ready_item(fake_db, "ft_1")
    _ready_item(fake_db, "ft_2")
    _fake_app(app, fake_db, FakeEmbedding())

    started = await client.post(
        "/internal/footage/reindex",
        headers=auth_headers,
        json={"scope": "ids", "footage_ids": ["ft_1", "ft_2"]},
    )

    assert started.status_code == 202
    body = started.json()
    assert body["total"] == 2
    assert body["done"] == 0
    assert body["failed"] == 0
    run_id = body["run_id"]
    assert run_id in fake_db.reindex_runs

    fetched = await client.get(f"/internal/footage/reindex/{run_id}", headers=auth_headers)
    assert fetched.status_code == 200
    assert fetched.json()["run_id"] == run_id
    assert fetched.json()["scope"]["scope"] == "ids"

    missing = await client.get("/internal/footage/reindex/re_missing", headers=auth_headers)
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOT_FOUND"


@pytest.mark.asyncio
async def test_put_descriptor_rejects_lint_errors_and_saves_warnings(
    client: httpx.AsyncClient,
    app,
    auth_headers: dict[str, str],
    fake_db: FakeAsyncSession,
) -> None:
    item = _ready_item(fake_db)
    item.index_status = IndexStatus.STALE.value
    _fake_app(app, fake_db, FakeEmbedding())

    valid = _descriptor().model_dump(mode="json")
    # ``canonical.keywords`` requires at least 2 entries, so the request body
    # schema rejects it before lint runs (contract validation behaviour).
    invalid = json.loads(json.dumps(valid))
    invalid["canonical"]["keywords"] = ["only-one"]

    rejected = await client.put(
        "/internal/footage/ft_1/descriptor",
        headers=auth_headers,
        json=invalid,
    )

    assert rejected.status_code == 422
    assert rejected.json()["error"]["code"] == "VALIDATION_ERROR"
    fields = {item["field"] for item in rejected.json()["error"]["details"]}
    assert any("canonical.keywords" in field for field in fields)

    # One short word keeps a lint warning (VISUAL_LEN) but still saves.
    warned = json.loads(json.dumps(valid))
    warned["canonical"]["visual"] = "hand plugs charger"
    saved = await client.put(
        "/internal/footage/ft_1/descriptor",
        headers=auth_headers,
        json=warned,
    )

    assert saved.status_code == 200
    body = saved.json()
    assert body["id"] == "ft_1"
    assert body["index_status"] == "indexed"
    assert fake_db.items["ft_1"].descriptor["canonical"]["visual"] == "hand plugs charger"
