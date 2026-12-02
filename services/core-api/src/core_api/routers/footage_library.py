from typing import Annotated

from contracts.api import (
    FootageBatchSearchRequest,
    FootageItemDTO,
    FootageListResponse,
    FootageMetadataPatchRequest,
    FootageSearchItem,
    SceneSearchResult,
    SceneSingleSearchRequest,
)
from contracts.enums import ErrorCode, FootageStatus, Orientation
from contracts.models import FootageMetadataV0
from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status

from core_api.clients import FootageServiceClient, get_footage_client
from core_api.errors import AppError

router = APIRouter(prefix="/api/footage", tags=["footage-library"])


@router.get("", response_model=FootageListResponse)
async def list_library_footage(
    footage_client: Annotated[FootageServiceClient, Depends(get_footage_client)],
    status_filter: Annotated[FootageStatus | None, Query(alias="status")] = None,
    orientation: Annotated[Orientation | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FootageListResponse:
    return await footage_client.list_footage(
        status=status_filter,
        orientation=orientation,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=FootageItemDTO, status_code=status.HTTP_202_ACCEPTED)
async def upload_library_footage(
    file: Annotated[UploadFile, File(...)],
    metadata: Annotated[str, Form(...)],
    footage_client: Annotated[FootageServiceClient, Depends(get_footage_client)],
) -> FootageItemDTO:
    validated_meta = FootageMetadataV0.model_validate_json(metadata)
    content = await file.read()
    if not content:
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message="Uploaded footage file must not be empty.",
        )
    return await footage_client.upload_footage(
        filename=file.filename or "upload.mp4",
        content=content,
        content_type=file.content_type,
        metadata_json=validated_meta.model_dump_json(),
    )


@router.get("/{footage_id}", response_model=FootageItemDTO)
async def get_library_footage(
    footage_id: str,
    footage_client: Annotated[FootageServiceClient, Depends(get_footage_client)],
) -> FootageItemDTO:
    return await footage_client.get_footage(footage_id)


@router.patch("/{footage_id}", response_model=FootageItemDTO)
async def patch_library_footage(
    footage_id: str,
    req: FootageMetadataPatchRequest,
    footage_client: Annotated[FootageServiceClient, Depends(get_footage_client)],
) -> FootageItemDTO:
    return await footage_client.patch_footage(footage_id, req)


@router.post("/search", response_model=SceneSearchResult)
async def search_library_footage(
    req: SceneSingleSearchRequest,
    footage_client: Annotated[FootageServiceClient, Depends(get_footage_client)],
) -> SceneSearchResult:
    batch_resp = await footage_client.search_batch(
        FootageBatchSearchRequest(
            queries=[
                FootageSearchItem(
                    scene_id="library-search",
                    query=req.query,
                    top_k=req.top_k,
                )
            ]
        )
    )
    if batch_resp.results:
        return batch_resp.results[0]
    return SceneSearchResult(scene_id="library-search", coverage="missing", candidates=[])
