import logging
import os
from datetime import UTC, datetime
from typing import Annotated
from uuid import uuid4

from contracts.api import (
    FootageBatchSearchRequest,
    FootageBatchSearchResponse,
    FootageItemDTO,
    FootageListResponse,
    FootageMetadataPatchRequest,
    FootagePresignRequest,
    FootagePresignResponse,
)
from contracts.enums import ErrorCode, FootageStatus, Orientation, SelectionSource
from contracts.errors import ErrorDetail
from contracts.events import FootageIngestJob, FootageIngestResultEvent
from contracts.models import FootageMetadataV0
from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from footage_service.auth import require_internal_token
from footage_service.config import Settings, get_settings
from footage_service.db import get_db
from footage_service.errors import AppError
from footage_service.models import FootageItem, build_search_text, footage_row_to_dto
from footage_service.mq import RabbitMQPublisher, get_mq
from footage_service.s3 import S3Storage, extract_file_extension, get_s3
from footage_service.search import FootageSearchEngine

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


@router.post("", response_model=FootageItemDTO, status_code=status.HTTP_202_ACCEPTED)
async def upload_footage(
    file: Annotated[UploadFile, File()],
    metadata: Annotated[str, Form()],
    session: Annotated[AsyncSession, Depends(get_db)],
    s3: Annotated[S3Storage, Depends(get_s3)],
    mq: Annotated[RabbitMQPublisher, Depends(get_mq)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FootageItemDTO:
    meta = _parse_metadata_json(metadata)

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
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FootageListResponse:
    filters = []
    if status_filter is not None:
        filters.append(FootageItem.status == status_filter.value)
    if orientation is not None:
        filters.append(FootageItem.orientation == orientation.value)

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


@router.post("/search", response_model=FootageBatchSearchResponse)
async def search_footage(
    payload: FootageBatchSearchRequest,
    session: Annotated[AsyncSession, Depends(get_db)],
    s3: Annotated[S3Storage, Depends(get_s3)],
) -> FootageBatchSearchResponse:
    engine = FootageSearchEngine(session=session, s3=s3)
    return await engine.search_batch(payload)


@router.post("/presign", response_model=FootagePresignResponse)
async def presign_footage_uris(
    payload: FootagePresignRequest,
    s3: Annotated[S3Storage, Depends(get_s3)],
) -> FootagePresignResponse:
    urls = {uri: s3.presign_uri(uri) for uri in payload.s3_uris}
    return FootagePresignResponse(urls=urls)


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
    proxy_url, thumbnail_url = s3.presign_item_urls(row.proxy_key, row.thumbnail_key)
    return footage_row_to_dto(row, proxy_url=proxy_url, thumbnail_url=thumbnail_url)
