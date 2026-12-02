from __future__ import annotations

from unittest.mock import AsyncMock, patch

import aio_pika
import pytest
from contracts.api import FootageItemDTO
from contracts.enums import FootageStatus
from contracts.events import (
    MAX_INGEST_RETRIES,
    RMQ_DLX_MEDIA,
    RMQ_EXCHANGE_MEDIA,
    RMQ_QUEUE_FOOTAGE_INGEST,
    RMQ_QUEUE_FOOTAGE_INGEST_DLQ,
    RMQ_ROUTING_FOOTAGE_INGEST,
    RMQ_ROUTING_FOOTAGE_INGEST_DLQ,
)
from contracts.models import FootageMetadataV0
from media_worker.ffmpeg import MediaProcessingError
from media_worker.worker import RETRY_HEADER, declare_topology

from .conftest import IntegrationHarness, make_rmq_incoming_message


@pytest.mark.asyncio
async def test_media_worker_exhausted_retries_marks_footage_failed_and_nacks_to_dlq(
    integration_harness: IntegrationHarness,
) -> None:
    h = integration_harness

    # 1. Upload a corrupt clip through core-api -> footage-service
    meta = FootageMetadataV0(
        title="Corrupt Upload Clip",
        description="Intentionally corrupt bytes to trigger worker retries and DLQ",
        tags=["corrupt", "dlq"],
    )
    upload_resp = await h.core_client.post(
        "/api/footage",
        files={"file": ("corrupt.mp4", b"not-a-valid-mp4-stream", "video/mp4")},
        data={"metadata": meta.model_dump_json()},
    )
    assert upload_resp.status_code == 202, upload_resp.text
    uploaded = FootageItemDTO.model_validate(upload_resp.json())
    assert uploaded.status == FootageStatus.PROCESSING
    assert len(h.mq_publisher.published_jobs) == 1

    job = h.mq_publisher.published_jobs[0]
    raw_body = job.model_dump_json().encode("utf-8")

    # 2. Drive MediaIngestWorker across MAX_INGEST_RETRIES (0, 1, 2) + terminal failure (3)
    worker, exchange, worker_http = h.build_media_worker()
    try:
        with patch(
            "media_worker.worker.probe_video",
            AsyncMock(side_effect=MediaProcessingError("moov atom not found")),
        ):
            current_headers: dict[str, int] = {}

            # Retries 0 .. MAX_INGEST_RETRIES - 1 => republish with incremented x-retry-count & ack
            for expected_attempt in range(MAX_INGEST_RETRIES):
                msg = make_rmq_incoming_message(raw_body, headers=dict(current_headers))
                await worker.handle_message(msg)

                msg.ack.assert_awaited_once()
                msg.nack.assert_not_awaited()
                assert len(exchange.republished) == expected_attempt + 1

                republished_msg, routing_key = exchange.republished[-1]
                assert routing_key == RMQ_ROUTING_FOOTAGE_INGEST
                assert republished_msg.headers[RETRY_HEADER] == expected_attempt + 1
                current_headers = dict(republished_msg.headers)

                # DB status must remain 'processing' while retries remain
                check_resp = await h.core_client.get(f"/api/footage/{uploaded.id}")
                assert check_resp.status_code == 200
                assert check_resp.json()["status"] == "processing"

            # Terminal attempt (retry_count == MAX_INGEST_RETRIES) -> status='failed' & nack
            assert current_headers[RETRY_HEADER] == MAX_INGEST_RETRIES
            terminal_msg = make_rmq_incoming_message(raw_body, headers=dict(current_headers))
            await worker.handle_message(terminal_msg)

            terminal_msg.ack.assert_not_awaited()
            terminal_msg.nack.assert_awaited_once_with(requeue=False)
            # No further retry republish occurred
            assert len(exchange.republished) == MAX_INGEST_RETRIES
    finally:
        await worker_http.aclose()

    # 3. Verify footage-service updated footage.items.status to 'failed' (not stuck in 'processing')
    after_resp = await h.core_client.get(f"/api/footage/{uploaded.id}")
    assert after_resp.status_code == 200
    after_dto = FootageItemDTO.model_validate(after_resp.json())
    assert after_dto.status == FootageStatus.FAILED
    assert after_dto.proxy_key is None
    assert after_dto.thumbnail_key is None


@pytest.mark.asyncio
async def test_media_worker_declares_dlx_and_dlq_topology() -> None:
    media_ex = AsyncMock()
    dlx_ex = AsyncMock()
    dlq = AsyncMock()
    ingest_q = AsyncMock()

    channel = AsyncMock()
    channel.declare_exchange = AsyncMock(side_effect=[media_ex, dlx_ex])
    channel.declare_queue = AsyncMock(side_effect=[dlq, ingest_q])

    out_ex, out_q = await declare_topology(channel)
    assert out_ex is media_ex
    assert out_q is ingest_q

    channel.declare_exchange.assert_any_await(
        RMQ_EXCHANGE_MEDIA, aio_pika.ExchangeType.DIRECT, durable=True
    )
    channel.declare_exchange.assert_any_await(
        RMQ_DLX_MEDIA, aio_pika.ExchangeType.DIRECT, durable=True
    )
    channel.declare_queue.assert_any_await(RMQ_QUEUE_FOOTAGE_INGEST_DLQ, durable=True)
    channel.declare_queue.assert_any_await(
        RMQ_QUEUE_FOOTAGE_INGEST,
        durable=True,
        arguments={
            "x-dead-letter-exchange": RMQ_DLX_MEDIA,
            "x-dead-letter-routing-key": RMQ_ROUTING_FOOTAGE_INGEST_DLQ,
        },
    )
    dlq.bind.assert_awaited_once_with(dlx_ex, routing_key=RMQ_ROUTING_FOOTAGE_INGEST_DLQ)
    ingest_q.bind.assert_awaited_once_with(media_ex, routing_key=RMQ_ROUTING_FOOTAGE_INGEST)
