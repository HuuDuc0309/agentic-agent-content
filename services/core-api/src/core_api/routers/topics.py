from typing import Annotated

from contracts.api import TopicCreateRequest, TopicDTO, TopicUpdateRequest
from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from core_api.db import get_db_session
from core_api.services import topics as topic_service

router = APIRouter(prefix="/api/topics", tags=["topics"])


@router.get("", response_model=list[TopicDTO])
async def list_topics(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[TopicDTO]:
    return await topic_service.list_topics(session)


@router.post("", response_model=TopicDTO, status_code=status.HTTP_201_CREATED)
async def create_topic(
    req: TopicCreateRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TopicDTO:
    return await topic_service.create_topic(session, req)


@router.get("/{topic_id}", response_model=TopicDTO)
async def get_topic(
    topic_id: str,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TopicDTO:
    return await topic_service.get_topic(session, topic_id)


@router.put("/{topic_id}", response_model=TopicDTO)
async def update_topic(
    topic_id: str,
    req: TopicUpdateRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TopicDTO:
    return await topic_service.update_topic(session, topic_id, req)
