import logging
from typing import Any

from contracts.api import (
    AiGenMockRequest,
    FootageBatchSearchOptions,
    FootageBatchSearchRequest,
    FootageBatchSearchResponse,
    FootagePresignRequest,
    FootageSearchItem,
    ManifestDTO,
    PrefetchStatusResponse,
    SceneFootageDTO,
    SceneSearchResult,
    SceneSelectionRequest,
    SceneSingleSearchRequest,
    SearchBatchV2Request,
    SearchBatchV2Response,
    SearchContext,
    SearchFeedback,
    SearchRequest,
    SearchResult,
    UsageIncrementRequest,
)
from contracts.enums import (
    ErrorCode,
    FootageStatus,
    ProjectStatus,
    SelectionSource,
    can_transition_project,
)
from contracts.errors import ErrorDetail
from contracts.footage_utils import parse_search_profile, upgrade_query_v0_to_v2
from contracts.models import (
    FootageQueryV0,
    ManifestScene,
    ManifestSceneFootage,
    ProductionManifest,
    ProjectParams,
    SceneVisualQueryV2,
    ScriptDocument,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core_api.clients import FootageServiceClient
from core_api.config import Settings
from core_api.errors import AppError
from core_api.models import ManifestModel, ProjectModel, SceneFootageModel, new_id, utcnow
from core_api.services.projects import get_current_script_model, get_project_model
from core_api.services.scripts import build_prefetch_request
from core_api.services.topics import get_topic_at_version

logger = logging.getLogger(__name__)

_MANUAL_SELECTION_VIA = frozenset({"free_text", "more_like_this"})


def _to_scene_footage_dto(row: SceneFootageModel) -> SceneFootageDTO:
    return SceneFootageDTO(
        id=row.id,
        project_id=row.project_id,
        script_version=row.script_version,
        scene_id=row.scene_id,
        selection_source=SelectionSource(row.selection_source),
        footage_id=row.footage_id,
        asset_uri=row.asset_uri,
        in_s=row.in_s,
        out_s=row.out_s,
        edits=row.edits or [],
        selected_rank=row.selected_rank,
        selection_via=row.selection_via,  # type: ignore[arg-type]
        search_request_id=row.search_request_id,
        search_snapshot=row.search_snapshot,
        updated_at=row.updated_at,
    )


def _ensure_footage_review_phase(project: ProjectModel) -> bool:
    status = ProjectStatus(project.status)
    if status == ProjectStatus.FOOTAGE_REVIEW:
        return False
    if status == ProjectStatus.SCRIPT_APPROVED:
        if not can_transition_project(status, ProjectStatus.FOOTAGE_REVIEW):
            raise AppError(
                code=ErrorCode.CONFLICT_STATE_TRANSITION,
                status_code=409,
                message=f"Cannot enter footage review from '{project.status}'.",
            )
        project.status = ProjectStatus.FOOTAGE_REVIEW.value
        project.updated_at = utcnow()
        return True
    raise AppError(
        code=ErrorCode.CONFLICT_STATE_TRANSITION,
        status_code=409,
        message=f"Project status '{project.status}' does not allow footage review actions.",
    )


async def _upsert_scene_footage(
    session: AsyncSession,
    *,
    project_id: str,
    script_version: int,
    scene_id: str,
    selection_source: SelectionSource,
    footage_id: str | None,
    asset_uri: str,
    in_s: float,
    out_s: float,
    edits: list[dict],
    selected_rank: int | None = None,
    selection_via: str | None = None,
    search_request_id: str | None = None,
    search_snapshot: dict | None = None,
) -> SceneFootageModel:
    stmt = select(SceneFootageModel).where(
        SceneFootageModel.project_id == project_id,
        SceneFootageModel.script_version == script_version,
        SceneFootageModel.scene_id == scene_id,
    )
    existing = (await session.execute(stmt)).scalar_one_or_none()
    now = utcnow()
    if existing is not None:
        existing.selection_source = selection_source.value
        existing.footage_id = footage_id
        existing.asset_uri = asset_uri
        existing.in_s = in_s
        existing.out_s = out_s
        existing.edits = edits
        existing.selected_rank = selected_rank
        existing.selection_via = selection_via
        existing.search_request_id = search_request_id
        existing.search_snapshot = search_snapshot
        existing.updated_at = now
        row = existing
    else:
        row = SceneFootageModel(
            id=new_id("sf"),
            project_id=project_id,
            script_version=script_version,
            scene_id=scene_id,
            selection_source=selection_source.value,
            footage_id=footage_id,
            asset_uri=asset_uri,
            in_s=in_s,
            out_s=out_s,
            edits=edits,
            selected_rank=selected_rank,
            selection_via=selection_via,
            search_request_id=search_request_id,
            search_snapshot=search_snapshot,
            updated_at=now,
        )
        session.add(row)
    await session.commit()
    await session.refresh(row)
    return row


async def list_project_footage(
    session: AsyncSession, project_id: str
) -> list[SceneFootageDTO]:
    project = await get_project_model(session, project_id)
    stmt = (
        select(SceneFootageModel)
        .where(
            SceneFootageModel.project_id == project.id,
            SceneFootageModel.script_version == project.current_script_version,
        )
        .order_by(SceneFootageModel.updated_at.asc(), SceneFootageModel.id.asc())
    )
    rows = (await session.execute(stmt)).scalars().all()
    return [_to_scene_footage_dto(r) for r in rows]


async def search_batch_footage(
    session: AsyncSession,
    project_id: str,
    options: FootageBatchSearchOptions | None,
    footage_client: FootageServiceClient,
) -> FootageBatchSearchResponse:
    project = await get_project_model(session, project_id)
    transitioned = _ensure_footage_review_phase(project)
    script_row = await get_current_script_model(session, project)
    script_doc = ScriptDocument.model_validate(script_row.data)

    if transitioned:
        await session.commit()
        await session.refresh(project)

    top_k = options.top_k if options is not None else 5
    queries = [
        FootageSearchItem(scene_id=scene.scene_id, query=scene.footage_query, top_k=top_k)
        for scene in sorted(script_doc.scenes, key=lambda s: s.order)
    ]
    if not queries:
        return FootageBatchSearchResponse(results=[])

    return await footage_client.search_batch(FootageBatchSearchRequest(queries=queries))


def _scene_query_v2(scene: Any) -> SceneVisualQueryV2 | None:
    query = scene.footage_query
    if isinstance(query, SceneVisualQueryV2):
        return query
    if isinstance(query, FootageQueryV0):
        return upgrade_query_v0_to_v2(query)
    return None


async def search_scene_verify(
    session: AsyncSession,
    project_id: str,
    scene_id: str,
    req: SearchRequest,
    footage_client: FootageServiceClient,
) -> SearchResult:
    """``profile="verify"`` search for one scene, enriched with DB context + topic profile."""
    project = await get_project_model(session, project_id)
    script_row = await get_current_script_model(session, project)
    script_doc = ScriptDocument.model_validate(script_row.data)
    scene = next((s for s in script_doc.scenes if s.scene_id == scene_id), None)
    if scene is None:
        raise AppError(
            code=ErrorCode.NOT_FOUND,
            status_code=404,
            message=f"Scene '{scene_id}' not found in current script.",
        )

    topic_dto = await get_topic_at_version(session, project.topic_id, project.topic_version)
    profile = parse_search_profile(topic_dto.config)
    params = ProjectParams.model_validate(project.params)

    context = req.context.model_copy(
        update={
            "project_id": project.id,
            "scene_id": scene_id,
            "topic_id": project.topic_id,
            "narration": scene.narration,
            "est_duration_s": scene.est_duration_s,
            "aspect_ratio": params.aspect_ratio,
        }
    )
    filters = req.filters.model_copy(deep=True)
    if not filters.topic_tags and profile.boost_topic_tags:
        filters.topic_tags = list(profile.boost_topic_tags)
    if not filters.shot_types and profile.default_shot_types:
        filters.shot_types = list(profile.default_shot_types)
    if req.mode == "structured" and req.query is None:
        req = req.model_copy(update={"query": _scene_query_v2(scene)})

    enriched = req.model_copy(
        update={
            "profile": "verify",
            "context": context,
            "filters": filters,
            "schema_version": "0.2",
        }
    )
    return await footage_client.search_v2(enriched, timeout_s=footage_client.proxy_timeout_s)


async def prefetch_project_footage(
    session: AsyncSession,
    project_id: str,
    profile: str,
    footage_client: FootageServiceClient,
) -> SearchBatchV2Response:
    """Build a batch for ``profile`` (``probe`` sync / ``verify`` async) and proxy it."""
    if profile not in ("probe", "verify"):
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message="profile must be 'probe' or 'verify'.",
            details=[ErrorDetail(field="profile", reason="INVALID_PROFILE")],
        )

    project = await get_project_model(session, project_id)
    transitioned = False
    if profile == "verify":
        transitioned = _ensure_footage_review_phase(project)
    script_row = await get_current_script_model(session, project)
    script_doc = ScriptDocument.model_validate(script_row.data)

    if profile == "verify":
        if transitioned:
            await session.commit()
            await session.refresh(project)
        topic_dto = await get_topic_at_version(
            session, project.topic_id, project.topic_version
        )
        request = build_prefetch_request(project, script_doc, topic_dto.config)
        if not request.requests:
            return SearchBatchV2Response(results=[], accepted=True)
        request.async_prefetch = True
        return await footage_client.search_batch_v2(request)

    # probe: synchronous coverage check for the Script Editor.
    topic_dto = await get_topic_at_version(session, project.topic_id, project.topic_version)
    profile_v1 = parse_search_profile(topic_dto.config)
    common_filters: dict[str, Any] = {}
    if profile_v1.boost_topic_tags:
        common_filters["topic_tags"] = list(profile_v1.boost_topic_tags)
    if profile_v1.default_shot_types:
        common_filters["shot_types"] = list(profile_v1.default_shot_types)

    requests: list[SearchRequest] = []
    for scene in sorted(script_doc.scenes, key=lambda s: s.order):
        query = _scene_query_v2(scene)
        if query is None:
            continue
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
                profile="probe",
            )
        )
    if not requests:
        return SearchBatchV2Response(results=[], accepted=False)
    return await footage_client.search_batch_v2(
        SearchBatchV2Request(
            requests=requests,
            assign=False,
            async_prefetch=False,
            project_id=project.id,
            script_version=project.current_script_version,
        )
    )


async def get_project_candidates(
    session: AsyncSession,
    project_id: str,
    footage_client: FootageServiceClient,
) -> PrefetchStatusResponse:
    project = await get_project_model(session, project_id)
    return await footage_client.get_prefetch_status(
        project.id, project.current_script_version
    )


async def _record_selection_feedback(
    project: ProjectModel,
    scene_id: str,
    req: SceneSelectionRequest,
    footage_client: FootageServiceClient,
) -> None:
    """Best-effort ``SearchFeedback``; a feedback failure must not undo the selection."""
    if not req.search_request_id:
        return

    if req.selection_via in _MANUAL_SELECTION_VIA:
        feedback_type = "manual_pick"
        mode = req.selection_via
    else:
        mode = req.selection_via or "structured"
        if req.selected_rank == 1:
            feedback_type = "top1_pick"
        elif req.selected_rank is not None and req.selected_rank > 1:
            feedback_type = "non_top1_pick"
        else:
            feedback_type = "manual_pick"

    snapshot = req.search_snapshot or {}
    raw_text = snapshot.get("text") or snapshot.get("raw_text")
    feedback = SearchFeedback(
        request_id=req.search_request_id,
        project_id=project.id,
        scene_id=scene_id,
        feedback_type=feedback_type,  # type: ignore[arg-type]
        mode=mode,  # type: ignore[arg-type]
        chosen_footage_id=req.footage_id,
        rank_of_chosen=req.selected_rank,
        raw_text=raw_text if isinstance(raw_text, str) else None,
    )
    try:
        await footage_client.submit_feedback(feedback)
    except Exception as exc:  # noqa: BLE001 - feedback is best-effort
        logger.warning(
            "Search feedback failed for project_id=%s scene_id=%s: %s",
            project.id,
            scene_id,
            exc,
        )


async def search_single_scene_footage(
    session: AsyncSession,
    project_id: str,
    scene_id: str,
    req: SceneSingleSearchRequest,
    footage_client: FootageServiceClient,
) -> SceneSearchResult:
    project = await get_project_model(session, project_id)
    script_row = await get_current_script_model(session, project)
    script_doc = ScriptDocument.model_validate(script_row.data)
    if not any(s.scene_id == scene_id for s in script_doc.scenes):
        raise AppError(
            code=ErrorCode.NOT_FOUND,
            status_code=404,
            message=f"Scene '{scene_id}' not found in current script.",
        )

    batch_resp = await footage_client.search_batch(
        FootageBatchSearchRequest(
            queries=[FootageSearchItem(scene_id=scene_id, query=req.query, top_k=req.top_k)]
        )
    )
    if batch_resp.results:
        return batch_resp.results[0]
    return SceneSearchResult(scene_id=scene_id, coverage="missing", candidates=[])


async def select_scene_footage(
    session: AsyncSession,
    project_id: str,
    scene_id: str,
    req: SceneSelectionRequest,
    footage_client: FootageServiceClient,
    settings: Settings,
) -> SceneFootageDTO:
    project = await get_project_model(session, project_id)
    _ensure_footage_review_phase(project)
    script_row = await get_current_script_model(session, project)
    script_doc = ScriptDocument.model_validate(script_row.data)

    if not any(s.scene_id == scene_id for s in script_doc.scenes):
        raise AppError(
            code=ErrorCode.NOT_FOUND,
            status_code=404,
            message=f"Scene '{scene_id}' not found in current script.",
        )

    if req.selection_source == SelectionSource.LIBRARY:
        assert req.footage_id is not None
        footage_item = await footage_client.get_footage(req.footage_id)
        if footage_item.status != FootageStatus.READY:
            raise AppError(
                code=ErrorCode.CONFLICT_STATE_TRANSITION,
                status_code=409,
                message=(
                    f"Footage '{req.footage_id}' is not ready "
                    f"(status='{footage_item.status.value}')."
                ),
                details=[
                    ErrorDetail(
                        field="footage_id",
                        reason="FOOTAGE_NOT_READY",
                        extra={"status": footage_item.status.value},
                    )
                ],
            )
        if footage_item.duration_s is not None and req.out_s > footage_item.duration_s:
            raise AppError(
                code=ErrorCode.VALIDATION_ERROR,
                status_code=422,
                message=(
                    f"out_s ({req.out_s}s) exceeds footage duration "
                    f"({footage_item.duration_s}s)."
                ),
                details=[
                    ErrorDetail(
                        field="out_s",
                        reason="OUT_S_EXCEEDS_DURATION",
                        extra={"duration_s": footage_item.duration_s},
                    )
                ],
            )
        if not footage_item.proxy_key:
            raise AppError(
                code=ErrorCode.CONFLICT_STATE_TRANSITION,
                status_code=409,
                message=f"Footage '{req.footage_id}' has no proxy_key available.",
            )
        if footage_item.proxy_key.startswith("s3://"):
            asset_uri = footage_item.proxy_key
        else:
            asset_uri = (
                f"s3://{settings.minio_bucket_proxy}/{footage_item.proxy_key.lstrip('/')}"
            )
    else:
        assert req.asset_uri is not None
        asset_uri = req.asset_uri

    row = await _upsert_scene_footage(
        session,
        project_id=project.id,
        script_version=project.current_script_version,
        scene_id=scene_id,
        selection_source=req.selection_source,
        footage_id=req.footage_id,
        asset_uri=asset_uri,
        in_s=req.in_s,
        out_s=req.out_s,
        edits=req.edits,
        selected_rank=req.selected_rank,
        selection_via=req.selection_via,
        search_request_id=req.search_request_id,
        search_snapshot=req.search_snapshot,
    )
    await _record_selection_feedback(project, scene_id, req, footage_client)
    return _to_scene_footage_dto(row)


async def mock_ai_gen_scene(
    session: AsyncSession,
    project_id: str,
    scene_id: str,
    req: AiGenMockRequest | None,
    settings: Settings,
) -> SceneFootageDTO:
    project = await get_project_model(session, project_id)
    _ensure_footage_review_phase(project)
    script_row = await get_current_script_model(session, project)
    script_doc = ScriptDocument.model_validate(script_row.data)

    target_scene = next((s for s in script_doc.scenes if s.scene_id == scene_id), None)
    if target_scene is None:
        raise AppError(
            code=ErrorCode.NOT_FOUND,
            status_code=404,
            message=f"Scene '{scene_id}' not found in current script.",
        )

    out_s = (
        req.duration_s
        if (req is not None and req.duration_s is not None)
        else target_scene.est_duration_s
    )
    row = await _upsert_scene_footage(
        session,
        project_id=project.id,
        script_version=project.current_script_version,
        scene_id=scene_id,
        selection_source=SelectionSource.MOCK,
        footage_id=None,
        asset_uri=settings.mock_ai_asset_uri,
        in_s=0.0,
        out_s=out_s,
        edits=[],
    )
    return _to_scene_footage_dto(row)


async def _resolve_playable_urls(
    manifest: ProductionManifest, footage_client: FootageServiceClient
) -> dict[str, str]:
    uris = list(dict.fromkeys(scene.footage.uri for scene in manifest.scenes))
    if not uris:
        return {}
    presigned = await footage_client.presign(FootagePresignRequest(s3_uris=uris))
    return {
        scene.scene_id: presigned.urls[scene.footage.uri]
        for scene in manifest.scenes
        if scene.footage.uri in presigned.urls
    }


async def approve_footage(
    session: AsyncSession,
    project_id: str,
    footage_client: FootageServiceClient,
) -> ManifestDTO:
    project = await get_project_model(session, project_id)
    current_status = ProjectStatus(project.status)
    if not can_transition_project(current_status, ProjectStatus.FOOTAGE_APPROVED):
        raise AppError(
            code=ErrorCode.CONFLICT_STATE_TRANSITION,
            status_code=409,
            message=f"Cannot approve footage when project status is '{project.status}'.",
        )

    script_row = await get_current_script_model(session, project)
    script_doc = ScriptDocument.model_validate(script_row.data)
    ordered_scenes = sorted(script_doc.scenes, key=lambda s: s.order)
    if not ordered_scenes:
        raise AppError(
            code=ErrorCode.CONFLICT_STATE_TRANSITION,
            status_code=409,
            message="Cannot approve footage for a script with no scenes.",
        )

    stmt = select(SceneFootageModel).where(
        SceneFootageModel.project_id == project.id,
        SceneFootageModel.script_version == project.current_script_version,
    )
    selections = {row.scene_id: row for row in (await session.execute(stmt)).scalars().all()}

    missing_details: list[ErrorDetail] = []
    for idx, scene in enumerate(ordered_scenes):
        if scene.scene_id not in selections:
            missing_details.append(
                ErrorDetail(
                    field=f"scenes[{idx}].scene_id",
                    reason="MISSING_FOOTAGE_SELECTION",
                    extra={"scene_id": scene.scene_id},
                )
            )

    if missing_details:
        raise AppError(
            code=ErrorCode.CONFLICT_STATE_TRANSITION,
            status_code=409,
            message=(
                f"Cannot approve footage while {len(missing_details)} "
                "scenes have no selected clip."
            ),
            details=missing_details,
        )

    manifest_scenes: list[ManifestScene] = []
    for scene in ordered_scenes:
        sel = selections[scene.scene_id]
        manifest_scenes.append(
            ManifestScene(
                scene_id=scene.scene_id,
                order=scene.order,
                narration=scene.narration,
                on_screen_text=scene.on_screen_text,
                target_duration_s=scene.est_duration_s,
                footage=ManifestSceneFootage(
                    source=SelectionSource(sel.selection_source),
                    asset_id=sel.footage_id or f"mock:{scene.scene_id}",
                    uri=sel.asset_uri,
                    in_s=sel.in_s,
                    out_s=sel.out_s,
                    edits=sel.edits or [],
                ),
            )
        )

    manifest_data = ProductionManifest(
        project_id=project.id,
        script_version=project.current_script_version,
        params=ProjectParams.model_validate(project.params),
        hook=script_doc.hook,
        caption=script_doc.caption,
        cta=script_doc.cta,
        scenes=manifest_scenes,
    )

    now = utcnow()
    manifest_row = ManifestModel(
        id=new_id("man"),
        project_id=project.id,
        script_version=project.current_script_version,
        data=manifest_data.model_dump(mode="json"),
        created_at=now,
    )
    project.status = ProjectStatus.FOOTAGE_APPROVED.value
    project.updated_at = now
    session.add(manifest_row)
    await session.commit()
    await session.refresh(manifest_row)

    playable_urls = await _resolve_playable_urls(manifest_data, footage_client)
    await _increment_usage(selections, footage_client)
    return ManifestDTO(
        id=manifest_row.id,
        project_id=manifest_row.project_id,
        script_version=manifest_row.script_version,
        data=manifest_data,
        playable_urls=playable_urls,
        created_at=manifest_row.created_at,
    )


async def _increment_usage(
    selections: dict[str, SceneFootageModel],
    footage_client: FootageServiceClient,
) -> None:
    """Best-effort usage_count bump for approved library clips (TDD §9.3)."""
    footage_ids = list(
        dict.fromkeys(
            row.footage_id
            for row in selections.values()
            if row.selection_source == SelectionSource.LIBRARY.value and row.footage_id
        )
    )
    if not footage_ids:
        return
    try:
        await footage_client.usage_increment(UsageIncrementRequest(footage_ids=footage_ids))
    except Exception as exc:  # noqa: BLE001 - usage stats must not block approval
        logger.warning("Usage increment failed for footage_ids=%s: %s", footage_ids, exc)


async def get_project_manifest(
    session: AsyncSession,
    project_id: str,
    footage_client: FootageServiceClient,
) -> ManifestDTO:
    project = await get_project_model(session, project_id)
    stmt = (
        select(ManifestModel)
        .where(ManifestModel.project_id == project.id)
        .order_by(ManifestModel.created_at.desc(), ManifestModel.id.desc())
        .limit(1)
    )
    manifest_row = (await session.execute(stmt)).scalar_one_or_none()
    if manifest_row is None:
        raise AppError(
            code=ErrorCode.NOT_FOUND,
            status_code=404,
            message=f"Manifest for project '{project_id}' not found.",
        )

    manifest_data = ProductionManifest.model_validate(manifest_row.data)
    playable_urls = await _resolve_playable_urls(manifest_data, footage_client)
    return ManifestDTO(
        id=manifest_row.id,
        project_id=manifest_row.project_id,
        script_version=manifest_row.script_version,
        data=manifest_data,
        playable_urls=playable_urls,
        created_at=manifest_row.created_at,
    )
