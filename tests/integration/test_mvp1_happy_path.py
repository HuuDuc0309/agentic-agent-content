from __future__ import annotations

import json
import shutil
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from claude_agent_sdk import (
    AssistantMessage,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)
from contracts.api import (
    FootageBatchSearchResponse,
    FootageItemDTO,
    ManifestDTO,
    MessageDTO,
    ProjectDetailDTO,
    ScriptVersionDTO,
    TopicDTO,
)
from contracts.enums import FootageStatus, Orientation, ProjectStatus, ScriptStatus, SelectionSource
from contracts.models import FootageMetadataV0, ProductionManifest, ScriptDocument
from core_api.models import MessageModel, ScriptVersionModel
from media_worker.ffmpeg import VideoProbeResult
from sqlalchemy import select

from .conftest import (
    MOCK_AI_ASSET_URI,
    IntegrationHarness,
    call_content_tool,
    create_synthetic_mp4,
    make_rmq_incoming_message,
    parse_sse_frames,
)


@pytest.mark.asyncio
async def test_mvp1_end_to_end_happy_path(
    integration_harness: IntegrationHarness,
    tmp_path: Path,
) -> None:
    h = integration_harness
    client = h.core_client

    # 1. Create Topic
    topic_resp = await client.post(
        "/api/topics",
        json={
            "name": "Review Cà Phê Sáng",
            "config": {
                "schema_version": "0.1",
                "writing_skill": "# Skill\nViết ngắn gọn, mở đầu cuốn hút trong 3 giây đầu.",
                "structure_hint": ["Hook mở đầu", "Trải nghiệm sản phẩm", "CTA"],
                "scene_rules": {
                    "min_scenes": 2,
                    "max_scenes": 6,
                    "scene_duration_range_s": [1.0, 15.0],
                },
                "extra_fields": [
                    {
                        "key": "product_name",
                        "label": "Tên sản phẩm",
                        "type": "text",
                        "required": True,
                        "options": [],
                    }
                ],
                "kb_scope": {},
                "footage_hints": {},
            },
        },
    )
    assert topic_resp.status_code == 201, topic_resp.text
    topic = TopicDTO.model_validate(topic_resp.json())
    assert topic.current_version == 1

    # 2. Create Project
    proj_resp = await client.post(
        "/api/projects",
        json={
            "name": "Video Cà Phê Phin Sáng",
            "topic_id": topic.id,
            "params": {
                "schema_version": "0.1",
                "target_duration_s": 10,
                "output_language": "vi",
                "aspect_ratio": "9:16",
                "tone": "năng động",
                "audience": "dân văn phòng",
                "extra": {"product_name": "Cà phê Phin X"},
            },
        },
    )
    assert proj_resp.status_code == 201, proj_resp.text
    project_detail = ProjectDetailDTO.model_validate(proj_resp.json())
    project_id = project_detail.project.id
    assert project_detail.project.status == ProjectStatus.SCRIPTING
    assert project_detail.project.current_script_version == 1
    assert project_detail.script.version == 1
    assert project_detail.script.status == ScriptStatus.DRAFT

    # 3. Configure mocked claude_agent_sdk.query for Turn 1 & Turn 2
    turn_counter = 0

    async def scripted_query(*, prompt: str, options: Any) -> AsyncIterator[Any]:
        nonlocal turn_counter
        turn_counter += 1

        if turn_counter == 1:
            yield SystemMessage(subtype="init", data={"session_id": "sdk_sess_happy_1"})

            # Tool 1: set_outline -> MCP -> core-api PUT /internal/projects/{id}/script/outline
            outline_args = {
                "hook": "Bí quyết tỉnh táo chỉ trong 3 giây sáng nay!",
                "caption": "Cà phê Phin X chuẩn vị mỗi sáng #coffee",
                "cta": "Lưu lại và thử ngay hôm nay!",
                "outline_items": [
                    {
                        "scene_id": "scene_1",
                        "order": 1,
                        "role": "hook",
                        "key_point": "Pha cà phê buổi sáng",
                        "est_duration_s": 1.2,
                        "visual_hint": "Barista pouring hot morning coffee",
                    },
                    {
                        "scene_id": "scene_2",
                        "order": 2,
                        "role": "body",
                        "key_point": "Làm việc tập trung bên laptop",
                        "est_duration_s": 2.0,
                        "visual_hint": "Futuristic holographic AI productivity dashboard",
                    },
                ],
            }
            yield StreamEvent(
                uuid="ev_t1_s1",
                session_id="sdk_sess_happy_1",
                event={
                    "type": "content_block_start",
                    "content_block": {
                        "type": "tool_use",
                        "id": "tu_outline",
                        "name": "mcp__content_tools__set_outline",
                    },
                },
            )
            outline_res = await call_content_tool(options, "set_outline", outline_args)
            assert outline_res["is_error"] is False, outline_res
            yield UserMessage(
                content=[
                    ToolResultBlock(
                        tool_use_id="tu_outline",
                        content=outline_res["content"],
                        is_error=False,
                    )
                ]
            )

            # Tool 2: upsert_scene for scene_1
            scene1_args = {
                "scene_id": "scene_1",
                "order": 1,
                "role": "hook",
                "narration": "Sáng nay bạn đã có ly cà phê Phin X chưa?",
                "on_screen_text": "3 giây tỉnh táo!",
                "est_duration_s": 1.2,
                "footage_query": {
                    "schema_version": "0.1",
                    "visual": "Barista pouring hot coffee morning sunlight",
                    "keywords": ["coffee", "barista", "morning"],
                    "min_duration_s": 1.0,
                    "orientation": "vertical",
                    "ext": {},
                },
                "notes": "Cận cảnh rót cà phê",
            }
            yield AssistantMessage(
                content=[
                    ToolUseBlock(
                        id="tu_sc1",
                        name="mcp__content_tools__upsert_scene",
                        input=scene1_args,
                    )
                ],
                model="claude-opus-5-5",
                session_id="sdk_sess_happy_1",
            )
            sc1_res = await call_content_tool(options, "upsert_scene", scene1_args)
            assert sc1_res["is_error"] is False, sc1_res
            yield UserMessage(
                content=[
                    ToolResultBlock(
                        tool_use_id="tu_sc1",
                        content=sc1_res["content"],
                        is_error=False,
                    )
                ]
            )

            # Tool 3: upsert_scene for scene_2
            scene2_args = {
                "scene_id": "scene_2",
                "order": 2,
                "role": "body",
                "narration": "Tập trung hoàn thành deadline nhẹ nhàng hơn hẳn.",
                "on_screen_text": "Tập trung tối đa",
                "est_duration_s": 2.0,
                "footage_query": {
                    "schema_version": "0.1",
                    "visual": "Holographic neural interface animation neon",
                    "keywords": ["hologram", "futuristic"],
                    "min_duration_s": 1.5,
                    "orientation": "vertical",
                    "ext": {},
                },
                "notes": "Dùng AI gen mock nếu không có clip",
            }
            yield AssistantMessage(
                content=[
                    ToolUseBlock(
                        id="tu_sc2",
                        name="mcp__content_tools__upsert_scene",
                        input=scene2_args,
                    )
                ],
                model="claude-opus-5-5",
                session_id="sdk_sess_happy_1",
            )
            sc2_res = await call_content_tool(options, "upsert_scene", scene2_args)
            assert sc2_res["is_error"] is False, sc2_res
            yield UserMessage(
                content=[
                    ToolResultBlock(
                        tool_use_id="tu_sc2",
                        content=sc2_res["content"],
                        is_error=False,
                    )
                ]
            )

            # Tool 4: validate_script
            yield AssistantMessage(
                content=[
                    ToolUseBlock(
                        id="tu_val",
                        name="mcp__content_tools__validate_script",
                        input={},
                    )
                ],
                model="claude-opus-5-5",
                session_id="sdk_sess_happy_1",
            )
            val_res = await call_content_tool(options, "validate_script", {})
            assert val_res["is_error"] is False, val_res
            val_payload = json.loads(val_res["content"][0]["text"])
            assert val_payload["valid"] is True
            yield UserMessage(
                content=[
                    ToolResultBlock(
                        tool_use_id="tu_val",
                        content=val_res["content"],
                        is_error=False,
                    )
                ]
            )

            yield StreamEvent(
                uuid="ev_t1_txt",
                session_id="sdk_sess_happy_1",
                event={
                    "type": "content_block_delta",
                    "delta": {
                        "type": "text_delta",
                        "text": "Đã tạo xong kịch bản 2 scenes và kiểm tra hợp lệ.",
                    },
                },
            )
            yield ResultMessage(
                subtype="success",
                duration_ms=120,
                duration_api_ms=95,
                is_error=False,
                num_turns=1,
                session_id="sdk_sess_happy_1",
            )
        else:
            # Turn 2: just acknowledge diff
            yield StreamEvent(
                uuid="ev_t2_txt",
                session_id="sdk_sess_happy_1",
                event={
                    "type": "content_block_delta",
                    "delta": {
                        "type": "text_delta",
                        "text": "Tôi đã nhận thấy các chỉnh sửa thủ công của bạn và đồng bộ.",
                    },
                },
            )
            yield ResultMessage(
                subtype="success",
                duration_ms=60,
                duration_api_ms=45,
                is_error=False,
                num_turns=1,
                session_id="sdk_sess_happy_1",
            )

    h.set_sdk_query_handler(scripted_query)

    # 4. Turn 1 Chat SSE through core-api -> agent-service -> MCP -> core-api
    chat1_resp = await client.post(
        f"/api/projects/{project_id}/chat",
        json={"message": "Hãy lên dàn ý và viết 2 scene hoàn chỉnh."},
    )
    assert chat1_resp.status_code == 200, chat1_resp.text
    assert chat1_resp.headers["content-type"].startswith("text/event-stream")
    frames1 = parse_sse_frames(chat1_resp.text)
    event_names1 = [name for name, _ in frames1]

    assert "agent.tool_start" in event_names1
    assert "agent.tool_result" in event_names1
    assert "agent.script_updated" in event_names1
    assert "agent.text_delta" in event_names1
    assert event_names1[-1] == "agent.done"

    done_payload = frames1[-1][1]
    assert done_payload["message_id"].startswith("msg_")
    assert done_payload["script_version"] == 4
    assert done_payload["sdk_session_id"] == "sdk_sess_happy_1"

    # Verify core.script_versions & core.messages persisted in core-api DB
    async with h.core_session_factory() as db:
        sv_rows = (
            (
                await db.execute(
                    select(ScriptVersionModel)
                    .where(ScriptVersionModel.project_id == project_id)
                    .order_by(ScriptVersionModel.version.asc())
                )
            )
            .scalars()
            .all()
        )
        assert [r.version for r in sv_rows] == [1, 2, 3, 4]
        assert sv_rows[-1].created_by == "agent"

        msg_rows = (
            (
                await db.execute(
                    select(MessageModel)
                    .where(MessageModel.project_id == project_id)
                    .order_by(MessageModel.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        assert len(msg_rows) == 2
        assert msg_rows[1].id == done_payload["message_id"]
        assert msg_rows[1].script_version_after == 4

    # Verify HTTP messages endpoint matches persisted records
    msgs_resp = await client.get(f"/api/projects/{project_id}/messages")
    assert msgs_resp.status_code == 200
    msgs = [MessageDTO.model_validate(m) for m in msgs_resp.json()]
    assert len(msgs) == 2
    assert msgs[1].id == done_payload["message_id"]
    assert [tc.tool_name for tc in msgs[1].tool_calls] == [
        "mcp__content_tools__set_outline",
        "mcp__content_tools__upsert_scene",
        "mcp__content_tools__upsert_scene",
        "mcp__content_tools__validate_script",
    ]

    # Verify isolated workspace files created by agent-service
    ws_dir = h.agent_settings.agent_workspaces_root / project_id
    assert (ws_dir / "CLAUDE.md").is_file()
    assert (ws_dir / ".claude" / "skills" / "topic-guide" / "SKILL.md").is_file()
    assert (ws_dir / "context" / "project_params.json").is_file()
    assert (ws_dir / "context" / "current_script.json").is_file()

    # 5. Manual edit via PUT /api/projects/{id}/script -> bumps to v5
    script_v4_resp = await client.get(f"/api/projects/{project_id}/script")
    assert script_v4_resp.status_code == 200
    script_v4 = ScriptVersionDTO.model_validate(script_v4_resp.json())
    assert script_v4.version == 4

    edited_doc = ScriptDocument.model_validate(script_v4.data.model_dump())
    edited_doc.hook = "Hook mới người dùng tự chỉnh sửa!"
    edited_doc.scenes[0].narration = "Lời thoại scene 1 đã được biên tập viên sửa lại."

    put_resp = await client.put(
        f"/api/projects/{project_id}/script",
        json={"data": edited_doc.model_dump(mode="json")},
    )
    assert put_resp.status_code == 200, put_resp.text
    script_v5 = ScriptVersionDTO.model_validate(put_resp.json())
    assert script_v5.version == 5
    assert script_v5.created_by == "local-user"

    # 6. Second chat turn -> verifies [USER_SCRIPT_DIFF] is injected into agent-service prompt
    chat2_resp = await client.post(
        f"/api/projects/{project_id}/chat",
        json={"message": "Kiểm tra lại bản sửa tay của tôi giúp nhé."},
    )
    assert chat2_resp.status_code == 200
    frames2 = parse_sse_frames(chat2_resp.text)
    assert frames2[-1][0] == "agent.done"
    assert frames2[-1][1]["message_id"].startswith("msg_")

    assert len(h.recorded_sdk_calls) == 2
    turn2_call = h.recorded_sdk_calls[1]
    assert turn2_call["options"].resume == "sdk_sess_happy_1"
    assert "[USER_SCRIPT_DIFF]" in turn2_call["prompt"]
    assert "Hook mới người dùng tự chỉnh sửa!" in turn2_call["prompt"]
    assert "Lời thoại scene 1 đã được biên tập viên sửa lại." in turn2_call["prompt"]

    # 7. Approve Script
    approve_script_resp = await client.post(f"/api/projects/{project_id}/script/approve")
    assert approve_script_resp.status_code == 200, approve_script_resp.text
    approved_detail = ProjectDetailDTO.model_validate(approve_script_resp.json())
    assert approved_detail.project.status == ProjectStatus.SCRIPT_APPROVED
    assert approved_detail.script.status == ScriptStatus.APPROVED

    # 8. Upload 2 footage clips via POST /api/footage
    clip1_path = tmp_path / "coffee_pour.mp4"
    clip2_path = tmp_path / "office_desk.mp4"
    has_ffmpeg = await create_synthetic_mp4(clip1_path, duration_s=1.5, width=1080, height=1920)
    await create_synthetic_mp4(clip2_path, duration_s=1.5, width=1080, height=1920)

    meta1 = FootageMetadataV0(
        title="Barista pouring morning coffee",
        description="Vertical close-up of barista pouring hot black coffee in morning sunlight",
        summary="Morning coffee pour",
        tags=["coffee", "barista", "morning"],
    )
    meta2 = FootageMetadataV0(
        title="Quiet wooden desk workspace",
        description="Minimal wooden office desk with notebook in daylight",
        summary="Wooden desk shot",
        tags=["office", "desk"],
    )

    up1_resp = await client.post(
        "/api/footage",
        files={"file": ("coffee_pour.mp4", clip1_path.read_bytes(), "video/mp4")},
        data={"metadata": meta1.model_dump_json()},
    )
    assert up1_resp.status_code == 202, up1_resp.text
    clip1 = FootageItemDTO.model_validate(up1_resp.json())
    assert clip1.status == FootageStatus.PROCESSING

    up2_resp = await client.post(
        "/api/footage",
        files={"file": ("office_desk.mp4", clip2_path.read_bytes(), "video/mp4")},
        data={"metadata": meta2.model_dump_json()},
    )
    assert up2_resp.status_code == 202, up2_resp.text
    clip2 = FootageItemDTO.model_validate(up2_resp.json())
    assert clip2.status == FootageStatus.PROCESSING

    assert len(h.mq_publisher.published_jobs) == 2

    # 9. Process both jobs via MediaIngestWorker -> PATCH /internal/footage/{id}/ingest-result
    worker, _, worker_http = h.build_media_worker()
    try:
        for job in h.mq_publisher.published_jobs:
            msg = make_rmq_incoming_message(job.model_dump_json().encode("utf-8"))
            if has_ffmpeg and shutil.which("ffmpeg") and shutil.which("ffprobe"):
                await worker.handle_message(msg)
            else:
                fake_probe = VideoProbeResult(
                    duration_s=1.5, width=1080, height=1920, orientation=Orientation.VERTICAL
                )

                async def _fake_thumb(_src: Path, out: Path, **_: Any) -> Path:
                    out.write_bytes(b"fake-jpg-thumb")
                    return out

                async def _fake_proxy(_src: Path, out: Path, **_: Any) -> Path:
                    out.write_bytes(b"fake-mp4-proxy")
                    return out

                with (
                    patch("media_worker.worker.probe_video", AsyncMock(return_value=fake_probe)),
                    patch("media_worker.worker.generate_thumbnail", side_effect=_fake_thumb),
                    patch("media_worker.worker.generate_proxy", side_effect=_fake_proxy),
                ):
                    await worker.handle_message(msg)

            msg.ack.assert_awaited_once()
            msg.nack.assert_not_awaited()
    finally:
        await worker_http.aclose()

    # Verify both clips are now READY with proxy/thumbnail keys and duration
    for cid in (clip1.id, clip2.id):
        get_ft = await client.get(f"/api/footage/{cid}")
        assert get_ft.status_code == 200
        dto = FootageItemDTO.model_validate(get_ft.json())
        assert dto.status == FootageStatus.READY
        assert dto.orientation == Orientation.VERTICAL
        assert dto.duration_s is not None and dto.duration_s >= 1.0
        assert dto.proxy_url is not None and dto.proxy_url.startswith("http://localhost:9000/")
        assert dto.thumbnail_url is not None

    # 10. Batch search across scenes
    batch_resp = await client.post(
        f"/api/projects/{project_id}/footage/search-batch",
        json={"top_k": 5},
    )
    assert batch_resp.status_code == 200, batch_resp.text
    batch_data = FootageBatchSearchResponse.model_validate(batch_resp.json())
    results_by_scene = {r.scene_id: r for r in batch_data.results}
    assert set(results_by_scene.keys()) == {"scene_1", "scene_2"}
    assert len(results_by_scene["scene_1"].candidates) >= 1
    assert results_by_scene["scene_1"].candidates[0].footage.id == clip1.id
    assert results_by_scene["scene_2"].coverage == "missing"

    # 11. Select 1 library clip (scene_1) + 1 ai-gen-mock (scene_2)
    sel1_resp = await client.put(
        f"/api/projects/{project_id}/scenes/scene_1/selection",
        json={
            "selection_source": "library",
            "footage_id": clip1.id,
            "in_s": 0.0,
            "out_s": 1.0,
        },
    )
    assert sel1_resp.status_code == 200, sel1_resp.text
    sel1_data = sel1_resp.json()
    assert sel1_data["selection_source"] == "library"
    assert sel1_data["asset_uri"] == f"s3://footage-proxy/{clip1.id}/proxy.mp4"

    sel2_resp = await client.post(
        f"/api/projects/{project_id}/scenes/scene_2/ai-gen-mock",
        json={"duration_s": 2.0},
    )
    assert sel2_resp.status_code == 200, sel2_resp.text
    sel2_data = sel2_resp.json()
    assert sel2_data["selection_source"] == "mock"
    assert sel2_data["asset_uri"] == MOCK_AI_ASSET_URI

    # 12. Approve Footage & Fetch Manifest
    approve_ft_resp = await client.post(f"/api/projects/{project_id}/footage/approve")
    assert approve_ft_resp.status_code == 200, approve_ft_resp.text

    manifest_resp = await client.get(f"/api/projects/{project_id}/manifest")
    assert manifest_resp.status_code == 200, manifest_resp.text
    manifest_dto = ManifestDTO.model_validate(manifest_resp.json())

    # Validate ProductionManifest contract (C6)
    prod_manifest = ProductionManifest.model_validate(manifest_dto.data)
    assert prod_manifest.project_id == project_id
    assert prod_manifest.script_version == 5
    assert prod_manifest.hook == "Hook mới người dùng tự chỉnh sửa!"
    assert len(prod_manifest.scenes) == 2

    scene_map = {s.scene_id: s for s in prod_manifest.scenes}
    assert scene_map["scene_1"].footage.source == SelectionSource.LIBRARY
    assert scene_map["scene_1"].footage.asset_id == clip1.id
    assert scene_map["scene_1"].footage.in_s == 0.0
    assert scene_map["scene_1"].footage.out_s == 1.0

    assert scene_map["scene_2"].footage.source == SelectionSource.MOCK
    assert scene_map["scene_2"].footage.uri == MOCK_AI_ASSET_URI

    # Verify playable_urls keyed by scene_id
    assert set(manifest_dto.playable_urls.keys()) == {"scene_1", "scene_2"}
    assert f"{clip1.id}/proxy.mp4" in manifest_dto.playable_urls["scene_1"]
    assert "mock/placeholder.mp4" in manifest_dto.playable_urls["scene_2"]
    assert manifest_dto.playable_urls["scene_1"].startswith("http://localhost:9000/")
    assert manifest_dto.playable_urls["scene_2"].startswith("http://localhost:9000/")

    # Project should now be footage_approved
    final_proj = ProjectDetailDTO.model_validate(
        (await client.get(f"/api/projects/{project_id}")).json()
    )
    assert final_proj.project.status == ProjectStatus.FOOTAGE_APPROVED
