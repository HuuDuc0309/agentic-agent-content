import io

import httpx
import pytest

from footage_service.errors import AppError
from footage_service.s3 import S3Storage, extract_file_extension, parse_s3_uri


def test_parse_s3_uri_valid() -> None:
    assert parse_s3_uri("s3://footage-proxy/ft_01/proxy.mp4") == (
        "footage-proxy",
        "ft_01/proxy.mp4",
    )
    assert parse_s3_uri("s3://footage-thumb///ft_01/thumb.jpg") == (
        "footage-thumb",
        "ft_01/thumb.jpg",
    )


@pytest.mark.parametrize(
    "bad_uri",
    [
        "http://localhost:9000/footage-proxy/a.mp4",
        "s3://footage-proxy",
        "s3://footage-proxy/",
        "s3:///only-key.mp4",
        "",
    ],
)
def test_parse_s3_uri_invalid_raises_validation_error(bad_uri: str) -> None:
    with pytest.raises(AppError) as exc_info:
        parse_s3_uri(bad_uri)
    assert exc_info.value.status_code == 422
    assert exc_info.value.code.value == "VALIDATION_ERROR"


def test_extract_file_extension() -> None:
    assert extract_file_extension("clip.MOV") == "mov"
    assert extract_file_extension("video.mp4") == "mp4"
    assert extract_file_extension("no_ext") == "mp4"
    assert extract_file_extension(None) == "mp4"


@pytest.mark.asyncio
async def test_s3_uses_internal_for_upload_and_public_for_presign(
    fake_s3: S3Storage,
) -> None:
    await fake_s3.upload_raw("ft_1/raw.mp4", io.BytesIO(b"video-data"), content_type="video/mp4")
    fake_s3._internal_client.upload_fileobj.assert_called_once()

    url = fake_s3.presign_uri("s3://footage-proxy/ft_1/proxy.mp4")
    assert url.startswith("http://localhost:9000/footage-proxy/ft_1/proxy.mp4?")
    assert "X-Amz-Signature=" in url


@pytest.mark.asyncio
async def test_presign_endpoint_returns_urls(
    client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> None:
    resp = await client.post(
        "/internal/footage/presign",
        headers=auth_headers,
        json={
            "s3_uris": [
                "s3://footage-proxy/ft_1/proxy.mp4",
                "s3://footage-proxy/mock/placeholder.mp4",
            ]
        },
    )
    assert resp.status_code == 200
    urls = resp.json()["urls"]
    assert urls["s3://footage-proxy/ft_1/proxy.mp4"].startswith(
        "http://localhost:9000/footage-proxy/ft_1/proxy.mp4?"
    )
    assert urls["s3://footage-proxy/mock/placeholder.mp4"].startswith(
        "http://localhost:9000/footage-proxy/mock/placeholder.mp4?"
    )


@pytest.mark.asyncio
async def test_presign_endpoint_rejects_invalid_s3_uri(
    client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> None:
    resp = await client.post(
        "/internal/footage/presign",
        headers=auth_headers,
        json={"s3_uris": ["https://example.com/not-s3.mp4"]},
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "VALIDATION_ERROR"
