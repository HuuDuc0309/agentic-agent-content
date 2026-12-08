"""30-day cache over ``footage.llm_cache`` for repeatable LLM calls."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from footage_service.models import LlmCache

CACHE_TTL = timedelta(days=30)


def canonical_json(value: Any) -> str:
    """Stable JSON encoding so identical inputs hash identically."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def build_cache_key(
    kind: str,
    model: str,
    prompt_version: str,
    payload: Any,
) -> str:
    """``sha256`` over ``kind``, ``model``, ``prompt_version`` and the canonical input."""
    material = canonical_json(
        {
            "kind": kind,
            "model": model,
            "prompt_version": prompt_version,
            "input": payload,
        }
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


class LLMCache:
    """Read/write ``footage.llm_cache`` with a 30-day freshness window."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, cache_key: str, *, now: datetime | None = None) -> dict[str, Any] | None:
        """Return a cached value, or ``None`` when missing or older than 30 days."""
        cutoff = (now or datetime.now(UTC)) - CACHE_TTL
        stmt = select(LlmCache).where(
            LlmCache.cache_key == cache_key,
            LlmCache.created_at >= cutoff,
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        if row is None:
            return None
        return dict(row.value)

    async def put(self, cache_key: str, kind: str, value: dict[str, Any]) -> None:
        """Insert or replace a cache entry, refreshing ``created_at``."""
        row = await self._session.get(LlmCache, cache_key)
        if row is None:
            row = LlmCache(
                cache_key=cache_key,
                kind=kind,
                value=value,
                created_at=datetime.now(UTC),
            )
            self._session.add(row)
        else:
            row.kind = kind
            row.value = value
            row.created_at = datetime.now(UTC)
        await self._session.flush()

    async def purge_expired(self, *, now: datetime | None = None) -> int:
        """Delete entries older than 30 days and return how many were removed."""
        cutoff = (now or datetime.now(UTC)) - CACHE_TTL
        result = await self._session.execute(
            delete(LlmCache).where(LlmCache.created_at < cutoff)
        )
        return int(result.rowcount or 0)