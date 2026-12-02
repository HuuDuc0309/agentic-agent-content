import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request

from agent_service.config import get_settings
from agent_service.db import close_db
from agent_service.errors import register_exception_handlers
from agent_service.routers.agent import router as agent_router
from agent_service.routers.health import router as health_router


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))
    yield
    await close_db()


def create_app() -> FastAPI:
    app = FastAPI(
        title="AI Content System - Agent Service",
        version="0.1.0",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def attach_request_id(request: Request, call_next):
        request_id = request.headers.get("X-Request-Id") or f"req_{uuid.uuid4().hex[:16]}"
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers.setdefault("X-Request-Id", request_id)
        return response

    register_exception_handlers(app)
    app.include_router(health_router)
    app.include_router(agent_router)
    return app


app = create_app()
