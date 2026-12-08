"""Corpus vocabulary used by the Content Agent before it writes a query.

``footage_vocabulary`` (TDD §10.1, §4.7) reports what the active, indexed part
of the library actually contains: the most frequent English ``subjects``,
``settings`` and ``keywords`` together with the ``shot_type``/``mood``/``topic
tag`` distributions.  The Agent caches the payload until ``vocab_version``
changes, and every group is capped at ``limit_per_group`` (default 30) so the
context window does not grow with the corpus.

Aggregation happens in Python after one filtered read of ``footage.items``.
The MVP corpus is a few hundred rows (TDD §8.5), the endpoint is cached per
``vocab_version``, and this keeps the counters testable without a live
Postgres.  Only ``canonical`` fields are counted: they are the English terms
the engine's dense/sparse channels actually rank against.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from typing import Any

from contracts.api import FootageVocabulary
from contracts.enums import IndexStatus
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from footage_service.models import FootageItem, FootageSetting

DEFAULT_LIMIT_PER_GROUP = 30
VOCAB_VERSION_KEY = "vocab_version"
# Distribution keys that carry no vocabulary signal for the Agent.
_IGNORED_VALUES = {"", "unknown"}


def _clean(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()


def _add_one(counter: Counter[str], value: Any) -> None:
    cleaned = _clean(value)
    if cleaned and cleaned.casefold() not in _IGNORED_VALUES:
        counter[cleaned] += 1


def _add_all(counter: Counter[str], values: Any) -> None:
    if not isinstance(values, Iterable) or isinstance(values, (str, bytes, dict)):
        return
    for value in values:
        _add_one(counter, value)


def _sorted_counts(counter: Counter[str]) -> list[tuple[str, int]]:
    """Most frequent first; ties break alphabetically for a stable payload."""

    return sorted(counter.items(), key=lambda item: (-item[1], item[0].casefold(), item[0]))


def _top(counter: Counter[str], limit: int) -> list[tuple[str, int]]:
    return _sorted_counts(counter)[:limit]


async def _read_vocab_version(session: AsyncSession) -> str:
    setting = await session.get(FootageSetting, VOCAB_VERSION_KEY)
    if setting is None or setting.value is None:
        return "0"
    return str(setting.value)


async def build_vocabulary(
    session: AsyncSession,
    *,
    limit_per_group: int = DEFAULT_LIMIT_PER_GROUP,
) -> FootageVocabulary:
    """Aggregate the vocabulary of active, fully indexed clips."""

    limit = max(1, int(limit_per_group))
    stmt = select(FootageItem).where(
        FootageItem.is_active.is_(True),
        FootageItem.index_status == IndexStatus.INDEXED.value,
        FootageItem.descriptor.is_not(None),
    )
    rows = (await session.execute(stmt)).scalars().all()

    subjects: Counter[str] = Counter()
    settings: Counter[str] = Counter()
    keywords: Counter[str] = Counter()
    shot_types: Counter[str] = Counter()
    moods: Counter[str] = Counter()
    topic_tags: Counter[str] = Counter()

    for row in rows:
        descriptor = row.descriptor or {}
        canonical = descriptor.get("canonical") or {}
        _add_all(subjects, canonical.get("subjects"))
        _add_one(settings, canonical.get("setting"))
        _add_all(keywords, canonical.get("keywords"))
        _add_one(shot_types, descriptor.get("shot_type"))
        _add_one(moods, descriptor.get("mood"))
        _add_all(topic_tags, descriptor.get("topic_tags"))

    return FootageVocabulary(
        vocab_version=await _read_vocab_version(session),
        clip_count=len(rows),
        subjects=_top(subjects, limit),
        settings=_top(settings, limit),
        keywords=_top(keywords, limit),
        shot_types=dict(_sorted_counts(shot_types)),
        moods=dict(_sorted_counts(moods)),
        topic_tags=_top(topic_tags, limit),
    )


__all__ = [
    "DEFAULT_LIMIT_PER_GROUP",
    "VOCAB_VERSION_KEY",
    "build_vocabulary",
]