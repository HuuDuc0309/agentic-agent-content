"""Tests for the MVP 2 ``footage.index`` / ``footage.reindex`` consumers."""

import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import aio_pika
import httpx
import pytest
from contracts.events import (
    INDEX_RETRY_BACKOFFS_S,
    RMQ_DLX_MEDIA,
    RMQ_EXCHANGE_MEDIA,
    RMQ_QUEUE_FOOTAGE_INDEX,
    RMQ_QUEUE_FOOTAGE_INDEX_DLQ,
    RMQ_QUEUE_FOOTAGE_INGEST_DLQ,
    RMQ_QUEUE_FOOTAGE_REINDEX,
    RMQ_QUEUE_FOOTAGE_REINDEX_DLQ,
    RMQ_ROUTING_FOOTAGE_INDEX,
    RMQ_ROUTING_FOOTAGE_INDEX_DLQ,
    RMQ_ROUTING_FOOTAGE_REINDEX,
    RMQ_ROUTING_FOOTAGE_REINDEX_DLQ,
    FootageIndexJob,
    FootageReindexJob,
)

from media_worker.config import Settings
from media_worker.worker import FootageIndexWorker, declare_topology

BASE_URL = "http://footage-service:8002"


def _make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "internal_service_token": "secret-test-token",
        "temp_work_dir": tmp_path / "work",
        "footage_service_url": BASE_URL,
        # Fast backoffs so unit tests never actually sleep for minutes.
        "media_worker_index_retry_backoffs_s": [0.01, 0.02, 0.03],
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _make_message(body: bytes) -> MagicMock:
    msg = MagicMock()
    msg.body = body
    msg.headers = {}
    msg.content_type = "application/json"
    msg.ack = AsyncMock()
    msg.nack = AsyncMock()
    return msg


def _index_job(**overrides: Any) -> FootageIndexJob:
    payload: dict[str, Any] = {
        "job_id": "job_index_1",
        "footage_id": "ft_001",
        "descriptor_hash": "hash-abc",
        "contract_version": "0.2",
        "embedding_model": "text-embedding-3-large",
        "template_variant": "v2",
        "force": False,
    }
    payload.update(overrides)
    return FootageIndexJob(**payload)


def _reindex_job(**overrides: Any) -> FootageReindexJob:
    payload: dict[str, Any] = {
        "run_id": "re_123",
        "footage_id": "ft_002",
        "contract_version": "0.2",
        "embedding_model": "text-embedding-3-large",
        "template_variant": "v2",
    }
    payload.update(overrides)
    return FootageReindexJob(**payload)


class RecordingSleep:
    """Async sleep double that records requested delays without waiting."""

    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)


def _flaky_handler(
    failures: int,
    captured: list[httpx.Request],
    *,
    status_code: int = 503,
) -> Any:
    """Return a MockTransport handler that fails ``failures`` index POSTs, then succeeds.

    Only ``POST .../index`` calls count as failures so the terminal
    ``PATCH .../index-status`` callback still succeeds and can be asserted.
    """
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if request.method != "POST":
            return httpx.Response(200, json={"footage_id": "ft", "index_status": "failed"})
        calls["count"] += 1
        if calls["count"] <= failures:
            return httpx.Response(status_code, text="embedding upstream unavailable")
        return httpx.Response(200, json={"footage_id": "ft", "index_status": "indexed"})

    return handler


class TestIndexTopology:
    async def test_declares_index_and_reindex_queues_with_contract_arguments(self) -> None:
        media_ex = AsyncMock()
        dlx_ex = AsyncMock()
        queues = [AsyncMock() for _ in range(6)]

        channel = AsyncMock()
        channel.declare_exchange = AsyncMock(side_effect=[media_ex, dlx_ex])
        channel.declare_queue = AsyncMock(side_effect=queues)

        out_ex, out_ingest = await declare_topology(channel)

        assert out_ex is media_ex
        assert out_ingest is queues[1]

        channel.declare_exchange.assert_any_await(
            RMQ_EXCHANGE_MEDIA, aio_pika.ExchangeType.DIRECT, durable=True
        )
        channel.declare_exchange.assert_any_await(
            RMQ_DLX_MEDIA, aio_pika.ExchangeType.DIRECT, durable=True
        )

        for queue_name in (
            RMQ_QUEUE_FOOTAGE_INGEST_DLQ,
            RMQ_QUEUE_FOOTAGE_INDEX_DLQ,
            RMQ_QUEUE_FOOTAGE_REINDEX_DLQ,
        ):
            channel.declare_queue.assert_any_await(queue_name, durable=True)

        # Argument sets must mirror footage-service/mq.py exactly (only the two
        # dead-letter arguments, otherwise RabbitMQ raises PRECONDITION_FAILED).
        channel.declare_queue.assert_any_await(
            RMQ_QUEUE_FOOTAGE_INDEX,
            durable=True,
            arguments={
                "x-dead-letter-exchange": RMQ_DLX_MEDIA,
                "x-dead-letter-routing-key": RMQ_ROUTING_FOOTAGE_INDEX_DLQ,
            },
        )
        channel.declare_queue.assert_any_await(
            RMQ_QUEUE_FOOTAGE_REINDEX,
            durable=True,
            arguments={
                "x-dead-letter-exchange": RMQ_DLX_MEDIA,
                "x-dead-letter-routing-key": RMQ_ROUTING_FOOTAGE_REINDEX_DLQ,
            },
        )

        # Queue declaration order: ingest dlq, ingest, index dlq, index, reindex dlq, reindex
        queues[2].bind.assert_awaited_once_with(
            dlx_ex, routing_key=RMQ_ROUTING_FOOTAGE_INDEX_DLQ
        )
        queues[3].bind.assert_awaited_once_with(
            media_ex, routing_key=RMQ_ROUTING_FOOTAGE_INDEX
        )
        queues[4].bind.assert_awaited_once_with(
            dlx_ex, routing_key=RMQ_ROUTING_FOOTAGE_REINDEX_DLQ
        )
        queues[5].bind.assert_awaited_once_with(
            media_ex, routing_key=RMQ_ROUTING_FOOTAGE_REINDEX
        )


class TestIndexConsumer:
    async def test_success_posts_index_and_acks(self, tmp_path: Path) -> None:
        settings = _make_settings(tmp_path)
        job = _index_job()
        captured: list[httpx.Request] = []
        msg = _make_message(job.model_dump_json().encode("utf-8"))

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_flaky_handler(0, captured))
        ) as client:
            worker = FootageIndexWorker(settings=settings, http_client=client)
            await worker.handle_index_message(msg)

        msg.ack.assert_awaited_once()
        msg.nack.assert_not_awaited()

        assert len(captured) == 1
        req = captured[0]
        assert req.method == "POST"
        assert str(req.url).startswith(f"{BASE_URL}/internal/footage/ft_001/index")
        assert req.url.params["force"] == "false"
        assert "run_id" not in req.url.params
        assert req.headers["x-internal-service-token"] == "secret-test-token"
        assert req.headers["x-request-id"] == "job_index_1"

    async def test_success_forwards_force_true(self, tmp_path: Path) -> None:
        settings = _make_settings(tmp_path)
        job = _index_job(force=True)
        captured: list[httpx.Request] = []
        msg = _make_message(job.model_dump_json().encode("utf-8"))

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_flaky_handler(0, captured))
        ) as client:
            worker = FootageIndexWorker(settings=settings, http_client=client)
            await worker.handle_index_message(msg)

        msg.ack.assert_awaited_once()
        assert captured[0].url.params["force"] == "true"

    async def test_retries_with_contract_backoff_then_succeeds(self, tmp_path: Path) -> None:
        settings = _make_settings(tmp_path)
        job = _index_job()
        captured: list[httpx.Request] = []
        sleep = RecordingSleep()
        msg = _make_message(job.model_dump_json().encode("utf-8"))

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_flaky_handler(2, captured))
        ) as client:
            worker = FootageIndexWorker(
                settings=settings, http_client=client, sleep=sleep
            )
            await worker.handle_index_message(msg)

        # 3 attempts total, backoff only between them.
        assert len(captured) == 3
        assert sleep.delays == [0.01, 0.02]
        msg.ack.assert_awaited_once()
        msg.nack.assert_not_awaited()

    async def test_default_backoffs_match_contract(self, tmp_path: Path) -> None:
        settings = Settings(
            internal_service_token="secret-test-token",
            temp_work_dir=tmp_path / "work",
            footage_service_url=BASE_URL,
        )
        async with httpx.AsyncClient() as client:
            worker = FootageIndexWorker(settings=settings, http_client=client)
        assert worker.index_backoffs == list(INDEX_RETRY_BACKOFFS_S)
        assert worker.index_backoffs == [10, 60, 300]

    async def test_three_failures_patch_failed_then_nack_without_requeue(
        self, tmp_path: Path
    ) -> None:
        settings = _make_settings(tmp_path)
        job = _index_job()
        captured: list[httpx.Request] = []
        sleep = RecordingSleep()
        msg = _make_message(job.model_dump_json().encode("utf-8"))
        # Always fail: 3 index attempts + one terminal PATCH index-status.
        handler = _flaky_handler(99, captured)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            worker = FootageIndexWorker(
                settings=settings, http_client=client, sleep=sleep
            )
            await worker.handle_index_message(msg)

        assert sleep.delays == [0.01, 0.02, 0.03]

        index_requests = [r for r in captured if r.method == "POST"]
        patch_requests = [r for r in captured if r.method == "PATCH"]
        # 1 initial attempt + 3 retries (contract "3 lần" retry).
        assert len(index_requests) == 4
        assert len(patch_requests) == 1

        patch = patch_requests[0]
        assert str(patch.url) == f"{BASE_URL}/internal/footage/ft_001/index-status"
        assert "run_id" not in patch.url.params
        assert patch.headers["x-internal-service-token"] == "secret-test-token"
        assert patch.headers["x-request-id"] == "job_index_1"
        body = json.loads(patch.content)
        assert body["footage_id"] == "ft_001"
        assert body["index_status"] == "failed"
        assert "embedding upstream unavailable" in body["error"]

        msg.nack.assert_awaited_once_with(requeue=False)
        msg.ack.assert_not_awaited()

    async def test_failed_callback_failure_still_nacks(self, tmp_path: Path) -> None:
        settings = _make_settings(tmp_path)
        job = _index_job()
        msg = _make_message(job.model_dump_json().encode("utf-8"))
        captured: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return httpx.Response(503, text="down")

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            worker = FootageIndexWorker(
                settings=settings, http_client=client, sleep=RecordingSleep()
            )
            await worker.handle_index_message(msg)

        msg.nack.assert_awaited_once_with(requeue=False)
        msg.ack.assert_not_awaited()
        assert any(r.method == "PATCH" for r in captured)

    async def test_invalid_payload_nacks_directly(self, tmp_path: Path) -> None:
        settings = _make_settings(tmp_path)

        async with httpx.AsyncClient() as client:
            worker = FootageIndexWorker(settings=settings, http_client=client)
            msg = _make_message(b"{not-a-job")
            await worker.handle_index_message(msg)

        msg.nack.assert_awaited_once_with(requeue=False)
        msg.ack.assert_not_awaited()


class TestReindexConsumer:
    async def test_success_posts_force_true_with_run_id_and_acks(self, tmp_path: Path) -> None:
        settings = _make_settings(tmp_path)
        job = _reindex_job()
        captured: list[httpx.Request] = []
        msg = _make_message(job.model_dump_json().encode("utf-8"))

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_flaky_handler(0, captured))
        ) as client:
            worker = FootageIndexWorker(settings=settings, http_client=client)
            await worker.handle_reindex_message(msg)

        msg.ack.assert_awaited_once()
        msg.nack.assert_not_awaited()

        req = captured[0]
        assert req.method == "POST"
        assert str(req.url).startswith(f"{BASE_URL}/internal/footage/ft_002/index")
        assert req.url.params["force"] == "true"
        assert req.url.params["run_id"] == "re_123"
        assert req.headers["x-request-id"] == "re_123"

    async def test_retries_then_succeeds(self, tmp_path: Path) -> None:
        settings = _make_settings(tmp_path)
        job = _reindex_job()
        captured: list[httpx.Request] = []
        sleep = RecordingSleep()
        msg = _make_message(job.model_dump_json().encode("utf-8"))

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_flaky_handler(1, captured))
        ) as client:
            worker = FootageIndexWorker(
                settings=settings, http_client=client, sleep=sleep
            )
            await worker.handle_reindex_message(msg)

        assert len(captured) == 2
        assert sleep.delays == [0.01]
        msg.ack.assert_awaited_once()

    async def test_three_failures_patch_failed_with_run_id_then_nack(
        self, tmp_path: Path
    ) -> None:
        settings = _make_settings(tmp_path)
        job = _reindex_job()
        captured: list[httpx.Request] = []
        sleep = RecordingSleep()
        msg = _make_message(job.model_dump_json().encode("utf-8"))

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_flaky_handler(99, captured))
        ) as client:
            worker = FootageIndexWorker(
                settings=settings, http_client=client, sleep=sleep
            )
            await worker.handle_reindex_message(msg)

        assert sleep.delays == [0.01, 0.02, 0.03]
        index_requests = [r for r in captured if r.method == "POST"]
        patch_requests = [r for r in captured if r.method == "PATCH"]
        assert len(index_requests) == 4
        assert len(patch_requests) == 1

        patch = patch_requests[0]
        assert str(patch.url).startswith(f"{BASE_URL}/internal/footage/ft_002/index-status")
        assert patch.url.params["run_id"] == "re_123"
        body = json.loads(patch.content)
        assert body["footage_id"] == "ft_002"
        assert body["index_status"] == "failed"
        assert body["error"]

        msg.nack.assert_awaited_once_with(requeue=False)
        msg.ack.assert_not_awaited()

    async def test_invalid_payload_nacks_directly(self, tmp_path: Path) -> None:
        settings = _make_settings(tmp_path)

        async with httpx.AsyncClient() as client:
            worker = FootageIndexWorker(settings=settings, http_client=client)
            msg = _make_message(b'{"footage_id": "only"}')
            await worker.handle_reindex_message(msg)

        msg.nack.assert_awaited_once_with(requeue=False)
        msg.ack.assert_not_awaited()


@pytest.mark.parametrize("status_code", [400, 404, 422, 500])
async def test_index_http_errors_are_retried(tmp_path: Path, status_code: int) -> None:
    settings = _make_settings(tmp_path)
    job = _index_job()
    captured: list[httpx.Request] = []
    msg = _make_message(job.model_dump_json().encode("utf-8"))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(_flaky_handler(1, captured, status_code=status_code))
    ) as client:
        worker = FootageIndexWorker(
            settings=settings, http_client=client, sleep=RecordingSleep()
        )
        await worker.handle_index_message(msg)

    assert len(captured) == 2
    msg.ack.assert_awaited_once()