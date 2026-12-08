import asyncio
import logging
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from uuid import uuid4

import aio_pika
import httpx
from aio_pika.abc import AbstractChannel, AbstractExchange, AbstractIncomingMessage, AbstractQueue
from contracts.enums import IndexStatus
from contracts.events import (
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
    FootageIndexJob,
    FootageIngestJob,
    FootageIngestResultEvent,
    FootageReindexJob,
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
    """Declare RabbitMQ exchanges, queues, and DLQ bindings per MVP-1/MVP-2 contract."""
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

    # MVP 2 background queues. The argument set must stay identical to the one
    # declared by footage-service/src/footage_service/mq.py so that both
    # services can declare the same durable queue without PRECONDITION_FAILED.
    await _declare_dlq_backed_queue(
        channel,
        exchange=media_exchange,
        dlx=dlx_exchange,
        queue_name=RMQ_QUEUE_FOOTAGE_INDEX,
        routing_key=RMQ_ROUTING_FOOTAGE_INDEX,
        dlq_name=RMQ_QUEUE_FOOTAGE_INDEX_DLQ,
        dlq_routing_key=RMQ_ROUTING_FOOTAGE_INDEX_DLQ,
    )
    await _declare_dlq_backed_queue(
        channel,
        exchange=media_exchange,
        dlx=dlx_exchange,
        queue_name=RMQ_QUEUE_FOOTAGE_REINDEX,
        routing_key=RMQ_ROUTING_FOOTAGE_REINDEX,
        dlq_name=RMQ_QUEUE_FOOTAGE_REINDEX_DLQ,
        dlq_routing_key=RMQ_ROUTING_FOOTAGE_REINDEX_DLQ,
    )
    return media_exchange, ingest_queue


async def _declare_dlq_backed_queue(
    channel: AbstractChannel,
    *,
    exchange: AbstractExchange,
    dlx: AbstractExchange,
    queue_name: str,
    routing_key: str,
    dlq_name: str,
    dlq_routing_key: str,
) -> AbstractQueue:
    """Declare a durable queue whose dead letters route to ``dlq_name``."""
    dlq = await channel.declare_queue(dlq_name, durable=True)
    await dlq.bind(dlx, routing_key=dlq_routing_key)

    queue = await channel.declare_queue(
        queue_name,
        durable=True,
        arguments={
            "x-dead-letter-exchange": RMQ_DLX_MEDIA,
            "x-dead-letter-routing-key": dlq_routing_key,
        },
    )
    await queue.bind(exchange, routing_key=routing_key)
    return queue


def _error_message(exc: BaseException) -> str:
    return str(exc) or exc.__class__.__name__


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


class FootageIndexWorker:
    """Consumes ``footage.index`` / ``footage.reindex`` jobs and drives footage-service indexing.

    The worker never touches PostgreSQL directly: it calls the internal REST
    endpoints of footage-service with ``X-Internal-Service-Token``. Indexing
    happens synchronously inside that service, so a transient failure surfaces
    as an HTTP error (or transport error) and is retried here with the
    contract backoff schedule (10s / 60s / 300s).
    """

    def __init__(
        self,
        *,
        settings: Settings,
        http_client: httpx.AsyncClient,
        index_backoffs: Sequence[float] | None = None,
        sleep: Any = None,
    ) -> None:
        self.settings = settings
        self.http_client = http_client
        self.index_backoffs = (
            list(index_backoffs)
            if index_backoffs is not None
            else list(settings.media_worker_index_retry_backoffs_s)
        )
        # Non-blocking sleep keeps the event loop (and the other consumer)
        # responsive while a retry waits.
        self._sleep = sleep or asyncio.sleep
        self._base_url = settings.footage_service_url.rstrip("/")

    def _headers(self, request_id: str) -> dict[str, str]:
        return {
            "X-Internal-Service-Token": self.settings.internal_service_token,
            "X-Request-Id": request_id,
        }

    async def _request(
        self,
        method: str,
        path: str,
        *,
        request_id: str,
        params: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> httpx.Response:
        response = await self.http_client.request(
            method,
            f"{self._base_url}{path}",
            params=params,
            json=json_body,
            headers=self._headers(request_id),
            timeout=self.settings.callback_timeout_s,
        )
        if not response.is_success:
            # Surface a short server detail so it lands in index_status.error.
            detail = response.text.strip()[:500]
            raise httpx.HTTPStatusError(
                f"{method} {path} -> {response.status_code}: {detail}",
                request=response.request,
                response=response,
            )
        return response

    async def _trigger_index(
        self,
        *,
        footage_id: str,
        force: bool,
        request_id: str,
        run_id: str | None = None,
    ) -> httpx.Response:
        params: dict[str, str] = {"force": "true" if force else "false"}
        if run_id is not None:
            params["run_id"] = run_id
        return await self._request(
            "POST",
            f"/internal/footage/{footage_id}/index",
            request_id=request_id,
            params=params,
        )

    async def _report_failed(
        self,
        *,
        footage_id: str,
        request_id: str,
        error: str,
        run_id: str | None = None,
    ) -> None:
        params = {"run_id": run_id} if run_id is not None else None
        await self._request(
            "PATCH",
            f"/internal/footage/{footage_id}/index-status",
            request_id=request_id,
            params=params,
            json_body={
                "footage_id": footage_id,
                "index_status": IndexStatus.FAILED.value,
                "error": error,
            },
        )

    async def _run_with_retries(
        self,
        *,
        label: str,
        footage_id: str,
        index_call: Any,
    ) -> bool:
        """Run ``index_call`` with backoff retries. Returns True on success."""
        max_attempts = len(self.index_backoffs) + 1
        for attempt in range(1, max_attempts + 1):
            try:
                await index_call()
            except Exception as exc:
                if attempt >= max_attempts:
                    logger.error(
                        "%s footage_id=%s exhausted %d attempts: %s",
                        label,
                        footage_id,
                        max_attempts,
                        exc,
                        exc_info=True,
                    )
                    raise
                delay = self.index_backoffs[attempt - 1]
                logger.warning(
                    "%s footage_id=%s failed on attempt %d/%d (%s); retrying in %.1fs",
                    label,
                    footage_id,
                    attempt,
                    max_attempts,
                    exc,
                    delay,
                )
                await self._sleep(delay)
            else:
                return True
        return False

    async def _handle_index_job(self, job: FootageIndexJob) -> None:
        request_id = job.job_id or f"job_{uuid4().hex[:16]}"
        logger.info(
            "Processing footage.index job_id=%s footage_id=%s force=%s",
            job.job_id,
            job.footage_id,
            job.force,
        )
        await self._run_with_retries(
            label="footage.index job",
            footage_id=job.footage_id,
            index_call=lambda: self._trigger_index(
                footage_id=job.footage_id,
                force=job.force,
                request_id=request_id,
            ),
        )

    async def _handle_reindex_job(self, job: FootageReindexJob) -> None:
        request_id = job.run_id or f"job_{uuid4().hex[:16]}"
        logger.info(
            "Processing footage.reindex run_id=%s footage_id=%s",
            job.run_id,
            job.footage_id,
        )
        await self._run_with_retries(
            label="footage.reindex job",
            footage_id=job.footage_id,
            index_call=lambda: self._trigger_index(
                footage_id=job.footage_id,
                force=True,
                request_id=request_id,
                run_id=job.run_id,
            ),
        )

    async def _fail_and_dead_letter(
        self,
        message: AbstractIncomingMessage,
        *,
        footage_id: str,
        request_id: str,
        error: str,
        run_id: str | None = None,
    ) -> None:
        try:
            await self._report_failed(
                footage_id=footage_id,
                request_id=request_id,
                error=error,
                run_id=run_id,
            )
        except Exception:
            logger.exception(
                "Failed to report index_status=failed for footage_id=%s", footage_id
            )
        await message.nack(requeue=False)

    async def handle_index_message(self, message: AbstractIncomingMessage) -> None:
        try:
            job = FootageIndexJob.model_validate_json(message.body)
        except (ValidationError, ValueError):
            logger.exception("Invalid FootageIndexJob payload; dead-lettering message")
            await message.nack(requeue=False)
            return

        try:
            await self._handle_index_job(job)
        except Exception as exc:
            await self._fail_and_dead_letter(
                message,
                footage_id=job.footage_id,
                request_id=job.job_id or f"job_{uuid4().hex[:16]}",
                error=_error_message(exc),
            )
            return

        await message.ack()
        logger.info("Completed footage.index job_id=%s footage_id=%s", job.job_id, job.footage_id)

    async def handle_reindex_message(self, message: AbstractIncomingMessage) -> None:
        try:
            job = FootageReindexJob.model_validate_json(message.body)
        except (ValidationError, ValueError):
            logger.exception("Invalid FootageReindexJob payload; dead-lettering message")
            await message.nack(requeue=False)
            return

        try:
            await self._handle_reindex_job(job)
        except Exception as exc:
            await self._fail_and_dead_letter(
                message,
                footage_id=job.footage_id,
                request_id=job.run_id or f"job_{uuid4().hex[:16]}",
                error=_error_message(exc),
                run_id=job.run_id,
            )
            return

        await message.ack()
        logger.info(
            "Completed footage.reindex run_id=%s footage_id=%s", job.run_id, job.footage_id
        )
