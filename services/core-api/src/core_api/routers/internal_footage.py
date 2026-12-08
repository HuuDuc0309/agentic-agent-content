from typing import Annotated

from contracts.api import FootageVocabulary, SearchBatchV2Request, SearchBatchV2Response
from fastapi import APIRouter, Depends, Query, Response, status

from core_api.auth import verify_internal_token
from core_api.clients import FootageServiceClient, get_footage_client

router = APIRouter(
    prefix="/internal/footage",
    tags=["internal-footage"],
    dependencies=[Depends(verify_internal_token)],
)


@router.get("/vocabulary", response_model=FootageVocabulary)
async def get_vocabulary(
    client: Annotated[FootageServiceClient, Depends(get_footage_client)],
    limit_per_group: Annotated[int, Query(ge=1, le=100)] = 30,
) -> FootageVocabulary:
    """Proxy corpus vocabulary to the Content Agent (MVP-2-CONTRACT §2.2)."""

    return await client.get_vocabulary(
        limit_per_group, timeout_s=client.proxy_timeout_s
    )


@router.post("/search_batch", response_model=SearchBatchV2Response)
async def search_batch(
    req: SearchBatchV2Request,
    client: Annotated[FootageServiceClient, Depends(get_footage_client)],
    response: Response,
) -> SearchBatchV2Response:
    """Proxy ``search_batch`` (probe sync ``200`` / prefetch async ``202``)."""

    result = await client.search_batch_v2(req, timeout_s=client.proxy_timeout_s)
    if result.accepted:
        response.status_code = status.HTTP_202_ACCEPTED
    return result