from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated

from contracts.api import (
    AgentChatRequest,
    WorkspaceSyncRequest,
    WorkspaceSyncResponse,
)
from contracts.enums import ErrorCode
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from agent_service.agent_runner import AgentRunner
from agent_service.auth import verify_internal_token
from agent_service.config import Settings, get_settings
from agent_service.db import get_db
from agent_service.errors import AppError, get_request_id
from agent_service.models import AgentSession
from agent_service.workspace import sync_workspace, validate_project_id

router = APIRouter(
    prefix="/internal/agent/projects",
    tags=["agent-internal"],
    dependencies=[Depends(verify_internal_token)],
)


def get_agent_runner(settings: Annotated[Settings, Depends(get_settings)]) -> AgentRunner:
    return AgentRunner(settings=settings)


@router.post("/{project_id}/workspace/sync", response_model=WorkspaceSyncResponse)
async def sync_project_workspace(
    project_id: str,
    body: WorkspaceSyncRequest,
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> WorkspaceSyncResponse:
    validate_project_id(project_id)
    workspace_dir = sync_workspace(
        workspaces_root=settings.agent_workspaces_root,
        project_id=project_id,
        topic_id=body.topic_id,
        topic_version=body.topic_version,
        topic_config=body.topic_config,
        params=body.params,
        current_script_version=body.current_script_version,
        current_script=body.current_script,
    )

    session_row = await db.get(AgentSession, project_id)
    if session_row is None:
        session_row = AgentSession(
            project_id=project_id,
            sdk_session_id=None,
            workspace_path=str(workspace_dir),
            topic_id=body.topic_id,
            topic_version=body.topic_version,
            last_seen_script_version=0,
            last_seen_snapshot=None,
        )
        db.add(session_row)
    else:
        session_row.workspace_path = str(workspace_dir)
        session_row.topic_id = body.topic_id
        session_row.topic_version = body.topic_version

    await db.commit()

    return WorkspaceSyncResponse(
        project_id=project_id,
        workspace_path=str(workspace_dir),
        synced_at=datetime.now(UTC),
    )


@router.post("/{project_id}/chat")
async def chat_with_agent(
    project_id: str,
    body: AgentChatRequest,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    runner: Annotated[AgentRunner, Depends(get_agent_runner)],
) -> StreamingResponse:
    validate_project_id(project_id)
    if body.project_id != project_id:
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message="Path project_id does not match request body project_id.",
        )

    request_id = get_request_id(request)

    async def event_stream() -> AsyncIterator[str]:
        async for sse_event in runner.stream_chat(
            request=body,
            request_id=request_id,
            db_session=db,
        ):
            yield sse_event.format_sse()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
