import logging
import os
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import uuid4

from contracts.api import (
    CanonicalizeRequest,
    CanonicalizeResponse,
    FootageBatchSearchRequest,
    FootageBatchSearchResponse,
    FootageItemDTO,
    FootageListResponse,
    FootageMetadataPatchRequest,
    FootagePresignRequest,
    FootagePresignResponse,
    FootageVocabulary,
    IndexStatusDTO,
    PrefetchStatusResponse,
    ReindexRunDTO,
    ReindexScope,
    SearchBatchV2Request,
    SearchBatchV2Response,
    SearchFeedback,
    SearchRequest,
    SearchResult,
    UsageIncrementRequest,
)
from contracts.enums import ErrorCode, FootageStatus, IndexStatus, Orientation, SelectionSource
from contracts.errors import ErrorDetail
from contracts.events import FootageIngestJob, FootageIngestResultEvent
from contracts.footage_utils import (
    compute_completeness,
    compute_descriptor_hash,
    lint_descriptor,
    upgrade_metadata_v0_to_descriptor_v2,
)
from contracts.models import FootageDescriptorV2, FootageMetadataV0
from fastapi import (
    APIRouter,
    Body,
    Depends,
    File,
    Form,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from footage_service.auth import require_internal_token
from footage_service.canonicalize import CANONICAL_PROMPT_VERSION, Canonicalizer
from footage_service.config import Settings, get_settings
from footage_service.db import get_db
from footage_service.errors import AppError
from footage_service.feedback import increment_usage, record_feedback
from footage_service.indexing import IndexingDependencies, IndexingService
from footage_service.models import FootageItem, build_search_text, footage_row_to_dto
from footage_service.mq import RabbitMQPublisher, get_mq
from footage_service.prefetch import (
    build_prefetch_job,
    get_batch_engine,
    get_prefetch_status,
    run_search_batch,
    schedule_prefetch,
)
from footage_service.providers.embedding import HttpEmbeddingProvider
from footage_service.providers.llm import AnthropicLLMProvider
from footage_service.s3 import S3Storage, extract_file_extension, get_s3
from footage_service.search import FootageSearchEngine, build_engine
from footage_service.search.v0_adapter import SearchV0Adapter
from footage_service.vocabulary import build_vocabulary

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/internal/footage",
    tags=["footage"],
    dependencies=[Depends(require_internal_token)],
)


def _parse_metadata_json(raw_metadata: str) -> FootageMetadataV0:
    try:
        return FootageMetadataV0.model_validate_json(raw_metadata)
    except ValidationError as exc:
        details = [
            ErrorDetail(
                field=".".join(str(p) for p in err.get("loc", ("metadata",))),
                reason=str(err.get("msg", "validation_error")),
            )
            for err in exc.errors()
        ]
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message="Invalid footage metadata JSON",
            details=details,
        ) from exc


def _parse_upload_payload(raw: str) -> dict[str, Any]:
    """Parse an upload metadata field as v0.1 or v0.2 and return both views."""
    import json

    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message="Metadata must be valid JSON",
            details=[ErrorDetail(field="metadata", reason="INVALID_JSON")],
        ) from exc
    if not isinstance(payload, dict):
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message="Metadata must be a JSON object",
            details=[ErrorDetail(field="metadata", reason="INVALID_JSON")],
        )

    if payload.get("schema_version") == "0.2" or "canonical" in payload:
        try:
            descriptor = FootageDescriptorV2.model_validate(payload)
        except ValidationError as exc:
            raise AppError(
                code=ErrorCode.VALIDATION_ERROR,
                status_code=422,
                message="Invalid FootageDescriptorV2",
                details=[
                    ErrorDetail(
                        field=".".join(str(p) for p in err.get("loc", ("descriptor",))),
                        reason=str(err.get("msg", "validation_error")),
                    )
                    for err in exc.errors()
                ],
            ) from exc
        metadata = FootageMetadataV0(
            title=descriptor.original.title,
            description=descriptor.original.visual or descriptor.canonical.visual,
            summary=descriptor.original.summary,
            tags=descriptor.original.keywords,
        )
        return {"metadata": metadata, "descriptor": descriptor}

    metadata = _parse_metadata_json(raw)
    return {"metadata": metadata, "descriptor": None}


def _is_descriptor_payload(raw: str) -> bool:
    import json

    try:
        payload = json.loads(raw)
    except ValueError:
        return False
    return isinstance(payload, dict) and (
        payload.get("schema_version") == "0.2" or "canonical" in payload
    )


def _parse_descriptor(raw: str) -> FootageDescriptorV2:
    try:
        return FootageDescriptorV2.model_validate_json(raw)
    except ValidationError as exc:
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message="Invalid FootageDescriptorV2",
            details=[
                ErrorDetail(
                    field=".".join(str(p) for p in err.get("loc", ("descriptor",))),
                    reason=str(err.get("msg", "validation_error")),
                )
                for err in exc.errors()
            ],
        ) from exc


def build_indexing_service(
    *,
    session: AsyncSession,
    s3: S3Storage,
    settings: Settings,
    mq: RabbitMQPublisher,
) -> IndexingService:
    return IndexingService(
        IndexingDependencies(
            session=session,
            settings=settings,
            embedding=HttpEmbeddingProvider(settings),
            publish_index_job=mq.publish_index_job,
            publish_reindex_job=mq.publish_reindex_job,
        )
    )


def build_canonicalizer(
    *, session: AsyncSession, settings: Settings
) -> Canonicalizer:
    return Canonicalizer(settings, AnthropicLLMProvider(settings), session)


def get_indexing_service(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db)],
) -> IndexingService:
    settings = getattr(request.app.state, "settings", None) or get_settings()
    mq = getattr(request.app.state, "mq", None)
    if mq is None:
        mq = RabbitMQPublisher(settings.rabbitmq_url)
    return build_indexing_service(
        session=session,
        s3=getattr(request.app.state, "s3", None),
        settings=settings,
        mq=mq,
    )


@router.post("", response_model=FootageItemDTO, status_code=status.HTTP_202_ACCEPTED)
async def upload_footage(
    file: Annotated[UploadFile, File()],
    metadata: Annotated[str, Form()],
    session: Annotated[AsyncSession, Depends(get_db)],
    s3: Annotated[S3Storage, Depends(get_s3)],
    mq: Annotated[RabbitMQPublisher, Depends(get_mq)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FootageItemDTO:
    parsed = _parse_upload_payload(metadata)
    meta: FootageMetadataV0 = parsed["metadata"]
    descriptor: FootageDescriptorV2 | None = parsed["descriptor"]

    file.file.seek(0, os.SEEK_END)
    file_size = file.file.tell()
    file.file.seek(0)
    if file_size <= 0:
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message="Uploaded footage file is empty",
            details=[ErrorDetail(field="file", reason="EMPTY_FILE")],
        )

    footage_id = f"ft_{uuid4().hex[:16]}"
    job_id = f"job_{uuid4().hex[:16]}"
    ext = extract_file_extension(file.filename)
    raw_key = f"{footage_id}/raw.{ext}"

    await s3.upload_raw(raw_key, file.file, content_type=file.content_type)

    row = FootageItem(
        id=footage_id,
        status=FootageStatus.PROCESSING.value,
        raw_key=raw_key,
        proxy_key=None,
        thumbnail_key=None,
        duration_s=None,
        width=None,
        height=None,
        orientation=None,
        source=SelectionSource.LIBRARY.value,
        metadata_json=meta.model_dump(),
        search_tsv=func.to_tsvector("simple", build_search_text(meta)),
        descriptor=descriptor.model_dump(mode="json") if descriptor else None,
        descriptor_hash=compute_descriptor_hash(descriptor) if descriptor else None,
        index_status=IndexStatus.NONE.value,
        is_active=True,
        created_at=datetime.now(UTC),
    )

    callback_url = (
        f"{settings.footage_service_url.rstrip('/')}/internal/footage/{footage_id}/ingest-result"
    )
    job = FootageIngestJob(
        job_id=job_id,
        footage_id=footage_id,
        raw_s3_key=raw_key,
        callback_url=callback_url,
    )

    try:
        session.add(row)
        await session.flush()
        await mq.publish_ingest_job(job)
        await session.commit()
    except Exception:
        await session.rollback()
        await s3.delete_object(settings.minio_bucket_raw, raw_key)
        raise

    return footage_row_to_dto(row)


@router.get("", response_model=FootageListResponse)
async def list_footage(
    session: Annotated[AsyncSession, Depends(get_db)],
    s3: Annotated[S3Storage, Depends(get_s3)],
    status_filter: Annotated[FootageStatus | None, Query(alias="status")] = None,
    orientation: Annotated[Orientation | None, Query()] = None,
    index_status: Annotated[IndexStatus | None, Query()] = None,
    needs_review: Annotated[bool | None, Query()] = None,
    metadata_suspect: Annotated[bool | None, Query()] = None,
    completeness_lt: Annotated[int | None, Query(ge=0, le=100)] = None,
    shot_type: Annotated[str | None, Query()] = None,
    mood: Annotated[str | None, Query()] = None,
    topic_tag: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FootageListResponse:
    filters = []
    if status_filter is not None:
        filters.append(FootageItem.status == status_filter.value)
    if orientation is not None:
        filters.append(FootageItem.orientation == orientation.value)
    if index_status is not None:
        filters.append(FootageItem.index_status == index_status.value)
    if needs_review is not None:
        filters.append(FootageItem.needs_review.is_(needs_review))
    if metadata_suspect is not None:
        filters.append(FootageItem.metadata_suspect.is_(metadata_suspect))
    if completeness_lt is not None:
        filters.append(FootageItem.completeness < completeness_lt)
    if shot_type is not None:
        filters.append(FootageItem.descriptor["shot_type"].astext == shot_type)
    if mood is not None:
        filters.append(FootageItem.descriptor["mood"].astext == mood)
    if topic_tag is not None:
        filters.append(FootageItem.descriptor["topic_tags"].contains([topic_tag]))

    total_stmt = select(func.count()).select_from(FootageItem).where(*filters)
    total = int((await session.execute(total_stmt)).scalar_one())

    items_stmt = (
        select(FootageItem)
        .where(*filters)
        .order_by(FootageItem.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    rows = (await session.execute(items_stmt)).scalars().all()

    items = []
    for row in rows:
        proxy_url, thumbnail_url = s3.presign_item_urls(row.proxy_key, row.thumbnail_key)
        items.append(footage_row_to_dto(row, proxy_url=proxy_url, thumbnail_url=thumbnail_url))

    return FootageListResponse(items=items, total=total)


def _is_v2_search_payload(payload: dict[str, Any]) -> bool:
    """Disambiguate v0.1 batch (``queries``) from a v0.2 :class:`SearchRequest`.

    ``schema_version='0.2'`` is authoritative; a versionless object with a
    ``mode`` field is still a v0.2 request (both versions of the payload union
    are accepted by the same route).
    """

    if payload.get("schema_version") == "0.2":
        return True
    if "queries" in payload:
        return False
    return "mode" in payload


@router.post("/search", response_model=None)
async def search_footage(
    payload: Annotated[dict[str, Any], Body()],
    session: Annotated[AsyncSession, Depends(get_db)],
    s3: Annotated[S3Storage, Depends(get_s3)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FootageBatchSearchResponse | SearchResult:
    """Search dispatch: v0.1 ``FootageBatchSearchRequest`` or v0.2 ``SearchRequest``.

    v0.1 payloads always use :class:`SearchV0Adapter` (MVP 1 contract, used by
    core-api during the migration).  v0.2 payloads use the engine selected by
    ``ENGINE_IMPL``; ``manual`` requests degrade to the v0 adapter when no
    matching ``index_rows`` exist (TDD §8.13).  ``mode='more_like_this'`` takes
    the same route and reuses the seed clip's stored vector/keywords with no
    LLM call (TDD §9.1).
    """

    if not _is_v2_search_payload(payload):
        try:
            batch = FootageBatchSearchRequest.model_validate(payload)
        except ValidationError as exc:
            raise _search_validation_error(exc) from exc
        engine = FootageSearchEngine(session=session, s3=s3)
        return await engine.search_batch(batch)

    try:
        request = SearchRequest.model_validate(payload)
    except ValidationError as exc:
        raise _search_validation_error(exc) from exc

    engine = build_engine(session=session, s3=s3, settings=settings)
    if isinstance(engine, SearchV0Adapter):
        raise AppError(
            code=ErrorCode.CONFLICT_STATE_TRANSITION,
            status_code=409,
            message=(
                "ENGINE_IMPL=v0 does not serve v0.2 search requests; "
                "set ENGINE_IMPL=hybrid after reindexing"
            ),
            details=[ErrorDetail(field="engine_impl", reason="V0_ENGINE_SELECTED")],
        )
    try:
        return await engine.search(request)
    finally:
        # Layer 0 may lazily build an Anthropic client; release it per request.
        await engine.aclose()


def _search_validation_error(exc: ValidationError) -> AppError:
    return AppError(
        code=ErrorCode.VALIDATION_ERROR,
        status_code=422,
        message="Invalid search request",
        details=[
            ErrorDetail(
                field=".".join(str(part) for part in err.get("loc", ("search",))),
                reason=str(err.get("msg", "validation_error")),
            )
            for err in exc.errors()
        ],
    )


@router.post("/search_batch", response_model=SearchBatchV2Response)
async def search_batch(
    payload: SearchBatchV2Request,
    request: Request,
    engine: Annotated[Any, Depends(get_batch_engine)],
    session: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    response: Response,
) -> SearchBatchV2Response:
    """Batch search for ``probe`` (sync, ``200``) or prefetch (async, ``202``).

    See TDD §8.12/§10.6 and ``MVP-2-CONTRACT.md`` §2.3.  An async request only
    needs ``project_id``/``script_version``; it schedules a detached task that
    writes ``footage.prefetch_results`` and immediately answers ``202``.
    """

    if not payload.async_prefetch:
        return await run_search_batch(payload, engine)

    job = build_prefetch_job(payload)
    session_factory = getattr(request.app.state, "session_factory", None)
    schedule_prefetch(
        job,
        settings=settings,
        session_factory=session_factory,
        fallback_session=None if session_factory is not None else session,
        app=request.app,
    )
    response.status_code = status.HTTP_202_ACCEPTED
    return SearchBatchV2Response(accepted=True, results=[])


@router.get("/prefetch/{project_id}", response_model=PrefetchStatusResponse)
async def prefetch_status(
    project_id: str,
    session: Annotated[AsyncSession, Depends(get_db)],
    script_version: Annotated[int, Query(ge=0)] = 0,
) -> PrefetchStatusResponse:
    """Prefetch progress and results for one project/script version (TDD §10.6)."""

    return await get_prefetch_status(
        session, project_id=project_id, script_version=script_version
    )


@router.post("/feedback")
async def submit_feedback(
    payload: SearchFeedback,
    session: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    """Persist user feedback; ``404`` when the referenced search event is unknown."""

    feedback_id = await record_feedback(session, payload)
    return {"id": feedback_id, "request_id": payload.request_id}


@router.post("/usage-increment")
async def usage_increment(
    payload: UsageIncrementRequest,
    session: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    """Increment ``usage_count`` for the approved project's clips (TDD §9.3)."""

    updated = await increment_usage(session, payload)
    return {"updated": updated}


@router.post("/presign", response_model=FootagePresignResponse)
async def presign_footage_uris(
    payload: FootagePresignRequest,
    s3: Annotated[S3Storage, Depends(get_s3)],
) -> FootagePresignResponse:
    urls = {uri: s3.presign_uri(uri) for uri in payload.s3_uris}
    return FootagePresignResponse(urls=urls)


@router.post("/reindex", response_model=ReindexRunDTO, status_code=status.HTTP_202_ACCEPTED)
async def start_reindex(
    payload: ReindexScope,
    service: Annotated[IndexingService, Depends(get_indexing_service)],
) -> ReindexRunDTO:
    return await service.start_reindex(payload)


@router.get("/reindex/{run_id}", response_model=ReindexRunDTO)
async def get_reindex_run(
    run_id: str,
    session: Annotated[AsyncSession, Depends(get_db)],
) -> ReindexRunDTO:
    from footage_service.models import ReindexRun

    run = await session.get(ReindexRun, run_id)
    if run is None:
        raise AppError(
            code=ErrorCode.NOT_FOUND,
            status_code=404,
            message=f"Reindex run {run_id} not found",
        )
    return ReindexRunDTO(
        run_id=run.run_id,
        scope=run.scope,
        total=run.total,
        done=run.done,
        failed=run.failed,
        started_at=run.started_at,
        finished_at=run.finished_at,
    )


@router.get("/vocabulary", response_model=FootageVocabulary)
async def get_vocabulary(
    session: Annotated[AsyncSession, Depends(get_db)],
    limit_per_group: Annotated[int, Query(ge=1, le=100)] = 30,
) -> FootageVocabulary:
    """Corpus vocabulary for the Content Agent (TDD §10.1).

    Registered before ``GET /{footage_id}`` so ``vocabulary`` is not captured as
    a footage id.
    """

    return await build_vocabulary(session, limit_per_group=limit_per_group)


@router.get("/{footage_id}", response_model=FootageItemDTO)
async def get_footage(
    footage_id: str,
    session: Annotated[AsyncSession, Depends(get_db)],
    s3: Annotated[S3Storage, Depends(get_s3)],
) -> FootageItemDTO:
    row = await session.get(FootageItem, footage_id)
    if row is None:
        raise AppError(
            code=ErrorCode.NOT_FOUND,
            status_code=404,
            message=f"Footage {footage_id} not found",
        )
    proxy_url, thumbnail_url = s3.presign_item_urls(row.proxy_key, row.thumbnail_key)
    return footage_row_to_dto(row, proxy_url=proxy_url, thumbnail_url=thumbnail_url)


@router.get("/{footage_id}/descriptor", response_model=FootageDescriptorV2)
async def get_descriptor(
    footage_id: str,
    session: Annotated[AsyncSession, Depends(get_db)],
) -> FootageDescriptorV2:
    row = await session.get(FootageItem, footage_id)
    if row is None:
        raise AppError(
            code=ErrorCode.NOT_FOUND,
            status_code=404,
            message=f"Footage {footage_id} not found",
        )
    if row.descriptor:
        return FootageDescriptorV2.model_validate(row.descriptor)
    return upgrade_metadata_v0_to_descriptor_v2(
        FootageMetadataV0.model_validate(row.metadata_json)
    )


@router.put("/{footage_id}/descriptor", response_model=FootageItemDTO)
async def put_descriptor(
    footage_id: str,
    payload: FootageDescriptorV2,
    session: Annotated[AsyncSession, Depends(get_db)],
    s3: Annotated[S3Storage, Depends(get_s3)],
    service: Annotated[IndexingService, Depends(get_indexing_service)],
) -> FootageItemDTO:
    row = await session.get(FootageItem, footage_id)
    if row is None:
        raise AppError(
            code=ErrorCode.NOT_FOUND,
            status_code=404,
            message=f"Footage {footage_id} not found",
        )

    lint = lint_descriptor(payload)
    if lint["errors"]:
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message="FootageDescriptorV2 validation failed",
            details=[
                ErrorDetail(
                    field=str(item.get("path", "descriptor")),
                    reason=str(item.get("code", "VALIDATION_ERROR")),
                    extra={"message": item.get("message", "")},
                )
                for item in lint["errors"]
            ],
        )

    row.descriptor = payload.model_dump(mode="json")
    row.descriptor_hash = compute_descriptor_hash(payload)
    row.completeness = compute_completeness(payload)[0]
    row.index_status = IndexStatus.STALE.value
    row.needs_review = not payload.canonical_reviewed or bool(lint["warnings"])
    await session.commit()
    await service.maybe_index(footage_id)
    await session.commit()

    proxy_url, thumbnail_url = s3.presign_item_urls(row.proxy_key, row.thumbnail_key)
    return footage_row_to_dto(row, proxy_url=proxy_url, thumbnail_url=thumbnail_url)


@router.post("/{footage_id}/canonicalize", response_model=CanonicalizeResponse)
async def canonicalize(
    footage_id: str,
    payload: CanonicalizeRequest,
    session: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> CanonicalizeResponse:
    canonicalizer = build_canonicalizer(session=session, settings=settings)
    result = await canonicalizer.canonicalize(payload.original, payload.topic_tags, [])
    return CanonicalizeResponse(
        canonical=result.canonical,
        canonical_source=result.canonical_source,
        canonical_reviewed=result.canonical_reviewed,
        warnings=[{**item, "prompt_version": CANONICAL_PROMPT_VERSION} for item in result.warnings],
    )


@router.post("/{footage_id}/index", response_model=IndexStatusDTO)
async def index_footage(
    footage_id: str,
    service: Annotated[IndexingService, Depends(get_indexing_service)],
    force: Annotated[bool, Query()] = False,
    run_id: Annotated[str | None, Query()] = None,
) -> IndexStatusDTO:
    result = await service.index(footage_id, force=force, run_id=run_id)
    await service.session.commit()
    return result


@router.patch("/{footage_id}/index-status", response_model=IndexStatusDTO)
async def patch_index_status(
    footage_id: str,
    payload: IndexStatusDTO,
    session: Annotated[AsyncSession, Depends(get_db)],
    service: Annotated[IndexingService, Depends(get_indexing_service)],
    run_id: Annotated[str | None, Query()] = None,
) -> IndexStatusDTO:
    row = await session.get(FootageItem, footage_id)
    if row is None:
        raise AppError(
            code=ErrorCode.NOT_FOUND,
            status_code=404,
            message=f"Footage {footage_id} not found",
        )
    row.index_status = payload.index_status.value
    if run_id is not None and payload.index_status == IndexStatus.FAILED:
        await service.record_failed(run_id)
    await session.commit()
    return IndexStatusDTO(
        footage_id=footage_id,
        index_status=payload.index_status,
        descriptor_hash=row.descriptor_hash,
        error=payload.error,
    )


@router.patch("/{footage_id}", response_model=FootageItemDTO)
async def patch_footage(
    footage_id: str,
    payload: FootageMetadataPatchRequest,
    session: Annotated[AsyncSession, Depends(get_db)],
    s3: Annotated[S3Storage, Depends(get_s3)],
) -> FootageItemDTO:
    row = await session.get(FootageItem, footage_id)
    if row is None:
        raise AppError(
            code=ErrorCode.NOT_FOUND,
            status_code=404,
            message=f"Footage {footage_id} not found",
        )

    merged = dict(row.metadata_json)
    patch_fields = payload.model_dump(exclude_unset=True, exclude_none=True, exclude={"is_active"})
    merged.update(patch_fields)
    updated_meta = FootageMetadataV0.model_validate(merged)

    row.metadata_json = updated_meta.model_dump()
    if payload.is_active is not None:
        row.is_active = payload.is_active
    row.search_tsv = func.to_tsvector("simple", build_search_text(updated_meta))

    await session.commit()
    proxy_url, thumbnail_url = s3.presign_item_urls(row.proxy_key, row.thumbnail_key)
    return footage_row_to_dto(row, proxy_url=proxy_url, thumbnail_url=thumbnail_url)


@router.patch("/{footage_id}/ingest-result", response_model=FootageItemDTO)
async def update_ingest_result(
    footage_id: str,
    payload: FootageIngestResultEvent,
    session: Annotated[AsyncSession, Depends(get_db)],
    s3: Annotated[S3Storage, Depends(get_s3)],
    service: Annotated[IndexingService, Depends(get_indexing_service)],
) -> FootageItemDTO:
    if payload.footage_id != footage_id:
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message="Path footage_id does not match payload footage_id",
            details=[ErrorDetail(field="footage_id", reason="ID_MISMATCH")],
        )

    row = await session.get(FootageItem, footage_id)
    if row is None:
        raise AppError(
            code=ErrorCode.NOT_FOUND,
            status_code=404,
            message=f"Footage {footage_id} not found",
        )

    row.status = payload.status
    if payload.status == FootageStatus.READY.value:
        row.proxy_key = payload.proxy_s3_key
        row.thumbnail_key = payload.thumbnail_s3_key
        row.duration_s = payload.duration_s
        row.width = payload.width
        row.height = payload.height
        row.orientation = payload.orientation.value if payload.orientation else None
    else:
        logger.warning(
            "Footage ingest failed for footage_id=%s job_id=%s error=%s",
            footage_id,
            payload.job_id,
            payload.error,
        )

    await session.commit()
    if payload.status == FootageStatus.READY.value:
        await service.maybe_index(footage_id)
        await session.commit()
    proxy_url, thumbnail_url = s3.presign_item_urls(row.proxy_key, row.thumbnail_key)
    return footage_row_to_dto(row, proxy_url=proxy_url, thumbnail_url=thumbnail_url)