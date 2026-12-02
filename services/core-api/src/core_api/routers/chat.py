from typing import Annotated

from contracts.api import ChatRequest, MessageDTO
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core_api.clients import AgentServiceClient, get_agent_client
from core_api.config import Settings, get_settings
from core_api.db import get_db_session, get_session_factory
from core_api.errors import get_request_id
from core_api.services import chat as chat_service

router = APIRouter(prefix="/api/projects/{project_id}", tags=["chat"])


@router.get("/messages", response_model=list[MessageDTO])
async def list_messages(
    project_id: str,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[MessageDTO]:
    return await chat_service.list_messages(session, project_id)


@router.post("/chat")
async def chat_stream(
    project_id: str,
    req: ChatRequest,
    request: Request,
    session_factory: Annotated[
        async_sessionmaker[AsyncSession], Depends(get_session_factory)
    ],
    agent_client: Annotated[AgentServiceClient, Depends(get_agent_client)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> StreamingResponse:
    async with session_factory() as session:
        agent_request = await chat_service.prepare_chat_turn(
            session=session,
            project_id=project_id,
            user_message=req.message,
            settings=settings,
        )
    request_id = get_request_id(request)
    stream = chat_service.stream_chat_and_persist(
        project_id=project_id,
        agent_request=agent_request,
        agent_client=agent_client,
        session_factory=session_factory,
        request_id=request_id,
    )
    return StreamingResponse(
        stream,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "X-Request-Id": request_id,
        },
    )
