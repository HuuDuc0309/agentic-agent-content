import json
from collections.abc import AsyncIterator

from contracts.api import AgentChatRequest, MessageDTO, ToolCallRecord
from contracts.enums import ErrorCode, MessageRole, ProjectStatus, SSEEventType
from contracts.events import SSEEvent
from contracts.models import ProjectParams, ScriptDocument
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core_api.clients import AgentServiceClient
from core_api.config import Settings
from core_api.errors import AppError
from core_api.models import MessageModel, new_id, utcnow
from core_api.services.projects import get_current_script_model, get_project_model
from core_api.services.topics import get_topic_at_version


def _to_message_dto(msg: MessageModel) -> MessageDTO:
    return MessageDTO(
        id=msg.id,
        project_id=msg.project_id,
        role=MessageRole(msg.role),
        content=msg.content,
        tool_calls=[ToolCallRecord.model_validate(tc) for tc in (msg.tool_calls or [])],
        script_version_after=msg.script_version_after,
        created_at=msg.created_at,
    )


async def list_messages(session: AsyncSession, project_id: str) -> list[MessageDTO]:
    await get_project_model(session, project_id)
    stmt = (
        select(MessageModel)
        .where(MessageModel.project_id == project_id)
        .order_by(MessageModel.created_at.asc(), MessageModel.id.asc())
    )
    rows = (await session.execute(stmt)).scalars().all()
    return [_to_message_dto(row) for row in rows]


async def prepare_chat_turn(
    session: AsyncSession,
    project_id: str,
    user_message: str,
    settings: Settings,
) -> AgentChatRequest:
    project = await get_project_model(session, project_id)
    if ProjectStatus(project.status) in (
        ProjectStatus.FOOTAGE_APPROVED,
        ProjectStatus.DONE,
    ):
        raise AppError(
            code=ErrorCode.CONFLICT_STATE_TRANSITION,
            status_code=409,
            message=f"Cannot chat while project status is '{project.status}'.",
        )

    topic_dto = await get_topic_at_version(session, project.topic_id, project.topic_version)
    script_row = await get_current_script_model(session, project)

    history_stmt = (
        select(MessageModel)
        .where(MessageModel.project_id == project_id)
        .order_by(MessageModel.created_at.desc(), MessageModel.id.desc())
        .limit(settings.recent_messages_limit)
    )
    recent_rows = list(reversed((await session.execute(history_stmt)).scalars().all()))
    recent_messages = [_to_message_dto(row) for row in recent_rows]

    user_msg = MessageModel(
        id=new_id("msg"),
        project_id=project.id,
        role=MessageRole.USER.value,
        content=user_message,
        tool_calls=[],
        script_version_after=project.current_script_version,
        created_at=utcnow(),
    )
    session.add(user_msg)
    await session.commit()

    return AgentChatRequest(
        project_id=project.id,
        user_message=user_message,
        topic_id=project.topic_id,
        topic_version=project.topic_version,
        topic_config=topic_dto.config,
        params=ProjectParams.model_validate(project.params),
        current_script_version=script_row.version,
        current_script=ScriptDocument.model_validate(script_row.data),
        recent_messages=recent_messages,
    )


async def stream_chat_and_persist(
    *,
    project_id: str,
    agent_request: AgentChatRequest,
    agent_client: AgentServiceClient,
    session_factory: async_sessionmaker[AsyncSession],
    request_id: str,
) -> AsyncIterator[str]:
    text_parts: list[str] = []
    tool_calls_by_id: dict[str, ToolCallRecord] = {}
    tool_call_order: list[str] = []
    latest_script_version = agent_request.current_script_version

    try:
        async for event_name, payload in agent_client.stream_chat(
            project_id, agent_request, request_id
        ):
            if event_name == SSEEventType.TEXT_DELTA.value:
                delta = str(payload.get("delta", ""))
                if delta:
                    text_parts.append(delta)
            elif event_name == SSEEventType.TOOL_START.value:
                tool_use_id = str(payload.get("tool_use_id", ""))
                tool_name = str(payload.get("tool_name", ""))
                if tool_use_id and tool_use_id not in tool_calls_by_id:
                    tool_calls_by_id[tool_use_id] = ToolCallRecord(
                        tool_use_id=tool_use_id,
                        tool_name=tool_name,
                        ok=True,
                        summary="",
                    )
                    tool_call_order.append(tool_use_id)
            elif event_name == SSEEventType.TOOL_RESULT.value:
                tool_use_id = str(payload.get("tool_use_id", ""))
                tool_name = str(payload.get("tool_name", ""))
                ok = bool(payload.get("ok", True))
                summary = str(payload.get("summary", ""))
                if tool_use_id:
                    if tool_use_id not in tool_calls_by_id:
                        tool_calls_by_id[tool_use_id] = ToolCallRecord(
                            tool_use_id=tool_use_id,
                            tool_name=tool_name,
                            ok=ok,
                            summary=summary,
                        )
                        tool_call_order.append(tool_use_id)
                    else:
                        existing = tool_calls_by_id[tool_use_id]
                        tool_calls_by_id[tool_use_id] = ToolCallRecord(
                            tool_use_id=tool_use_id,
                            tool_name=tool_name or existing.tool_name,
                            ok=ok,
                            summary=summary,
                        )
            elif event_name == SSEEventType.SCRIPT_UPDATED.value:
                sv = payload.get("script_version")
                if isinstance(sv, int):
                    latest_script_version = sv
            elif event_name == SSEEventType.DONE.value:
                sv = payload.get("script_version")
                final_script_version = sv if isinstance(sv, int) else latest_script_version
                tool_records = [
                    tool_calls_by_id[tid].model_dump(mode="json") for tid in tool_call_order
                ]
                async with session_factory() as db_session:
                    assistant_msg = MessageModel(
                        id=new_id("msg"),
                        project_id=project_id,
                        role=MessageRole.ASSISTANT.value,
                        content="".join(text_parts),
                        tool_calls=tool_records,
                        script_version_after=final_script_version,
                        created_at=utcnow(),
                    )
                    db_session.add(assistant_msg)
                    await db_session.commit()
                    await db_session.refresh(assistant_msg)

                payload = dict(payload)
                payload["message_id"] = assistant_msg.id
                payload.setdefault("script_version", final_script_version)
                yield f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                continue

            yield f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
    except AppError as exc:
        yield SSEEvent.error(exc.code, exc.message).format_sse()
    except Exception as exc:
        yield SSEEvent.error(ErrorCode.INTERNAL_ERROR, str(exc)).format_sse()
