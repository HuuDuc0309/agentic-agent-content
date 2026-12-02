from typing import Annotated

from contracts.api import ProjectCreateRequest, ProjectDetailDTO, ProjectDTO
from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from core_api.db import get_db_session
from core_api.services import projects as project_service

router = APIRouter(prefix="/api/projects", tags=["projects"])


@router.get("", response_model=list[ProjectDTO])
async def list_projects(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[ProjectDTO]:
    return await project_service.list_projects(session)


@router.post("", response_model=ProjectDetailDTO, status_code=status.HTTP_201_CREATED)
async def create_project(
    req: ProjectCreateRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ProjectDetailDTO:
    return await project_service.create_project(session, req)


@router.get("/{project_id}", response_model=ProjectDetailDTO)
async def get_project(
    project_id: str,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ProjectDetailDTO:
    return await project_service.get_project_detail(session, project_id)
