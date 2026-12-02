import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request, Response

from footage_service.config import Settings, get_settings
from footage_service.db import create_engine_and_sessionmaker
from footage_service.errors import register_exception_handlers
from footage_service.mq import RabbitMQPublisher
from footage_service.routers.footage import router as footage_router
from footage_service.routers.health import router as health_router
from footage_service.s3 import S3Storage

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = get_settings()
    engine, session_factory = create_engine_and_sessionmaker(settings.database_url)
    s3 = S3Storage(settings)
    mq = RabbitMQPublisher(settings.rabbitmq_url)

    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.s3 = s3
    app.state.mq = mq

    try:
        await mq.ensure_topology()
    except Exception as exc:
        logger.warning("RabbitMQ topology declaration deferred at startup: %s", exc)

    try:
        yield
    finally:
        await mq.close()
        await engine.dispose()


def create_app() -> FastAPI:
    settings = get_settings()
    logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))

    app = FastAPI(
        title="Footage Service",
        version="0.1.0",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next) -> Response:
        request_id = request.headers.get("X-Request-Id") or f"req_{uuid4().hex[:16]}"
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-Id"] = request_id
        return response

    register_exception_handlers(app, service_name=settings.service_name)
    app.include_router(health_router)
    app.include_router(footage_router)
    return app


app = create_app()
