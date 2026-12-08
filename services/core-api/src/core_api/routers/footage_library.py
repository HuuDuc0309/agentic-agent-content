import json
from typing import Annotated, Any

from contracts.api import (
    CanonicalizeRequest,
    CanonicalizeResponse,
    FootageBatchSearchRequest,
    FootageItemDTO,
    FootageListResponse,
    FootageMetadataPatchRequest,
    FootageSearchItem,
    FootageVocabulary,
    ReindexRunDTO,
    ReindexScope,
    SceneSearchResult,
    SceneSingleSearchRequest,
    SearchFeedback,
    SearchRequest,
    SearchResult,
)
from contracts.enums import (
    ErrorCode,
    FootageStatus,
    IndexStatus,
    MoodType,
    Orientation,
    ShotType,
)
from contracts.errors import ErrorDetail
from contracts.footage_utils import upgrade_metadata_v0_to_descriptor_v2
from contracts.models import FootageDescriptorV2, FootageMetadataV0
from fastapi import APIRouter, Body, Depends, File, Form, Query, UploadFile, status
from pydantic import TypeAdapter, ValidationError

from core_api.clients import FootageServiceClient, get_footage_client
from core_api.errors import AppError

router = APIRouter(prefix="/api/footage", tags=["footage-library"])

# Accepts either schema; the discriminator is the explicit `schema_version` field.
_FOOTAGE_PAYLOAD = TypeAdapter(FootageDescriptorV2 | FootageMetadataV0)


def _is_v2_search_payload(payload: dict[str, Any]) -> bool:
    """Discriminate v0.2 ``SearchRequest`` from legacy v0.1 ``SceneSingleSearchRequest``."""
    if payload.get("schema_version") == "0.2":
        return True
    return "mode" in payload or "context" in payload or "filters" in payload


def _search_validation_error(exc: ValidationError) -> AppError:
    details = [
        ErrorDetail(
            field=".".join(str(part) for part in err.get("loc", ("search",))),
            reason=str(err.get("msg", "validation_error")),
        )
        for err in exc.errors()
    ]
    return AppError(
        code=ErrorCode.VALIDATION_ERROR,
        status_code=422,
        message="Invalid search request.",
        details=details,
    )


def _parse_footage_payload(raw: str) -> FootageDescriptorV2 | FootageMetadataV0:
    """Validate a metadata form/body as FootageDescriptorV2 (0.2) or FootageMetadataV0 (0.1)."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message="Footage metadata must be valid JSON.",
            details=[ErrorDetail(field="metadata", reason="INVALID_JSON")],
        ) from exc
    if not isinstance(data, dict):
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message="Footage metadata must be a JSON object.",
            details=[ErrorDetail(field="metadata", reason="INVALID_JSON")],
        )
    try:
        return _FOOTAGE_PAYLOAD.validate_python(data)
    except ValidationError as exc:
        details = [
            ErrorDetail(
                field=".".join(str(part) for part in err.get("loc", ())),
                reason=str(err.get("type", "validation_error")),
                extra={"msg": str(err.get("msg", ""))},
            )
            for err in exc.errors()
        ]
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message="Invalid footage metadata.",
            details=details,
        ) from exc


def _payload_json(payload: FootageDescriptorV2 | FootageMetadataV0) -> str:
    return payload.model_dump_json()


def _as_descriptor(payload: FootageDescriptorV2 | FootageMetadataV0) -> FootageDescriptorV2:
    """Upgrade a v0.1 metadata payload to a provisional v0.2 descriptor before storage."""
    if isinstance(payload, FootageDescriptorV2):
        return payload
    return upgrade_metadata_v0_to_descriptor_v2(payload)


@router.get("", response_model=FootageListResponse)
async def list_library_footage(
    footage_client: Annotated[FootageServiceClient, Depends(get_footage_client)],
    status_filter: Annotated[FootageStatus | None, Query(alias="status")] = None,
    orientation: Annotated[Orientation | None, Query()] = None,
    index_status: Annotated[IndexStatus | None, Query()] = None,
    needs_review: Annotated[bool | None, Query()] = None,
    metadata_suspect: Annotated[bool | None, Query()] = None,
    completeness_lt: Annotated[int | None, Query(ge=0, le=100)] = None,
    shot_type: Annotated[ShotType | None, Query()] = None,
    mood: Annotated[MoodType | None, Query()] = None,
    topic_tag: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FootageListResponse:
    return await footage_client.list_footage(
        status=status_filter,
        orientation=orientation,
        index_status=index_status,
        needs_review=needs_review,
        metadata_suspect=metadata_suspect,
        completeness_lt=completeness_lt,
        shot_type=shot_type,
        mood=mood,
        topic_tag=topic_tag,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=FootageItemDTO, status_code=status.HTTP_202_ACCEPTED)
async def upload_library_footage(
    file: Annotated[UploadFile, File(...)],
    metadata: Annotated[str, Form(...)],
    footage_client: Annotated[FootageServiceClient, Depends(get_footage_client)],
) -> FootageItemDTO:
    validated = _parse_footage_payload(metadata)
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
        metadata_json=_payload_json(validated),
    )


@router.post("/search", response_model=None)
async def search_library_footage(
    payload: Annotated[dict[str, Any], Body()],
    footage_client: Annotated[FootageServiceClient, Depends(get_footage_client)],
) -> SearchResult | SceneSearchResult:
    """Manual search: v0.2 ``SearchRequest`` or legacy v0.1 ``SceneSingleSearchRequest``.

    The v0.2 payload is forwarded verbatim to ``footage-service /internal/footage/search``.
    Legacy payloads keep the MVP 1 ``SceneSearchResult`` proxy shape.
    """

    if _is_v2_search_payload(payload):
        try:
            request = SearchRequest.model_validate(payload)
        except ValidationError as exc:
            raise _search_validation_error(exc) from exc
        return await footage_client.search_v2(request, timeout_s=footage_client.proxy_timeout_s)

    try:
        legacy = SceneSingleSearchRequest.model_validate(payload)
    except ValidationError as exc:
        raise _search_validation_error(exc) from exc
    batch_resp = await footage_client.search_batch(
        FootageBatchSearchRequest(
            queries=[
                FootageSearchItem(
                    scene_id="library-search",
                    query=legacy.query,
                    top_k=legacy.top_k,
                )
            ]
        )
    )
    if batch_resp.results:
        return batch_resp.results[0]
    return SceneSearchResult(scene_id="library-search", coverage="missing", candidates=[])


@router.get("/vocabulary", response_model=FootageVocabulary)
async def get_library_vocabulary(
    footage_client: Annotated[FootageServiceClient, Depends(get_footage_client)],
    limit_per_group: Annotated[int, Query(ge=1, le=100)] = 30,
) -> FootageVocabulary:
    return await footage_client.get_vocabulary(
        limit_per_group, timeout_s=footage_client.proxy_timeout_s
    )


@router.post("/feedback")
async def submit_library_feedback(
    feedback: SearchFeedback,
    footage_client: Annotated[FootageServiceClient, Depends(get_footage_client)],
) -> dict[str, Any]:
    body = await footage_client.submit_feedback(feedback)
    return {"ok": True, "id": body.get("id"), "request_id": feedback.request_id}


@router.post("/reindex", response_model=ReindexRunDTO, status_code=status.HTTP_202_ACCEPTED)
async def trigger_library_reindex(
    scope: ReindexScope,
    footage_client: Annotated[FootageServiceClient, Depends(get_footage_client)],
) -> ReindexRunDTO:
    return await footage_client.trigger_reindex(scope)


@router.get("/reindex/{run_id}", response_model=ReindexRunDTO)
async def get_library_reindex_run(
    run_id: str,
    footage_client: Annotated[FootageServiceClient, Depends(get_footage_client)],
) -> ReindexRunDTO:
    return await footage_client.get_reindex_run(run_id)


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


@router.get("/{footage_id}/descriptor", response_model=FootageDescriptorV2)
async def get_library_descriptor(
    footage_id: str,
    footage_client: Annotated[FootageServiceClient, Depends(get_footage_client)],
) -> FootageDescriptorV2:
    return await footage_client.get_descriptor(footage_id)


@router.put("/{footage_id}/descriptor", response_model=FootageItemDTO)
async def put_library_descriptor(
    footage_id: str,
    payload: FootageDescriptorV2 | FootageMetadataV0,
    footage_client: Annotated[FootageServiceClient, Depends(get_footage_client)],
) -> FootageItemDTO:
    return await footage_client.put_descriptor(footage_id, _as_descriptor(payload))


@router.post("/{footage_id}/canonicalize", response_model=CanonicalizeResponse)
async def canonicalize_library_footage(
    footage_id: str,
    req: CanonicalizeRequest,
    footage_client: Annotated[FootageServiceClient, Depends(get_footage_client)],
) -> CanonicalizeResponse:
    return await footage_client.canonicalize(footage_id, req)