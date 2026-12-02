from typing import Annotated

from contracts.api import (
    AgentContextResponse,
    OutlineUpdateRequest,
    ReorderScenesRequest,
    SceneUpsertResponse,
    ScriptValidateRequest,
    ScriptValidationResult,
    ScriptVersionDTO,
)
from contracts.models import SceneItem
from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from core_api.auth import verify_internal_token
from core_api.config import Settings, get_settings
from core_api.db import get_db_session
from core_api.services import scripts as script_service

router = APIRouter(
    prefix="/internal/projects/{project_id}",
    tags=["internal"],
    dependencies=[Depends(verify_internal_token)],
)


@router.get("/agent-context", response_model=AgentContextResponse)
async def get_agent_context(
    project_id: str,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AgentContextResponse:
    return await script_service.get_agent_context(
        session, project_id, recent_limit=settings.recent_messages_limit
    )


@router.get("/script", response_model=ScriptVersionDTO)
async def get_internal_script(
    project_id: str,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ScriptVersionDTO:
    return await script_service.get_current_script(session, project_id)


@router.put("/script/outline", response_model=ScriptVersionDTO)
async def update_script_outline(
    project_id: str,
    req: OutlineUpdateRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ScriptVersionDTO:
    return await script_service.update_outline(session, project_id, req)


@router.put("/script/scenes/{scene_id}", response_model=SceneUpsertResponse)
async def upsert_script_scene(
    project_id: str,
    scene_id: str,
    scene: SceneItem,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> SceneUpsertResponse:
    return await script_service.upsert_scene(session, project_id, scene_id, scene)


@router.delete("/script/scenes/{scene_id}", response_model=ScriptVersionDTO)
async def delete_script_scene(
    project_id: str,
    scene_id: str,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ScriptVersionDTO:
    return await script_service.delete_scene(session, project_id, scene_id)


@router.put("/script/reorder", response_model=ScriptVersionDTO)
async def reorder_script_scenes(
    project_id: str,
    req: ReorderScenesRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ScriptVersionDTO:
    return await script_service.reorder_scenes(session, project_id, req)


@router.post("/script/validate", response_model=ScriptValidationResult)
async def validate_script(
    project_id: str,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    req: Annotated[ScriptValidateRequest | None, Body()] = None,
) -> ScriptValidationResult:
    return await script_service.validate_project_script(session, project_id, req)
