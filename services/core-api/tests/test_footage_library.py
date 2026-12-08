import json

from httpx import AsyncClient

from tests.conftest import FakeFootageClient

V0_METADATA = {
    "title": "Sunset drone shot",
    "description": "Aerial drone view of city sunset",
    "tags": ["drone", "sunset"],
}

V2_DESCRIPTOR = {
    "schema_version": "0.2",
    "canonical": {
        "visual": "Aerial drone shot flying over a coastal city at sunset.",
        "subjects": ["city", "coastline"],
        "actions": ["flying"],
        "setting": "coastal city at sunset",
        "keywords": ["aerial", "sunset", "coastline"],
    },
    "original": {
        "lang": "en",
        "title": "Sunset drone shot",
        "visual": "Drone view of the coast at golden hour",
        "summary": "Coastal sunset aerial",
        "keywords": ["drone", "sunset"],
    },
    "shot_type": "aerial",
    "mood": "warm",
    "topic_tags": ["travel"],
}


async def test_footage_library_proxy_endpoints(
    client: AsyncClient, fake_footage_client: FakeFootageClient
) -> None:
    # List all
    list_resp = await client.get("/api/footage")
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 2

    # Filter by status=ready
    ready_resp = await client.get("/api/footage?status=ready")
    assert ready_resp.status_code == 200
    assert ready_resp.json()["total"] == 1

    # Upload invalid metadata JSON -> 422
    bad_upload = await client.post(
        "/api/footage",
        files={"file": ("clip.mp4", b"fake-video-bytes", "video/mp4")},
        data={"metadata": json.dumps({"title": "X"})},  # missing description / too short
    )
    assert bad_upload.status_code == 422
    assert bad_upload.json()["error"]["code"] == "VALIDATION_ERROR"

    # Empty file -> 422
    empty_upload = await client.post(
        "/api/footage",
        files={"file": ("clip.mp4", b"", "video/mp4")},
        data={"metadata": json.dumps(V0_METADATA)},
    )
    assert empty_upload.status_code == 422

    # Valid v0.1 upload -> 202
    ok_upload = await client.post(
        "/api/footage",
        files={"file": ("clip.mp4", b"fake-video-bytes", "video/mp4")},
        data={"metadata": json.dumps(V0_METADATA)},
    )
    assert ok_upload.status_code == 202
    uploaded = ok_upload.json()
    assert uploaded["id"] == "ft_uploaded_1"
    assert uploaded["status"] == "processing"
    assert fake_footage_client.last_upload is not None
    assert fake_footage_client.last_upload["filename"] == "clip.mp4"
    assert fake_footage_client.last_upload["payload_type"] == "FootageMetadataV0"

    # Get single
    get_resp = await client.get("/api/footage/ft_ready_1")
    assert get_resp.status_code == 200
    assert get_resp.json()["id"] == "ft_ready_1"

    # Patch metadata
    patch_resp = await client.patch(
        "/api/footage/ft_ready_1",
        json={"title": "Updated Coffee Pour", "tags": ["coffee", "espresso"]},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["metadata"]["title"] == "Updated Coffee Pour"

    # Search library
    search_resp = await client.post(
        "/api/footage/search",
        json={
            "query": {"visual": "Coffee pour in morning light", "keywords": ["coffee"]},
            "top_k": 5,
        },
    )
    assert search_resp.status_code == 200
    assert search_resp.json()["scene_id"] == "library-search"
    assert len(search_resp.json()["candidates"]) == 1


async def test_upload_accepts_descriptor_v2(
    client: AsyncClient, fake_footage_client: FakeFootageClient
) -> None:
    response = await client.post(
        "/api/footage",
        files={"file": ("clip.mp4", b"fake-video-bytes", "video/mp4")},
        data={"metadata": json.dumps(V2_DESCRIPTOR)},
    )
    assert response.status_code == 202
    body = response.json()
    assert body["descriptor"]["schema_version"] == "0.2"
    assert body["descriptor"]["shot_type"] == "aerial"
    assert fake_footage_client.last_upload is not None
    assert fake_footage_client.last_upload["payload_type"] == "FootageDescriptorV2"


async def test_list_proxies_new_filters(
    client: AsyncClient, fake_footage_client: FakeFootageClient
) -> None:
    response = await client.get(
        "/api/footage",
        params={
            "index_status": "indexed",
            "needs_review": "true",
            "metadata_suspect": "false",
            "completeness_lt": 60,
            "shot_type": "aerial",
            "mood": "warm",
            "topic_tag": "travel",
            "limit": 10,
            "offset": 5,
        },
    )
    assert response.status_code == 200
    params = fake_footage_client.last_list_params
    assert params is not None
    assert params["index_status"].value == "indexed"
    assert params["needs_review"] is True
    assert params["metadata_suspect"] is False
    assert params["completeness_lt"] == 60
    assert params["shot_type"].value == "aerial"
    assert params["mood"].value == "warm"
    assert params["topic_tag"] == "travel"
    assert params["limit"] == 10
    assert params["offset"] == 5


async def test_list_rejects_invalid_enum_filter(client: AsyncClient) -> None:
    response = await client.get("/api/footage?index_status=not_a_status")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_descriptor_roundtrip(
    client: AsyncClient, fake_footage_client: FakeFootageClient
) -> None:
    # GET falls back to a descriptor built from stored v0.1 metadata.
    get_resp = await client.get("/api/footage/ft_ready_1/descriptor")
    assert get_resp.status_code == 200
    assert get_resp.json()["schema_version"] == "0.2"

    # PUT with a v0.2 descriptor stores it verbatim.
    put_resp = await client.put("/api/footage/ft_ready_1/descriptor", json=V2_DESCRIPTOR)
    assert put_resp.status_code == 200
    assert put_resp.json()["descriptor"]["shot_type"] == "aerial"
    assert fake_footage_client.last_descriptor_put is not None
    assert fake_footage_client.last_descriptor_put[1].schema_version == "0.2"

    # PUT with v0.1 metadata is upgraded to a v0.2 descriptor before proxying.
    put_v0 = await client.put("/api/footage/ft_ready_1/descriptor", json=V0_METADATA)
    assert put_v0.status_code == 200
    assert fake_footage_client.last_descriptor_put is not None
    assert fake_footage_client.last_descriptor_put[1].schema_version == "0.2"

    # Descriptor now reflects the last PUT.
    after_resp = await client.get("/api/footage/ft_ready_1/descriptor")
    assert after_resp.status_code == 200
    assert after_resp.json()["schema_version"] == "0.2"


async def test_canonicalize_returns_preview(
    client: AsyncClient, fake_footage_client: FakeFootageClient
) -> None:
    response = await client.post(
        "/api/footage/ft_ready_1/canonicalize",
        json={
            "original": {
                "lang": "vi",
                "title": "Cà phê buổi sáng",
                "visual": "Rót cà phê đen vào buổi sáng",
                "keywords": ["cà phê", "buổi sáng"],
            },
            "topic_tags": ["coffee"],
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["canonical_source"] == "auto_translated"
    assert body["canonical"]["keywords"]


async def test_reindex_trigger_and_poll(
    client: AsyncClient, fake_footage_client: FakeFootageClient
) -> None:
    trigger = await client.post("/api/footage/reindex", json={"scope": "stale"})
    assert trigger.status_code == 202
    run_id = trigger.json()["run_id"]
    assert trigger.json()["scope"] == {"scope": "stale", "footage_ids": []}

    poll = await client.get(f"/api/footage/reindex/{run_id}")
    assert poll.status_code == 200
    assert poll.json()["run_id"] == run_id
    assert poll.json()["total"] == 2

    missing = await client.get("/api/footage/reindex/ridx_missing")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOT_FOUND"