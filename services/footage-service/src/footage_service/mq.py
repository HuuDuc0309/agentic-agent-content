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
    RMQ_QUEUE_FOOTAGE_INGEST,
    RMQ_QUEUE_FOOTAGE_INGEST_DLQ,
    RMQ_ROUTING_FOOTAGE_INGEST,
    RMQ_ROUTING_FOOTAGE_INGEST_DLQ,
    FootageIngestJob,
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
        self._lock = asyncio.Lock()

    async def ensure_topology(self) -> None:
        async with self._lock:
            if self._connection is None or self._connection.is_closed:
                self._connection = await aio_pika.connect_robust(self.rabbitmq_url)
                self._channel = None
                self._exchange = None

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
                dlq = await self._channel.declare_queue(
                    RMQ_QUEUE_FOOTAGE_INGEST_DLQ, durable=True
                )
                await dlq.bind(dlx, routing_key=RMQ_ROUTING_FOOTAGE_INGEST_DLQ)

                queue = await self._channel.declare_queue(
                    RMQ_QUEUE_FOOTAGE_INGEST,
                    durable=True,
                    arguments={
                        "x-dead-letter-exchange": RMQ_DLX_MEDIA,
                        "x-dead-letter-routing-key": RMQ_ROUTING_FOOTAGE_INGEST_DLQ,
                    },
                )
                await queue.bind(exchange, routing_key=RMQ_ROUTING_FOOTAGE_INGEST)
                self._exchange = exchange

    async def publish_ingest_job(self, job: FootageIngestJob) -> None:
        try:
            await self.ensure_topology()
            assert self._exchange is not None
            message = Message(
                body=job.model_dump_json().encode("utf-8"),
                content_type="application/json",
                delivery_mode=DeliveryMode.PERSISTENT,
            )
            await self._exchange.publish(message, routing_key=RMQ_ROUTING_FOOTAGE_INGEST)
        except AppError:
            raise
        except (AMQPError, OSError, TimeoutError) as exc:
            logger.exception("Failed to publish FootageIngestJob %s", job.job_id)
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
