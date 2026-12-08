import asyncio
import json
import shutil
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import aio_pika
import httpx
import pytest
from contracts.enums import Orientation
from contracts.events import (
    MAX_INGEST_RETRIES,
    RMQ_DLX_MEDIA,
    RMQ_EXCHANGE_MEDIA,
    RMQ_QUEUE_FOOTAGE_INDEX,
    RMQ_QUEUE_FOOTAGE_INDEX_DLQ,
    RMQ_QUEUE_FOOTAGE_INGEST,
    RMQ_QUEUE_FOOTAGE_INGEST_DLQ,
    RMQ_QUEUE_FOOTAGE_REINDEX,
    RMQ_QUEUE_FOOTAGE_REINDEX_DLQ,
    RMQ_ROUTING_FOOTAGE_INDEX,
    RMQ_ROUTING_FOOTAGE_INDEX_DLQ,
    RMQ_ROUTING_FOOTAGE_INGEST,
    RMQ_ROUTING_FOOTAGE_INGEST_DLQ,
    RMQ_ROUTING_FOOTAGE_REINDEX,
    RMQ_ROUTING_FOOTAGE_REINDEX_DLQ,
    FootageIngestJob,
    FootageIngestResultEvent,
)

from media_worker.config import Settings
from media_worker.ffmpeg import MediaProcessingError, VideoProbeResult
from media_worker.main import connect_rabbitmq_with_retry
from media_worker.s3 import S3Storage, parse_s3_location
from media_worker.worker import MediaIngestWorker, declare_topology, get_retry_count


class FakeS3Storage(S3Storage):
    """In-memory S3 mock storing objects by (bucket, key) -> bytes."""

    def __init__(self, initial_objects: dict[tuple[str, str], bytes] | None = None) -> None:
        self.objects: dict[tuple[str, str], bytes] = dict(initial_objects or {})
        self.uploaded_content_types: dict[tuple[str, str], str | None] = {}

    async def download_file(self, bucket: str, key: str, dest_path: Path) -> Path:
        data = self.objects[(bucket, key)]
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(data)
        return dest_path

    async def upload_file(
        self,
        src_path: Path,
        bucket: str,
        key: str,
        content_type: str | None = None,
    ) -> str:
        self.objects[(bucket, key)] = src_path.read_bytes()
        self.uploaded_content_types[(bucket, key)] = content_type
        return f"s3://{bucket}/{key}"


def _make_message(
    body: bytes,
    headers: dict[str, Any] | None = None,
) -> MagicMock:
    msg = MagicMock()
    msg.body = body
    msg.headers = headers or {}
    msg.content_type = "application/json"
    msg.ack = AsyncMock()
    msg.nack = AsyncMock()
    return msg


def _make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "internal_service_token": "secret-test-token",
        "temp_work_dir": tmp_path / "work",
        "media_worker_max_retries": MAX_INGEST_RETRIES,
        "media_worker_prefetch": 2,
    }
    defaults.update(overrides)
    return Settings(**defaults)


class TestHelpers:
    @pytest.mark.parametrize(
        ("headers", "expected"),
        [
            (None, 0),
            ({}, 0),
            ({"x-retry-count": 0}, 0),
            ({"x-retry-count": 2}, 2),
            ({"x-retry-count": "3"}, 3),
            ({"x-retry-count": b"1"}, 1),
            ({"x-retry-count": -4}, 0),
            ({"x-retry-count": "bad"}, 0),
        ],
    )
    def test_get_retry_count(self, headers: dict[str, Any] | None, expected: int) -> None:
        assert get_retry_count(headers) == expected

    def test_parse_s3_location(self) -> None:
        assert parse_s3_location("ft_01/raw.mp4", "footage-raw") == ("footage-raw", "ft_01/raw.mp4")
        assert parse_s3_location("/ft_01/raw.mp4", "footage-raw") == (
            "footage-raw",
            "ft_01/raw.mp4",
        )
        assert parse_s3_location("s3://custom-bucket/a/b.mp4", "footage-raw") == (
            "custom-bucket",
            "a/b.mp4",
        )
        with pytest.raises(ValueError):
            parse_s3_location("s3://only-bucket/", "footage-raw")


class TestTopology:
    async def test_declare_topology_binds_dlx_and_queues(self) -> None:
        media_ex = AsyncMock()
        dlx_ex = AsyncMock()
        dlq = AsyncMock()
        ingest_q = AsyncMock()
        index_dlq = AsyncMock()
        index_q = AsyncMock()
        reindex_dlq = AsyncMock()
        reindex_q = AsyncMock()

        channel = AsyncMock()
        channel.declare_exchange = AsyncMock(side_effect=[media_ex, dlx_ex])
        channel.declare_queue = AsyncMock(
            side_effect=[dlq, ingest_q, index_dlq, index_q, reindex_dlq, reindex_q]
        )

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

        # MVP 2 index/reindex queues (arguments mirror footage-service/mq.py).
        channel.declare_queue.assert_any_await(RMQ_QUEUE_FOOTAGE_INDEX_DLQ, durable=True)
        channel.declare_queue.assert_any_await(
            RMQ_QUEUE_FOOTAGE_INDEX,
            durable=True,
            arguments={
                "x-dead-letter-exchange": RMQ_DLX_MEDIA,
                "x-dead-letter-routing-key": RMQ_ROUTING_FOOTAGE_INDEX_DLQ,
            },
        )
        channel.declare_queue.assert_any_await(RMQ_QUEUE_FOOTAGE_REINDEX_DLQ, durable=True)
        channel.declare_queue.assert_any_await(
            RMQ_QUEUE_FOOTAGE_REINDEX,
            durable=True,
            arguments={
                "x-dead-letter-exchange": RMQ_DLX_MEDIA,
                "x-dead-letter-routing-key": RMQ_ROUTING_FOOTAGE_REINDEX_DLQ,
            },
        )
        index_dlq.bind.assert_awaited_once_with(dlx_ex, routing_key=RMQ_ROUTING_FOOTAGE_INDEX_DLQ)
        index_q.bind.assert_awaited_once_with(media_ex, routing_key=RMQ_ROUTING_FOOTAGE_INDEX)
        reindex_dlq.bind.assert_awaited_once_with(
            dlx_ex, routing_key=RMQ_ROUTING_FOOTAGE_REINDEX_DLQ
        )
        reindex_q.bind.assert_awaited_once_with(media_ex, routing_key=RMQ_ROUTING_FOOTAGE_REINDEX)


class TestWorkerLifecycle:
    async def test_happy_path_processes_uploads_callbacks_acks_and_cleans_temp(
        self, tmp_path: Path
    ) -> None:
        settings = _make_settings(tmp_path)
        job = FootageIngestJob(
            job_id="job_123",
            footage_id="ft_001",
            raw_s3_key="ft_001/raw.mov",
            callback_url="http://footage-service:8002/internal/footage/ft_001/ingest-result",
        )
        s3 = FakeS3Storage({(settings.minio_bucket_raw, "ft_001/raw.mov"): b"fake-raw-bytes"})
        exchange = AsyncMock()

        captured_requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured_requests.append(request)
            return httpx.Response(200, json={"ok": True})

        async def fake_thumb(local_path: Path, out_path: Path, **_: Any) -> Path:
            assert local_path.name == "raw.mov"
            out_path.write_bytes(b"jpeg-bytes")
            return out_path

        async def fake_proxy(local_path: Path, out_path: Path, **_: Any) -> Path:
            out_path.write_bytes(b"mp4-bytes")
            return out_path

        fake_probe = VideoProbeResult(
            duration_s=7.25,
            width=1080,
            height=1920,
            orientation=Orientation.VERTICAL,
        )

        msg = _make_message(job.model_dump_json().encode("utf-8"))

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            worker = MediaIngestWorker(
                settings=settings,
                s3=s3,
                http_client=client,
                media_exchange=exchange,
            )
            with (
                patch("media_worker.worker.probe_video", AsyncMock(return_value=fake_probe)),
                patch("media_worker.worker.generate_thumbnail", side_effect=fake_thumb),
                patch("media_worker.worker.generate_proxy", side_effect=fake_proxy),
            ):
                await worker.handle_message(msg)

        msg.ack.assert_awaited_once()
        msg.nack.assert_not_awaited()
        exchange.publish.assert_not_awaited()

        assert s3.objects[(settings.minio_bucket_thumb, "ft_001/thumb.jpg")] == b"jpeg-bytes"
        assert s3.objects[(settings.minio_bucket_proxy, "ft_001/proxy.mp4")] == b"mp4-bytes"
        assert (
            s3.uploaded_content_types[(settings.minio_bucket_thumb, "ft_001/thumb.jpg")]
            == "image/jpeg"
        )
        assert (
            s3.uploaded_content_types[(settings.minio_bucket_proxy, "ft_001/proxy.mp4")]
            == "video/mp4"
        )

        assert len(captured_requests) == 1
        req = captured_requests[0]
        assert req.method == "PATCH"
        assert str(req.url) == job.callback_url
        assert req.headers["x-internal-service-token"] == "secret-test-token"
        assert req.headers["x-request-id"] == "job_123"

        event = FootageIngestResultEvent.model_validate(json.loads(req.content))
        assert event.status == "ready"
        assert event.job_id == "job_123"
        assert event.footage_id == "ft_001"
        assert event.proxy_s3_key == "ft_001/proxy.mp4"
        assert event.thumbnail_s3_key == "ft_001/thumb.jpg"
        assert event.duration_s == pytest.approx(7.25)
        assert event.width == 1080
        assert event.height == 1920
        assert event.orientation is Orientation.VERTICAL

        # Verify per-job temp directory was cleaned up
        assert list(settings.temp_work_dir.iterdir()) == []

    @pytest.mark.parametrize("current_retry", [0, 1, 2])
    async def test_retry_increments_header_and_acks_old_message(
        self, tmp_path: Path, current_retry: int
    ) -> None:
        settings = _make_settings(tmp_path)
        job = FootageIngestJob(
            job_id="job_retry",
            footage_id="ft_retry",
            raw_s3_key="ft_retry/raw.mp4",
            callback_url="http://footage-service:8002/internal/footage/ft_retry/ingest-result",
        )
        s3 = FakeS3Storage({(settings.minio_bucket_raw, "ft_retry/raw.mp4"): b"bad-video"})
        exchange = AsyncMock()
        captured_requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured_requests.append(request)
            return httpx.Response(200)

        msg = _make_message(
            job.model_dump_json().encode("utf-8"),
            headers={"x-retry-count": current_retry, "x-trace": "abc"},
        )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            worker = MediaIngestWorker(
                settings=settings,
                s3=s3,
                http_client=client,
                media_exchange=exchange,
            )
            with patch(
                "media_worker.worker.probe_video",
                AsyncMock(side_effect=MediaProcessingError("corrupt moov atom")),
            ):
                await worker.handle_message(msg)

        exchange.publish.assert_awaited_once()
        published_msg, kwargs = (
            exchange.publish.await_args.args[0],
            exchange.publish.await_args.kwargs,
        )
        assert kwargs["routing_key"] == RMQ_ROUTING_FOOTAGE_INGEST
        assert published_msg.body == msg.body
        assert published_msg.headers["x-retry-count"] == current_retry + 1
        assert published_msg.headers["x-trace"] == "abc"

        msg.ack.assert_awaited_once()
        msg.nack.assert_not_awaited()
        assert captured_requests == []
        assert list(settings.temp_work_dir.iterdir()) == []

    async def test_terminal_failure_sends_callback_and_nacks_to_dlq(self, tmp_path: Path) -> None:
        settings = _make_settings(tmp_path)
        job = FootageIngestJob(
            job_id="job_dead",
            footage_id="ft_dead",
            raw_s3_key="ft_dead/raw.mp4",
            callback_url="http://footage-service:8002/internal/footage/ft_dead/ingest-result",
        )
        s3 = FakeS3Storage({(settings.minio_bucket_raw, "ft_dead/raw.mp4"): b"bad-video"})
        exchange = AsyncMock()
        captured_requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured_requests.append(request)
            return httpx.Response(200, json={"status": "failed"})

        msg = _make_message(
            job.model_dump_json().encode("utf-8"),
            headers={"x-retry-count": MAX_INGEST_RETRIES},
        )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            worker = MediaIngestWorker(
                settings=settings,
                s3=s3,
                http_client=client,
                media_exchange=exchange,
            )
            with patch(
                "media_worker.worker.probe_video",
                AsyncMock(side_effect=MediaProcessingError("corrupt moov atom")),
            ):
                await worker.handle_message(msg)

        exchange.publish.assert_not_awaited()
        msg.ack.assert_not_awaited()
        msg.nack.assert_awaited_once_with(requeue=False)

        assert len(captured_requests) == 1
        req = captured_requests[0]
        assert req.method == "PATCH"
        assert str(req.url) == job.callback_url
        assert req.headers["x-internal-service-token"] == "secret-test-token"

        event = FootageIngestResultEvent.model_validate(json.loads(req.content))
        assert event.job_id == "job_dead"
        assert event.footage_id == "ft_dead"
        assert event.status == "failed"
        assert event.error == "corrupt moov atom"
        assert list(settings.temp_work_dir.iterdir()) == []

    async def test_terminal_failure_still_nacks_if_callback_fails(self, tmp_path: Path) -> None:
        settings = _make_settings(tmp_path)
        job = FootageIngestJob(
            job_id="job_dead_cb",
            footage_id="ft_dead_cb",
            raw_s3_key="ft_dead_cb/raw.mp4",
            callback_url="http://footage-service:8002/internal/footage/ft_dead_cb/ingest-result",
        )
        s3 = FakeS3Storage({(settings.minio_bucket_raw, "ft_dead_cb/raw.mp4"): b"bad"})
        exchange = AsyncMock()

        def failing_handler(_: httpx.Request) -> httpx.Response:
            return httpx.Response(503, text="unavailable")

        msg = _make_message(
            job.model_dump_json().encode("utf-8"),
            headers={"x-retry-count": MAX_INGEST_RETRIES},
        )

        async with httpx.AsyncClient(transport=httpx.MockTransport(failing_handler)) as client:
            worker = MediaIngestWorker(
                settings=settings,
                s3=s3,
                http_client=client,
                media_exchange=exchange,
            )
            with patch(
                "media_worker.worker.probe_video",
                AsyncMock(side_effect=MediaProcessingError("boom")),
            ):
                await worker.handle_message(msg)

        msg.nack.assert_awaited_once_with(requeue=False)
        msg.ack.assert_not_awaited()

    async def test_invalid_payload_nacks_directly_to_dlq(self, tmp_path: Path) -> None:
        settings = _make_settings(tmp_path)
        s3 = FakeS3Storage()
        exchange = AsyncMock()
        msg = _make_message(b"{not-valid-job")

        async with httpx.AsyncClient() as client:
            worker = MediaIngestWorker(
                settings=settings,
                s3=s3,
                http_client=client,
                media_exchange=exchange,
            )
            await worker.handle_message(msg)

        msg.nack.assert_awaited_once_with(requeue=False)
        msg.ack.assert_not_awaited()
        exchange.publish.assert_not_awaited()

    async def test_connect_rabbitmq_with_retry_succeeds_after_transient_error(
        self, tmp_path: Path
    ) -> None:
        settings = _make_settings(
            tmp_path,
            rabbitmq_connect_max_attempts=3,
            rabbitmq_connect_retry_delay_s=0.01,
        )
        fake_conn = AsyncMock()
        connect_mock = AsyncMock(side_effect=[OSError("booting"), fake_conn])

        with patch("media_worker.main.aio_pika.connect_robust", connect_mock):
            conn = await connect_rabbitmq_with_retry(settings)

        assert conn is fake_conn
        assert connect_mock.await_count == 2

    @pytest.mark.skipif(
        shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
        reason="ffmpeg/ffprobe not installed",
    )
    async def test_worker_end_to_end_with_real_ffmpeg(self, tmp_path: Path) -> None:
        raw_src = tmp_path / "source.mp4"
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=1.0:size=640x360:rate=24",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1.0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(raw_src),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await proc.communicate()
        assert proc.returncode == 0, stderr.decode("utf-8", errors="replace")

        settings = _make_settings(tmp_path)
        s3 = FakeS3Storage({(settings.minio_bucket_raw, "ft_real/raw.mp4"): raw_src.read_bytes()})
        exchange = AsyncMock()
        captured: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return httpx.Response(200)

        job = FootageIngestJob(
            job_id="job_real",
            footage_id="ft_real",
            raw_s3_key="ft_real/raw.mp4",
            callback_url="http://footage-service:8002/internal/footage/ft_real/ingest-result",
        )
        msg = _make_message(job.model_dump_json().encode("utf-8"))

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            worker = MediaIngestWorker(
                settings=settings,
                s3=s3,
                http_client=client,
                media_exchange=exchange,
            )
            await worker.handle_message(msg)

        msg.ack.assert_awaited_once()
        assert (settings.minio_bucket_thumb, "ft_real/thumb.jpg") in s3.objects
        assert (settings.minio_bucket_proxy, "ft_real/proxy.mp4") in s3.objects
        assert len(s3.objects[(settings.minio_bucket_thumb, "ft_real/thumb.jpg")]) > 0
        assert len(s3.objects[(settings.minio_bucket_proxy, "ft_real/proxy.mp4")]) > 0

        event = FootageIngestResultEvent.model_validate(json.loads(captured[0].content))
        assert event.status == "ready"
        assert event.width == 640
        assert event.height == 360
        assert event.orientation is Orientation.HORIZONTAL
        assert event.duration_s is not None and event.duration_s > 0.5
        assert list(settings.temp_work_dir.iterdir()) == []
