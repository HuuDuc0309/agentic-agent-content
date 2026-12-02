import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import aio_pika
import httpx
import pytest
from conftest import FakeAsyncSession, FakeMQPublisher
from contracts.enums import ErrorCode, FootageStatus, Orientation
from contracts.events import (
    RMQ_DLX_MEDIA,
    RMQ_EXCHANGE_MEDIA,
    RMQ_QUEUE_FOOTAGE_INGEST,
    RMQ_QUEUE_FOOTAGE_INGEST_DLQ,
    RMQ_ROUTING_FOOTAGE_INGEST,
    RMQ_ROUTING_FOOTAGE_INGEST_DLQ,
    FootageIngestJob,
)
from contracts.models import FootageMetadataV0

from footage_service.errors import AppError
from footage_service.models import FootageItem
from footage_service.mq import RabbitMQPublisher


@pytest.mark.asyncio
async def test_upload_footage_uploads_s3_inserts_db_and_publishes_rmq(
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    fake_db: FakeAsyncSession,
    fake_s3,
    fake_mq: FakeMQPublisher,
) -> None:
    meta = FootageMetadataV0(
        title="Đầu bếp xào rau",
        description="Cảnh quay cận chảo nóng trong bếp nhà hàng",
        summary="Cảnh bếp xào rau nhanh",
        tags=["bếp", "xào rau", "cooking"],
    )

    resp = await client.post(
        "/internal/footage",
        headers=auth_headers,
        files={"file": ("kitchen_clip.MOV", b"fake-video-bytes", "video/quicktime")},
        data={"metadata": meta.model_dump_json()},
    )

    assert resp.status_code == 202
    dto = resp.json()
    footage_id = dto["id"]
    assert footage_id.startswith("ft_")
    assert dto["status"] == "processing"
    assert dto["raw_key"] == f"{footage_id}/raw.mov"
    assert dto["metadata"]["title"] == "Đầu bếp xào rau"
    assert fake_db.committed is True
    assert footage_id in fake_db.items
    assert fake_s3._internal_client.upload_fileobj.called

    assert len(fake_mq.published_jobs) == 1
    job = fake_mq.published_jobs[0]
    assert job.footage_id == footage_id
    assert job.raw_s3_key == f"{footage_id}/raw.mov"
    assert job.callback_url == f"http://footage-service:8002/internal/footage/{footage_id}/ingest-result"


@pytest.mark.asyncio
async def test_upload_footage_rejects_invalid_metadata_and_empty_file(
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    bad_meta_resp = await client.post(
        "/internal/footage",
        headers=auth_headers,
        files={"file": ("clip.mp4", b"bytes", "video/mp4")},
        data={"metadata": json.dumps({"title": "a"})},
    )
    assert bad_meta_resp.status_code == 422
    assert bad_meta_resp.json()["error"]["code"] == "VALIDATION_ERROR"

    valid_meta = FootageMetadataV0(
        title="Valid clip",
        description="Valid description for empty file test",
    )
    empty_file_resp = await client.post(
        "/internal/footage",
        headers=auth_headers,
        files={"file": ("empty.mp4", b"", "video/mp4")},
        data={"metadata": valid_meta.model_dump_json()},
    )
    assert empty_file_resp.status_code == 422
    assert empty_file_resp.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.asyncio
async def test_upload_footage_rolls_back_db_and_deletes_s3_if_rmq_fails(
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    fake_db: FakeAsyncSession,
    fake_s3,
    fake_mq: FakeMQPublisher,
) -> None:
    fake_mq.fail_on_publish = AppError(
        code=ErrorCode.UPSTREAM_UNAVAILABLE,
        status_code=503,
        message="RabbitMQ down",
    )
    meta = FootageMetadataV0(
        title="Rollback test clip",
        description="Clip testing rollback when RabbitMQ fails",
    )

    resp = await client.post(
        "/internal/footage",
        headers=auth_headers,
        files={"file": ("clip.mp4", b"bytes", "video/mp4")},
        data={"metadata": meta.model_dump_json()},
    )

    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"
    assert fake_db.rolled_back is True
    assert len(fake_db.items) == 0
    fake_s3._internal_client.delete_object.assert_called_once()


@pytest.mark.asyncio
async def test_rabbitmq_publisher_declares_topology_and_publishes_persistent() -> None:
    mock_exchange = AsyncMock()
    mock_dlx = AsyncMock()
    mock_dlq = AsyncMock()
    mock_queue = AsyncMock()

    mock_channel = AsyncMock()
    mock_channel.is_closed = False
    mock_channel.declare_exchange = AsyncMock(side_effect=[mock_exchange, mock_dlx])
    mock_channel.declare_queue = AsyncMock(side_effect=[mock_dlq, mock_queue])

    mock_conn = MagicMock()
    mock_conn.is_closed = False
    mock_conn.channel = AsyncMock(return_value=mock_channel)
    mock_conn.close = AsyncMock()

    publisher = RabbitMQPublisher("amqp://guest:guest@localhost:5672/")
    job = FootageIngestJob(
        job_id="job_1",
        footage_id="ft_1",
        raw_s3_key="ft_1/raw.mp4",
        callback_url="http://footage-service:8002/internal/footage/ft_1/ingest-result",
    )

    with patch("footage_service.mq.aio_pika.connect_robust", AsyncMock(return_value=mock_conn)):
        await publisher.publish_ingest_job(job)

    mock_channel.declare_exchange.assert_any_call(
        RMQ_EXCHANGE_MEDIA, aio_pika.ExchangeType.DIRECT, durable=True
    )
    mock_channel.declare_exchange.assert_any_call(
        RMQ_DLX_MEDIA, aio_pika.ExchangeType.DIRECT, durable=True
    )
    mock_channel.declare_queue.assert_any_call(RMQ_QUEUE_FOOTAGE_INGEST_DLQ, durable=True)
    mock_channel.declare_queue.assert_any_call(
        RMQ_QUEUE_FOOTAGE_INGEST,
        durable=True,
        arguments={
            "x-dead-letter-exchange": RMQ_DLX_MEDIA,
            "x-dead-letter-routing-key": RMQ_ROUTING_FOOTAGE_INGEST_DLQ,
        },
    )
    mock_dlq.bind.assert_awaited_once_with(mock_dlx, routing_key=RMQ_ROUTING_FOOTAGE_INGEST_DLQ)
    mock_queue.bind.assert_awaited_once_with(mock_exchange, routing_key=RMQ_ROUTING_FOOTAGE_INGEST)

    mock_exchange.publish.assert_awaited_once()
    msg, kwargs = mock_exchange.publish.call_args.args[0], mock_exchange.publish.call_args.kwargs
    assert kwargs["routing_key"] == RMQ_ROUTING_FOOTAGE_INGEST
    assert msg.delivery_mode == aio_pika.DeliveryMode.PERSISTENT
    assert FootageIngestJob.model_validate_json(msg.body.decode("utf-8")) == job

    await publisher.close()


@pytest.mark.asyncio
async def test_ingest_result_callback_ready_and_failed(
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    fake_db: FakeAsyncSession,
) -> None:
    fake_db.add(
        FootageItem(
            id="ft_ready_test",
            status=FootageStatus.PROCESSING.value,
            raw_key="ft_ready_test/raw.mp4",
            metadata_json=FootageMetadataV0(
                title="Morning Coffee",
                description="Barista pouring latte art",
                tags=["coffee"],
            ).model_dump(),
            is_active=True,
            created_at=datetime.now(UTC),
        )
    )

    ready_resp = await client.patch(
        "/internal/footage/ft_ready_test/ingest-result",
        headers=auth_headers,
        json={
            "job_id": "job_1",
            "footage_id": "ft_ready_test",
            "status": "ready",
            "proxy_s3_key": "ft_ready_test/proxy.mp4",
            "thumbnail_s3_key": "ft_ready_test/thumb.jpg",
            "duration_s": 8.5,
            "width": 1080,
            "height": 1920,
            "orientation": Orientation.VERTICAL.value,
        },
    )
    assert ready_resp.status_code == 200
    body = ready_resp.json()
    assert body["status"] == "ready"
    assert body["proxy_key"] == "ft_ready_test/proxy.mp4"
    assert body["thumbnail_key"] == "ft_ready_test/thumb.jpg"
    assert body["duration_s"] == 8.5
    assert body["orientation"] == "vertical"
    assert body["proxy_url"].startswith("http://localhost:9000/footage-proxy/ft_ready_test/proxy.mp4?")
    assert body["thumbnail_url"].startswith(
        "http://localhost:9000/footage-thumb/ft_ready_test/thumb.jpg?"
    )

    # Failed callback test
    fake_db.add(
        FootageItem(
            id="ft_fail_test",
            status=FootageStatus.PROCESSING.value,
            raw_key="ft_fail_test/raw.mp4",
            metadata_json=FootageMetadataV0(
                title="Broken Clip",
                description="Corrupted mp4 upload",
            ).model_dump(),
            is_active=True,
            created_at=datetime.now(UTC),
        )
    )
    fail_resp = await client.patch(
        "/internal/footage/ft_fail_test/ingest-result",
        headers=auth_headers,
        json={
            "job_id": "job_2",
            "footage_id": "ft_fail_test",
            "status": "failed",
            "error": "ffmpeg exit code 1",
        },
    )
    assert fail_resp.status_code == 200
    assert fail_resp.json()["status"] == "failed"
    assert fail_resp.json()["proxy_url"] is None

    # Mismatched ID check
    mismatch_resp = await client.patch(
        "/internal/footage/ft_fail_test/ingest-result",
        headers=auth_headers,
        json={
            "job_id": "job_3",
            "footage_id": "ft_other",
            "status": "failed",
        },
    )
    assert mismatch_resp.status_code == 422
    assert mismatch_resp.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.asyncio
async def test_list_get_and_patch_footage(
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    fake_db: FakeAsyncSession,
) -> None:
    fake_db.add(
        FootageItem(
            id="ft_100",
            status=FootageStatus.READY.value,
            raw_key="ft_100/raw.mp4",
            proxy_key="ft_100/proxy.mp4",
            thumbnail_key="ft_100/thumb.jpg",
            duration_s=10.0,
            width=1080,
            height=1920,
            orientation=Orientation.VERTICAL.value,
            metadata_json=FootageMetadataV0(
                title="Old Title",
                description="Old description text",
                tags=["old"],
            ).model_dump(),
            is_active=True,
            created_at=datetime.now(UTC),
        )
    )

    list_resp = await client.get(
        "/internal/footage?status=ready&orientation=vertical",
        headers=auth_headers,
    )
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 1
    assert list_resp.json()["items"][0]["id"] == "ft_100"

    get_resp = await client.get("/internal/footage/ft_100", headers=auth_headers)
    assert get_resp.status_code == 200
    assert get_resp.json()["proxy_url"].startswith("http://localhost:9000/footage-proxy/")

    patch_resp = await client.patch(
        "/internal/footage/ft_100",
        headers=auth_headers,
        json={
            "title": "New Title Tiếng Việt",
            "tags": ["vietnam", "street"],
            "is_active": False,
        },
    )
    assert patch_resp.status_code == 200
    patched = patch_resp.json()
    assert patched["metadata"]["title"] == "New Title Tiếng Việt"
    assert patched["metadata"]["description"] == "Old description text"
    assert patched["metadata"]["tags"] == ["vietnam", "street"]
    assert patched["is_active"] is False
    assert fake_db.items["ft_100"].search_tsv is not None
