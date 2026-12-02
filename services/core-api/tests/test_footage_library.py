import json

from httpx import AsyncClient

from tests.conftest import FakeFootageClient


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
        data={
            "metadata": json.dumps(
                {
                    "title": "Valid title",
                    "description": "Valid description for clip",
                    "tags": ["test"],
                }
            )
        },
    )
    assert empty_upload.status_code == 422

    # Valid upload -> 202
    ok_upload = await client.post(
        "/api/footage",
        files={"file": ("clip.mp4", b"fake-video-bytes", "video/mp4")},
        data={
            "metadata": json.dumps(
                {
                    "title": "Sunset drone shot",
                    "description": "Aerial drone view of city sunset",
                    "tags": ["drone", "sunset"],
                }
            )
        },
    )
    assert ok_upload.status_code == 202
    uploaded = ok_upload.json()
    assert uploaded["id"] == "ft_uploaded_1"
    assert uploaded["status"] == "processing"
    assert fake_footage_client.last_upload is not None
    assert fake_footage_client.last_upload["filename"] == "clip.mp4"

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
