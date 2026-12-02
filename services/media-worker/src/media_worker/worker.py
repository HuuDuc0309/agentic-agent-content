import logging
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from uuid import uuid4

import aio_pika
import httpx
from aio_pika.abc import AbstractChannel, AbstractExchange, AbstractIncomingMessage, AbstractQueue
from contracts.events import (
    RMQ_DLX_MEDIA,
    RMQ_EXCHANGE_MEDIA,
    RMQ_QUEUE_FOOTAGE_INGEST,
    RMQ_QUEUE_FOOTAGE_INGEST_DLQ,
    RMQ_ROUTING_FOOTAGE_INGEST,
    RMQ_ROUTING_FOOTAGE_INGEST_DLQ,
    FootageIngestJob,
    FootageIngestResultEvent,
)
from pydantic import ValidationError

from media_worker.config import Settings
from media_worker.ffmpeg import generate_proxy, generate_thumbnail, probe_video
from media_worker.s3 import S3Storage, parse_s3_location

logger = logging.getLogger(__name__)

RETRY_HEADER = "x-retry-count"


def get_retry_count(headers: Mapping[str, Any] | None) -> int:
    """Extract non-negative integer retry count from AMQP message headers."""
    if not headers:
        return 0
    raw = headers.get(RETRY_HEADER, 0)
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    try:
        count = int(raw)
    except (TypeError, ValueError):
        return 0
    return max(0, count)


async def declare_topology(channel: AbstractChannel) -> tuple[AbstractExchange, AbstractQueue]:
    """Declare RabbitMQ exchanges, queues, and DLQ bindings per MVP-1 contract."""
    media_exchange = await channel.declare_exchange(
        RMQ_EXCHANGE_MEDIA,
        aio_pika.ExchangeType.DIRECT,
        durable=True,
    )
    dlx_exchange = await channel.declare_exchange(
        RMQ_DLX_MEDIA,
        aio_pika.ExchangeType.DIRECT,
        durable=True,
    )

    dlq = await channel.declare_queue(
        RMQ_QUEUE_FOOTAGE_INGEST_DLQ,
        durable=True,
    )
    await dlq.bind(dlx_exchange, routing_key=RMQ_ROUTING_FOOTAGE_INGEST_DLQ)

    ingest_queue = await channel.declare_queue(
        RMQ_QUEUE_FOOTAGE_INGEST,
        durable=True,
        arguments={
            "x-dead-letter-exchange": RMQ_DLX_MEDIA,
            "x-dead-letter-routing-key": RMQ_ROUTING_FOOTAGE_INGEST_DLQ,
        },
    )
    await ingest_queue.bind(media_exchange, routing_key=RMQ_ROUTING_FOOTAGE_INGEST)
    return media_exchange, ingest_queue


class MediaIngestWorker:
    """Consumes FootageIngestJob messages, processes media with FFmpeg, and reports results."""

    def __init__(
        self,
        *,
        settings: Settings,
        s3: S3Storage,
        http_client: httpx.AsyncClient,
        media_exchange: AbstractExchange,
    ) -> None:
        self.settings = settings
        self.s3 = s3
        self.http_client = http_client
        self.media_exchange = media_exchange

    async def send_callback(
        self,
        job: FootageIngestJob,
        event: FootageIngestResultEvent,
    ) -> None:
        response = await self.http_client.patch(
            job.callback_url,
            json=event.model_dump(mode="json"),
            headers={
                "X-Internal-Service-Token": self.settings.internal_service_token,
                "X-Request-Id": job.job_id,
            },
            timeout=self.settings.callback_timeout_s,
        )
        response.raise_for_status()

    async def process_job(self, job: FootageIngestJob) -> FootageIngestResultEvent:
        temp_root = Path(self.settings.temp_work_dir)
        temp_root.mkdir(parents=True, exist_ok=True)
        job_dir = temp_root / f"{job.footage_id}_{job.job_id}_{uuid4().hex[:8]}"
        job_dir.mkdir(parents=True, exist_ok=True)

        try:
            raw_bucket, raw_key = parse_s3_location(
                job.raw_s3_key,
                default_bucket=self.settings.minio_bucket_raw,
            )
            raw_suffix = Path(raw_key).suffix or ".mp4"
            local_raw = job_dir / f"raw{raw_suffix}"
            local_thumb = job_dir / "thumb.jpg"
            local_proxy = job_dir / "proxy.mp4"

            await self.s3.download_file(raw_bucket, raw_key, local_raw)

            probe = await probe_video(local_raw, ffprobe_bin=self.settings.ffprobe_bin)
            await generate_thumbnail(
                local_raw,
                local_thumb,
                duration_s=probe.duration_s,
                ffmpeg_bin=self.settings.ffmpeg_bin,
            )
            await generate_proxy(
                local_raw,
                local_proxy,
                ffmpeg_bin=self.settings.ffmpeg_bin,
            )

            thumb_key = f"{job.footage_id}/thumb.jpg"
            proxy_key = f"{job.footage_id}/proxy.mp4"

            await self.s3.upload_file(
                local_thumb,
                self.settings.minio_bucket_thumb,
                thumb_key,
                content_type="image/jpeg",
            )
            await self.s3.upload_file(
                local_proxy,
                self.settings.minio_bucket_proxy,
                proxy_key,
                content_type="video/mp4",
            )

            result_event = FootageIngestResultEvent(
                job_id=job.job_id,
                footage_id=job.footage_id,
                status="ready",
                proxy_s3_key=proxy_key,
                thumbnail_s3_key=thumb_key,
                duration_s=probe.duration_s,
                width=probe.width,
                height=probe.height,
                orientation=probe.orientation,
            )
            await self.send_callback(job, result_event)
            return result_event
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    async def handle_message(self, message: AbstractIncomingMessage) -> None:
        try:
            job = FootageIngestJob.model_validate_json(message.body)
        except (ValidationError, ValueError):
            logger.exception("Invalid FootageIngestJob payload; dead-lettering message")
            await message.nack(requeue=False)
            return

        retry_count = get_retry_count(message.headers)
        logger.info(
            "Processing footage ingest job_id=%s footage_id=%s retry=%d",
            job.job_id,
            job.footage_id,
            retry_count,
        )

        try:
            result = await self.process_job(job)
        except Exception as exc:
            if retry_count < self.settings.media_worker_max_retries:
                next_retry = retry_count + 1
                logger.warning(
                    "Job %s (footage_id=%s) failed on attempt %d/%d; republishing retry %d: %s",
                    job.job_id,
                    job.footage_id,
                    retry_count + 1,
                    self.settings.media_worker_max_retries + 1,
                    next_retry,
                    exc,
                )
                new_headers = dict(message.headers) if message.headers else {}
                new_headers[RETRY_HEADER] = next_retry
                retry_message = aio_pika.Message(
                    body=message.body,
                    headers=new_headers,
                    delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                    content_type=message.content_type or "application/json",
                )
                try:
                    await self.media_exchange.publish(
                        retry_message,
                        routing_key=RMQ_ROUTING_FOOTAGE_INGEST,
                    )
                except Exception:
                    logger.exception(
                        "Failed to republish retry for job_id=%s; requeueing original",
                        job.job_id,
                    )
                    await message.nack(requeue=True)
                    return

                await message.ack()
                return

            logger.error(
                "Job %s (footage_id=%s) exhausted %d retries; sending terminal failure callback",
                job.job_id,
                job.footage_id,
                self.settings.media_worker_max_retries,
                exc_info=True,
            )
            failure_event = FootageIngestResultEvent(
                job_id=job.job_id,
                footage_id=job.footage_id,
                status="failed",
                error=str(exc) or exc.__class__.__name__,
            )
            try:
                await self.send_callback(job, failure_event)
            except Exception:
                logger.exception(
                    "Terminal failure callback failed for job_id=%s footage_id=%s",
                    job.job_id,
                    job.footage_id,
                )

            await message.nack(requeue=False)
            return

        await message.ack()
        logger.info(
            "Completed footage ingest job_id=%s footage_id=%s duration=%.2fs orientation=%s",
            job.job_id,
            job.footage_id,
            result.duration_s or 0.0,
            result.orientation.value if result.orientation else "unknown",
        )
