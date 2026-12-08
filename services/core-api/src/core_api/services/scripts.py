import logging
from typing import Any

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
    SearchBatchV2Request,
    SearchContext,
    SearchRequest,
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
from contracts.footage_utils import (
    parse_search_profile,
    upgrade_query_v0_to_v2,
    validate_footage_query,
)
from contracts.models import (
    FootageQueryV0,
    ProjectParams,
    SceneItem,
    SceneVisualQueryV2,
    ScriptDocument,
    TopicConfig,
)
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core_api.errors import AppError, validation_error_details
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

logger = logging.getLogger(__name__)


def _is_v2_query(scene: SceneItem) -> bool:
    query = scene.footage_query
    return isinstance(query, SceneVisualQueryV2) or getattr(
        query, "schema_version", None
    ) == "0.2"


def _validation_issue_to_detail(issue: dict[str, Any], path_prefix: str) -> ErrorDetail:
    """Map a `validate_footage_query` issue to the MVP-2-CONTRACT §4 error shape."""
    raw_path = str(issue.get("path", ""))
    extra: dict[str, Any] = {"message": issue.get("message", "")}
    if issue.get("allowed") is not None:
        extra["allowed"] = issue["allowed"]
    return ErrorDetail(
        field=f"{path_prefix}.{raw_path}" if raw_path else path_prefix,
        reason=str(issue.get("code", "VALIDATION_ERROR")),
        extra=extra,
    )


def _validate_scene_query(scene: SceneItem) -> dict[str, Any]:
    """Run the shared v0.2 validator on a scene's footage query."""
    return validate_footage_query(scene.footage_query)


def _ensure_scene_query_valid(scene: SceneItem, *, path_prefix: str) -> None:
    if not _is_v2_query(scene):
        return
    report = _validate_scene_query(scene)
    if report["valid"]:
        return
    details = [_validation_issue_to_detail(e, path_prefix) for e in report["errors"]]
    raise AppError(
        code=ErrorCode.VALIDATION_ERROR,
        status_code=422,
        message="SceneVisualQueryV2 validation failed",
        details=details,
    )


class LenientSceneItem(BaseModel):
    """Scene body that keeps a malformed v0.2 query for service-side reporting."""

    model_config = {"extra": "allow"}

    scene_id: str
    order: int
    role: str = ""
    narration: str
    on_screen_text: str = ""
    est_duration_s: float
    footage_query: dict[str, Any] | SceneVisualQueryV2 | FootageQueryV0
    notes: str = ""


class LenientScriptDocument(BaseModel):
    model_config = {"extra": "allow"}

    schema_version: str = "0.2"
    hook: str = ""
    caption: str = ""
    cta: str = ""
    scenes: list[LenientSceneItem] = []


class LenientScriptSaveRequest(BaseModel):
    data: LenientScriptDocument


def _ensure_script_queries_valid(data: dict[str, Any]) -> ScriptDocument:
    """Validate a raw script document, reporting v0.2 query schema failures in the §4 shape.

    Only schema-level problems (invalid enums, bounds) block a save; lint issues
    such as `NOT_ENGLISH` stay advisory and are surfaced by `validate_script`
    instead, so editors can keep imperfect drafts. The document is re-validated
    against the contract before it is stored.
    """
    details: list[ErrorDetail] = []
    for idx, raw_scene in enumerate(data.get("scenes", [])):
        raw_query = raw_scene.get("footage_query") if isinstance(raw_scene, dict) else None
        if not isinstance(raw_query, dict) or raw_query.get("schema_version") != "0.2":
            continue
        try:
            SceneItem.model_validate(raw_scene)
        except ValidationError as exc:
            for detail in validation_error_details(list(exc.errors())):
                field = detail.field or ""
                if field and not field.startswith("scenes["):
                    field = f"scenes[{idx}].{field}"
                details.append(detail.model_copy(update={"field": field}))
    if details:
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message="SceneVisualQueryV2 validation failed",
            details=details,
        )
    try:
        return ScriptDocument.model_validate(data)
    except ValidationError as exc:
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message="Script validation failed.",
            details=validation_error_details(list(exc.errors())),
        ) from exc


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

        if _is_v2_query(scene):
            report = _validate_scene_query(scene)
            for issue in report["errors"]:
                has_hard_error = True
                issues.append(
                    ValidationIssue(
                        path=f"scenes[{idx}].footage_query.{issue.get('path', '')}".rstrip("."),
                        code=str(issue.get("code", "VALIDATION_ERROR")),
                        message=str(issue.get("message", "")),
                    )
                )
            for issue in report["warnings"]:
                issues.append(
                    ValidationIssue(
                        path=f"scenes[{idx}].footage_query.{issue.get('path', '')}".rstrip("."),
                        code=str(issue.get("code", "WARNING")),
                        message=str(issue.get("message", "")),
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
    req: ScriptSaveRequest | LenientScriptSaveRequest,
    created_by: str,
) -> ScriptVersionDTO:
    project = await get_project_model(session, project_id)
    _ensure_script_mutable(project)
    script_doc = _ensure_script_queries_valid(req.data.model_dump(mode="json"))
    new_row = await _create_next_script_version(session, project, script_doc, created_by)
    return to_script_version_dto(new_row)


_FOOTAGE_CLIENT_UNSET: Any = object()


def build_prefetch_request(
    project: ProjectModel,
    script_doc: ScriptDocument,
    topic_config: TopicConfig,
) -> SearchBatchV2Request:
    """Build an async `profile="verify"` prefetch batch for every scene (TDD §10.6)."""
    profile = parse_search_profile(topic_config)
    common_filters: dict[str, Any] = {}
    if profile.boost_topic_tags:
        common_filters["topic_tags"] = list(profile.boost_topic_tags)
    if profile.default_shot_types:
        common_filters["shot_types"] = list(profile.default_shot_types)

    requests: list[SearchRequest] = []
    for scene in script_doc.scenes:
        if isinstance(scene.footage_query, SceneVisualQueryV2):
            query = scene.footage_query
        else:
            # v0.1 scenes are upgraded in memory so v0.2 engines can search them.
            query = upgrade_query_v0_to_v2(scene.footage_query)
        filters = dict(common_filters)
        if query.orientation is not None:
            filters["orientation"] = query.orientation
        requests.append(
            SearchRequest(
                mode="structured",
                query=query,
                context=SearchContext(
                    project_id=project.id,
                    scene_id=scene.scene_id,
                    topic_id=project.topic_id,
                    narration=scene.narration,
                    est_duration_s=scene.est_duration_s,
                ),
                filters=filters,
                profile="verify",
            )
        )

    return SearchBatchV2Request(
        requests=requests,
        assign=True,
        async_prefetch=True,
        project_id=project.id,
        script_version=project.current_script_version,
    )


async def trigger_project_prefetch(
    project: ProjectModel,
    script_doc: ScriptDocument,
    topic_config: TopicConfig,
    footage_client: Any,
) -> bool:
    """Fire-and-forget verify prefetch; never lets a downstream failure block approval."""
    try:
        request = build_prefetch_request(project, script_doc, topic_config)
        if not request.requests:
            return True
        await footage_client.search_batch_v2(request)
        return True
    except Exception as exc:  # noqa: BLE001 - prefetch is best-effort by design
        logger.warning(
            "Verify prefetch failed for project_id=%s: %s", project.id, exc
        )
        return False


async def approve_script(
    session: AsyncSession,
    project_id: str,
    footage_client: Any = _FOOTAGE_CLIENT_UNSET,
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

    if footage_client is not _FOOTAGE_CLIENT_UNSET:
        await trigger_project_prefetch(project, script_doc, topic_dto.config, footage_client)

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
    _ensure_scene_query_valid(scene, path_prefix="footage_query")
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
