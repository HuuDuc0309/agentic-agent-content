import json
from typing import Any

import httpx
import pytest
from contracts.api import FootageVocabulary, PrefetchStatusResponse
from httpx import ASGITransport, AsyncClient

from core_api.clients import FootageServiceClient, get_footage_client
from core_api.config import Settings, get_settings
from core_api.main import create_app
from tests.conftest import TEST_INTERNAL_TOKEN, FakeFootageClient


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


async def _enter_footage_review(client: AsyncClient, project_id: str) -> None:
    resp = await client.post(
        f"/api/projects/{project_id}/footage/search-batch", json={"top_k": 3}
    )
    assert resp.status_code == 200


async def test_verify_scene_search_uses_db_context_and_profile(
    client: AsyncClient, fake_footage_client: FakeFootageClient
) -> None:
    project_id = await _setup_approved_script_project(client)
    fake_footage_client.search_v2_calls.clear()

    resp = await client.post(
        f"/api/projects/{project_id}/scenes/sc_1/footage/search",
        json={
            "mode": "free_text",
            "text": "coffee pouring close up",
            "profile": "manual",
            "top_k": 3,
        },
    )
    assert resp.status_code == 200
    assert resp.json()["coverage"] == "good"

    assert len(fake_footage_client.search_v2_calls) == 1
    forwarded = fake_footage_client.search_v2_calls[0]
    assert forwarded.profile == "verify"
    assert forwarded.mode == "free_text"
    assert forwarded.text == "coffee pouring close up"
    assert forwarded.context.project_id == project_id
    assert forwarded.context.scene_id == "sc_1"
    assert forwarded.context.topic_id is not None
    assert forwarded.context.narration == "Freshly ground beans"
    assert forwarded.context.est_duration_s == 4.0
    assert forwarded.context.aspect_ratio == "9:16"


async def test_verify_scene_search_structured_defaults_to_scene_query(
    client: AsyncClient, fake_footage_client: FakeFootageClient
) -> None:
    project_id = await _setup_approved_script_project(client)
    fake_footage_client.search_v2_calls.clear()

    resp = await client.post(
        f"/api/projects/{project_id}/scenes/sc_2/footage/search",
        json={"mode": "structured"},
    )
    assert resp.status_code == 200
    forwarded = fake_footage_client.search_v2_calls[0]
    assert forwarded.query is not None
    assert "Steaming cup" in forwarded.query.visual
    assert forwarded.context.scene_id == "sc_2"


async def test_verify_scene_search_unknown_scene_returns_404(
    client: AsyncClient,
) -> None:
    project_id = await _setup_approved_script_project(client)
    resp = await client.post(
        f"/api/projects/{project_id}/scenes/sc_missing/footage/search",
        json={"mode": "free_text", "text": "anything"},
    )
    assert resp.status_code == 404


async def test_prefetch_probe_returns_sync_200(
    client: AsyncClient, fake_footage_client: FakeFootageClient
) -> None:
    project_id = await _setup_approved_script_project(client)
    fake_footage_client.search_batch_v2_calls.clear()

    resp = await client.post(
        f"/api/projects/{project_id}/footage/prefetch", json={"profile": "probe"}
    )
    assert resp.status_code == 200
    assert resp.json()["accepted"] is False

    assert len(fake_footage_client.search_batch_v2_calls) == 1
    req = fake_footage_client.search_batch_v2_calls[0]
    assert req.async_prefetch is False
    assert req.project_id == project_id
    assert {r.profile for r in req.requests} == {"probe"}
    assert [r.context.scene_id for r in req.requests] == ["sc_1", "sc_2"]

    # probe must not move the project into footage_review
    proj = (await client.get(f"/api/projects/{project_id}")).json()["project"]
    assert proj["status"] == "script_approved"


async def test_prefetch_verify_returns_async_202(
    client: AsyncClient, fake_footage_client: FakeFootageClient
) -> None:
    project_id = await _setup_approved_script_project(client)
    fake_footage_client.search_batch_v2_calls.clear()

    resp = await client.post(
        f"/api/projects/{project_id}/footage/prefetch", json={"profile": "verify"}
    )
    assert resp.status_code == 202
    assert resp.json()["accepted"] is True

    assert len(fake_footage_client.search_batch_v2_calls) == 1
    req = fake_footage_client.search_batch_v2_calls[0]
    assert req.async_prefetch is True
    assert req.assign is True
    assert {r.profile for r in req.requests} == {"verify"}

    proj = (await client.get(f"/api/projects/{project_id}")).json()["project"]
    assert proj["status"] == "footage_review"


async def test_prefetch_rejects_unknown_profile(client: AsyncClient) -> None:
    project_id = await _setup_approved_script_project(client)
    resp = await client.post(
        f"/api/projects/{project_id}/footage/prefetch", json={"profile": "bogus"}
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_candidates_passthrough(
    client: AsyncClient, fake_footage_client: FakeFootageClient
) -> None:
    project_id = await _setup_approved_script_project(client)
    fake_footage_client.next_prefetch_status = PrefetchStatusResponse(
        project_id=project_id,
        script_version=1,
        ready=True,
        total_scenes=2,
        completed_scenes=2,
        current_index_epoch=3,
        results_index_epoch=3,
    )

    resp = await client.get(f"/api/projects/{project_id}/footage/candidates")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ready"] is True
    assert body["completed_scenes"] == 2
    assert body["current_index_epoch"] == 3
    proj = (await client.get(f"/api/projects/{project_id}")).json()["project"]
    assert fake_footage_client.prefetch_status_calls == [
        (project_id, proj["current_script_version"])
    ]


@pytest.mark.parametrize(
    ("payload", "expected_kind", "expected_mode"),
    [
        (
            {"selected_rank": 1, "selection_via": "structured"},
            "top1_pick",
            "structured",
        ),
        (
            {"selected_rank": 3, "selection_via": "structured"},
            "non_top1_pick",
            "structured",
        ),
        (
            {"selected_rank": 2, "selection_via": "free_text"},
            "manual_pick",
            "free_text",
        ),
    ],
)
async def test_select_persists_snapshot_and_sends_feedback(
    client: AsyncClient,
    fake_footage_client: FakeFootageClient,
    payload: dict[str, Any],
    expected_kind: str,
    expected_mode: str,
) -> None:
    project_id = await _setup_approved_script_project(client)
    await _enter_footage_review(client, project_id)
    fake_footage_client.feedback_calls.clear()

    snapshot = {"query": {"visual": "coffee"}, "top5": ["ft_ready_1"], "coverage": "good"}
    resp = await client.post(
        f"/api/projects/{project_id}/scenes/sc_1/footage/select",
        json={
            "selection_source": "library",
            "footage_id": "ft_ready_1",
            "in_s": 0.5,
            "out_s": 4.5,
            "search_request_id": "req_abc",
            "search_snapshot": snapshot,
            **payload,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["selected_rank"] == payload["selected_rank"]
    assert body["selection_via"] == payload["selection_via"]
    assert body["search_request_id"] == "req_abc"
    assert body["search_snapshot"] == snapshot

    assert len(fake_footage_client.feedback_calls) == 1
    feedback = fake_footage_client.feedback_calls[0]
    assert feedback.feedback_type == expected_kind
    assert feedback.mode == expected_mode
    assert feedback.request_id == "req_abc"
    assert feedback.project_id == project_id
    assert feedback.scene_id == "sc_1"
    assert feedback.chosen_footage_id == "ft_ready_1"
    assert feedback.rank_of_chosen == payload["selected_rank"]


async def test_select_without_request_id_sends_no_feedback(
    client: AsyncClient, fake_footage_client: FakeFootageClient
) -> None:
    project_id = await _setup_approved_script_project(client)
    await _enter_footage_review(client, project_id)
    fake_footage_client.feedback_calls.clear()

    resp = await client.put(
        f"/api/projects/{project_id}/scenes/sc_1/selection",
        json={
            "selection_source": "library",
            "footage_id": "ft_ready_1",
            "in_s": 0.0,
            "out_s": 3.0,
        },
    )
    assert resp.status_code == 200
    assert resp.json()["search_request_id"] is None
    assert fake_footage_client.feedback_calls == []


async def test_selection_alias_matches_select_endpoint(
    client: AsyncClient, fake_footage_client: FakeFootageClient
) -> None:
    project_id = await _setup_approved_script_project(client)
    await _enter_footage_review(client, project_id)

    resp = await client.put(
        f"/api/projects/{project_id}/scenes/sc_1/selection",
        json={
            "selection_source": "library",
            "footage_id": "ft_ready_1",
            "in_s": 0.0,
            "out_s": 3.0,
            "selected_rank": 1,
        },
    )
    assert resp.status_code == 200
    assert resp.json()["selected_rank"] == 1


async def test_approve_increments_usage_for_library_clips_only(
    client: AsyncClient, fake_footage_client: FakeFootageClient
) -> None:
    project_id = await _setup_approved_script_project(client)
    await _enter_footage_review(client, project_id)
    fake_footage_client.usage_increment_calls.clear()

    await client.post(
        f"/api/projects/{project_id}/scenes/sc_1/footage/select",
        json={
            "selection_source": "library",
            "footage_id": "ft_ready_1",
            "in_s": 0.0,
            "out_s": 3.0,
        },
    )
    await client.post(f"/api/projects/{project_id}/scenes/sc_2/ai-gen-mock")

    approve = await client.post(f"/api/projects/{project_id}/footage/approve")
    assert approve.status_code == 200
    assert len(fake_footage_client.usage_increment_calls) == 1
    assert fake_footage_client.usage_increment_calls[0].footage_ids == ["ft_ready_1"]


async def test_approve_tolerates_usage_increment_failure(
    client: AsyncClient, fake_footage_client: FakeFootageClient
) -> None:
    project_id = await _setup_approved_script_project(client)
    await _enter_footage_review(client, project_id)

    await client.post(
        f"/api/projects/{project_id}/scenes/sc_1/footage/select",
        json={
            "selection_source": "library",
            "footage_id": "ft_ready_1",
            "in_s": 0.0,
            "out_s": 3.0,
        },
    )
    await client.post(f"/api/projects/{project_id}/scenes/sc_2/ai-gen-mock")
    fake_footage_client.fail_usage_increment = True

    approve = await client.post(f"/api/projects/{project_id}/footage/approve")
    assert approve.status_code == 200
    proj = (await client.get(f"/api/projects/{project_id}")).json()["project"]
    assert proj["status"] == "footage_approved"


# --- Library routes proxied through a real FootageServiceClient (httpx.MockTransport) ---

def _mock_library_client(
    handler: Any,
) -> tuple[FootageServiceClient, Settings]:
    settings = Settings(
        database_url="sqlite+aiosqlite:///:memory:",
        internal_service_token=TEST_INTERNAL_TOKEN,
        footage_service_url="http://footage-service:8002",
    )
    client = FootageServiceClient(settings, transport=httpx.MockTransport(handler))
    return client, settings


def _library_app_client(footage_client: FootageServiceClient, settings: Settings) -> AsyncClient:
    app = create_app()
    app.dependency_overrides[get_footage_client] = lambda: footage_client
    app.dependency_overrides[get_settings] = lambda: settings
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")


async def test_library_search_v2_forwards_to_footage_service() -> None:
    seen: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "schema_version": "0.2",
                "request_id": "req_v2",
                "coverage": "good",
                "latency_ms": 11,
            },
        )

    footage_client, settings = _mock_library_client(handler)
    async with _library_app_client(footage_client, settings) as client:
        resp = await client.post(
            "/api/footage/search",
            json={"mode": "free_text", "text": "coffee pour", "profile": "manual"},
        )

    assert resp.status_code == 200
    assert resp.json()["request_id"] == "req_v2"
    assert len(seen) == 1
    upstream = seen[0]
    assert upstream.url.path == "/internal/footage/search"
    assert upstream.headers["X-Internal-Service-Token"] == TEST_INTERNAL_TOKEN
    assert json.loads(upstream.content)["mode"] == "free_text"


async def test_library_search_v0_payload_uses_legacy_batch() -> None:
    seen: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={"results": [{"scene_id": "library-search", "coverage": "good"}]},
        )

    footage_client, settings = _mock_library_client(handler)
    async with _library_app_client(footage_client, settings) as client:
        resp = await client.post(
            "/api/footage/search",
            json={"query": {"visual": "coffee pour", "keywords": ["coffee"]}, "top_k": 3},
        )

    assert resp.status_code == 200
    assert resp.json()["scene_id"] == "library-search"
    assert len(seen) == 1
    assert seen[0].url.path == "/internal/footage/search"


async def test_library_vocabulary_and_feedback_proxy() -> None:
    seen: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/vocabulary"):
            return httpx.Response(
                200,
                json=FootageVocabulary(
                    vocab_version="v1", clip_count=2
                ).model_dump(mode="json"),
            )
        return httpx.Response(200, json={"id": "fb_9", "request_id": "req_1"})

    footage_client, settings = _mock_library_client(handler)
    async with _library_app_client(footage_client, settings) as client:
        vocab = await client.get("/api/footage/vocabulary", params={"limit_per_group": 5})
        feedback = await client.post(
            "/api/footage/feedback",
            json={
                "request_id": "req_1",
                "feedback_type": "top1_pick",
                "mode": "structured",
            },
        )

    assert vocab.status_code == 200
    assert vocab.json()["clip_count"] == 2
    assert feedback.status_code == 200
    assert feedback.json()["ok"] is True

    paths = [r.url.path for r in seen]
    assert "/internal/footage/vocabulary" in paths
    assert "/internal/footage/feedback" in paths
    vocab_req = next(r for r in seen if r.url.path.endswith("/vocabulary"))
    assert vocab_req.url.params["limit_per_group"] == "5"
