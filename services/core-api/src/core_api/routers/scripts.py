from typing import Annotated

from contracts.api import ProjectDetailDTO, ScriptVersionDTO
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from core_api.auth import get_actor_id
from core_api.clients import FootageServiceClient, get_footage_client
from core_api.db import get_db_session
from core_api.services import scripts as script_service
from core_api.services.scripts import LenientScriptSaveRequest

router = APIRouter(prefix="/api/projects/{project_id}/script", tags=["scripts"])


@router.get("", response_model=ScriptVersionDTO)
async def get_script(
    project_id: str,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ScriptVersionDTO:
    return await script_service.get_current_script(session, project_id)


@router.put("", response_model=ScriptVersionDTO)
async def save_script(
    project_id: str,
    req: LenientScriptSaveRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    actor_id: Annotated[str, Depends(get_actor_id)],
) -> ScriptVersionDTO:
    return await script_service.save_script(session, project_id, req, created_by=actor_id)


@router.post("/approve", response_model=ProjectDetailDTO)
async def approve_script(
    project_id: str,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    footage_client: Annotated[FootageServiceClient, Depends(get_footage_client)],
) -> ProjectDetailDTO:
    return await script_service.approve_script(session, project_id, footage_client)
