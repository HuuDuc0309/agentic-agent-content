"""Batch search + async prefetch (T2-FT-03, TDD §8.12, §10.6).

* ``POST /internal/footage/search_batch`` runs :meth:`HybridFootageEngine.search_batch`
  and either returns the results (``async_prefetch=False``, ``200``) or schedules
  a background job and answers ``202`` with ``accepted=True``.
* The background job runs one scene at a time over the batch results and upserts
  each scene into ``footage.prefetch_results`` together with the ``index_epoch``
  that was current when the prefetch started.  Exceptions are logged and never
  propagate (the task is detached from the request).
* ``GET /internal/footage/prefetch/{project_id}`` merges those rows with
  ``footage.settings['index_epoch']`` so the UI can flag stale results.

The route handlers live in :mod:`footage_service.routers.footage`; this module
holds the FastAPI dependencies and the persistence helpers so they stay unit
testable without an HTTP round trip.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated, Any

from contracts.api import (
    PrefetchStatusResponse,
    SearchBatchV2Request,
    SearchBatchV2Response,
    SearchResult,
)
from contracts.enums import ErrorCode
from contracts.errors import ErrorDetail
from fastapi import Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from footage_service.config import Settings, get_settings
from footage_service.db import get_db
from footage_service.errors import AppError
from footage_service.models import FootageSetting, PrefetchResult
from footage_service.providers.embedding import HttpEmbeddingProvider
from footage_service.search.hybrid_engine import (
    HybridFootageEngine,
    HybridSearchDependencies,
)

logger = logging.getLogger(__name__)

INDEX_EPOCH_KEY = "index_epoch"
PREFETCH_TOTAL_KEY_TEMPLATE = "prefetch_total:{project_id}:{script_version}"


@dataclass
class PrefetchJob:
    """Everything a detached prefetch task needs after the response is sent."""

    project_id: str
    script_version: int
    payload: SearchBatchV2Request


# --------------------------------------------------------------------------- #
# Engine / session plumbing
# --------------------------------------------------------------------------- #
def build_prefetch_engine(
    session: AsyncSession, settings: Settings
) -> HybridFootageEngine:
    """Build the hybrid engine used for sync batch search and prefetch jobs."""

    return HybridFootageEngine(
        HybridSearchDependencies(
            session=session,
            settings=settings,
            embedding=HttpEmbeddingProvider(settings),
        )
    )


async def get_batch_engine(
    session: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AsyncIterator[HybridFootageEngine]:
    """FastAPI dependency: one engine per request, closed afterwards."""

    engine = build_prefetch_engine(session, settings)
    try:
        yield engine
    finally:
        await engine.aclose()


async def read_index_epoch(session: AsyncSession) -> int:
    """Read ``footage.settings['index_epoch']`` (0 when unset/invalid)."""

    setting = await session.get(FootageSetting, INDEX_EPOCH_KEY)
    if setting is None:
        return 0
    try:
        return int(setting.value)
    except (TypeError, ValueError):
        return 0


def _prefetch_total_key(project_id: str, script_version: int) -> str:
    return PREFETCH_TOTAL_KEY_TEMPLATE.format(
        project_id=project_id, script_version=script_version
    )


# --------------------------------------------------------------------------- #
# Synchronous batch search
# --------------------------------------------------------------------------- #
async def run_search_batch(
    payload: SearchBatchV2Request, engine: HybridFootageEngine
) -> SearchBatchV2Response:
    """Run the batch and wrap the per-scene results in the contract response."""

    results = await engine.search_batch(list(payload.requests), assign=payload.assign)
    return SearchBatchV2Response(results=list(results), accepted=False)


# --------------------------------------------------------------------------- #
# Prefetch persistence
# --------------------------------------------------------------------------- #
async def _upsert_prefetch_row(
    session: AsyncSession,
    *,
    project_id: str,
    script_version: int,
    scene_id: str,
    result: SearchResult,
    index_epoch: int,
) -> None:
    existing = await session.get(
        PrefetchResult, (project_id, script_version, scene_id)
    )
    payload = result.model_dump(mode="json")
    if existing is None:
        session.add(
            PrefetchResult(
                project_id=project_id,
                script_version=script_version,
                scene_id=scene_id,
                request_id=result.request_id,
                result=payload,
                index_epoch=index_epoch,
            )
        )
        return
    existing.request_id = result.request_id
    existing.result = payload
    existing.index_epoch = index_epoch


async def store_prefetch_results(
    session: AsyncSession,
    *,
    job: PrefetchJob,
    results: list[SearchResult],
    index_epoch: int,
) -> None:
    """Persist one ``footage.prefetch_results`` row per requested scene.

    The scene id comes from the request context (falling back to a positional
    id) so the UI can map every stored row back to its script scene.
    """

    total_setting = await session.get(
        FootageSetting, _prefetch_total_key(job.project_id, job.script_version)
    )
    total = len(job.payload.requests)
    if total_setting is None:
        session.add(
            FootageSetting(
                key=_prefetch_total_key(job.project_id, job.script_version),
                value=total,
            )
        )
    else:
        total_setting.value = total

    for position, result in enumerate(results):
        request = (
            job.payload.requests[position]
            if position < len(job.payload.requests)
            else None
        )
        scene_id = (
            (request.context.scene_id if request is not None else None)
            or f"scene_{position}"
        )
        await _upsert_prefetch_row(
            session,
            project_id=job.project_id,
            script_version=job.script_version,
            scene_id=scene_id,
            result=result,
            index_epoch=index_epoch,
        )
    await session.commit()


async def execute_prefetch(
    job: PrefetchJob, engine: HybridFootageEngine, session: AsyncSession
) -> None:
    """Run the batch and store every scene; used by the detached task."""

    index_epoch = await read_index_epoch(session)
    results = await engine.search_batch(list(job.payload.requests), assign=job.payload.assign)
    await store_prefetch_results(
        session,
        job=job,
        results=list(results),
        index_epoch=index_epoch,
    )


# --------------------------------------------------------------------------- #
# Background task scheduling
# --------------------------------------------------------------------------- #
async def _prefetch_job(
    job: PrefetchJob,
    *,
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession] | None,
    fallback_session: AsyncSession | None,
    engine_factory: Any | None = None,
) -> None:
    """Detached job body; logs and swallows every exception."""

    build_engine = engine_factory or build_prefetch_engine
    try:
        if session_factory is not None:
            async with session_factory() as session:
                engine = build_engine(session, settings)
                try:
                    await execute_prefetch(job, engine, session)
                finally:
                    await engine.aclose()
            return
        if fallback_session is None:  # pragma: no cover - defensive
            logger.warning(
                "prefetch job skipped: no session available project_id=%s script_version=%d",
                job.project_id,
                job.script_version,
            )
            return
        engine = build_engine(fallback_session, settings)
        try:
            await execute_prefetch(job, engine, fallback_session)
        finally:
            await engine.aclose()
    except Exception:  # noqa: BLE001 - detached task must never crash the loop
        logger.exception(
            "prefetch job failed project_id=%s script_version=%d",
            job.project_id,
            job.script_version,
        )


def schedule_prefetch(
    job: PrefetchJob,
    *,
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession] | None,
    fallback_session: AsyncSession | None,
    app: Any | None = None,
    engine_factory: Any | None = None,
) -> asyncio.Task[None]:
    """Create and track the detached prefetch task.

    ``app.state.prefetch_tasks`` keeps a strong reference so the task is not
    garbage collected mid-flight; tests await the tracked tasks deterministically.
    """

    task = asyncio.create_task(
        _prefetch_job(
            job,
            settings=settings,
            session_factory=session_factory,
            fallback_session=fallback_session,
            engine_factory=engine_factory,
        ),
        name=f"prefetch:{job.project_id}:{job.script_version}",
    )
    if app is not None:
        tasks = getattr(app.state, "prefetch_tasks", None)
        if tasks is None:
            tasks = set()
            app.state.prefetch_tasks = tasks
        tasks.add(task)
        task.add_done_callback(tasks.discard)
    return task


# --------------------------------------------------------------------------- #
# Prefetch status
# --------------------------------------------------------------------------- #
async def get_prefetch_status(
    session: AsyncSession, *, project_id: str, script_version: int
) -> PrefetchStatusResponse:
    """Merge stored prefetch rows with the current index epoch (TDD §10.6)."""

    stmt = select(PrefetchResult).where(
        PrefetchResult.project_id == project_id,
        PrefetchResult.script_version == script_version,
    )
    rows = list((await session.execute(stmt)).scalars().all())
    current_epoch = await read_index_epoch(session)

    total_setting = await session.get(
        FootageSetting, _prefetch_total_key(project_id, script_version)
    )
    try:
        total_scenes = int(total_setting.value) if total_setting is not None else len(rows)
    except (TypeError, ValueError):
        total_scenes = len(rows)

    results: dict[str, SearchResult] = {}
    epochs: set[int] = set()
    for row in rows:
        results[row.scene_id] = SearchResult.model_validate(row.result)
        epochs.add(int(row.index_epoch))

    results_index_epoch = max(epochs) if epochs else None
    completed = len(rows)
    ready = (
        completed > 0
        and completed >= total_scenes
        and results_index_epoch == current_epoch
    )
    logger.info(
        "footage.prefetch_status project_id=%s script_version=%d completed=%d "
        "total=%d current_epoch=%d results_epoch=%s",
        project_id,
        script_version,
        completed,
        total_scenes,
        current_epoch,
        results_index_epoch,
    )
    return PrefetchStatusResponse(
        project_id=project_id,
        script_version=script_version,
        ready=ready,
        total_scenes=total_scenes,
        completed_scenes=completed,
        current_index_epoch=current_epoch,
        results_index_epoch=results_index_epoch,
        results=results,
    )


def build_prefetch_job(payload: SearchBatchV2Request) -> PrefetchJob:
    """Validate the prefetch coordinates and return the detached job description."""

    if payload.project_id is None or payload.script_version is None:
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message="project_id and script_version are required for async prefetch",
            details=[
                ErrorDetail(field="project_id", reason="REQUIRED_FOR_ASYNC_PREFETCH"),
                ErrorDetail(field="script_version", reason="REQUIRED_FOR_ASYNC_PREFETCH"),
            ],
        )
    return PrefetchJob(
        project_id=payload.project_id,
        script_version=payload.script_version,
        payload=payload,
    )


__all__ = [
    "INDEX_EPOCH_KEY",
    "PrefetchJob",
    "build_prefetch_engine",
    "build_prefetch_job",
    "execute_prefetch",
    "get_batch_engine",
    "get_prefetch_status",
    "read_index_epoch",
    "run_search_batch",
    "schedule_prefetch",
    "store_prefetch_results",
]