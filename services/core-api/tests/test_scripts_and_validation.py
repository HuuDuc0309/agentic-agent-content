from httpx import AsyncClient

from tests.conftest import FakeFootageClient


def _make_invalid_enum_scene(scene_id: str, order: int, duration_s: float = 6.0) -> dict:
    """Send an invalid enum as a raw string so the service, not Pydantic, reports it."""
    return {
        "scene_id": scene_id,
        "order": order,
        "role": "body",
        "narration": f"Narration for {scene_id}",
        "on_screen_text": f"Text {order}",
        "est_duration_s": duration_s,
        "footage_query": {
            "schema_version": "0.2",
            "visual": f"Person coding on a laptop in scene {order}",
            "keywords": ["coding", "laptop"],
            "orientation": "vertical",
            "shot_type": "close_shot",
        },
        "notes": "",
    }


def _make_v2_scene(
    scene_id: str,
    order: int,
    duration_s: float = 5.0,
    *,
    visual: str | None = None,
    shot_type: str | None = None,
) -> dict:
    query: dict = {
        "schema_version": "0.2",
        "visual": visual or f"Person coding on a laptop in scene {order}",
        "keywords": ["coding", "laptop"],
        "orientation": "vertical",
    }
    if shot_type is not None:
        query["shot_type"] = shot_type
    return {
        "scene_id": scene_id,
        "order": order,
        "role": "body",
        "narration": f"Narration for {scene_id}",
        "on_screen_text": f"Text {order}",
        "est_duration_s": duration_s,
        "footage_query": query,
        "notes": "",
    }


async def _create_project(client: AsyncClient, *, target_duration_s: int = 20) -> str:
    topic_resp = await client.post(
        "/api/topics",
        json={
            "name": "Tech Tips",
            "config": {
                "writing_skill": "Clear short tips",
                "scene_rules": {
                    "min_scenes": 3,
                    "max_scenes": 5,
                    "scene_duration_range_s": [2.0, 10.0],
                },
            },
        },
    )
    topic_id = topic_resp.json()["id"]
    proj_resp = await client.post(
        "/api/projects",
        json={
            "name": "AI Tip #1",
            "topic_id": topic_id,
            "params": {"target_duration_s": target_duration_s},
        },
    )
    return proj_resp.json()["project"]["id"]


def _make_scene(scene_id: str, order: int, duration_s: float = 5.0) -> dict:
    return {
        "scene_id": scene_id,
        "order": order,
        "role": "body",
        "narration": f"Narration for {scene_id}",
        "on_screen_text": f"Text {order}",
        "est_duration_s": duration_s,
        "footage_query": {
            "visual": f"Person coding on laptop scene {order}",
            "keywords": ["coding", "laptop"],
            "orientation": "vertical",
        },
        "notes": "",
    }


async def test_internal_script_mutations_and_agent_context(
    client: AsyncClient, internal_headers: dict[str, str]
) -> None:
    project_id = await _create_project(client)

    # 1. Update outline -> version 2
    outline_resp = await client.put(
        f"/internal/projects/{project_id}/script/outline",
        headers=internal_headers,
        json={
            "hook": "Stop wasting hours debugging!",
            "caption": "3 tips",
            "cta": "Follow for more",
            "outline_items": [
                {
                    "scene_id": "sc_1",
                    "order": 1,
                    "role": "hook",
                    "key_point": "Show common bug",
                    "est_duration_s": 5.0,
                    "visual_hint": "Developer looking stressed at screen",
                },
                {
                    "scene_id": "sc_2",
                    "order": 2,
                    "role": "tip",
                    "key_point": "Use structured logs",
                    "est_duration_s": 7.0,
                    "visual_hint": "Clean terminal logs scrolling fast",
                },
            ],
        },
    )
    assert outline_resp.status_code == 200
    v2 = outline_resp.json()
    assert v2["version"] == 2
    assert v2["created_by"] == "agent"
    assert len(v2["data"]["scenes"]) == 2

    # 2. Upsert scene with mismatched path vs body scene_id -> 422
    mismatch_resp = await client.put(
        f"/internal/projects/{project_id}/script/scenes/sc_1",
        headers=internal_headers,
        json=_make_scene("sc_other", 1),
    )
    assert mismatch_resp.status_code == 422
    assert mismatch_resp.json()["error"]["code"] == "VALIDATION_ERROR"

    # 3. Valid upsert new scene sc_3 -> version 3
    upsert_resp = await client.put(
        f"/internal/projects/{project_id}/script/scenes/sc_3",
        headers=internal_headers,
        json=_make_scene("sc_3", 3, duration_s=8.0),
    )
    assert upsert_resp.status_code == 200
    assert upsert_resp.json()["script_version"] == 3
    assert len(upsert_resp.json()["script"]["scenes"]) == 3

    # 4. Reorder scenes -> version 4
    bad_reorder = await client.put(
        f"/internal/projects/{project_id}/script/reorder",
        headers=internal_headers,
        json={"scene_ids": ["sc_1", "sc_2"]},
    )
    assert bad_reorder.status_code == 422

    reorder_resp = await client.put(
        f"/internal/projects/{project_id}/script/reorder",
        headers=internal_headers,
        json={"scene_ids": ["sc_3", "sc_1", "sc_2"]},
    )
    assert reorder_resp.status_code == 200
    v4 = reorder_resp.json()
    assert v4["version"] == 4
    assert [s["scene_id"] for s in v4["data"]["scenes"]] == ["sc_3", "sc_1", "sc_2"]
    assert [s["order"] for s in v4["data"]["scenes"]] == [1, 2, 3]

    # 5. Delete scene -> version 5
    del_missing = await client.delete(
        f"/internal/projects/{project_id}/script/scenes/sc_nonexistent",
        headers=internal_headers,
    )
    assert del_missing.status_code == 404

    del_resp = await client.delete(
        f"/internal/projects/{project_id}/script/scenes/sc_1",
        headers=internal_headers,
    )
    assert del_resp.status_code == 200
    v5 = del_resp.json()
    assert v5["version"] == 5
    assert [s["scene_id"] for s in v5["data"]["scenes"]] == ["sc_3", "sc_2"]
    assert [s["order"] for s in v5["data"]["scenes"]] == [1, 2]

    # 6. Check agent-context and internal GET script
    ctx_resp = await client.get(
        f"/internal/projects/{project_id}/agent-context",
        headers=internal_headers,
    )
    assert ctx_resp.status_code == 200
    assert ctx_resp.json()["current_script_version"] == 5

    int_script_resp = await client.get(
        f"/internal/projects/{project_id}/script",
        headers=internal_headers,
    )
    assert int_script_resp.status_code == 200
    assert int_script_resp.json()["version"] == 5


async def test_validate_and_approve_state_machine(
    client: AsyncClient, internal_headers: dict[str, str]
) -> None:
    project_id = await _create_project(client, target_duration_s=45)

    # Empty v1 script fails validation and approve
    val_empty = await client.post(
        f"/internal/projects/{project_id}/script/validate",
        headers=internal_headers,
    )
    assert val_empty.status_code == 200
    assert val_empty.json()["valid"] is False
    codes = {i["code"] for i in val_empty.json()["issues"]}
    assert "EMPTY_HOOK" in codes
    assert "MIN_SCENES_NOT_MET" in codes

    approve_fail = await client.post(f"/api/projects/{project_id}/script/approve")
    assert approve_fail.status_code == 409
    assert approve_fail.json()["error"]["code"] == "CONFLICT_STATE_TRANSITION"

    # Save script with scene duration out of range -> invalid
    await client.put(
        f"/api/projects/{project_id}/script",
        headers={"X-Actor-Id": "editor-1"},
        json={
            "data": {
                "hook": "Great hook!",
                "caption": "Cap",
                "cta": "Subscribe",
                "scenes": [
                    _make_scene("sc_1", 1, duration_s=1.0),  # < 2.0 min range
                    _make_scene("sc_2", 2, duration_s=5.0),
                    _make_scene("sc_3", 3, duration_s=5.0),
                ],
            }
        },
    )
    val_range = await client.post(
        f"/internal/projects/{project_id}/script/validate",
        headers=internal_headers,
    )
    assert val_range.json()["valid"] is False
    assert any(i["code"] == "SCENE_DURATION_OUT_OF_RANGE" for i in val_range.json()["issues"])

    # Save valid 3 scenes (total 18s vs 45s target -> advisory warning, still valid=True)
    save_ok = await client.put(
        f"/api/projects/{project_id}/script",
        headers={"X-Actor-Id": "editor-1"},
        json={
            "data": {
                "hook": "Great hook!",
                "caption": "Cap",
                "cta": "Subscribe",
                "scenes": [
                    _make_scene("sc_1", 1, duration_s=6.0),
                    _make_scene("sc_2", 2, duration_s=6.0),
                    _make_scene("sc_3", 3, duration_s=6.0),
                ],
            }
        },
    )
    assert save_ok.status_code == 200
    assert save_ok.json()["created_by"] == "editor-1"
    assert save_ok.json()["version"] == 3

    val_ok = await client.post(
        f"/internal/projects/{project_id}/script/validate",
        headers=internal_headers,
    )
    assert val_ok.json()["valid"] is True
    assert any(i["code"] == "TARGET_DURATION_DEVIATION" for i in val_ok.json()["issues"])

    # Approve succeeds -> status script_approved
    approve_ok = await client.post(f"/api/projects/{project_id}/script/approve")
    assert approve_ok.status_code == 200
    detail = approve_ok.json()
    assert detail["project"]["status"] == "script_approved"
    assert detail["script"]["status"] == "approved"

    # Re-approving when already script_approved -> 409
    re_approve = await client.post(f"/api/projects/{project_id}/script/approve")
    assert re_approve.status_code == 409

    # Editing after approval creates draft v4 and transitions back to scripting
    re_edit = await client.put(
        f"/api/projects/{project_id}/script",
        json={
            "data": {
                "hook": "Updated hook!",
                "caption": "Cap",
                "cta": "Subscribe",
                "scenes": [
                    _make_scene("sc_1", 1, duration_s=6.0),
                    _make_scene("sc_2", 2, duration_s=6.0),
                    _make_scene("sc_3", 3, duration_s=6.0),
                ],
            }
        },
    )
    assert re_edit.status_code == 200
    assert re_edit.json()["version"] == 4
    assert re_edit.json()["status"] == "draft"

    proj_after = (await client.get(f"/api/projects/{project_id}")).json()
    assert proj_after["project"]["status"] == "scripting"


async def test_upsert_scene_validates_v2_query(
    client: AsyncClient, internal_headers: dict[str, str]
) -> None:
    project_id = await _create_project(client)

    # Enum error -> 422 with MVP-2-CONTRACT §4 detail shape
    enum_resp = await client.put(
        f"/internal/projects/{project_id}/script/scenes/sc_1",
        headers=internal_headers,
        json=_make_v2_scene("sc_1", 1, shot_type="close_shot"),
    )
    assert enum_resp.status_code == 422
    error = enum_resp.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    enum_detail = next(d for d in error["details"] if d["field"] == "footage_query.shot_type")
    assert enum_detail["reason"] == "ENUM"
    assert "close_up" in enum_detail["extra"]["allowed"]
    assert "message" in enum_detail["extra"]

    # NOT_ENGLISH visual -> 422
    vi_resp = await client.put(
        f"/internal/projects/{project_id}/script/scenes/sc_1",
        headers=internal_headers,
        json=_make_v2_scene("sc_1", 1, visual="Một người đang gõ máy tính"),
    )
    assert vi_resp.status_code == 422
    vi_details = vi_resp.json()["error"]["details"]
    assert any(d["reason"] == "NOT_ENGLISH" for d in vi_details)

    # VISUAL_LEN: too few words -> 422, while too-short strings fail schema before that.
    short_resp = await client.put(
        f"/internal/projects/{project_id}/script/scenes/sc_1",
        headers=internal_headers,
        json=_make_v2_scene("sc_1", 1, visual="Developer coding laptop"),
    )
    assert short_resp.status_code == 422
    short_details = short_resp.json()["error"]["details"]
    assert any(d["reason"] == "VISUAL_LEN" for d in short_details)

    # Valid v0.2 query is accepted
    ok_resp = await client.put(
        f"/internal/projects/{project_id}/script/scenes/sc_1",
        headers=internal_headers,
        json=_make_v2_scene("sc_1", 1, shot_type="close_up"),
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["scene"]["footage_query"]["schema_version"] == "0.2"

    # v0.1 queries keep working without v0.2 lint enforcement
    v0_resp = await client.put(
        f"/internal/projects/{project_id}/script/scenes/sc_2",
        headers=internal_headers,
        json=_make_scene("sc_2", 2),
    )
    assert v0_resp.status_code == 200
    assert v0_resp.json()["scene"]["footage_query"]["schema_version"] == "0.1"


async def test_save_script_rejects_invalid_v2_enum(
    client: AsyncClient,
) -> None:
    project_id = await _create_project(client, target_duration_s=30)

    save_resp = await client.put(
        f"/api/projects/{project_id}/script",
        json={
            "data": {
                "hook": "Great hook!",
                "caption": "Cap",
                "cta": "Subscribe",
                "scenes": [
                    _make_invalid_enum_scene("sc_1", 1),
                    _make_v2_scene("sc_2", 2, duration_s=6.0),
                    _make_v2_scene("sc_3", 3, duration_s=6.0),
                ],
            }
        },
    )
    assert save_resp.status_code == 422
    error = save_resp.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    detail = next(d for d in error["details"] if d["field"] == "scenes[0].footage_query.shot_type")
    assert detail["reason"] == "ENUM"
    assert "close_up" in detail["extra"]["allowed"]
    assert "message" in detail["extra"]


async def test_validate_script_checks_v2_queries(
    client: AsyncClient, internal_headers: dict[str, str]
) -> None:
    project_id = await _create_project(client, target_duration_s=30)

    save_resp = await client.put(
        f"/api/projects/{project_id}/script",
        json={
            "data": {
                "hook": "Great hook!",
                "caption": "Cap",
                "cta": "Subscribe",
                "scenes": [
                    _make_v2_scene("sc_1", 1, duration_s=6.0, visual="Một người đang gõ máy tính"),
                    _make_v2_scene("sc_2", 2, duration_s=6.0),
                    _make_v2_scene("sc_3", 3, duration_s=6.0),
                ],
            }
        },
    )
    assert save_resp.status_code == 200

    validation = await client.post(
        f"/internal/projects/{project_id}/script/validate",
        headers=internal_headers,
    )
    assert validation.status_code == 200
    body = validation.json()
    assert body["valid"] is False
    codes = {(i["path"], i["code"]) for i in body["issues"]}
    assert ("scenes[0].footage_query.visual", "NOT_ENGLISH") in codes


async def test_validate_script_includes_v2_warnings_without_blocking(
    client: AsyncClient, internal_headers: dict[str, str]
) -> None:
    project_id = await _create_project(client, target_duration_s=45)

    await client.put(
        f"/api/projects/{project_id}/script",
        json={
            "data": {
                "hook": "Great hook!",
                "caption": "Cap",
                "cta": "Subscribe",
                "scenes": [
                    _make_v2_scene("sc_1", 1, duration_s=6.0),
                    _make_v2_scene("sc_2", 2, duration_s=6.0),
                    _make_v2_scene("sc_3", 3, duration_s=6.0),
                ],
            }
        },
    )
    validation = await client.post(
        f"/internal/projects/{project_id}/script/validate",
        headers=internal_headers,
    )
    body = validation.json()
    assert body["valid"] is True


async def test_approve_script_triggers_verify_prefetch(
    client: AsyncClient,
    internal_headers: dict[str, str],
    fake_footage_client: FakeFootageClient,
) -> None:
    project_id = await _create_project(client, target_duration_s=45)
    await client.put(
        f"/api/projects/{project_id}/script",
        json={
            "data": {
                "hook": "Great hook!",
                "caption": "Cap",
                "cta": "Subscribe",
                "scenes": [
                    _make_v2_scene("sc_1", 1, duration_s=6.0),
                    _make_scene("sc_2", 2, duration_s=6.0),
                    _make_scene("sc_3", 3, duration_s=6.0),
                ],
            }
        },
    )

    approve = await client.post(f"/api/projects/{project_id}/script/approve")
    assert approve.status_code == 200
    assert approve.json()["project"]["status"] == "script_approved"

    assert len(fake_footage_client.search_batch_v2_calls) == 1
    prefetch = fake_footage_client.search_batch_v2_calls[0]
    assert prefetch.async_prefetch is True
    assert prefetch.assign is True
    assert prefetch.project_id == project_id
    assert [r.context.scene_id for r in prefetch.requests] == ["sc_1", "sc_2", "sc_3"]
    assert all(r.profile == "verify" for r in prefetch.requests)
    # v0.2 scene is kept; v0.1 scene is upgraded in memory for prefetch.
    assert prefetch.requests[0].query.schema_version == "0.2"


async def test_approve_script_survives_prefetch_failure(
    client: AsyncClient,
    internal_headers: dict[str, str],
    fake_footage_client: FakeFootageClient,
) -> None:
    project_id = await _create_project(client, target_duration_s=45)
    await client.put(
        f"/api/projects/{project_id}/script",
        json={
            "data": {
                "hook": "Great hook!",
                "caption": "Cap",
                "cta": "Subscribe",
                "scenes": [
                    _make_v2_scene("sc_1", 1, duration_s=6.0),
                    _make_v2_scene("sc_2", 2, duration_s=6.0),
                    _make_v2_scene("sc_3", 3, duration_s=6.0),
                ],
            }
        },
    )
    fake_footage_client.fail_search_batch_v2 = True

    approve = await client.post(f"/api/projects/{project_id}/script/approve")
    assert approve.status_code == 200
    assert approve.json()["project"]["status"] == "script_approved"
