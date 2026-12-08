import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.responses import Response

from core_api.config import get_settings
from core_api.db import dispose_default_engine
from core_api.errors import register_exception_handlers, request_id_ctx
from core_api.routers import (
    chat,
    footage_library,
    health,
    internal,
    internal_footage,
    projects,
    scripts,
    topics,
    verify,
)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    yield
    await dispose_default_engine()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="AI Content & Video Production - Core API",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-Id"],
    )

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next) -> Response:
        incoming = request.headers.get("X-Request-Id")
        request_id = (
            incoming.strip()
            if incoming and incoming.strip()
            else f"req_{uuid.uuid4().hex[:16]}"
        )
        request.state.request_id = request_id
        token = request_id_ctx.set(request_id)
        try:
            response = await call_next(request)
        finally:
            request_id_ctx.reset(token)
        response.headers["X-Request-Id"] = request_id
        return response

    register_exception_handlers(app)

    app.include_router(health.router)
    app.include_router(topics.router)
    app.include_router(projects.router)
    app.include_router(scripts.router)
    app.include_router(chat.router)
    app.include_router(verify.router)
    app.include_router(footage_library.router)
    app.include_router(internal.router)
    app.include_router(internal_footage.router)

    return app


app = create_app()
