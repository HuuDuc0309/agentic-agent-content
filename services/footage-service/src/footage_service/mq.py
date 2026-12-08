import asyncio
import logging

import aio_pika
from aio_pika import DeliveryMode, ExchangeType, Message
from aio_pika.abc import AbstractChannel, AbstractExchange, AbstractRobustConnection
from aio_pika.exceptions import AMQPError
from contracts.enums import ErrorCode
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
    FootageReindexJob,
)
from fastapi import Request

from footage_service.errors import AppError

logger = logging.getLogger(__name__)


class RabbitMQPublisher:
    def __init__(self, rabbitmq_url: str) -> None:
        self.rabbitmq_url = rabbitmq_url
        self._connection: AbstractRobustConnection | None = None
        self._channel: AbstractChannel | None = None
        self._exchange: AbstractExchange | None = None
        self._extension_dlx: AbstractExchange | None = None
        self._extension_ready = False
        self._lock = asyncio.Lock()

    async def ensure_topology(self) -> None:
        async with self._lock:
            if self._connection is None or self._connection.is_closed:
                self._connection = await aio_pika.connect_robust(self.rabbitmq_url)
                self._channel = None
                self._exchange = None
                self._extension_ready = False

            if self._channel is None or self._channel.is_closed:
                self._channel = await self._connection.channel(publisher_confirms=True)
                self._exchange = None

            if self._exchange is None:
                exchange = await self._channel.declare_exchange(
                    RMQ_EXCHANGE_MEDIA, ExchangeType.DIRECT, durable=True
                )
                dlx = await self._channel.declare_exchange(
                    RMQ_DLX_MEDIA, ExchangeType.DIRECT, durable=True
                )
                self._extension_dlx = dlx
                # Ingest declaration stays in the MVP 1 order so existing
                # topology assertions remain stable.
                dlq = await self._channel.declare_queue(
                    RMQ_QUEUE_FOOTAGE_INGEST_DLQ, durable=True
                )
                await dlq.bind(dlx, routing_key=RMQ_ROUTING_FOOTAGE_INGEST_DLQ)
                ingest_queue = await self._channel.declare_queue(
                    RMQ_QUEUE_FOOTAGE_INGEST,
                    durable=True,
                    arguments={
                        "x-dead-letter-exchange": RMQ_DLX_MEDIA,
                        "x-dead-letter-routing-key": RMQ_ROUTING_FOOTAGE_INGEST_DLQ,
                    },
                )
                await ingest_queue.bind(exchange, routing_key=RMQ_ROUTING_FOOTAGE_INGEST)
                self._exchange = exchange

    async def _ensure_extension_queues(self) -> None:
        if self._extension_ready:
            return
        await self.ensure_topology()
        assert self._exchange is not None
        await self._declare_extension_queues(self._exchange, self._extension_dlx)
        self._extension_ready = True

    async def _declare_extension_queues(
        self,
        exchange: AbstractExchange,
        dlx: AbstractExchange,
    ) -> None:
        """Declare MVP 2 index/reindex queues after the MVP 1 ingest topology.

        Failures are logged instead of raised: the ingest path does not depend
        on these queues, and ``media-worker`` owns their consumption.
        """
        assert self._channel is not None
        try:
            await self._declare_queue(
                self._channel,
                exchange,
                dlx,
                queue_name=RMQ_QUEUE_FOOTAGE_INDEX,
                routing_key=RMQ_ROUTING_FOOTAGE_INDEX,
                dlq_name=RMQ_QUEUE_FOOTAGE_INDEX_DLQ,
                dlq_routing_key=RMQ_ROUTING_FOOTAGE_INDEX_DLQ,
            )
            await self._declare_queue(
                self._channel,
                exchange,
                dlx,
                queue_name=RMQ_QUEUE_FOOTAGE_REINDEX,
                routing_key=RMQ_ROUTING_FOOTAGE_REINDEX,
                dlq_name=RMQ_QUEUE_FOOTAGE_REINDEX_DLQ,
                dlq_routing_key=RMQ_ROUTING_FOOTAGE_REINDEX_DLQ,
            )
        except (AMQPError, OSError, TimeoutError) as exc:
            logger.warning("Deferred footage.index/footage.reindex topology: %s", exc)

    @staticmethod
    async def _declare_queue(
        channel: AbstractChannel,
        exchange: AbstractExchange,
        dlx: AbstractExchange,
        *,
        queue_name: str,
        routing_key: str,
        dlq_name: str,
        dlq_routing_key: str,
    ) -> None:
        dlq = await channel.declare_queue(dlq_name, durable=True)
        await dlq.bind(dlx, routing_key=dlq_routing_key)

        # Keep this argument set identical to the media-worker declaration so
        # both services can declare the same queue without PRECONDITION_FAILED.
        arguments: dict[str, object] = {
            "x-dead-letter-exchange": RMQ_DLX_MEDIA,
            "x-dead-letter-routing-key": dlq_routing_key,
        }
        queue = await channel.declare_queue(
            queue_name, durable=True, arguments=arguments
        )
        await queue.bind(exchange, routing_key=routing_key)

    async def publish_ingest_job(self, job: FootageIngestJob) -> None:
        await self._publish(job.model_dump_json(), RMQ_ROUTING_FOOTAGE_INGEST, job.job_id)

    async def publish_index_job(self, job: FootageIndexJob) -> None:
        await self._ensure_extension_queues()
        await self._publish(job.model_dump_json(), RMQ_ROUTING_FOOTAGE_INDEX, job.job_id)

    async def publish_reindex_job(self, job: FootageReindexJob) -> None:
        await self._ensure_extension_queues()
        await self._publish(
            job.model_dump_json(), RMQ_ROUTING_FOOTAGE_REINDEX, job.run_id
        )

    async def _publish(self, body: str, routing_key: str, label: str) -> None:
        try:
            await self.ensure_topology()
            assert self._exchange is not None
            message = Message(
                body=body.encode("utf-8"),
                content_type="application/json",
                delivery_mode=DeliveryMode.PERSISTENT,
            )
            await self._exchange.publish(message, routing_key=routing_key)
        except AppError:
            raise
        except (AMQPError, OSError, TimeoutError) as exc:
            logger.exception("Failed to publish job %s", label)
            raise AppError(
                code=ErrorCode.UPSTREAM_UNAVAILABLE,
                status_code=503,
                message=f"RabbitMQ publish failed: {exc}",
            ) from exc

    async def close(self) -> None:
        async with self._lock:
            if self._channel is not None and not self._channel.is_closed:
                await self._channel.close()
            if self._connection is not None and not self._connection.is_closed:
                await self._connection.close()
            self._channel = None
            self._exchange = None
            self._connection = None


def get_mq(request: Request) -> RabbitMQPublisher:
    return request.app.state.mq