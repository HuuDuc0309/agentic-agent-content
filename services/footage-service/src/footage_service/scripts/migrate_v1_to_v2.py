"""One-off migration of MVP 1 footage rows to the v0.2 descriptor (TDD §4.12).

Only rows whose ``footage.items.descriptor`` is ``NULL`` are selected, so the
script is idempotent by ``footage_id``: a second run calls no LLM, writes no
rows and re-indexes nothing. Legacy ``metadata`` and ``search_tsv`` stay
untouched so the v0.1 search adapter keeps working.

Canonicalization runs in batch mode with at most four concurrent LLM requests
(``asyncio.Semaphore(4)``), an optional start-rate limiter, and progress logs.
A per-clip ``LLMUnavailableError`` falls back to the provisional canonical
text, persists the descriptor anyway (``index_status='pending'``) and
publishes an index retry job, matching the runtime behaviour in TDD §7.4.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal
from uuid import uuid4

from contracts.enums import FootageStatus, IndexStatus, MoodType, ShotType
from contracts.events import FootageIndexJob
from contracts.footage_utils import (
    compute_completeness,
    compute_descriptor_hash,
    normalize_keywords,
    upgrade_metadata_v0_to_descriptor_v2,
)
from contracts.models import CanonicalText, FootageDescriptorV2, FootageMetadataV0
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from footage_service.canonicalize import Canonicalizer
from footage_service.config import Settings, get_settings
from footage_service.db import create_engine_and_sessionmaker
from footage_service.indexing import (
    CONTRACT_VERSION,
    IndexingDependencies,
    IndexingService,
)
from footage_service.models import FootageItem
from footage_service.mq import RabbitMQPublisher
from footage_service.providers.embedding import (
    EmbeddingProvider,
    HttpEmbeddingProvider,
)
from footage_service.providers.llm import (
    AnthropicLLMProvider,
    LLMProvider,
)

logger = logging.getLogger(__name__)

PublishJob = Callable[[Any], Awaitable[None]]
CanonicalSource = Literal["user", "auto_translated", "vlm_suggested"]

DEFAULT_MAX_CONCURRENCY = 4
DEFAULT_BATCH_SIZE = 64
DEFAULT_PROGRESS_EVERY = 25
DEFAULT_TOP_KEYWORDS = 50


@dataclass
class MigrationReport:
    """Counters returned by :func:`migrate_v1_to_v2`."""

    selected: int = 0
    migrated: int = 0
    canonical_failed: int = 0
    indexed: int = 0
    index_pending: int = 0
    skipped_metadata: int = 0
    failed: int = 0
    dry_run: bool = False


@dataclass
class _CanonicalOutcome:
    footage_id: str
    canonical: CanonicalText
    canonical_source: CanonicalSource
    failed: bool = False
    error: str | None = None


class _RateLimiter:
    """Ensure canonical requests start no faster than one per ``min_interval_s``."""

    def __init__(self, min_interval_s: float) -> None:
        self._min_interval_s = max(0.0, min_interval_s)
        self._lock = asyncio.Lock()
        self._last_start: float | None = None

    async def wait(self) -> None:
        if self._min_interval_s <= 0:
            return
        loop = asyncio.get_running_loop()
        async with self._lock:
            now = loop.time()
            if self._last_start is not None:
                delay = self._last_start + self._min_interval_s - now
                if delay > 0:
                    await asyncio.sleep(delay)
                    now = loop.time()
            self._last_start = now


def _fallback_source(provisional: FootageDescriptorV2) -> CanonicalSource:
    return "user" if provisional.original.lang == "en" else "auto_translated"


def _extract_topic_tags(meta: FootageMetadataV0) -> list[str]:
    raw = meta.ext.get("topic_tags") if isinstance(meta.ext, dict) else None
    if not isinstance(raw, list):
        return []
    tags = [str(item).strip() for item in raw if str(item).strip()]
    return tags[:10]


def _top_keywords(keywords: list[list[str]], limit: int) -> list[str]:
    counter: Counter[str] = Counter()
    for group in keywords:
        for keyword in normalize_keywords(group):
            counter[keyword] += 1
    return [keyword for keyword, _count in counter.most_common(limit)]


def _prepare(
    row: FootageItem,
) -> tuple[FootageMetadataV0, FootageDescriptorV2, list[str]] | None:
    try:
        meta = FootageMetadataV0.model_validate(row.metadata_json)
    except ValidationError as exc:
        logger.warning("Skipping %s: invalid v0.1 metadata: %s", row.id, exc)
        return None
    try:
        provisional = upgrade_metadata_v0_to_descriptor_v2(meta)
    except ValidationError as exc:
        logger.warning("Skipping %s: cannot upgrade metadata: %s", row.id, exc)
        return None
    return meta, provisional, _extract_topic_tags(meta)


async def _canonicalize_clip(
    *,
    row_id: str,
    provisional: FootageDescriptorV2,
    topic_tags: list[str],
    top_keywords: list[str],
    settings: Settings,
    llm: LLMProvider,
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession] | None,
    semaphore: asyncio.Semaphore,
    rate_limiter: _RateLimiter,
) -> _CanonicalOutcome:
    async with semaphore:
        await rate_limiter.wait()
        if session_factory is None:
            return await _run_canonicalize(
                row_id=row_id,
                provisional=provisional,
                topic_tags=topic_tags,
                top_keywords=top_keywords,
                settings=settings,
                llm=llm,
                session=session,
            )
        async with session_factory() as worker_session:
            outcome = await _run_canonicalize(
                row_id=row_id,
                provisional=provisional,
                topic_tags=topic_tags,
                top_keywords=top_keywords,
                settings=settings,
                llm=llm,
                session=worker_session,
            )
            # Persist the LLM cache entry written by this worker session.
            await worker_session.commit()
            return outcome


async def _run_canonicalize(
    *,
    row_id: str,
    provisional: FootageDescriptorV2,
    topic_tags: list[str],
    top_keywords: list[str],
    settings: Settings,
    llm: LLMProvider,
    session: AsyncSession,
) -> _CanonicalOutcome:
    canonicalizer = Canonicalizer(settings, llm, session)
    try:
        result = await canonicalizer.canonicalize(
            provisional.original,
            topic_tags,
            top_keywords,
        )
    except Exception as exc:  # noqa: BLE001 - one bad clip must not stop the batch
        logger.warning("Canonicalize failed for %s, keeping provisional text: %s", row_id, exc)
        return _CanonicalOutcome(
            footage_id=row_id,
            canonical=provisional.canonical,
            canonical_source=_fallback_source(provisional),
            failed=True,
            error=str(exc),
        )
    return _CanonicalOutcome(
        footage_id=row_id,
        canonical=result.canonical,
        canonical_source=result.canonical_source,
    )


def _build_descriptor(
    provisional: FootageDescriptorV2,
    outcome: _CanonicalOutcome,
    topic_tags: list[str],
) -> FootageDescriptorV2:
    return FootageDescriptorV2(
        canonical=outcome.canonical,
        original=provisional.original,
        shot_type=ShotType.UNKNOWN,
        mood=MoodType.UNKNOWN,
        on_screen_text=provisional.on_screen_text,
        topic_tags=list(topic_tags),
        facets=provisional.facets,
        canonical_source=outcome.canonical_source,
        canonical_reviewed=False,
        segments=provisional.segments,
    )


def _index_job(row: FootageItem, settings: Settings) -> FootageIndexJob:
    return FootageIndexJob(
        job_id=f"job_{_uuid_hex()}",
        footage_id=row.id,
        descriptor_hash=row.descriptor_hash or "",
        contract_version=CONTRACT_VERSION,
        embedding_model=settings.embedding_model,
        template_variant=settings.template_variant,
        force=False,
    )


def _uuid_hex() -> str:
    return uuid4().hex[:16]


async def _apply_outcome(
    *,
    session: AsyncSession,
    row: FootageItem,
    provisional: FootageDescriptorV2,
    outcome: _CanonicalOutcome,
    topic_tags: list[str],
    settings: Settings,
    indexing: IndexingService,
    publish_index_job: PublishJob,
) -> tuple[bool, bool]:
    """Persist one descriptor and index it. Returns ``(indexed, retry_published)``."""
    descriptor = _build_descriptor(provisional, outcome, topic_tags)
    row.descriptor = descriptor.model_dump(mode="json")
    row.descriptor_hash = compute_descriptor_hash(descriptor)
    row.completeness = compute_completeness(descriptor)[0]
    row.needs_review = True
    row.index_status = (
        IndexStatus.PENDING.value if outcome.failed else IndexStatus.STALE.value
    )
    # ``metadata_json`` and ``search_tsv`` stay untouched for the v0.1 adapter.

    await session.flush()

    if row.status != FootageStatus.READY.value:
        await session.commit()
        return False, False

    if outcome.failed:
        await publish_index_job(_index_job(row, settings))
        await session.commit()
        return False, True

    status = await indexing.maybe_index(row.id)
    await session.commit()
    indexed = status is not None and status.index_status == IndexStatus.INDEXED
    return indexed, not indexed


async def migrate_v1_to_v2(
    session: AsyncSession,
    settings: Settings,
    llm: LLMProvider,
    embedding: EmbeddingProvider,
    publish_index_job: PublishJob,
    publish_reindex_job: PublishJob,
    *,
    limit: int | None = None,
    max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
    rate_limit_per_second: float | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    progress_every: int = DEFAULT_PROGRESS_EVERY,
    top_keywords_limit: int = DEFAULT_TOP_KEYWORDS,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    dry_run: bool = False,
) -> MigrationReport:
    """Migrate every ``descriptor IS NULL`` row to a v0.2 descriptor.

    ``session`` owns the descriptor writes; ``session_factory`` is optional and
    only used to give each concurrent canonicalizer its own session (the real
    CLI passes it, tests can omit it).
    """
    if max_concurrency < 1:
        raise ValueError("max_concurrency must be >= 1")
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")

    report = MigrationReport(dry_run=dry_run)

    stmt = (
        select(FootageItem)
        .where(FootageItem.descriptor.is_(None))
        .order_by(FootageItem.created_at.asc(), FootageItem.id.asc())
    )
    if limit is not None:
        stmt = stmt.limit(limit)

    fetched = (await session.execute(stmt)).scalars().all()
    legacy = [row for row in fetched if row.descriptor is None]
    report.selected = len(legacy)
    if not legacy:
        logger.info("No legacy footage rows to migrate")
        return report

    prepared: list[tuple[FootageItem, FootageDescriptorV2, list[str]]] = []
    for row in legacy:
        parsed = _prepare(row)
        if parsed is None:
            report.skipped_metadata += 1
            continue
        _meta, provisional, topic_tags = parsed
        prepared.append((row, provisional, topic_tags))
    if not prepared:
        return report

    top_keywords = _top_keywords(
        [provisional.original.keywords for _row, provisional, _tags in prepared],
        top_keywords_limit,
    )

    indexing = IndexingService(
        IndexingDependencies(
            session=session,
            settings=settings,
            embedding=embedding,
            publish_index_job=publish_index_job,
            publish_reindex_job=publish_reindex_job,
        )
    )
    semaphore = asyncio.Semaphore(max_concurrency)
    interval = 1.0 / rate_limit_per_second if rate_limit_per_second else 0.0
    rate_limiter = _RateLimiter(interval)

    processed = 0
    total = len(prepared)
    for start in range(0, total, batch_size):
        chunk = prepared[start : start + batch_size]
        tasks = [
            _canonicalize_clip(
                row_id=row.id,
                provisional=provisional,
                topic_tags=topic_tags,
                top_keywords=top_keywords,
                settings=settings,
                llm=llm,
                session=session,
                session_factory=session_factory,
                semaphore=semaphore,
                rate_limiter=rate_limiter,
            )
            for row, provisional, topic_tags in chunk
        ]
        outcomes = await asyncio.gather(*tasks)

        for (row, provisional, topic_tags), outcome in zip(chunk, outcomes, strict=True):
            if outcome.failed:
                report.canonical_failed += 1
                logger.info("Keeping provisional canonical for %s: %s", row.id, outcome.error)
            if dry_run:
                report.migrated += 1
                continue
            try:
                indexed, pending = await _apply_outcome(
                    session=session,
                    row=row,
                    provisional=provisional,
                    outcome=outcome,
                    topic_tags=topic_tags,
                    settings=settings,
                    indexing=indexing,
                    publish_index_job=publish_index_job,
                )
            except Exception:  # noqa: BLE001 - report the clip and continue the batch
                logger.exception("Failed to persist descriptor for %s", row.id)
                await session.rollback()
                report.failed += 1
                continue
            report.migrated += 1
            report.indexed += int(indexed)
            report.index_pending += int(pending)

        processed += len(chunk)
        if progress_every > 0 and (processed % progress_every == 0 or processed == total):
            logger.info("Migration progress: %d/%d clips canonicalized", processed, total)

    logger.info(
        "Migration finished: selected=%d migrated=%d canonical_failed=%d "
        "indexed=%d index_pending=%d skipped_metadata=%d failed=%d",
        report.selected,
        report.migrated,
        report.canonical_failed,
        report.indexed,
        report.index_pending,
        report.skipped_metadata,
        report.failed,
    )
    return report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m footage_service.scripts.migrate_v1_to_v2",
        description="Migrate footage.items from v0.1 metadata to v0.2 descriptors.",
    )
    parser.add_argument("--limit", type=int, default=None, help="Migrate at most N clips")
    parser.add_argument(
        "--max-concurrency",
        type=int,
        default=DEFAULT_MAX_CONCURRENCY,
        help="Maximum concurrent canonicalization requests (default 4)",
    )
    parser.add_argument(
        "--rate-limit",
        type=float,
        default=None,
        metavar="REQ_PER_SEC",
        help="Optional cap on canonicalization request starts per second",
    )
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument("--progress-every", type=int, default=DEFAULT_PROGRESS_EVERY)
    parser.add_argument("--top-keywords", type=int, default=DEFAULT_TOP_KEYWORDS)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Canonicalize and report without writing descriptors or index rows",
    )
    parser.add_argument("--log-level", default="INFO")
    return parser


async def _run_cli(args: argparse.Namespace) -> MigrationReport:
    settings = get_settings()
    engine, session_factory = create_engine_and_sessionmaker(settings.database_url)
    llm = AnthropicLLMProvider(settings)
    embedding = HttpEmbeddingProvider(settings)
    mq = RabbitMQPublisher(settings.rabbitmq_url)
    try:
        async with session_factory() as session:
            return await migrate_v1_to_v2(
                session,
                settings,
                llm,
                embedding,
                mq.publish_index_job,
                mq.publish_reindex_job,
                limit=args.limit,
                max_concurrency=args.max_concurrency,
                rate_limit_per_second=args.rate_limit,
                batch_size=args.batch_size,
                progress_every=args.progress_every,
                top_keywords_limit=args.top_keywords,
                session_factory=session_factory,
                dry_run=args.dry_run,
            )
    finally:
        await llm.aclose()
        await embedding.aclose()
        await mq.close()
        await engine.dispose()


def main() -> None:
    args = _build_parser().parse_args()
    logging.basicConfig(
        level=args.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    report = asyncio.run(_run_cli(args))
    print(
        f"selected={report.selected} migrated={report.migrated} "
        f"canonical_failed={report.canonical_failed} indexed={report.indexed} "
        f"index_pending={report.index_pending} skipped_metadata={report.skipped_metadata} "
        f"failed={report.failed} dry_run={report.dry_run}"
    )


if __name__ == "__main__":
    main()