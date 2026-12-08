"""Layer 4 retrieval: dense cosine, sparse English and sparse original.

Each channel returns at most :data:`RETRIEVAL_TOP_K` rows as
:class:`RetrievalHit` values so fusion can treat all channels uniformly:

* dense -> ``1 - (embedding <=> :qvec)`` (cosine similarity)
* sparse -> ``ts_rank_cd(tsv, to_tsquery(...), 32)``

Dense retrieval optionally enables pgvector's iterative scan (pgvector >= 0.8)
so a restrictive filter does not starve the HNSW request.  The setting is
best-effort: an older pgvector raises and we simply skip it.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, bindparam, cast, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from footage_service.models import FootageItem, IndexRow, Vector
from footage_service.search.filters import ResolvedFilters, where_clauses
from footage_service.text_prep import build_tsquery_en, build_tsquery_orig

logger = logging.getLogger(__name__)

RETRIEVAL_TOP_K = 30
HNSW_EF_SEARCH = 80
SPARSE_NORMALIZATION = 32
SPARSE_QUERY_LIMIT = 64
# Kept for callers that enumerate the indexed row kinds; Layer 4 only ranks the
# ``primary`` rows (segment rows arrive in Phase 4, TDD §8.5).
SOURCE_KINDS: tuple[str, ...] = ("primary", "segment")


@dataclass(frozen=True)
class RetrievalHit:
    footage_id: str
    score: float
    row_id: str = ""
    kind: str = "primary"
    segment_start_s: float | None = None
    segment_end_s: float | None = None

    @property
    def segment(self) -> tuple[float, float] | None:
        if self.segment_start_s is None or self.segment_end_s is None:
            return None
        return (self.segment_start_s, self.segment_end_s)


def _base_statement(resolved: ResolvedFilters, score: Any) -> Select[Any]:
    return (
        select(
            IndexRow.row_id,
            IndexRow.footage_id,
            IndexRow.kind,
            IndexRow.segment_start_s,
            IndexRow.segment_end_s,
            score.label("score"),
        )
        .join(FootageItem, FootageItem.id == IndexRow.footage_id)
        .where(*where_clauses(resolved))
        .order_by(score.desc(), IndexRow.row_id)
        .limit(RETRIEVAL_TOP_K)
    )


def _with_index_version(
    stmt: Select[Any], *, embedding_model: str, template_variant: str
) -> Select[Any]:
    """Restrict to rows built with the active model/template (TDD §8.13)."""

    return stmt.where(
        IndexRow.embedding_model == embedding_model,
        IndexRow.template_variant == template_variant,
    )


def _row_value(row: Any, key: str, default: Any = None) -> Any:
    """Read a selected column from a SQLAlchemy ``Row`` or an ORM object."""

    mapping = getattr(row, "_mapping", None)
    if mapping is not None and key in mapping:
        return mapping[key]
    return getattr(row, key, default)


def _hits(rows: list[Any]) -> list[RetrievalHit]:
    hits: list[RetrievalHit] = []
    for row in rows:
        if isinstance(row, (tuple, list)):
            # Plain tuple fallback (fake sessions / alternate drivers); mirrors
            # the column order of :func:`_base_statement`.
            row_id, footage_id, kind, start_s, end_s, score = row
            hits.append(
                RetrievalHit(
                    footage_id=str(footage_id),
                    score=float(score or 0.0),
                    row_id=str(row_id),
                    kind=str(kind),
                    segment_start_s=start_s,
                    segment_end_s=end_s,
                )
            )
            continue
        hits.append(
            RetrievalHit(
                footage_id=str(_row_value(row, "footage_id", "")),
                score=float(_row_value(row, "score", 0.0) or 0.0),
                row_id=str(_row_value(row, "row_id", "")),
                kind=str(_row_value(row, "kind", "primary")),
                segment_start_s=_row_value(row, "segment_start_s"),
                segment_end_s=_row_value(row, "segment_end_s"),
            )
        )
    return hits


def _vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(repr(float(item)) for item in vector) + "]"


def _vector_param(vector: list[float]) -> Any:
    """Bind a query vector as text cast to ``vector(dim)``.

    asyncpg cannot send a Python list directly to a pgvector column, so the
    literal is passed as text and cast server-side, which pgvector supports.
    """

    return cast(bindparam("qvec", _vector_literal(vector)), Vector(len(vector)))


async def _apply_pgvector_settings(session: AsyncSession, *, filtered: bool) -> None:
    statements = [f"SET LOCAL hnsw.ef_search = {HNSW_EF_SEARCH}"]
    if filtered:
        statements.append("SET LOCAL hnsw.iterative_scan = relaxed_order")
    for statement in statements:
        try:
            async with session.begin_nested():
                await session.execute(text(statement))
        except Exception as exc:  # pragma: no cover - pgvector/driver dependent
            logger.debug("pgvector setting %r skipped: %s", statement, exc)
            break


async def dense_retrieve(
    session: AsyncSession,
    query_vector: list[float],
    resolved: ResolvedFilters,
    *,
    embedding_model: str,
    template_variant: str,
) -> list[RetrievalHit]:
    """Top-N by cosine similarity against ``footage.index_rows.embedding``."""

    await _apply_pgvector_settings(session, filtered=resolved.is_filtered)
    distance = IndexRow.embedding.op("<=>")(_vector_param(query_vector))
    score = (1.0 - distance).label("score")
    stmt = (
        _with_index_version(
            _base_statement(resolved, score).where(IndexRow.kind == "primary"),
            embedding_model=embedding_model,
            template_variant=template_variant,
        )
        # Ascending distance lets Postgres use the HNSW index.
        .order_by(distance.asc(), IndexRow.row_id)
    )
    result = await session.execute(stmt)
    return _hits(list(result.all()))


async def sparse_en_retrieve(
    session: AsyncSession,
    terms: list[str],
    resolved: ResolvedFilters,
    *,
    embedding_model: str,
    template_variant: str,
) -> list[RetrievalHit]:
    """Top-N English sparse results from ``tsv_en`` (``english`` config)."""

    tsquery = build_tsquery_en(terms)
    if not tsquery:
        return []
    # ``text`` bounds the tsquery text to a single value while
    # ``to_tsquery('english', ...)`` still applies the ``english`` dictionary.
    query_expr = func.to_tsquery(
        "english", text(":sparse_query_en").bindparams(sparse_query_en=tsquery)
    )
    match = IndexRow.tsv_en.op("@@")(query_expr)
    score = func.ts_rank_cd(IndexRow.tsv_en, query_expr, SPARSE_NORMALIZATION)
    stmt = _with_index_version(
        _base_statement(resolved, score)
        .where(IndexRow.kind == "primary", match),
        embedding_model=embedding_model,
        template_variant=template_variant,
    )
    result = await session.execute(stmt)
    return _hits(list(result.all()))


async def sparse_orig_retrieve(
    session: AsyncSession,
    free_text: str,
    resolved: ResolvedFilters,
    *,
    embedding_model: str,
    template_variant: str,
) -> list[RetrievalHit]:
    """Top-N original-language sparse results, including unigram bigrams."""

    tsquery = build_tsquery_orig(free_text)
    if not tsquery:
        return []
    query_expr = func.to_tsquery(
        "simple", func.unaccent(text(":sparse_query_orig").bindparams(sparse_query_orig=tsquery))
    )
    match = IndexRow.tsv_orig.op("@@")(query_expr)
    score = func.ts_rank_cd(IndexRow.tsv_orig, query_expr, SPARSE_NORMALIZATION)
    stmt = _with_index_version(
        _base_statement(resolved, score)
        .where(IndexRow.kind == "primary", match),
        embedding_model=embedding_model,
        template_variant=template_variant,
    )
    result = await session.execute(stmt)
    return _hits(list(result.all()))


__all__ = [
    "HNSW_EF_SEARCH",
    "RETRIEVAL_TOP_K",
    "SOURCE_KINDS",
    "SPARSE_QUERY_LIMIT",
    "RetrievalHit",
    "dense_retrieve",
    "sparse_en_retrieve",
    "sparse_orig_retrieve",
]