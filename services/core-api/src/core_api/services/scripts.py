from contracts.api import (
    AgentContextResponse,
    MessageDTO,
    OutlineUpdateRequest,
    ProjectDetailDTO,
    ReorderScenesRequest,
    SceneUpsertResponse,
    ScriptSaveRequest,
    ScriptValidateRequest,
    ScriptValidationResult,
    ScriptVersionDTO,
    ToolCallRecord,
    ValidationIssue,
)
from contracts.enums import (
    ErrorCode,
    MessageRole,
    ProjectStatus,
    ScriptStatus,
    can_transition_project,
)
from contracts.errors import ErrorDetail
from contracts.models import (
    FootageQueryV0,
    ProjectParams,
    SceneItem,
    ScriptDocument,
    TopicConfig,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core_api.errors import AppError
from core_api.models import (
    MessageModel,
    ProjectModel,
    ScriptVersionModel,
    new_id,
    utcnow,
)
from core_api.services.projects import (
    get_current_script_model,
    get_project_model,
    to_project_dto,
    to_script_version_dto,
)
from core_api.services.topics import get_topic_at_version


def _ensure_script_mutable(project: ProjectModel) -> None:
    current_status = ProjectStatus(project.status)
    if current_status in (
        ProjectStatus.DRAFT,
        ProjectStatus.FOOTAGE_APPROVED,
        ProjectStatus.DONE,
    ):
        raise AppError(
            code=ErrorCode.CONFLICT_STATE_TRANSITION,
            status_code=409,
            message=f"Script cannot be edited while project status is '{project.status}'.",
        )
    if current_status in (ProjectStatus.SCRIPT_APPROVED, ProjectStatus.FOOTAGE_REVIEW):
        if not can_transition_project(current_status, ProjectStatus.SCRIPTING):
            raise AppError(
                code=ErrorCode.CONFLICT_STATE_TRANSITION,
                status_code=409,
                message=f"Cannot transition project from '{project.status}' to 'scripting'.",
            )
        project.status = ProjectStatus.SCRIPTING.value


async def _create_next_script_version(
    session: AsyncSession,
    project: ProjectModel,
    script_doc: ScriptDocument,
    created_by: str,
) -> ScriptVersionModel:
    next_version = project.current_script_version + 1
    now = utcnow()
    new_row = ScriptVersionModel(
        id=new_id("sv"),
        project_id=project.id,
        version=next_version,
        status=ScriptStatus.DRAFT.value,
        data=script_doc.model_dump(mode="json"),
        created_by=created_by,
        created_at=now,
    )
    project.current_script_version = next_version
    project.updated_at = now
    session.add(new_row)
    await session.commit()
    await session.refresh(new_row)
    await session.refresh(project)
    return new_row


def validate_script_document(
    script: ScriptDocument,
    topic_config: TopicConfig,
    params: ProjectParams,
) -> ScriptValidationResult:
    rules = topic_config.scene_rules
    scene_count = len(script.scenes)
    total_est_duration_s = round(sum(s.est_duration_s for s in script.scenes), 2)
    issues: list[ValidationIssue] = []
    has_hard_error = False

    if not script.hook.strip():
        has_hard_error = True
        issues.append(
            ValidationIssue(
                path="hook",
                code="EMPTY_HOOK",
                message="Script hook must not be empty.",
            )
        )

    if not script.cta.strip():
        issues.append(
            ValidationIssue(
                path="cta",
                code="EMPTY_CTA",
                message="Script CTA is empty (recommended to fill before publishing).",
            )
        )

    if scene_count < rules.min_scenes:
        has_hard_error = True
        issues.append(
            ValidationIssue(
                path="scenes",
                code="MIN_SCENES_NOT_MET",
                message=(
                    f"Script has {scene_count} scenes, "
                    f"but topic requires at least {rules.min_scenes}."
                ),
            )
        )

    if scene_count > rules.max_scenes:
        has_hard_error = True
        issues.append(
            ValidationIssue(
                path="scenes",
                code="MAX_SCENES_EXCEEDED",
                message=(
                    f"Script has {scene_count} scenes, "
                    f"exceeding topic maximum of {rules.max_scenes}."
                ),
            )
        )

    lo, hi = rules.scene_duration_range_s
    seen_ids: set[str] = set()
    for idx, scene in enumerate(script.scenes):
        if scene.scene_id in seen_ids:
            has_hard_error = True
            issues.append(
                ValidationIssue(
                    path=f"scenes[{idx}].scene_id",
                    code="DUPLICATE_SCENE_ID",
                    message=f"Duplicate scene_id '{scene.scene_id}'.",
                )
            )
        seen_ids.add(scene.scene_id)

        if scene.est_duration_s < lo or scene.est_duration_s > hi:
            has_hard_error = True
            issues.append(
                ValidationIssue(
                    path=f"scenes[{idx}].est_duration_s",
                    code="SCENE_DURATION_OUT_OF_RANGE",
                    message=(
                        f"Scene '{scene.scene_id}' duration {scene.est_duration_s}s "
                        f"is outside topic range [{lo}s, {hi}s]."
                    ),
                )
            )

        if not scene.narration.strip():
            has_hard_error = True
            issues.append(
                ValidationIssue(
                    path=f"scenes[{idx}].narration",
                    code="EMPTY_NARRATION",
                    message=f"Scene '{scene.scene_id}' narration must not be empty.",
                )
            )

        if not scene.footage_query.visual.strip():
            has_hard_error = True
            issues.append(
                ValidationIssue(
                    path=f"scenes[{idx}].footage_query.visual",
                    code="EMPTY_VISUAL_QUERY",
                    message=f"Scene '{scene.scene_id}' visual query must not be empty.",
                )
            )

    if scene_count > 0 and params.target_duration_s > 0:
        diff = abs(total_est_duration_s - params.target_duration_s)
        if diff > params.target_duration_s * 0.25:
            issues.append(
                ValidationIssue(
                    path="scenes",
                    code="TARGET_DURATION_DEVIATION",
                    message=(
                        f"Total estimated duration ({total_est_duration_s}s) differs by "
                        f"more than 25% from target_duration_s ({params.target_duration_s}s)."
                    ),
                )
            )

    return ScriptValidationResult(
        valid=not has_hard_error,
        total_est_duration_s=total_est_duration_s,
        scene_count=scene_count,
        issues=issues,
    )


async def get_current_script(
    session: AsyncSession, project_id: str
) -> ScriptVersionDTO:
    project = await get_project_model(session, project_id)
    script_row = await get_current_script_model(session, project)
    return to_script_version_dto(script_row)


async def save_script(
    session: AsyncSession,
    project_id: str,
    req: ScriptSaveRequest,
    created_by: str,
) -> ScriptVersionDTO:
    project = await get_project_model(session, project_id)
    _ensure_script_mutable(project)
    new_row = await _create_next_script_version(session, project, req.data, created_by)
    return to_script_version_dto(new_row)


async def approve_script(
    session: AsyncSession, project_id: str
) -> ProjectDetailDTO:
    project = await get_project_model(session, project_id)
    current_status = ProjectStatus(project.status)
    if not can_transition_project(current_status, ProjectStatus.SCRIPT_APPROVED):
        raise AppError(
            code=ErrorCode.CONFLICT_STATE_TRANSITION,
            status_code=409,
            message=f"Cannot approve script when project status is '{project.status}'.",
        )

    topic_dto = await get_topic_at_version(session, project.topic_id, project.topic_version)
    script_row = await get_current_script_model(session, project)
    script_doc = ScriptDocument.model_validate(script_row.data)
    params = ProjectParams.model_validate(project.params)

    validation = validate_script_document(script_doc, topic_dto.config, params)
    if not validation.valid:
        details = [
            ErrorDetail(
                field=issue.path,
                reason=issue.code,
                extra={"message": issue.message},
            )
            for issue in validation.issues
        ]
        raise AppError(
            code=ErrorCode.CONFLICT_STATE_TRANSITION,
            status_code=409,
            message="Script failed validation rules and cannot be approved.",
            details=details,
        )

    script_row.status = ScriptStatus.APPROVED.value
    project.status = ProjectStatus.SCRIPT_APPROVED.value
    project.updated_at = utcnow()
    await session.commit()
    await session.refresh(project)
    await session.refresh(script_row)

    return ProjectDetailDTO(
        project=to_project_dto(project),
        topic=topic_dto,
        script=to_script_version_dto(script_row),
    )


async def get_agent_context(
    session: AsyncSession, project_id: str, recent_limit: int = 20
) -> AgentContextResponse:
    project = await get_project_model(session, project_id)
    topic_dto = await get_topic_at_version(session, project.topic_id, project.topic_version)
    script_row = await get_current_script_model(session, project)

    msg_stmt = (
        select(MessageModel)
        .where(MessageModel.project_id == project.id)
        .order_by(MessageModel.created_at.desc(), MessageModel.id.desc())
        .limit(recent_limit)
    )
    recent_rows = list(reversed((await session.execute(msg_stmt)).scalars().all()))
    recent_messages = [
        MessageDTO(
            id=m.id,
            project_id=m.project_id,
            role=MessageRole(m.role),
            content=m.content,
            tool_calls=[ToolCallRecord.model_validate(tc) for tc in (m.tool_calls or [])],
            script_version_after=m.script_version_after,
            created_at=m.created_at,
        )
        for m in recent_rows
    ]

    return AgentContextResponse(
        project=to_project_dto(project),
        topic_config=topic_dto.config,
        current_script_version=script_row.version,
        current_script=ScriptDocument.model_validate(script_row.data),
        recent_messages=recent_messages,
    )


async def update_outline(
    session: AsyncSession, project_id: str, req: OutlineUpdateRequest
) -> ScriptVersionDTO:
    project = await get_project_model(session, project_id)
    _ensure_script_mutable(project)
    script_row = await get_current_script_model(session, project)
    current_doc = ScriptDocument.model_validate(script_row.data)

    existing_by_id = {scene.scene_id: scene for scene in current_doc.scenes}
    seen_ids: set[str] = set()
    new_scenes: list[SceneItem] = []

    for item in sorted(req.outline_items, key=lambda x: x.order):
        if item.scene_id in seen_ids:
            raise AppError(
                code=ErrorCode.VALIDATION_ERROR,
                status_code=422,
                message=f"Duplicate scene_id '{item.scene_id}' in outline_items.",
                details=[ErrorDetail(field="outline_items", reason="DUPLICATE_SCENE_ID")],
            )
        seen_ids.add(item.scene_id)
        existing = existing_by_id.get(item.scene_id)
        if existing is not None:
            new_scenes.append(
                SceneItem(
                    scene_id=item.scene_id,
                    order=item.order,
                    role=item.role,
                    narration=existing.narration or item.key_point,
                    on_screen_text=existing.on_screen_text,
                    est_duration_s=item.est_duration_s,
                    footage_query=existing.footage_query,
                    notes=item.key_point,
                )
            )
        else:
            new_scenes.append(
                SceneItem(
                    scene_id=item.scene_id,
                    order=item.order,
                    role=item.role,
                    narration=item.key_point,
                    on_screen_text="",
                    est_duration_s=item.est_duration_s,
                    footage_query=FootageQueryV0(visual=item.visual_hint),
                    notes=item.key_point,
                )
            )

    new_doc = ScriptDocument(
        hook=req.hook,
        caption=req.caption,
        cta=req.cta,
        scenes=new_scenes,
    )
    new_row = await _create_next_script_version(session, project, new_doc, created_by="agent")
    return to_script_version_dto(new_row)


async def upsert_scene(
    session: AsyncSession,
    project_id: str,
    scene_id: str,
    scene: SceneItem,
) -> SceneUpsertResponse:
    if scene_id != scene.scene_id:
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message=f"Path scene_id '{scene_id}' does not match body scene_id '{scene.scene_id}'.",
            details=[ErrorDetail(field="scene_id", reason="PATH_BODY_MISMATCH")],
        )

    project = await get_project_model(session, project_id)
    _ensure_script_mutable(project)
    script_row = await get_current_script_model(session, project)
    current_doc = ScriptDocument.model_validate(script_row.data)

    scenes = list(current_doc.scenes)
    replaced = False
    for idx, existing in enumerate(scenes):
        if existing.scene_id == scene_id:
            scenes[idx] = scene
            replaced = True
            break
    if not replaced:
        scenes.append(scene)

    scenes.sort(key=lambda s: s.order)
    new_doc = current_doc.model_copy(update={"scenes": scenes})
    new_row = await _create_next_script_version(session, project, new_doc, created_by="agent")
    return SceneUpsertResponse(
        script_version=new_row.version,
        script=new_doc,
        scene=scene,
    )


async def delete_scene(
    session: AsyncSession, project_id: str, scene_id: str
) -> ScriptVersionDTO:
    project = await get_project_model(session, project_id)
    _ensure_script_mutable(project)
    script_row = await get_current_script_model(session, project)
    current_doc = ScriptDocument.model_validate(script_row.data)

    remaining = [s for s in current_doc.scenes if s.scene_id != scene_id]
    if len(remaining) == len(current_doc.scenes):
        raise AppError(
            code=ErrorCode.NOT_FOUND,
            status_code=404,
            message=f"Scene '{scene_id}' not found in current script.",
        )

    renumbered = [
        s.model_copy(update={"order": idx + 1}) for idx, s in enumerate(remaining)
    ]
    new_doc = current_doc.model_copy(update={"scenes": renumbered})
    new_row = await _create_next_script_version(session, project, new_doc, created_by="agent")
    return to_script_version_dto(new_row)


async def reorder_scenes(
    session: AsyncSession, project_id: str, req: ReorderScenesRequest
) -> ScriptVersionDTO:
    project = await get_project_model(session, project_id)
    _ensure_script_mutable(project)
    script_row = await get_current_script_model(session, project)
    current_doc = ScriptDocument.model_validate(script_row.data)

    by_id = {s.scene_id: s for s in current_doc.scenes}
    if len(set(req.scene_ids)) != len(req.scene_ids):
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message="scene_ids contains duplicate entries.",
            details=[ErrorDetail(field="scene_ids", reason="DUPLICATE_SCENE_IDS")],
        )
    if set(req.scene_ids) != set(by_id.keys()):
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message="scene_ids must match the exact set of scenes in the current script.",
            details=[ErrorDetail(field="scene_ids", reason="SCENE_SET_MISMATCH")],
        )

    reordered = [
        by_id[sid].model_copy(update={"order": idx + 1})
        for idx, sid in enumerate(req.scene_ids)
    ]
    new_doc = current_doc.model_copy(update={"scenes": reordered})
    new_row = await _create_next_script_version(session, project, new_doc, created_by="agent")
    return to_script_version_dto(new_row)


async def validate_project_script(
    session: AsyncSession,
    project_id: str,
    req: ScriptValidateRequest | None = None,
) -> ScriptValidationResult:
    project = await get_project_model(session, project_id)
    topic_dto = await get_topic_at_version(session, project.topic_id, project.topic_version)
    params = ProjectParams.model_validate(project.params)

    if req is not None and req.script is not None:
        script_doc = req.script
    else:
        script_row = await get_current_script_model(session, project)
        script_doc = ScriptDocument.model_validate(script_row.data)

    return validate_script_document(script_doc, topic_dto.config, params)
