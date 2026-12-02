from typing import Annotated

from contracts.api import (
    AiGenMockRequest,
    FootageBatchSearchOptions,
    FootageBatchSearchResponse,
    ManifestDTO,
    SceneFootageDTO,
    SceneSearchResult,
    SceneSelectionRequest,
    SceneSingleSearchRequest,
)
from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from core_api.clients import FootageServiceClient, get_footage_client
from core_api.config import Settings, get_settings
from core_api.db import get_db_session
from core_api.services import footage as footage_service

router = APIRouter(prefix="/api/projects/{project_id}", tags=["verify-manifest"])


@router.get("/footage", response_model=list[SceneFootageDTO])
async def list_project_footage(
    project_id: str,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[SceneFootageDTO]:
    return await footage_service.list_project_footage(session, project_id)


@router.post("/footage/search-batch", response_model=FootageBatchSearchResponse)
async def search_batch_footage(
    project_id: str,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    footage_client: Annotated[FootageServiceClient, Depends(get_footage_client)],
    options: Annotated[FootageBatchSearchOptions | None, Body()] = None,
) -> FootageBatchSearchResponse:
    return await footage_service.search_batch_footage(
        session, project_id, options, footage_client
    )


@router.post("/scenes/{scene_id}/search", response_model=SceneSearchResult)
async def search_single_scene(
    project_id: str,
    scene_id: str,
    req: SceneSingleSearchRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    footage_client: Annotated[FootageServiceClient, Depends(get_footage_client)],
) -> SceneSearchResult:
    return await footage_service.search_single_scene_footage(
        session, project_id, scene_id, req, footage_client
    )


@router.put("/scenes/{scene_id}/selection", response_model=SceneFootageDTO)
async def select_scene_footage(
    project_id: str,
    scene_id: str,
    req: SceneSelectionRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    footage_client: Annotated[FootageServiceClient, Depends(get_footage_client)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> SceneFootageDTO:
    return await footage_service.select_scene_footage(
        session, project_id, scene_id, req, footage_client, settings
    )


@router.post("/scenes/{scene_id}/ai-gen-mock", response_model=SceneFootageDTO)
async def ai_gen_mock_scene(
    project_id: str,
    scene_id: str,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    req: Annotated[AiGenMockRequest | None, Body()] = None,
) -> SceneFootageDTO:
    return await footage_service.mock_ai_gen_scene(
        session, project_id, scene_id, req, settings
    )


@router.post("/footage/approve", response_model=ManifestDTO)
async def approve_footage(
    project_id: str,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    footage_client: Annotated[FootageServiceClient, Depends(get_footage_client)],
) -> ManifestDTO:
    return await footage_service.approve_footage(session, project_id, footage_client)


@router.get("/manifest", response_model=ManifestDTO)
async def get_manifest(
    project_id: str,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    footage_client: Annotated[FootageServiceClient, Depends(get_footage_client)],
) -> ManifestDTO:
    return await footage_service.get_project_manifest(session, project_id, footage_client)
