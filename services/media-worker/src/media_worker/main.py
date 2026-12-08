import asyncio
import logging
import signal
from pathlib import Path

import aio_pika
import httpx
from aio_pika.abc import AbstractQueue, AbstractRobustConnection
from contracts.events import RMQ_QUEUE_FOOTAGE_INDEX, RMQ_QUEUE_FOOTAGE_REINDEX

from media_worker.config import Settings
from media_worker.s3 import S3Storage
from media_worker.worker import FootageIndexWorker, MediaIngestWorker, declare_topology

logger = logging.getLogger(__name__)


def configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )


async def connect_rabbitmq_with_retry(settings: Settings) -> AbstractRobustConnection:
    """Connect to RabbitMQ with bounded startup retries while broker boots."""
    last_error: Exception | None = None
    for attempt in range(1, settings.rabbitmq_connect_max_attempts + 1):
        try:
            connection = await aio_pika.connect_robust(settings.rabbitmq_url)
            logger.info("Connected to RabbitMQ on attempt %d", attempt)
            return connection
        except Exception as exc:
            last_error = exc
            logger.warning(
                "RabbitMQ connection attempt %d/%d failed (%s); retrying in %.1fs",
                attempt,
                settings.rabbitmq_connect_max_attempts,
                exc,
                settings.rabbitmq_connect_retry_delay_s,
            )
            if attempt < settings.rabbitmq_connect_max_attempts:
                await asyncio.sleep(settings.rabbitmq_connect_retry_delay_s)

    raise RuntimeError(
        f"Could not connect to RabbitMQ after {settings.rabbitmq_connect_max_attempts} attempts"
    ) from last_error


async def run_worker(settings: Settings | None = None) -> None:
    settings = settings or Settings()
    configure_logging(settings.log_level)

    Path(settings.temp_work_dir).mkdir(parents=True, exist_ok=True)

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    connection = await connect_rabbitmq_with_retry(settings)
    s3 = S3Storage(
        endpoint_url=settings.minio_endpoint,
        access_key=settings.minio_access_key,
        secret_key=settings.minio_secret_key,
        region_name=settings.minio_region,
    )

    consumer_tags: list[tuple[AbstractQueue, str]] = []

    async with httpx.AsyncClient() as http_client:
        try:
            channel = await connection.channel()
            await channel.set_qos(prefetch_count=settings.media_worker_prefetch)
            media_exchange, ingest_queue = await declare_topology(channel)

            worker = MediaIngestWorker(
                settings=settings,
                s3=s3,
                http_client=http_client,
                media_exchange=media_exchange,
            )
            ingest_tag = await ingest_queue.consume(worker.handle_message)
            consumer_tags.append((ingest_queue, ingest_tag))
            logger.info(
                "media-worker consuming queue=%s prefetch=%d max_retries=%d",
                ingest_queue.name,
                settings.media_worker_prefetch,
                settings.media_worker_max_retries,
            )

            index_worker = FootageIndexWorker(settings=settings, http_client=http_client)
            index_queue = await channel.get_queue(RMQ_QUEUE_FOOTAGE_INDEX)
            reindex_queue = await channel.get_queue(RMQ_QUEUE_FOOTAGE_REINDEX)
            index_tag = await index_queue.consume(index_worker.handle_index_message)
            consumer_tags.append((index_queue, index_tag))
            reindex_tag = await reindex_queue.consume(index_worker.handle_reindex_message)
            consumer_tags.append((reindex_queue, reindex_tag))
            logger.info(
                "media-worker consuming queues=%s,%s backoffs=%s",
                index_queue.name,
                reindex_queue.name,
                settings.media_worker_index_retry_backoffs_s,
            )

            await stop_event.wait()
        finally:
            for queue, tag in consumer_tags:
                try:
                    await queue.cancel(tag)
                except Exception:
                    logger.debug("Failed to cancel consumer cleanly", exc_info=True)
            await connection.close()
            logger.info("media-worker shut down")


def run() -> None:
    try:
        asyncio.run(run_worker())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    run()
