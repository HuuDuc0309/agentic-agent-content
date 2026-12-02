from typing import Any

from contracts.api import (
    ProjectCreateRequest,
    ProjectDetailDTO,
    ProjectDTO,
    ScriptVersionDTO,
)
from contracts.enums import ErrorCode, ProjectStatus, ScriptStatus
from contracts.errors import ErrorDetail
from contracts.models import ProjectParams, ScriptDocument, TopicConfig
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core_api.errors import AppError
from core_api.models import ProjectModel, ScriptVersionModel, new_id, utcnow
from core_api.services.topics import get_topic, get_topic_at_version


def to_project_dto(project: ProjectModel) -> ProjectDTO:
    return ProjectDTO(
        id=project.id,
        name=project.name,
        topic_id=project.topic_id,
        topic_version=project.topic_version,
        params=ProjectParams.model_validate(project.params),
        status=ProjectStatus(project.status),
        current_script_version=project.current_script_version,
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


def to_script_version_dto(script_row: ScriptVersionModel) -> ScriptVersionDTO:
    return ScriptVersionDTO(
        id=script_row.id,
        project_id=script_row.project_id,
        version=script_row.version,
        status=ScriptStatus(script_row.status),
        data=ScriptDocument.model_validate(script_row.data),
        created_by=script_row.created_by,
        created_at=script_row.created_at,
    )


def _is_empty_extra_value(val: Any) -> bool:
    if val is None:
        return True
    if isinstance(val, str) and not val.strip():
        return True
    return False


def validate_extra_fields(topic_config: TopicConfig, extra: dict[str, Any]) -> None:
    details: list[ErrorDetail] = []
    for field_def in topic_config.extra_fields:
        val = extra.get(field_def.key)
        field_path = f"params.extra.{field_def.key}"

        if field_def.required and _is_empty_extra_value(val):
            details.append(
                ErrorDetail(
                    field=field_path,
                    reason="REQUIRED_EXTRA_FIELD",
                    extra={"label": field_def.label},
                )
            )
            continue

        if _is_empty_extra_value(val):
            continue

        if field_def.type == "number":
            if isinstance(val, bool):
                details.append(
                    ErrorDetail(field=field_path, reason="INVALID_NUMBER_EXTRA_FIELD")
                )
            elif isinstance(val, (int, float)):
                pass
            elif isinstance(val, str):
                try:
                    float(val)
                except ValueError:
                    details.append(
                        ErrorDetail(field=field_path, reason="INVALID_NUMBER_EXTRA_FIELD")
                    )
            else:
                details.append(
                    ErrorDetail(field=field_path, reason="INVALID_NUMBER_EXTRA_FIELD")
                )
        elif field_def.type == "select" and field_def.options:
            if str(val) not in field_def.options:
                details.append(
                    ErrorDetail(
                        field=field_path,
                        reason="INVALID_SELECT_OPTION",
                        extra={"allowed_options": field_def.options},
                    )
                )

    if details:
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message="Project params.extra failed topic extra_fields validation.",
            details=details,
        )


async def list_projects(session: AsyncSession) -> list[ProjectDTO]:
    stmt = select(ProjectModel).order_by(ProjectModel.created_at.desc(), ProjectModel.id.desc())
    rows = (await session.execute(stmt)).scalars().all()
    return [to_project_dto(p) for p in rows]


async def get_project_model(session: AsyncSession, project_id: str) -> ProjectModel:
    project = await session.get(ProjectModel, project_id)
    if project is None:
        raise AppError(
            code=ErrorCode.NOT_FOUND,
            status_code=404,
            message=f"Project '{project_id}' not found.",
        )
    return project


async def create_project(
    session: AsyncSession, req: ProjectCreateRequest
) -> ProjectDetailDTO:
    topic_dto = await get_topic(session, req.topic_id)
    if not topic_dto.is_active:
        raise AppError(
            code=ErrorCode.CONFLICT_STATE_TRANSITION,
            status_code=409,
            message=f"Topic '{req.topic_id}' is inactive and cannot be used for new projects.",
        )

    validate_extra_fields(topic_dto.config, req.params.extra)

    now = utcnow()
    project = ProjectModel(
        id=new_id("prj"),
        name=req.name,
        topic_id=topic_dto.id,
        topic_version=topic_dto.current_version,
        params=req.params.model_dump(mode="json"),
        status=ProjectStatus.SCRIPTING.value,
        current_script_version=1,
        created_at=now,
        updated_at=now,
    )
    initial_script = ScriptVersionModel(
        id=new_id("sv"),
        project_id=project.id,
        version=1,
        status=ScriptStatus.DRAFT.value,
        data=ScriptDocument().model_dump(mode="json"),
        created_by="system",
        created_at=now,
    )
    session.add(project)
    session.add(initial_script)
    await session.commit()
    await session.refresh(project)
    await session.refresh(initial_script)

    return ProjectDetailDTO(
        project=to_project_dto(project),
        topic=topic_dto,
        script=to_script_version_dto(initial_script),
    )


async def get_current_script_model(
    session: AsyncSession, project: ProjectModel
) -> ScriptVersionModel:
    stmt = select(ScriptVersionModel).where(
        ScriptVersionModel.project_id == project.id,
        ScriptVersionModel.version == project.current_script_version,
    )
    script_row = (await session.execute(stmt)).scalar_one_or_none()
    if script_row is None:
        raise AppError(
            code=ErrorCode.NOT_FOUND,
            status_code=404,
            message=(
                f"Script version {project.current_script_version} "
                f"for project '{project.id}' not found."
            ),
        )
    return script_row


async def get_project_detail(
    session: AsyncSession, project_id: str
) -> ProjectDetailDTO:
    project = await get_project_model(session, project_id)
    topic_dto = await get_topic_at_version(session, project.topic_id, project.topic_version)
    script_row = await get_current_script_model(session, project)
    return ProjectDetailDTO(
        project=to_project_dto(project),
        topic=topic_dto,
        script=to_script_version_dto(script_row),
    )
