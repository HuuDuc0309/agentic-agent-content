"""Hybrid engine: orchestration of layers 2/4/5/6 (TDD §8.13).

Responsibilities
----------------
* Verify that ``footage.index_rows`` has rows matching the active
  ``embedding_model``/``template_variant``.  Requests that need the v0.2 index
  return ``409`` when none exist; ``manual`` profile falls back to
  :class:`SearchV0Adapter` (the UI shows a banner).
* Run Layer 2 → Layer 4 → Layer 5 → Layer 6, gracefully degrading to sparse-only
  search when :class:`EmbeddingProvider` is unavailable
  (``stages_skipped['dense']``).
* Persist one ``footage.search_events`` row per request with ``index_epoch``,
  ``latency_ms``, ``stages_run`` and ``stages_skipped``; narration is never
  written to stdout.

T2-FT-01 adds the two zero-LLM read paths from TDD §9.1/§10.1:

* ``similar`` / ``mode='more_like_this'`` reuses the stored ``primary``
  embedding and English keywords of a seed clip as the dense/sparse query, so
  no embedding or LLM call is made at request time.
* ``vocabulary`` delegates to :func:`footage_service.vocabulary.build_vocabulary`.

T2-FT-02 adds layers 0/1/3:

* Layer 0 (:mod:`footage_service.search.normalizer`) turns ``free_text`` into a
  :class:`SceneVisualQueryV2`, with ``fast_raw``/``smart=False`` raw paths and a
  raw-path fallback when the LLM fails or times out.
* Layer 1 validates ``structured`` queries with the shared
  ``validate_footage_query`` (``422`` per ``MVP-2-CONTRACT.md`` §4) and folds
  ``SearchProfileV1.avoid_default`` into the parsed query.
* Layer 3 (behind ``ENABLE_MULTI_QUERY``) embeds ``[visual] + alt_visuals`` in
  one batch call and fuses the dense lists at weights ``1.0 / 0.6 / 0.6``.
* ``mode='browse'`` lists filtered clips by ``created_at DESC`` without vectors.

T2-FT-03 adds the probe-optimised batch path:

* :meth:`HybridFootageEngine.search_batch` collects the embedding texts of every
  scene, makes exactly **one** ``embed_query`` call for the whole batch, then
  runs retrieval/fusion/boost per scene with ``asyncio.Semaphore(4)``.
* :meth:`HybridFootageEngine.assign_scenes` is the Layer 10 Hungarian
  assignment (T3-FT-02, :mod:`footage_service.search.assignment`).

T3-FT-03 adds Layer 11:

* :mod:`footage_service.search.coverage` classifies the merged candidate list
  with the calibrated ``T_low``/``T_high`` read from ``footage.calibration``
  (defaults ``0.30``/``0.65`` until calibrated), computes ``missing_terms`` with
  one zero-LLM SQL query and persists ``calibration_id`` on every
  ``footage.search_events`` row.

Deliberately out of scope (tracked elsewhere): Visual verify (Layer 9, Phase 4).
Layer 8 Rerank B lives in :mod:`footage_service.search.rerank_b` and runs after
Layer 6 boost for eligible profiles (T3-FT-01).
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from contracts.api import (
    Candidate,
    FootageBatchSearchRequest,
    FootageBatchSearchResponse,
    FootageVocabulary,
    ReindexRunDTO,
    ReindexScope,
    SearchFeedback,
    SearchFilters,
    SearchRequest,
    SearchResult,
)
from contracts.enums import (
    CoverageLevel,
    ErrorCode,
    FootageStatus,
    IndexStatus,
    MoodType,
    ShotType,
)
from contracts.errors import ErrorDetail
from contracts.footage_utils import (
    normalize_keywords,
    normalize_list,
    normalize_text,
    render_embedding_text,
    validate_footage_query,
)
from contracts.models import (
    FootageDescriptorV2,
    FootageQueryV0,
    SceneVisualQueryV2,
    SearchProfileV1,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from footage_service.calibration import CalibrationStore
from footage_service.config import Settings
from footage_service.errors import AppError
from footage_service.models import FootageItem, FootageSetting, IndexRow, SearchEvent
from footage_service.providers.embedding import (
    EmbeddingProvider,
    EmbeddingUnavailableError,
)
from footage_service.providers.llm import LLMProvider
from footage_service.s3 import S3Storage
from footage_service.search import assignment as assignment_layer
from footage_service.search import boost as boost_layer
from footage_service.search import coverage as coverage_layer
from footage_service.search import filters as filter_layer
from footage_service.search import retrieval as retrieval_layer
from footage_service.search.fusion import (
    DENSE_ALT_WEIGHT,
    DENSE_WEIGHT,
    SPARSE_EN_WEIGHT,
    SPARSE_ORIG_WEIGHT,
    WeightedList,
    fuse,
)
from footage_service.search.normalizer import Normalizer
from footage_service.search.rerank_b import RerankB
from footage_service.search.v0_adapter import SearchV0Adapter
from footage_service.text_prep import tokenize
from footage_service.vocabulary import build_vocabulary

logger = logging.getLogger(__name__)

CONTRACT_VERSION = "0.2"
# Layer 11 (TDD §8.11) reads verdicts/candidates from the top-5 only, so the
# widened candidate window has to cover it even when ``top_k`` is 1.
LAYER_CANDIDATE_LIMIT = 20
# Modes/profiles that must have a usable v0.2 index; ``manual`` may fall back.
INDEX_REQUIRED_MODES = {"structured", "probe"}
# Layer 1 fold-in bound (TDD §8.2, SceneVisualQueryV2.avoid max_length=5).
AVOID_MAX = 5
# Layer 3 caps the number of dense query vectors at ``visual`` + 2 alt visuals.
MULTI_QUERY_MAX_VARIANTS = 3
# TDD §8.4: primary 1.0, each alt variant 0.6.
MULTI_QUERY_WEIGHTS: tuple[float, ...] = (DENSE_WEIGHT, DENSE_ALT_WEIGHT, DENSE_ALT_WEIGHT)
# TDD §8.12: ``search_batch`` runs at most four scenes concurrently.
BATCH_CONCURRENCY = 4


@dataclass
class HybridSearchDependencies:
    session: AsyncSession
    settings: Settings
    embedding: EmbeddingProvider
    s3: S3Storage | None = None
    llm: LLMProvider | None = None


@dataclass
class _Prepared:
    """Request normalization output shared across all layers."""

    parsed_query: SceneVisualQueryV2 | None
    resolved: filter_layer.ResolvedFilters
    search_profile: SearchProfileV1
    free_text: str | None
    stages_skipped: dict[str, str] = field(default_factory=dict)
    seed: _Seed | None = None
    llm_calls: list[dict[str, Any]] = field(default_factory=list)
    llm_cost_usd: float = 0.0


@dataclass
class _TextTarget:
    """English/sparse text assembled from the parsed query."""

    terms: list[str]
    embedding_text: str
    embedding_texts: list[str] = field(default_factory=list)
    weights: tuple[float, ...] = ()


@dataclass(frozen=True)
class _Seed:
    """Stored ``primary`` row of a more-like-this seed clip."""

    footage_id: str
    embedding: list[float]
    keywords: tuple[str, ...]
    embedding_text: str
    shot_type: str
    mood: str


class HybridFootageEngine:
    """MVP 2 hybrid engine (implements the v0.2 ``FootageEnginePort`` surface)."""

    def __init__(self, deps: HybridSearchDependencies) -> None:
        self.session = deps.session
        self.settings = deps.settings
        self.embedding = deps.embedding
        self.s3 = deps.s3
        self.llm = deps.llm
        self._owns_llm = False
        self._calibration: CalibrationStore | None = None

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #
    async def search(
        self,
        req: SearchRequest,
        *,
        search_profile: SearchProfileV1 | None = None,
    ) -> SearchResult:
        started = time.perf_counter()
        stages_run: list[str] = ["validate", "filter"]

        seed: _Seed | None = None
        if req.mode == "more_like_this":
            seed = await self._load_seed(req.seed_footage_id)
            # TDD §9.1: the seed clip itself must never be a candidate.
            req = req.model_copy(
                update={
                    "filters": req.filters.model_copy(
                        update={
                            "exclude_footage_ids": _with_seed_excluded(
                                req.filters.exclude_footage_ids, seed.footage_id
                            )
                        }
                    )
                }
            )
            stages_run.append("seed")

        prepared = await self._prepare(
            req, search_profile, stages_run, seed=seed
        )
        if req.mode != "browse":
            # Browse lists clips straight from ``footage.items``; it does not
            # depend on the v0.2 index (TDD §9.1).
            await self._ensure_index_ready(req, prepared)

        return await self._execute(req, prepared, stages_run, started=started)

    async def _execute(
        self,
        req: SearchRequest,
        prepared: _Prepared,
        stages_run: list[str],
        *,
        started: float,
        precomputed_vectors: list[list[float]] | None = None,
        dense_failure_reason: str | None = None,
    ) -> SearchResult:
        """Run one already-prepared scene (shared by ``search`` and the batch)."""

        request_id = f"sr_{uuid4().hex[:16]}"

        if prepared.stages_skipped.get("hybrid"):
            result = await self._search_v0_fallback(req, request_id, prepared)
            stages_run.extend(result.stages_run)
            result.stages_run = stages_run
            await self._record_event(
                req=req,
                request_id=request_id,
                prepared=prepared,
                candidates=result.candidates,
                coverage=str(result.coverage),
                stages_run=result.stages_run,
                latency_ms=result.latency_ms,
                index_epoch=result.index_epoch,
            )
            return result

        if req.mode == "browse":
            candidates = await self._browse(req, prepared)
            stages_run.append("browse")
        else:
            stages_run.append("retrieval")
            fused = await self._retrieve(
                req,
                prepared,
                precomputed_vectors=precomputed_vectors,
                dense_failure_reason=dense_failure_reason,
            )
            stages_run.append("fusion")
            candidates = await self._rank(req, prepared, fused)
            stages_run.append("boost")
            # Layer 8: LLM listwise rerank (TDD §8.8). Gated inside RerankB so
            # ``probe``/``fast_raw``/flag-off never reach the provider.
            if req.mode != "more_like_this":
                candidates = await self._rerank_b(req, prepared, candidates, stages_run)

        # Layers 10/11 need the wider window, not just ``top_k``: assignment
        # reads each scene's top-5 and the verdict branch reads top-5 too.
        ranked = candidates[: max(req.top_k, LAYER_CANDIDATE_LIMIT)]
        t_low, t_high, calibration_id = await self._calibration_thresholds()
        coverage = coverage_layer.classify_coverage(ranked, t_low, t_high)
        missing_terms: list[str] = []
        if coverage != CoverageLevel.GOOD and prepared.parsed_query is not None:
            missing_terms = await self._missing_terms(
                prepared.parsed_query, prepared.resolved
            )
        latency_ms = int((time.perf_counter() - started) * 1000)
        index_epoch = await self._read_index_epoch()

        result = SearchResult(
            request_id=request_id,
            coverage=coverage,
            candidates=candidates[: req.top_k],
            parsed_query=prepared.parsed_query,
            missing_terms=missing_terms,
            stages_run=stages_run,
            stages_skipped=prepared.stages_skipped,
            latency_ms=latency_ms,
            index_epoch=index_epoch,
        )
        await self._record_event(
            req=req,
            request_id=request_id,
            prepared=prepared,
            candidates=result.candidates,
            coverage=coverage.value,
            stages_run=stages_run,
            latency_ms=latency_ms,
            index_epoch=index_epoch,
            calibration_id=calibration_id,
        )
        return result

    async def search_batch(
        self,
        reqs: list[SearchRequest] | FootageBatchSearchRequest,
        *,
        assign: bool = True,
    ) -> list[SearchResult] | FootageBatchSearchResponse:
        """Batch search optimised for ``probe`` (TDD §8.12).

        Every scene's embedding texts are collected first and sent to
        :meth:`EmbeddingProvider.embed_query` in exactly **one** call, then the
        per-scene retrieval/fusion/boost work runs concurrently with at most
        :data:`BATCH_CONCURRENCY` scenes in flight.

        ``assign`` invokes :meth:`assign_scenes` (Layer 10 Hungarian
        assignment, T3-FT-02); ``assign=False`` keeps per-scene ranking intact.
        """

        if isinstance(reqs, FootageBatchSearchRequest):
            return await self.search_batch_v0(reqs)

        requests = list(reqs)
        if not requests:
            return []

        started = time.perf_counter()

        # Layers 0/1 + index consistency for every scene first, so an invalid
        # scene fails the whole batch before any embedding budget is spent.
        prepared_batch: list[tuple[SearchRequest, _Prepared, list[str]]] = []
        for req in requests:
            stages_run: list[str] = ["validate", "filter"]
            seed: _Seed | None = None
            if req.mode == "more_like_this":
                # Mirror ``search``: load the seed and exclude it as a candidate.
                seed = await self._load_seed(req.seed_footage_id)
                req = req.model_copy(
                    update={
                        "filters": req.filters.model_copy(
                            update={
                                "exclude_footage_ids": _with_seed_excluded(
                                    req.filters.exclude_footage_ids, seed.footage_id
                                )
                            }
                        )
                    }
                )
                stages_run.append("seed")
            prepared = await self._prepare(req, None, stages_run, seed=seed)
            if req.mode != "browse":
                await self._ensure_index_ready(req, prepared)
            prepared_batch.append((req, prepared, stages_run))

        # One batch embedding call for all scenes.
        all_texts: list[str] = []
        per_scene_texts: list[list[str]] = []
        for req, prepared, _ in prepared_batch:
            texts = self._embedding_texts(req, prepared)
            per_scene_texts.append(texts)
            all_texts.extend(texts)
        all_vectors, dense_failure_reason = await self._embed_batch(all_texts)

        # Slice the flat vector list back per scene in the same order.
        per_scene_vectors: list[list[list[float]]] = []
        cursor = 0
        for texts in per_scene_texts:
            count = len(texts)
            per_scene_vectors.append(all_vectors[cursor : cursor + count])
            cursor += count

        semaphore = asyncio.Semaphore(BATCH_CONCURRENCY)

        async def _run_scene(
            req: SearchRequest,
            prepared: _Prepared,
            stages_run: list[str],
            vectors: list[list[float]],
        ) -> SearchResult:
            async with semaphore:
                return await self._execute(
                    req,
                    prepared,
                    stages_run,
                    started=started,
                    precomputed_vectors=vectors if vectors else None,
                    dense_failure_reason=dense_failure_reason,
                )

        results = list(
            await asyncio.gather(
                *(
                    _run_scene(req, prepared, stages_run, vectors)
                    for (req, prepared, stages_run), vectors in zip(
                        prepared_batch, per_scene_vectors, strict=True
                    )
                )
            )
        )

        if assign:
            results = await self.assign_scenes(requests, results)
        return results

    async def assign_scenes(
        self, reqs: list[SearchRequest], results: list[SearchResult]
    ) -> list[SearchResult]:
        """Layer 10: cross-scene Hungarian assignment (TDD §8.10).

        The solver runs over the union of every scene's top-5 clips so a clip
        is only proposed as top-1 for multiple scenes when the library has no
        better option; repeats get the ``reused_in_script`` flag and a score
        penalty (see :mod:`footage_service.search.assignment`).
        """

        del reqs
        return assignment_layer.assign_results(results)

    def _embedding_texts(self, req: SearchRequest, prepared: _Prepared) -> list[str]:
        """Texts this scene would embed for its dense channels.

        Mirrors the selection in :meth:`_retrieve` so the batch can pre-embed
        exactly the same strings; ``smart=False`` and more-like-this need no
        provider call.
        """

        if not req.smart or prepared.seed is not None:
            return []
        target = self._text_target(prepared)
        texts = target.embedding_texts or [
            target.embedding_text or prepared.free_text or ""
        ]
        return [text for text in texts if text]

    async def _embed_batch(
        self, texts: list[str]
    ) -> tuple[list[list[float]], str | None]:
        """Single ``embed_query`` call for the whole batch, degrading to sparse."""

        if not texts:
            return [], None
        try:
            return list(await self.embedding.embed_query(texts)), None
        except EmbeddingUnavailableError as exc:
            return [], f"EmbeddingProvider unavailable: {exc}"

    async def search_batch_v0(
        self, request: FootageBatchSearchRequest
    ) -> FootageBatchSearchResponse:
        """Legacy v0.1 batch entry point, delegated to :class:`SearchV0Adapter`."""

        adapter = self._v0_adapter()
        return await adapter.search_batch(request)

    async def similar(
        self, footage_id: str, filters: SearchFilters, top_k: int = 8
    ) -> SearchResult:
        """More-like-this search from a stored clip (TDD §9.1, zero LLM calls).

        The seed's saved ``primary`` vector and English keywords drive the
        dense/sparse channels; the seed itself is excluded.
        """

        request = SearchRequest(
            mode="more_like_this",
            seed_footage_id=footage_id,
            filters=filters,
            top_k=min(max(top_k, 1), 20),
        )
        return await self.search(request)

    async def vocabulary(self, limit_per_group: int = 30) -> FootageVocabulary:
        return await build_vocabulary(self.session, limit_per_group=limit_per_group)

    async def record_feedback(self, fb: SearchFeedback) -> None:
        raise NotImplementedError("feedback persistence is implemented in T2-FT-03")

    async def reindex(self, scope: ReindexScope) -> ReindexRunDTO:
        raise NotImplementedError("reindex is owned by IndexingService")

    async def upsert_descriptor(
        self, footage_id: str, d: FootageDescriptorV2
    ) -> IndexStatus:
        raise NotImplementedError("descriptor upsert is owned by IndexingService")

    # ------------------------------------------------------------------ #
    # Preparation / index consistency
    # ------------------------------------------------------------------ #
    async def _prepare(
        self,
        req: SearchRequest,
        search_profile: SearchProfileV1 | None,
        stages_run: list[str],
        *,
        seed: _Seed | None = None,
    ) -> _Prepared:
        """Layers 0 + 1: build the parsed query the engine ranks with."""

        profile = search_profile or SearchProfileV1()
        parsed_query: SceneVisualQueryV2 | None = None
        stages_skipped: dict[str, str] = {}
        llm_calls: list[dict[str, Any]] = []
        llm_cost_usd = 0.0

        if req.mode == "structured":
            if req.query is None:
                raise self._validation_error("query", "query is required for structured mode")
            # Layer 1: contracts validation -> 422 (MVP-2-CONTRACT.md §4).
            self._raise_on_invalid_query(req.query)
            parsed_query = _clean_query(_merge_avoid_default(req.query, profile))
            stages_run.append("lint")
        elif req.mode == "free_text":
            if not normalize_text(req.text or ""):
                raise self._validation_error("text", "text is required for free_text mode")
            text = normalize_text(req.text or "")
            if not req.smart:
                # Smart off: sparse only, no LLM, no vector (TDD §9.2).
                parsed_query = None
                stages_skipped["normalize"] = "smart=false: sparse only"
                stages_run.append("raw_text")
            elif req.fast_raw:
                # Fast raw: skip Normalizer & rerank; raw dense + sparse.
                parsed_query = None
                stages_skipped["normalize"] = "fast_raw=true: raw dense + sparse"
                stages_skipped["rerank_b"] = "fast_raw=true"
                stages_run.extend(["raw_text", "raw_dense"])
            else:
                normalizer = Normalizer(
                    self.session,
                    self.settings,
                    llm=self._llm_provider(),
                )
                normalized = await normalizer.normalize(
                    text,
                    profile=profile,
                    topic_id=req.context.topic_id,
                )
                llm_calls = list(normalized.llm_calls)
                llm_cost_usd = normalized.llm_cost_usd
                stages_skipped.update(normalized.stages_skipped)
                if normalized.parsed_query is not None:
                    parsed_query = _merge_avoid_default(normalized.parsed_query, profile)
                    parsed_query = _clean_query(parsed_query)
                    stages_run.extend(normalized.stages_run)
                else:  # pragma: no cover - Normalizer always returns a query now
                    stages_run.extend(["raw_text", "raw_dense"])
        elif req.mode == "more_like_this":
            if seed is None:
                # Defensive: callers must go through ``search``/``similar``.
                raise self._validation_error(
                    "seed_footage_id", "seed_footage_id is required for more_like_this mode"
                )
            parsed_query = _merge_avoid_default(seed_query(seed), profile)
        elif req.mode != "browse":
            raise self._validation_error("mode", f"unsupported mode {req.mode!r}")

        resolved = filter_layer.resolve_filters(req, profile)
        return _Prepared(
            parsed_query=parsed_query,
            resolved=resolved,
            search_profile=profile,
            free_text=normalize_text(req.text) or None,
            stages_skipped=stages_skipped,
            seed=seed,
            llm_calls=llm_calls,
            llm_cost_usd=llm_cost_usd,
        )

    @staticmethod
    def _raise_on_invalid_query(query: SceneVisualQueryV2) -> None:
        """Layer 1: map ``validate_footage_query`` errors to a ``422`` AppError.

        The payload follows ``MVP-2-CONTRACT.md`` §4: one ``ErrorDetail`` per
        lint error with ``field`` (the lint path) and ``reason`` (the lint code).
        """

        report = validate_footage_query(query)
        errors = report.get("errors") or []
        if not errors:
            return
        details = [
            ErrorDetail(
                field=str(issue.get("path") or "query"),
                reason=str(issue.get("code") or "VALIDATION_ERROR"),
                extra={
                    "message": issue.get("message", ""),
                    **({"allowed": issue["allowed"]} if "allowed" in issue else {}),
                },
            )
            for issue in errors
        ]
        raise AppError(
            status_code=422,
            code=ErrorCode.VALIDATION_ERROR,
            message="SceneVisualQueryV2 validation failed",
            details=details,
        )

    def _llm_provider(self) -> LLMProvider:
        if self.llm is None:
            from footage_service.providers.llm import AnthropicLLMProvider

            self.llm = AnthropicLLMProvider(self.settings)
            self._owns_llm = True
        return self.llm

    async def aclose(self) -> None:
        """Close the LLM client this engine created (dependency-injected ones stay open)."""

        if self._owns_llm and self.llm is not None:
            close = getattr(self.llm, "aclose", None)
            if callable(close):
                await close()
            self.llm = None
            self._owns_llm = False

    async def _load_seed(self, footage_id: str | None) -> _Seed:
        """Read the stored ``primary`` row of the seed clip, else ``404``."""

        if not normalize_text(footage_id or ""):
            raise self._validation_error(
                "seed_footage_id", "seed_footage_id is required for more_like_this mode"
            )
        stmt = (
            select(
                IndexRow.footage_id,
                IndexRow.embedding,
                IndexRow.tsv_en,
                IndexRow.embedding_text,
                IndexRow.shot_type,
                IndexRow.mood,
                FootageItem.descriptor,
            )
            .join(FootageItem, FootageItem.id == IndexRow.footage_id)
            .where(
                IndexRow.footage_id == footage_id,
                IndexRow.kind == "primary",
                IndexRow.embedding_model == self.settings.embedding_model,
                IndexRow.template_variant == self.settings.template_variant,
            )
            .limit(1)
        )
        row = (await self.session.execute(stmt)).first()
        if row is None:
            raise AppError(
                status_code=404,
                code=ErrorCode.NOT_FOUND,
                message=f"No indexed primary row for footage {footage_id}",
                details=[ErrorDetail(field="seed_footage_id", reason="SEED_NOT_INDEXED")],
            )

        values = _row_mapping(row)
        descriptor = values.get("descriptor")
        canonical = (descriptor or {}).get("canonical") or {}
        keywords = tuple(
            normalize_text(keyword)
            for keyword in canonical.get("keywords") or ()
            if normalize_text(keyword)
        )
        embedding = values.get("embedding")
        return _Seed(
            footage_id=str(values.get("footage_id") or footage_id),
            embedding=_coerce_vector(embedding),
            keywords=keywords,
            embedding_text=str(values.get("embedding_text") or ""),
            shot_type=str(values.get("shot_type") or "unknown"),
            mood=str(values.get("mood") or "unknown"),
        )

    async def _index_exists(self) -> bool:
        stmt = (
            select(IndexRow.row_id)
            .where(
                IndexRow.kind == "primary",
                IndexRow.embedding_model == self.settings.embedding_model,
                IndexRow.template_variant == self.settings.template_variant,
                IndexRow.contract_version == CONTRACT_VERSION,
            )
            .limit(1)
        )
        return (await self.session.execute(stmt)).first() is not None

    async def _ensure_index_ready(self, req: SearchRequest, prepared: _Prepared) -> None:
        if await self._index_exists():
            return
        if req.profile == "manual":
            prepared.stages_skipped["hybrid"] = (
                "no matching index_rows; manual search falls back to SearchV0Adapter"
            )
            return
        raise AppError(
            status_code=409,
            code=ErrorCode.CONFLICT_STATE_TRANSITION,
            message=(
                "No index_rows match the active embedding model/template; "
                "reindex footage before searching"
            ),
            details=[
                ErrorDetail(
                    field="index_rows",
                    reason="INDEX_STALE",
                    extra={
                        "embedding_model": self.settings.embedding_model,
                        "template_variant": self.settings.template_variant,
                    },
                )
            ],
        )

    async def _read_index_epoch(self) -> int:
        setting = await self.session.get(FootageSetting, "index_epoch")
        if setting is None:
            return 0
        try:
            return int(setting.value)
        except (TypeError, ValueError):
            return 0

    # ------------------------------------------------------------------ #
    # v0 fallback (manual)
    # ------------------------------------------------------------------ #
    def _v0_adapter(self) -> SearchV0Adapter:
        if self.s3 is None:
            raise AppError(
                status_code=503,
                code=ErrorCode.UPSTREAM_UNAVAILABLE,
                message="SearchV0Adapter fallback requires S3 storage access",
            )
        return SearchV0Adapter(session=self.session, s3=self.s3)

    async def _search_v0_fallback(
        self, req: SearchRequest, request_id: str, prepared: _Prepared
    ) -> SearchResult:
        started = time.perf_counter()
        query = prepared.parsed_query
        if query is None:
            # free_text/browse fallback: sparse-only on the raw text via v0 batch.
            v0_query = FootageQueryV0(
                visual=(req.text or "footage").strip()[:500] or "footage",
                keywords=[req.text] if req.text else [],
            )
        else:
            v0_query = FootageQueryV0(
                visual=query.visual,
                keywords=query.keywords,
                min_duration_s=query.min_duration_s,
                orientation=query.orientation,
            )
        from contracts.api import FootageSearchItem

        batch = FootageBatchSearchRequest(
            queries=[
                FootageSearchItem(
                    scene_id=req.context.scene_id or request_id,
                    query=v0_query,
                    top_k=req.top_k,
                )
            ]
        )
        response = await self._v0_adapter().search_batch(batch)
        scene_result = response.results[0]
        candidates = [
            Candidate(
                footage_id=item.footage.id,
                footage=item.footage,
                score=item.score,
                reasons=item.match_reasons if req.explain else [],
                breakdown={"v0_score": item.score} if req.explain else {},
            )
            for item in scene_result.candidates
        ]
        coverage = CoverageLevel.MISSING
        if scene_result.coverage == "good":
            coverage = CoverageLevel.GOOD
        elif scene_result.coverage == "weak":
            coverage = CoverageLevel.WEAK
        latency_ms = int((time.perf_counter() - started) * 1000)
        return SearchResult(
            request_id=request_id,
            coverage=coverage,
            candidates=candidates,
            parsed_query=prepared.parsed_query,
            stages_run=["v0_fallback"],
            stages_skipped=prepared.stages_skipped,
            latency_ms=latency_ms,
            index_epoch=await self._read_index_epoch(),
        )

    # ------------------------------------------------------------------ #
    # Retrieval / fusion / ranking
    # ------------------------------------------------------------------ #
    def _text_target(self, prepared: _Prepared) -> _TextTarget:
        query = prepared.parsed_query
        if query is None:
            # Raw free-text path (fast_raw / smart=False / fallback): the
            # sentence feeds both the dense and the sparse English channels;
            # ``tsv_orig`` is added separately in ``_retrieve`` (TDD §8.1).
            raw = prepared.free_text or ""
            # One term per token so the English channel ORs the words instead of
            # demanding the whole sentence as one phrase.
            terms = tokenize(raw)[: retrieval_layer.SPARSE_QUERY_LIMIT]
            return _TextTarget(
                terms=terms,
                embedding_text=raw,
            )

        terms: list[str] = []
        seen: set[str] = set()
        for term in [
            *query.keywords,
            *query.must_have,
            *query.subjects,
            *query.actions,
        ]:
            cleaned = normalize_text(term)
            if cleaned and cleaned.casefold() not in seen:
                seen.add(cleaned.casefold())
                terms.append(cleaned)
        if not terms:
            terms = [query.visual]

        embedding_text = _render_query_text(query, self.settings.template_variant)

        # Layer 3: densify ``[visual] + alt_visuals`` (max 3 total).  The engine
        # batch-embeds these in one ``embed_query`` call while keeping the best
        # rank per clip during fusion (TDD §8.4).
        embedding_texts: list[str] = []
        weights: tuple[float, ...] = ()
        if self.settings.enable_multi_query and query.alt_visuals:
            variants = [query.visual, *query.alt_visuals][:MULTI_QUERY_MAX_VARIANTS]
            embedding_texts = [
                _render_query_text(
                    query.model_copy(update={"visual": variant, "alt_visuals": []}),
                    self.settings.template_variant,
                )
                for variant in variants
            ]
            weights = MULTI_QUERY_WEIGHTS[: len(embedding_texts)]

        # ``to_tsquery`` rejects more than 100 terms with "query is too big";
        # the contract caps these fields, but keep a hard bound for safety.
        return _TextTarget(
            terms=terms[: retrieval_layer.SPARSE_QUERY_LIMIT],
            embedding_text=embedding_text,
            embedding_texts=embedding_texts,
            weights=weights,
        )

    async def _retrieve(
        self,
        req: SearchRequest,
        prepared: _Prepared,
        *,
        precomputed_vectors: list[list[float]] | None = None,
        dense_failure_reason: str | None = None,
    ) -> list[Any]:
        target = self._text_target(prepared)
        weighted_lists: list[WeightedList] = []
        seed = prepared.seed

        dense_skip_reason: str | None = None
        if not req.smart:
            dense_skip_reason = "smart=false: sparse only"
        elif seed is not None:
            # More-like-this reuses the stored seed vector: zero LLM, zero
            # embedding-provider calls (TDD §9.1).
            if seed.embedding:
                dense_hits = await retrieval_layer.dense_retrieve(
                    self.session,
                    seed.embedding,
                    prepared.resolved,
                    embedding_model=self.settings.embedding_model,
                    template_variant=self.settings.template_variant,
                )
                weighted_lists.append(
                    WeightedList(name="dense", weight=DENSE_WEIGHT, hits=dense_hits)
                )
            else:
                dense_skip_reason = "seed has no stored embedding"
        else:
            # Layer 3/4: one batch ``embed_query`` call for the primary vector
            # plus any alt visuals, then dense top-N per vector.  ``search_batch``
            # pre-embeds the whole batch and passes the vectors in here.
            texts = target.embedding_texts or [target.embedding_text or prepared.free_text or ""]
            texts = [text for text in texts if text]
            if not texts:
                dense_skip_reason = "no embedding text for query"
            else:
                if precomputed_vectors is not None:
                    vectors = list(precomputed_vectors)
                elif dense_failure_reason is not None:
                    vectors = []
                    dense_skip_reason = dense_failure_reason
                else:
                    try:
                        vectors = await self.embedding.embed_query(texts)
                    except EmbeddingUnavailableError as exc:
                        vectors = []
                        dense_skip_reason = f"EmbeddingProvider unavailable: {exc}"
                if len(vectors) > len(texts):
                    vectors = vectors[: len(texts)]
                for index, vector in enumerate(vectors):
                    name = "dense" if index == 0 else f"dense_alt_{index}"
                    weight = (
                        target.weights[index]
                        if index < len(target.weights)
                        else DENSE_ALT_WEIGHT
                    )
                    dense_hits = await retrieval_layer.dense_retrieve(
                        self.session,
                        vector,
                        prepared.resolved,
                        embedding_model=self.settings.embedding_model,
                        template_variant=self.settings.template_variant,
                    )
                    weighted_lists.append(
                        WeightedList(name=name, weight=weight, hits=dense_hits)
                    )
                if not vectors and dense_skip_reason is None:
                    dense_skip_reason = "EmbeddingProvider returned no vectors"

        if dense_skip_reason is not None:
            prepared.stages_skipped["dense"] = dense_skip_reason

        if target.terms:
            en_hits = await retrieval_layer.sparse_en_retrieve(
                self.session,
                target.terms,
                prepared.resolved,
                embedding_model=self.settings.embedding_model,
                template_variant=self.settings.template_variant,
            )
            weighted_lists.append(
                WeightedList(name="sparse_en", weight=SPARSE_EN_WEIGHT, hits=en_hits)
            )

        # The original-language channel is only meaningful for free text; a
        # more_like_this request has no user sentence to match against.
        if prepared.free_text and req.mode != "more_like_this":
            orig_hits = await retrieval_layer.sparse_orig_retrieve(
                self.session,
                prepared.free_text,
                prepared.resolved,
                embedding_model=self.settings.embedding_model,
                template_variant=self.settings.template_variant,
            )
            weighted_lists.append(
                WeightedList(name="sparse_orig", weight=SPARSE_ORIG_WEIGHT, hits=orig_hits)
            )

        return fuse(weighted_lists)

    async def _rank(
        self,
        req: SearchRequest,
        prepared: _Prepared,
        fused: list[Any],
    ) -> list[Candidate]:
        if not fused:
            return []

        footage_ids = [item.footage_id for item in fused]
        facts = await self._load_clip_facts(footage_ids)
        items = await self._load_items(footage_ids)
        query = prepared.parsed_query
        boost_query = boost_layer.build_boost_query(
            shot_type=_enum(ShotType, query.shot_type if query else None),
            mood=_enum(MoodType, query.mood if query else None),
            must_have=list(query.must_have) if query else [],
            avoid=list(query.avoid) if query else [],
            resolved=prepared.resolved,
            est_duration_s=req.context.est_duration_s,
            search_profile=prepared.search_profile,
        )

        candidates: list[Candidate] = []
        for fused_candidate in fused:
            clip = facts.get(fused_candidate.footage_id)
            if clip is None:
                continue
            boosted = boost_layer.boost_candidate(
                fused_candidate.rrf_score, clip, boost_query
            )
            item = items.get(fused_candidate.footage_id)
            breakdown = dict(boosted.breakdown)
            if req.explain:
                breakdown.update(
                    {
                        f"rank_{name}": float(rank)
                        for name, rank in fused_candidate.channel_ranks.items()
                    }
                )
            candidates.append(
                Candidate(
                    footage_id=fused_candidate.footage_id,
                    footage=self._dto(item) if item is not None else None,
                    segment=fused_candidate.segment,
                    score=boosted.raw,
                    reasons=boosted.reasons if req.explain else [],
                    flags=boosted.flags,
                    breakdown=breakdown if req.explain else {},
                )
            )

        boost_layer.normalize_candidates(candidates)
        candidates.sort(key=lambda candidate: (-candidate.score, candidate.footage_id))
        return candidates

    async def _rerank_b(
        self,
        req: SearchRequest,
        prepared: _Prepared,
        candidates: list[Candidate],
        stages_run: list[str],
    ) -> list[Candidate]:
        """Layer 8: listwise LLM rerank with cost guard (TDD §8.8, §14.3).

        Gating lives in :class:`RerankB`; this method only checks it first so a
        disabled/non-eligible request never instantiates an LLM client.  The
        stage always degrades to the pre-rerank order instead of raising.
        """

        skip = RerankB.skip_reason(
            req, self.settings, candidates, prepared.parsed_query
        )
        if skip is not None:
            prepared.stages_skipped.setdefault("rerank_b", skip)
            return candidates

        outcome = await RerankB(
            self.session,
            self.settings,
            llm=self._llm_provider(),
        ).rerank(
            req,
            prepared.parsed_query,
            candidates,
            current_cost_usd=prepared.llm_cost_usd,
            stages_skipped=prepared.stages_skipped,
        )
        if outcome.ran:
            stages_run.append("rerank_b")
        prepared.llm_calls.extend(outcome.llm_calls)
        prepared.llm_cost_usd += outcome.llm_cost_usd
        return outcome.candidates

    async def _browse(self, req: SearchRequest, prepared: _Prepared) -> list[Candidate]:
        """Browse mode: filters only, newest clips first (TDD §9.1).

        No vector, no RRF, no boost.  Candidates keep ``score=1.0`` and the
        recency order so the UI can page through the library.  Only the hard
        filters of TDD §8.3 apply; nothing is ranked.
        """

        resolved = prepared.resolved
        clauses: list[Any] = [
            FootageItem.status == FootageStatus.READY.value,
            FootageItem.is_active.is_(True),
        ]
        if resolved.min_duration_s is not None:
            clauses.append(FootageItem.duration_s >= resolved.min_duration_s)
        if resolved.strict_orientation is not None:
            clauses.append(FootageItem.orientation == resolved.strict_orientation.value)
        if resolved.source:
            clauses.append(FootageItem.source.in_(list(resolved.source)))
        if resolved.metadata_suspect is not None:
            clauses.append(FootageItem.metadata_suspect.is_(resolved.metadata_suspect))
        if resolved.exclude_footage_ids:
            clauses.append(FootageItem.id.notin_(list(resolved.exclude_footage_ids)))
        if resolved.restrict_to_footage_ids is not None:
            clauses.append(FootageItem.id.in_(list(resolved.restrict_to_footage_ids)))

        # Chip filters (shot type, mood, topic tag, facet, review flag) live on
        # the index rows, so they are applied through a sub-select.
        chip_clauses = filter_layer.index_filter_clauses(resolved)
        if len(chip_clauses) > 1:  # the first clause is the always-on is_active
            subquery = (
                select(IndexRow.footage_id)
                .where(IndexRow.kind == "primary", *chip_clauses)
                .scalar_subquery()
            )
            clauses.append(FootageItem.id.in_(subquery))

        stmt = (
            select(FootageItem)
            .where(*clauses)
            .order_by(FootageItem.created_at.desc())
            .limit(req.top_k)
        )
        rows = (await self.session.execute(stmt)).scalars().all()
        excluded = set(resolved.exclude_footage_ids)
        candidates = [
            Candidate(footage_id=row.id, footage=self._dto(row), score=1.0)
            for row in rows
            if row.id not in excluded
        ]
        return candidates

    async def _load_clip_facts(
        self, footage_ids: list[str]
    ) -> dict[str, boost_layer.ClipFacts]:
        stmt = (
            select(
                IndexRow.footage_id,
                IndexRow.embedding_text,
                IndexRow.shot_type,
                IndexRow.mood,
                IndexRow.orientation,
                IndexRow.duration_s,
                IndexRow.topic_tags,
                IndexRow.needs_review,
            )
            .where(
                IndexRow.footage_id.in_(footage_ids),
                IndexRow.kind == "primary",
                IndexRow.embedding_model == self.settings.embedding_model,
                IndexRow.template_variant == self.settings.template_variant,
            )
        )
        facts: dict[str, boost_layer.ClipFacts] = {}
        for row in (await self.session.execute(stmt)).all():
            mapping = getattr(row, "_mapping", None)
            values = dict(mapping) if mapping is not None else {}
            footage_id = str(values.get("footage_id", row[0]))
            orientation = values.get("orientation")
            facts[footage_id] = boost_layer.ClipFacts(
                footage_id=footage_id,
                shot_type=str(values.get("shot_type") or "unknown"),
                mood=str(values.get("mood") or "unknown"),
                orientation=(
                    None if orientation in (None, "", "unknown") else str(orientation)
                ),
                duration_s=values.get("duration_s"),
                topic_tags=tuple(values.get("topic_tags") or ()),
                embedding_text=str(values.get("embedding_text") or ""),
                needs_review=bool(values.get("needs_review", False)),
            )
        return facts

    async def _load_items(self, footage_ids: list[str]) -> dict[str, FootageItem]:
        if not footage_ids:
            return {}
        stmt = select(FootageItem).where(FootageItem.id.in_(footage_ids))
        return {
            item.id: item
            for item in (await self.session.execute(stmt)).scalars().all()
        }

    def _dto(self, item: FootageItem) -> Any:
        from footage_service.models import footage_row_to_dto

        proxy_url = thumbnail_url = None
        if self.s3 is not None:
            proxy_url, thumbnail_url = self.s3.presign_item_urls(
                item.proxy_key, item.thumbnail_key
            )
        return footage_row_to_dto(item, proxy_url=proxy_url, thumbnail_url=thumbnail_url)

    @staticmethod
    def _classify_coverage(
        candidates: list[Candidate],
        t_low: float = coverage_layer.DEFAULT_T_LOW,
        t_high: float = coverage_layer.DEFAULT_T_HIGH,
    ) -> CoverageLevel:
        """Layer 11 (kept for callers that only have candidates at hand)."""

        return coverage_layer.classify_coverage(candidates, t_low, t_high)

    async def _calibration_thresholds(self) -> tuple[float, float, str | None]:
        """Active ``footage.calibration`` thresholds, read once per engine.

        Falls back to ``T_low=0.30 / T_high=0.65`` (TDD §12.5) until the
        calibration CLI has written an active row.
        """

        if self._calibration is None:
            self._calibration = CalibrationStore(
                self.session,
                embedding_model=self.settings.embedding_model,
                template_variant=self.settings.template_variant,
            )
        return await self._calibration.get()

    async def _missing_terms(
        self, parsed_query: SceneVisualQueryV2, resolved: filter_layer.ResolvedFilters
    ) -> list[str]:
        """Zero-LLM ``missing_terms`` over the same clip scope as the search."""

        restrict = resolved.restrict_to_footage_ids
        try:
            return await coverage_layer.compute_missing_terms(
                self.session, parsed_query, restrict_to_footage_ids=restrict
            )
        except Exception as exc:  # noqa: BLE001 - coverage must never fail a search
            logger.warning("missing_terms computation failed: %s", exc)
            return []

    # ------------------------------------------------------------------ #
    # Persistence and logging
    # ------------------------------------------------------------------ #
    async def _record_event(
        self,
        *,
        req: SearchRequest,
        request_id: str,
        prepared: _Prepared,
        candidates: list[Candidate],
        coverage: str,
        stages_run: list[str],
        latency_ms: int,
        index_epoch: int,
        calibration_id: str | None = None,
    ) -> None:
        event = SearchEvent(
            request_id=request_id,
            mode=req.mode,
            profile=req.profile,
            project_id=req.context.project_id,
            scene_id=req.context.scene_id,
            topic_id=req.context.topic_id,
            request=_safe_payload(req),
            parsed_query=(
                prepared.parsed_query.model_dump(mode="json")
                if prepared.parsed_query is not None
                else None
            ),
            candidates=[
                {
                    "footage_id": candidate.footage_id,
                    "score": candidate.score,
                    "verdict": candidate.verdict.value,
                    "breakdown": candidate.breakdown,
                    "flags": candidate.flags,
                }
                for candidate in candidates
            ],
            coverage=coverage,
            stages_run=stages_run,
            stages_skipped=prepared.stages_skipped,
            latency_ms=latency_ms,
            llm_calls=prepared.llm_calls,
            llm_cost_usd=prepared.llm_cost_usd,
            index_epoch=index_epoch,
            calibration_id=calibration_id,
        )
        self.session.add(event)
        await self.session.flush()

        # Never log narration or raw query text: only counters.
        logger.info(
            "footage.search request_id=%s mode=%s profile=%s coverage=%s "
            "candidates=%d stages_skipped=%s latency_ms=%d index_epoch=%d",
            request_id,
            req.mode,
            req.profile,
            coverage,
            len(candidates),
            sorted(prepared.stages_skipped),
            latency_ms,
            index_epoch,
        )

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _validation_error(field: str, message: str) -> AppError:
        return AppError(
            status_code=422,
            code=ErrorCode.VALIDATION_ERROR,
            message=message,
            details=[ErrorDetail(field=field, reason="INVALID_QUERY")],
        )


def _enum(enum_cls: type[Any], value: Any) -> Any:
    if value is None or isinstance(value, enum_cls):
        return value
    try:
        return enum_cls(value)
    except ValueError:
        return None


def _safe_payload(req: SearchRequest) -> dict[str, Any]:
    """Persist the request without narration content (privacy, TDD §8.13)."""

    payload = req.model_dump(mode="json")
    context = payload.get("context")
    if isinstance(context, dict):
        context.pop("narration", None)
    return payload


_SEED_COLUMNS = (
    "footage_id",
    "embedding",
    "tsv_en",
    "embedding_text",
    "shot_type",
    "mood",
    "descriptor",
)


def _row_mapping(row: Any) -> dict[str, Any]:
    """Read a selected-column row as a mapping (Row, tuple, dict or object)."""

    if isinstance(row, dict):
        return row
    mapping = getattr(row, "_mapping", None)
    if mapping is not None:
        return dict(mapping)
    if isinstance(row, (tuple, list)):
        return dict(zip(_SEED_COLUMNS, row, strict=False))
    return dict(getattr(row, "__dict__", {}))


def _coerce_vector(value: Any) -> list[float]:
    """Normalize a pgvector read-back to ``list[float]``.

    asyncpg may hand back the literal ``"[0.1,0.2,...]"`` text rather than a
    sequence; ``dense_retrieve`` only needs a list of floats.
    """

    if value is None:
        return []
    if isinstance(value, str):
        stripped = value.strip().strip("[]")
        return [float(item) for item in stripped.split(",") if item.strip()]
    return [float(item) for item in value]


def _with_seed_excluded(existing: list[str], seed_id: str) -> list[str]:
    """Return ``exclude_footage_ids`` guaranteed to contain the seed clip."""

    excluded = [str(item) for item in existing if str(item) != seed_id]
    excluded.append(seed_id)
    return excluded


def _clean_query(query: SceneVisualQueryV2) -> SceneVisualQueryV2:
    """Normalize list fields so the UI shows a canonical ``parsed_query``."""

    update: dict[str, Any] = {}
    for field_name in (
        "keywords",
        "subjects",
        "actions",
        "must_have",
        "avoid",
        "alt_visuals",
    ):
        original = list(getattr(query, field_name))
        cleaned = normalize_list(original, lowercase=False) if original else original
        if field_name == "keywords":
            cleaned = normalize_keywords(original) if original else original
        if cleaned != original:
            update[field_name] = cleaned
    return query.model_copy(update=update) if update else query


def _dedupe_keep_first(items: list[str]) -> list[str]:
    """Case-insensitive de-duplication that keeps the first spelling."""

    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        cleaned = normalize_text(item)
        if not cleaned:
            continue
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(cleaned)
    return result


def _render_query_text(query: SceneVisualQueryV2, variant: str) -> str:
    """Render ``visual`` (and shared facets) for the embedding model (§4.9)."""

    return render_embedding_text(
        query.visual,
        query.subjects,
        query.actions,
        query.setting,
        variant=variant,
    )


def _merge_avoid_default(
    query: SceneVisualQueryV2, profile: SearchProfileV1
) -> SceneVisualQueryV2:
    """Fold ``SearchProfileV1.avoid_default`` into ``avoid`` (TDD §8.2).

    The query's own ``avoid`` wins the limited slots; profile defaults fill the
    remainder up to :data:`AVOID_MAX` (5).  Keywords are normalized (lowercase,
    ``#`` stripped, de-duplicated) so the UI shows a canonical ``parsed_query``.
    """

    merged: list[str] = list(query.avoid)
    if profile.avoid_default:
        # Query terms occupy the slots first; profile defaults fill the rest.
        merged = _dedupe_keep_first(
            [*list(query.avoid)[:AVOID_MAX], *profile.avoid_default]
        )[:AVOID_MAX]
    keywords = normalize_keywords(query.keywords)
    if merged == list(query.avoid) and keywords == list(query.keywords):
        return query
    return query.model_copy(update={"avoid": merged, "keywords": keywords})


def seed_query(seed: _Seed) -> SceneVisualQueryV2:
    """Build the query a more-like-this request runs with (TDD §9.1).

    ``visual``/``keywords``/``shot_type``/``mood`` come straight from the seed's
    stored descriptor so the same sparse and boost channels apply without any
    LLM normalization.
    """

    visual = normalize_text(seed.embedding_text)
    if len(visual) < 10:
        visual = f"Footage clip {seed.footage_id} showing a similar scene."
    keywords = [keyword for keyword in seed.keywords if keyword][:8]
    if not keywords:
        keywords = [visual[:60]]
    return SceneVisualQueryV2(
        visual=visual[:400],
        keywords=keywords,
        shot_type=_enum(ShotType, seed.shot_type),
        mood=_enum(MoodType, seed.mood),
    )


__all__ = [
    "AVOID_MAX",
    "CONTRACT_VERSION",
    "HybridFootageEngine",
    "HybridSearchDependencies",
    "MULTI_QUERY_MAX_VARIANTS",
    "MULTI_QUERY_WEIGHTS",
    "seed_query",
]