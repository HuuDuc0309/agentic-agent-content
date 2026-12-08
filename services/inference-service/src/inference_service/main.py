import hmac
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import uuid4

from contracts.api import EmbedRequest, EmbedResponse, HealthResponse, RerankRequest
from contracts.enums import ErrorCode
from contracts.errors import ErrorResponse, make_error_response
from fastapi import Depends, FastAPI, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from inference_service.clients import EmbeddingClient, InferenceError
from inference_service.config import Settings, get_settings

logger = logging.getLogger(__name__)


def _request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "") or request.headers.get("X-Request-Id", "")


def _error_body(
    request: Request,
    settings: Settings,
    *,
    code: ErrorCode,
    message: str,
) -> dict:
    body = make_error_response(
        code=code,
        message=message,
        service=settings.service_name,
        request_id=_request_id(request),
    )
    return body.model_dump(mode="json")


async def require_internal_token(
    settings: Annotated[Settings, Depends(get_settings)],
    x_internal_service_token: Annotated[
        str | None, Header(alias="X-Internal-Service-Token")
    ] = None,
) -> None:
    if not x_internal_service_token or not hmac.compare_digest(
        x_internal_service_token, settings.internal_service_token
    ):
        raise InferenceError(
            code=ErrorCode.UNAUTHORIZED_INTERNAL,
            status_code=401,
            message="Missing or invalid X-Internal-Service-Token",
        )


def create_app() -> FastAPI:
    settings = get_settings()
    logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        application_settings: Settings = getattr(app.state, "settings", settings)
        client = EmbeddingClient(application_settings)
        app.state.embedding_client = client
        try:
            yield
        finally:
            await client.aclose()

    app = FastAPI(
        title="Inference Service",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = settings

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next) -> Response:
        request_id = request.headers.get("X-Request-Id") or f"req_{uuid4().hex[:16]}"
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-Id"] = request_id
        return response

    def current_settings(request: Request) -> Settings:
        return getattr(request.app.state, "settings", settings)

    def embedding_client(request: Request) -> EmbeddingClient:
        client = getattr(request.app.state, "embedding_client", None)
        if client is None:
            client = EmbeddingClient(current_settings(request))
            request.app.state.embedding_client = client
        return client

    @app.exception_handler(InferenceError)
    async def handle_inference_error(request: Request, exc: InferenceError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_body(
                request,
                current_settings(request),
                code=exc.code,
                message=exc.message,
            ),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=_error_body(
                request,
                current_settings(request),
                code=ErrorCode.VALIDATION_ERROR,
                message="Request validation failed",
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        mapping = {
            401: ErrorCode.UNAUTHORIZED_INTERNAL,
            403: ErrorCode.FORBIDDEN_PATH,
            404: ErrorCode.NOT_FOUND,
            422: ErrorCode.VALIDATION_ERROR,
            502: ErrorCode.UPSTREAM_UNAVAILABLE,
            503: ErrorCode.UPSTREAM_UNAVAILABLE,
            504: ErrorCode.DEPENDENCY_TIMEOUT,
        }
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_body(
                request,
                current_settings(request),
                code=mapping.get(exc.status_code, ErrorCode.INTERNAL_ERROR),
                message=str(exc.detail),
            ),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled exception in inference-service", exc_info=exc)
        return JSONResponse(
            status_code=500,
            content=_error_body(
                request,
                current_settings(request),
                code=ErrorCode.INTERNAL_ERROR,
                message="Internal server error",
            ),
        )

    @app.get("/health", response_model=HealthResponse)
    async def health_check(request: Request) -> HealthResponse:
        settings_obj = current_settings(request)
        return HealthResponse(
            status="ok",
            service=settings_obj.service_name,
            details={
                "embedding_model": settings_obj.embedding_model,
                "dim": settings_obj.embedding_dim,
                "rerank_configured": bool(settings_obj.rerank_model),
                "embedding_provider_configured": bool(
                    settings_obj.embedding_provider_base_url
                ),
            },
        )

    @app.post(
        "/embed",
        response_model=EmbedResponse,
        dependencies=[Depends(require_internal_token)],
    )
    async def embed(
        payload: EmbedRequest,
        request: Request,
    ) -> EmbedResponse:
        client = embedding_client(request)
        return await client.embed(payload)

    @app.post(
        "/rerank",
        response_model=None,
        responses={501: {"model": ErrorResponse}},
        dependencies=[Depends(require_internal_token)],
    )
    async def rerank(payload: RerankRequest, request: Request) -> Response:
        settings_obj = current_settings(request)
        if not settings_obj.rerank_model:
            return JSONResponse(
                status_code=501,
                content=_error_body(
                    request,
                    settings_obj,
                    code=ErrorCode.UPSTREAM_UNAVAILABLE,
                    message="Rerank model is not configured in MVP 2",
                ),
            )
        # Placeholder for a future reranker implementation.
        return JSONResponse(
            status_code=501,
            content=_error_body(
                request,
                settings_obj,
                code=ErrorCode.UPSTREAM_UNAVAILABLE,
                message="Rerank provider is not implemented in MVP 2",
            ),
        )

    return app


app = create_app()