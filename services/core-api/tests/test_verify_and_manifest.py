from httpx import AsyncClient

from tests.conftest import FakeFootageClient


async def _setup_approved_script_project(client: AsyncClient) -> str:
    topic_id = (
        await client.post(
            "/api/topics",
            json={
                "name": "Product Demo",
                "config": {
                    "writing_skill": "Short demo",
                    "scene_rules": {
                        "min_scenes": 2,
                        "max_scenes": 6,
                        "scene_duration_range_s": [2.0, 15.0],
                    },
                },
            },
        )
    ).json()["id"]

    project_id = (
        await client.post(
            "/api/projects",
            json={"name": "Espresso Demo", "topic_id": topic_id, "params": {}},
        )
    ).json()["project"]["id"]

    await client.put(
        f"/api/projects/{project_id}/script",
        json={
            "data": {
                "hook": "Watch this espresso extraction!",
                "caption": "Morning espresso",
                "cta": "Try today",
                "scenes": [
                    {
                        "scene_id": "sc_1",
                        "order": 1,
                        "role": "hook",
                        "narration": "Freshly ground beans",
                        "on_screen_text": "Step 1",
                        "est_duration_s": 4.0,
                        "footage_query": {
                            "visual": "Close up pouring coffee",
                            "keywords": ["coffee"],
                        },
                    },
                    {
                        "scene_id": "sc_2",
                        "order": 2,
                        "role": "cta",
                        "narration": "Taste the crema",
                        "on_screen_text": "Step 2",
                        "est_duration_s": 5.0,
                        "footage_query": {
                            "visual": "Steaming cup on wooden table",
                            "keywords": ["cup"],
                        },
                    },
                ],
            }
        },
    )
    approve = await client.post(f"/api/projects/{project_id}/script/approve")
    assert approve.status_code == 200
    return project_id


async def test_verify_footage_flow_and_manifest_generation(
    client: AsyncClient, fake_footage_client: FakeFootageClient
) -> None:
    project_id = await _setup_approved_script_project(client)

    # Cannot approve footage before entering footage_review
    early_approve = await client.post(f"/api/projects/{project_id}/footage/approve")
    assert early_approve.status_code == 409

    # Batch search transitions script_approved -> footage_review
    batch_resp = await client.post(
        f"/api/projects/{project_id}/footage/search-batch",
        json={"top_k": 3},
    )
    assert batch_resp.status_code == 200
    assert len(batch_resp.json()["results"]) == 2
    proj = (await client.get(f"/api/projects/{project_id}")).json()["project"]
    assert proj["status"] == "footage_review"

    # Single scene search
    single_resp = await client.post(
        f"/api/projects/{project_id}/scenes/sc_1/search",
        json={
            "query": {"visual": "Coffee pour slow motion", "keywords": ["coffee"]},
            "top_k": 2,
        },
    )
    assert single_resp.status_code == 200
    assert single_resp.json()["scene_id"] == "sc_1"

    # Selecting processing footage -> 409
    proc_sel = await client.put(
        f"/api/projects/{project_id}/scenes/sc_1/selection",
        json={
            "selection_source": "library",
            "footage_id": "ft_processing_1",
            "in_s": 0.0,
            "out_s": 3.0,
        },
    )
    assert proc_sel.status_code == 409

    # Selecting out_s > duration_s (12.0s) -> 422
    too_long_sel = await client.put(
        f"/api/projects/{project_id}/scenes/sc_1/selection",
        json={
            "selection_source": "library",
            "footage_id": "ft_ready_1",
            "in_s": 0.0,
            "out_s": 15.0,
        },
    )
    assert too_long_sel.status_code == 422
    assert too_long_sel.json()["error"]["details"][0]["reason"] == "OUT_S_EXCEEDS_DURATION"

    # Valid library selection for sc_1
    sel_1 = await client.put(
        f"/api/projects/{project_id}/scenes/sc_1/selection",
        json={
            "selection_source": "library",
            "footage_id": "ft_ready_1",
            "in_s": 0.5,
            "out_s": 4.5,
        },
    )
    assert sel_1.status_code == 200
    assert sel_1.json()["asset_uri"] == "s3://footage-proxy/ft_ready_1/proxy.mp4"

    # Approving with sc_2 missing -> 409 with MISSING_FOOTAGE_SELECTION
    partial_approve = await client.post(f"/api/projects/{project_id}/footage/approve")
    assert partial_approve.status_code == 409
    err = partial_approve.json()["error"]
    assert err["code"] == "CONFLICT_STATE_TRANSITION"
    assert err["details"][0]["reason"] == "MISSING_FOOTAGE_SELECTION"
    assert err["details"][0]["extra"]["scene_id"] == "sc_2"

    # Mock AI gen for sc_2
    mock_sel = await client.post(
        f"/api/projects/{project_id}/scenes/sc_2/ai-gen-mock",
    )
    assert mock_sel.status_code == 200
    assert mock_sel.json()["selection_source"] == "mock"
    assert mock_sel.json()["asset_uri"] == "s3://footage-proxy/mock/placeholder.mp4"
    assert mock_sel.json()["out_s"] == 5.0

    # List project footage
    list_sf = await client.get(f"/api/projects/{project_id}/footage")
    assert list_sf.status_code == 200
    assert len(list_sf.json()) == 2

    # Approve footage -> ProductionManifest + presigned playable_urls
    approve_resp = await client.post(f"/api/projects/{project_id}/footage/approve")
    assert approve_resp.status_code == 200
    manifest_dto = approve_resp.json()
    assert manifest_dto["script_version"] == 2
    assert len(manifest_dto["data"]["scenes"]) == 2
    assert manifest_dto["playable_urls"]["sc_1"].startswith(
        "http://localhost:9000/presigned/footage-proxy/ft_ready_1/proxy.mp4"
    )
    assert manifest_dto["playable_urls"]["sc_2"].startswith(
        "http://localhost:9000/presigned/footage-proxy/mock/placeholder.mp4"
    )

    # Project is now footage_approved and script cannot be mutated
    proj_after = (await client.get(f"/api/projects/{project_id}")).json()["project"]
    assert proj_after["status"] == "footage_approved"

    locked_edit = await client.put(
        f"/api/projects/{project_id}/script",
        json={"data": {"hook": "Nope", "scenes": []}},
    )
    assert locked_edit.status_code == 409

    # GET manifest returns persisted manifest with fresh presigned URLs
    get_manifest = await client.get(f"/api/projects/{project_id}/manifest")
    assert get_manifest.status_code == 200
    assert get_manifest.json()["id"] == manifest_dto["id"]
    assert len(fake_footage_client.presign_calls) == 2
