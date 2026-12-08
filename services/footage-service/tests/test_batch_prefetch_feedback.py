"""Batch search, async prefetch, feedback and usage increment (T2-FT-03).

Covers TDD §8.12/§9.3/§10.5/§10.6:

* ``search_batch`` embeds the whole batch in exactly one ``embed_query`` call
  and runs at most four scenes concurrently.
* ``POST /internal/footage/search_batch`` returns ``200`` synchronously and
  ``202 accepted=True`` for async prefetch, persisting one ``prefetch_results``
  row per scene with the current ``index_epoch``.
* ``GET /internal/footage/prefetch/{project_id}`` reports epochs and staleness.
* Feedback ``404``/success and usage increment.

The engine is exercised against the in-memory session from
``test_hybrid_search`` so no live Postgres is required.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any

from contracts.api import (
    PrefetchStatusResponse,
    SearchBatchV2Request,
    SearchContext,
    SearchFeedback,
    SearchFilters,
    SearchRequest,
    SearchResult,
    UsageIncrementRequest,
)
from contracts.enums import CoverageLevel
from contracts.models import FootageMetadataV0
from test_hybrid_search import (
    QUERY,
    EngineSession,
    StubEmbedding,
    _add_clip,
    _engine,
    _settings,
)

from footage_service.db import get_db
from footage_service.feedback import increment_usage, record_feedback
from footage_service.models import (
    FootageItem,
    FootageSetting,
    PrefetchResult,
    SearchEvent,
)
from footage_service.prefetch import (
    PrefetchJob,
    build_prefetch_job,
    execute_prefetch,
    get_prefetch_status,
)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
class TrackingEmbedding(StubEmbedding):
    """Records every ``embed_query`` call and the texts it was given."""

    def __init__(self) -> None:
        super().__init__()
        self.batch_sizes: list[list[str]] = []

    async def embed_query(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        self.batch_sizes.append(list(texts))
        return [[0.1] * 4 for _ in texts]


def _scene_request(scene_id: str) -> SearchRequest:
    return SearchRequest(
        mode="structured",
        query=QUERY,
        context=SearchContext(project_id="p1", scene_id=scene_id, est_duration_s=6.0),
        filters=SearchFilters(),
        top_k=5,
    )


def _batch_request(count: int = 8, **overrides: Any) -> SearchBatchV2Request:
    payload = {
        "requests": [_scene_request(f"s{i}") for i in range(count)],
        "project_id": "p1",
        "script_version": 2,
    }
    payload.update(overrides)
    return SearchBatchV2Request(**payload)


def _result(scene_id: str) -> SearchResult:
    return SearchResult(
        request_id=f"sr_{scene_id}",
        coverage=CoverageLevel.GOOD,
        latency_ms=3,
        index_epoch=2,
    )


class FakeBatchEngine:
    def __init__(self, results: list[SearchResult]) -> None:
        self._results = results
        self.searched: list[SearchRequest] = []
        self.closed = False

    async def search_batch(
        self, reqs: list[SearchRequest], *, assign: bool = True
    ) -> list[SearchResult]:
        self.searched = list(reqs)
        return list(self._results)

    async def aclose(self) -> None:
        self.closed = True


class _Rows:
    def __init__(self, rows: list[Any] | None = None, *, first: Any = None) -> None:
        self._rows = list(rows or [])
        self._first = first

    def all(self) -> list[Any]:
        return self._rows

    def scalars(self) -> _Rows:
        return self

    def first(self) -> Any:
        return self._first if self._first is not None else (
            self._rows[0] if self._rows else None
        )


def _param(params: dict[str, Any], prefix: str) -> Any:
    for key, value in params.items():
        if key.startswith(prefix):
            return value
    return None


class PrefetchSession:
    """Minimal session for ``feetage.prefetch_results`` + ``footage.settings``."""

    def __init__(self, *, epoch: int | None = 2) -> None:
        self.settings: dict[str, FootageSetting] = {}
        if epoch is not None:
            self.settings["index_epoch"] = FootageSetting(key="index_epoch", value=epoch)
        self.prefetch_rows: dict[tuple[str, int, str], PrefetchResult] = {}
        self.commits = 0

    def add(self, obj: Any) -> None:
        if isinstance(obj, FootageSetting):
            self.settings[obj.key] = obj
        elif isinstance(obj, PrefetchResult):
            self.prefetch_rows[
                (obj.project_id, obj.script_version, obj.scene_id)
            ] = obj

    async def get(self, model: type[Any], ident: Any) -> Any:
        if model is FootageSetting:
            return self.settings.get(ident)
        if model is PrefetchResult:
            return self.prefetch_rows.get(tuple(ident))
        return None

    async def execute(self, stmt: Any) -> _Rows:
        sql = str(stmt)
        if "prefetch_results" in sql:
            params = stmt.compile().params
            project_id = _param(params, "project_id")
            script_version = _param(params, "script_version")
            rows = [
                row
                for row in self.prefetch_rows.values()
                if row.project_id == project_id
                and (script_version is None or row.script_version == script_version)
            ]
            return _Rows(rows)
        return _Rows()

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        self.commits += 1


class FeedbackSession:
    def __init__(self, *, known: set[str] | None = None) -> None:
        self.known = known or set()
        self.feedback_rows: list[Any] = []
        self.committed = False

    async def get(self, model: type[Any], ident: Any) -> Any:
        if model is SearchEvent and ident in self.known:
            return SearchEvent(
                request_id=ident,
                mode="structured",
                profile="verify",
                project_id="p1",
                scene_id="s1",
                request={},
                candidates=[],
                coverage="good",
                stages_run=[],
                latency_ms=1,
                index_epoch=0,
            )
        return None

    def add(self, obj: Any) -> None:
        self.feedback_rows.append(obj)

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        self.committed = True


class UsageSession:
    def __init__(self, items: list[FootageItem]) -> None:
        self.items = {item.id: item for item in items}
        self.committed = False

    async def execute(self, stmt: Any) -> _Rows:
        sql = str(stmt)
        if sql.lstrip().upper().startswith("UPDATE"):
            params = stmt.compile().params
            wanted = next(
                (v for k, v in params.items() if k.startswith("id")), []
            )
            for footage_id in list(wanted):
                if footage_id in self.items:
                    self.items[footage_id].usage_count += 1
            return _Rows()
        # ``SELECT footage.items.id ... WHERE id IN (...)``
        params = stmt.compile().params
        wanted = _param(params, "id")
        ids = [fid for fid in (wanted or []) if fid in self.items]
        return _Rows(list(ids))

    async def commit(self) -> None:
        self.committed = True


class _SessionFactory:
    def __init__(self, session: Any) -> None:
        self._session = session

    def __call__(self) -> Any:
        session = self._session

        @asynccontextmanager
        async def _cm() -> Any:
            yield session

        return _cm()


def _footage_item(footage_id: str) -> FootageItem:
    return FootageItem(
        id=footage_id,
        status="ready",
        raw_key=f"{footage_id}/raw.mp4",
        metadata_json=FootageMetadataV0(
            title="Clip", description="A short test clip."
        ).model_dump(),
        usage_count=0,
    )


# --------------------------------------------------------------------------- #
# Engine: one embed call, bounded concurrency
# --------------------------------------------------------------------------- #
async def test_batch_embeds_once_and_caps_concurrency() -> None:
    session = EngineSession()
    _add_clip(session, "ft_1")
    tracking = TrackingEmbedding()
    engine, _ = _engine(session, embedding=tracking)

    active = 0
    peak = 0
    original_execute = engine._execute

    async def wrapped(*args: Any, **kwargs: Any) -> SearchResult:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        try:
            await asyncio.sleep(0.01)
            return await original_execute(*args, **kwargs)
        finally:
            active -= 1

    engine._execute = wrapped  # type: ignore[method-assign]

    reqs = [_scene_request(f"s{i}") for i in range(8)]
    results = await engine.search_batch(reqs)

    assert isinstance(results, list)
    assert [r.request_id for r in results] and len(results) == 8
    # Exactly one embed_query call for the whole 8-scene batch.
    assert tracking.calls == 1
    assert len(tracking.batch_sizes[0]) == 8
    # Semaphore(4): never more than four scenes in flight.
    assert peak <= 4
    assert peak >= 2


async def test_batch_slices_vectors_per_scene() -> None:
    session = EngineSession()
    _add_clip(session, "ft_1")
    tracking = TrackingEmbedding()
    engine, _ = _engine(session, embedding=tracking)

    results = await engine.search_batch([_scene_request(f"s{i}") for i in range(5)])

    assert len(results) == 5
    assert tracking.calls == 1
    assert len(tracking.batch_sizes[0]) == 5
    assert all(r.candidates for r in results)


# --------------------------------------------------------------------------- #
# Routes: sync 200 / async 202 + persistence
# --------------------------------------------------------------------------- #
async def test_search_batch_sync_returns_200(
    client: Any, app: Any, auth_headers: dict[str, str]
) -> None:
    from footage_service.prefetch import get_batch_engine

    fake = FakeBatchEngine([_result("s0"), _result("s1")])
    app.dependency_overrides[get_batch_engine] = lambda: fake
    try:
        response = await client.post(
            "/internal/footage/search_batch",
            json=_batch_request(2, async_prefetch=False).model_dump(mode="json"),
            headers=auth_headers,
        )
    finally:
        app.dependency_overrides.pop(get_batch_engine, None)

    assert response.status_code == 200
    body = response.json()
    assert body["accepted"] is False
    assert [r["request_id"] for r in body["results"]] == ["sr_s0", "sr_s1"]
    assert len(fake.searched) == 2


async def test_search_batch_async_returns_202_and_persists(
    client: Any, app: Any, auth_headers: dict[str, str], monkeypatch: Any
) -> None:
    import footage_service.prefetch as prefetch_module

    prefetch_session = PrefetchSession(epoch=2)
    app.state.session_factory = _SessionFactory(prefetch_session)
    fake_engine = FakeBatchEngine([_result("s0"), _result("s1")])
    monkeypatch.setattr(
        prefetch_module,
        "build_prefetch_engine",
        lambda session, settings: fake_engine,
    )

    payload = _batch_request(2, async_prefetch=True)
    response = await client.post(
        "/internal/footage/search_batch",
        json=payload.model_dump(mode="json"),
        headers=auth_headers,
    )

    assert response.status_code == 202
    body = response.json()
    assert body["accepted"] is True
    assert body["results"] == []

    async def _drain() -> None:
        for _ in range(200):
            if len(prefetch_session.prefetch_rows) >= 2:
                return
            await asyncio.sleep(0.01)
        raise AssertionError("prefetch rows were not persisted")

    await asyncio.wait_for(_drain(), timeout=5)

    rows = list(prefetch_session.prefetch_rows.values())
    assert {row.scene_id for row in rows} == {"s0", "s1"}
    assert all(row.index_epoch == 2 for row in rows)
    assert all(row.request_id == f"sr_{row.scene_id}" for row in rows)
    assert fake_engine.closed is True


async def test_prefetch_get_reports_stale_epoch(
    client: Any, app: Any, auth_headers: dict[str, str]
) -> None:
    session = PrefetchSession(epoch=2)
    job = build_prefetch_job(_batch_request(2, async_prefetch=True))
    engine = FakeBatchEngine([_result("s0"), _result("s1")])
    await execute_prefetch(job, engine, session)  # type: ignore[arg-type]

    # Reindex bumps the epoch after the results were stored.
    session.settings["index_epoch"] = FootageSetting(key="index_epoch", value=9)

    async def _override_db() -> Any:
        yield session

    app.dependency_overrides[get_db] = _override_db
    try:
        response = await client.get(
            "/internal/footage/prefetch/p1?script_version=2", headers=auth_headers
        )
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 200
    status = PrefetchStatusResponse.model_validate(response.json())
    assert status.current_index_epoch == 9
    assert status.results_index_epoch == 2
    assert status.results_index_epoch != status.current_index_epoch
    assert status.ready is False
    assert status.completed_scenes == 2
    assert status.total_scenes == 2
    assert set(status.results) == {"s0", "s1"}


async def test_prefetch_ready_when_epochs_match() -> None:
    session = PrefetchSession(epoch=4)
    job = build_prefetch_job(_batch_request(2, async_prefetch=True))
    engine = FakeBatchEngine([_result("s0"), _result("s1")])
    await execute_prefetch(job, engine, session)  # type: ignore[arg-type]

    status = await get_prefetch_status(
        session, project_id="p1", script_version=2  # type: ignore[arg-type]
    )
    assert status.ready is True
    assert status.current_index_epoch == status.results_index_epoch == 4


async def test_prefetch_job_swallows_errors(monkeypatch: Any) -> None:
    """A failing prefetch engine logs instead of crashing the event loop."""

    import footage_service.prefetch as prefetch_module

    class BoomEngine(FakeBatchEngine):
        async def search_batch(self, reqs: list[SearchRequest], *, assign: bool = True):
            raise RuntimeError("boom")

    session = PrefetchSession(epoch=1)
    monkeypatch.setattr(
        prefetch_module,
        "build_prefetch_engine",
        lambda session_arg, settings: BoomEngine([]),
    )
    job = PrefetchJob(
        project_id="p1",
        script_version=1,
        payload=_batch_request(2, async_prefetch=True),
    )
    # Should not raise.
    await prefetch_module._prefetch_job(
        job,
        settings=_settings(),
        session_factory=_SessionFactory(session),
        fallback_session=None,
    )
    assert session.prefetch_rows == {}


# --------------------------------------------------------------------------- #
# Feedback & usage increment
# --------------------------------------------------------------------------- #
async def test_feedback_unknown_request_returns_404(
    client: Any, app: Any, auth_headers: dict[str, str]
) -> None:
    session = FeedbackSession(known=set())

    async def _override_db() -> Any:
        yield session

    app.dependency_overrides[get_db] = _override_db
    try:
        response = await client.post(
            "/internal/footage/feedback",
            json={
                "request_id": "sr_missing",
                "feedback_type": "top1_pick",
                "mode": "structured",
            },
            headers=auth_headers,
        )
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 404
    assert session.feedback_rows == []


async def test_feedback_known_request_persists() -> None:
    session = FeedbackSession(known={"sr_known"})
    feedback = SearchFeedback(
        request_id="sr_known",
        feedback_type="non_top1_pick",
        mode="structured",
        chosen_footage_id="ft_2",
        rank_of_chosen=2,
        rejected_footage_ids=["ft_9"],
    )
    feedback_id = await record_feedback(session, feedback)  # type: ignore[arg-type]

    assert feedback_id.startswith("fb_")
    assert session.committed is True
    assert len(session.feedback_rows) == 1
    row = session.feedback_rows[0]
    assert row.request_id == "sr_known"
    assert row.feedback_type == "non_top1_pick"
    assert row.rank_of_chosen == 2
    assert row.rejected_footage_ids == ["ft_9"]


async def test_usage_increment_bumps_counts(
    client: Any, app: Any, auth_headers: dict[str, str]
) -> None:
    session = UsageSession([_footage_item("ft_1"), _footage_item("ft_2")])

    async def _override_db() -> Any:
        yield session

    app.dependency_overrides[get_db] = _override_db
    try:
        response = await client.post(
            "/internal/footage/usage-increment",
            json={"footage_ids": ["ft_1", "ft_2", "ft_unknown"]},
            headers=auth_headers,
        )
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 200
    assert response.json()["updated"] == 2
    assert session.items["ft_1"].usage_count == 1
    assert session.items["ft_2"].usage_count == 1


async def test_usage_increment_helper_direct() -> None:
    session = UsageSession([_footage_item("ft_1")])
    updated = await increment_usage(
        session, UsageIncrementRequest(footage_ids=["ft_1"])  # type: ignore[arg-type]
    )
    updated_again = await increment_usage(
        session, UsageIncrementRequest(footage_ids=["ft_1"])  # type: ignore[arg-type]
    )
    assert updated == 1
    assert updated_again == 1
    assert session.items["ft_1"].usage_count == 2