import pytest
from contracts import (
    ErrorCode,
    FootageIngestJob,
    FootageMetadataV0,
    FootageQueryV0,
    ManifestScene,
    ManifestSceneFootage,
    Orientation,
    ProductionManifest,
    ProjectParams,
    ProjectStatus,
    SceneItem,
    SceneRules,
    ScriptDocument,
    SelectionSource,
    SSEEvent,
    SSEEventType,
    TopicConfig,
    can_transition_project,
    make_error_response,
)
from contracts.api import (
    FootagePresignResponse,
    SceneSelectionRequest,
    WorkspaceSyncRequest,
)
from pydantic import ValidationError


def test_project_params_defaults_and_bounds():
    params = ProjectParams()
    assert params.schema_version == "0.1"
    assert params.target_duration_s == 45
    assert params.output_language == "vi"

    with pytest.raises(ValidationError):
        ProjectParams(target_duration_s=5)


def test_topic_config_scene_rules_validation():
    cfg = TopicConfig(writing_skill="Viết ngắn gọn, tự nhiên.")
    assert cfg.scene_rules.min_scenes == 3

    with pytest.raises(ValidationError):
        SceneRules(min_scenes=8, max_scenes=4)


def test_script_and_manifest_roundtrip():
    scene = SceneItem(
        scene_id="sc_1",
        order=1,
        role="hook",
        narration="Bạn có biết chiếc tai nghe này lọc ồn tốt thế nào không?",
        on_screen_text="Test lọc ồn thực tế",
        est_duration_s=4.5,
        footage_query=FootageQueryV0(
            visual="Người đeo tai nghe ngồi làm việc ở quán cà phê đông người",
            keywords=["tai nghe", "quán cà phê"],
            orientation=Orientation.VERTICAL,
        ),
    )
    script = ScriptDocument(hook="Hook mẫu", scenes=[scene])
    assert script.scenes[0].scene_id == "sc_1"

    manifest = ProductionManifest(
        project_id="proj_1",
        script_version=1,
        params=ProjectParams(),
        hook=script.hook,
        scenes=[
            ManifestScene(
                scene_id=scene.scene_id,
                order=scene.order,
                narration=scene.narration,
                on_screen_text=scene.on_screen_text,
                target_duration_s=scene.est_duration_s,
                footage=ManifestSceneFootage(
                    source=SelectionSource.LIBRARY,
                    asset_id="ft_1",
                    uri="s3://footage-proxy/ft_1/proxy.mp4",
                    in_s=0.0,
                    out_s=4.5,
                ),
            )
        ],
    )
    restored = ProductionManifest.model_validate_json(manifest.model_dump_json())
    assert restored.scenes[0].footage.asset_id == "ft_1"


def test_manifest_trim_invalid():
    with pytest.raises(ValidationError):
        ManifestSceneFootage(
            source=SelectionSource.LIBRARY,
            asset_id="ft_1",
            uri="s3://footage-proxy/ft_1/proxy.mp4",
            in_s=5.0,
            out_s=3.0,
        )


def test_scene_selection_validation():
    valid_lib = SceneSelectionRequest(
        selection_source=SelectionSource.LIBRARY,
        footage_id="ft_1",
        in_s=0.0,
        out_s=4.0,
    )
    assert valid_lib.footage_id == "ft_1"

    with pytest.raises(ValidationError):
        SceneSelectionRequest(selection_source=SelectionSource.LIBRARY, in_s=0.0, out_s=4.0)

    with pytest.raises(ValidationError):
        SceneSelectionRequest(
            selection_source=SelectionSource.MOCK,
            asset_uri="s3://footage-proxy/mock/placeholder.mp4",
            in_s=5.0,
            out_s=2.0,
        )


def test_project_state_machine_transitions():
    assert can_transition_project(ProjectStatus.DRAFT, ProjectStatus.SCRIPTING)
    assert can_transition_project(ProjectStatus.SCRIPTING, ProjectStatus.SCRIPT_APPROVED)
    assert not can_transition_project(ProjectStatus.DRAFT, ProjectStatus.DONE)
    assert not can_transition_project(ProjectStatus.SCRIPTING, ProjectStatus.FOOTAGE_APPROVED)


def test_error_response_and_events():
    err = make_error_response(
        code=ErrorCode.NOT_FOUND,
        message="Project not found",
        service="core-api",
        request_id="req_123",
    )
    assert err.error.code == ErrorCode.NOT_FOUND
    assert err.error.service == "core-api"

    job = FootageIngestJob(
        job_id="job_1",
        footage_id="ft_1",
        raw_s3_key="ft_1/raw.mp4",
        callback_url="http://footage-service:8002/internal/footage/ft_1/ingest-result",
    )
    assert job.footage_id == "ft_1"

    sse = SSEEvent.text_delta("xin chào")
    assert sse.event == SSEEventType.TEXT_DELTA
    formatted = sse.format_sse()
    assert formatted.startswith("event: agent.text_delta\n")
    assert '"delta": "xin chào"' in formatted

    done_sse = SSEEvent.done(script_version=2, sdk_session_id="sdk_1", message_id="msg_1")
    assert done_sse.data["message_id"] == "msg_1"


def test_footage_metadata_and_api_dtos():
    meta = FootageMetadataV0(
        title="Quán cà phê buổi sáng",
        description="Cảnh người dùng ngồi mở laptop và đeo tai nghe trong quán cà phê.",
        tags=["cafe", "laptop"],
    )
    assert meta.schema_version == "0.1"

    presign = FootagePresignResponse(
        urls={"s3://footage-proxy/ft_1/proxy.mp4": "http://localhost:9000/footage-proxy/ft_1/proxy.mp4"}
    )
    assert "s3://footage-proxy/ft_1/proxy.mp4" in presign.urls

    sync = WorkspaceSyncRequest(
        topic_id="top_1",
        topic_version=1,
        topic_config=TopicConfig(writing_skill="Ngắn gọn"),
        params=ProjectParams(),
        current_script_version=1,
        current_script=ScriptDocument(),
    )
    assert sync.topic_id == "top_1"
