import logging

from contracts.enums import ErrorCode
from contracts.errors import ErrorDetail, make_error_response
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)


class AppError(Exception):
    def __init__(
        self,
        *,
        code: ErrorCode,
        status_code: int,
        message: str,
        details: list[ErrorDetail] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.message = message
        self.details = details or []


def get_request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "") or request.headers.get("X-Request-Id", "")


def _map_http_status_to_error_code(status_code: int) -> ErrorCode:
    mapping = {
        401: ErrorCode.UNAUTHORIZED_INTERNAL,
        403: ErrorCode.FORBIDDEN_PATH,
        404: ErrorCode.NOT_FOUND,
        409: ErrorCode.CONFLICT_STATE_TRANSITION,
        422: ErrorCode.VALIDATION_ERROR,
        502: ErrorCode.UPSTREAM_UNAVAILABLE,
        503: ErrorCode.UPSTREAM_UNAVAILABLE,
        504: ErrorCode.DEPENDENCY_TIMEOUT,
    }
    return mapping.get(status_code, ErrorCode.INTERNAL_ERROR)


def register_exception_handlers(app: FastAPI, service_name: str) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        body = make_error_response(
            code=exc.code,
            message=exc.message,
            service=service_name,
            request_id=get_request_id(request),
            details=exc.details,
        )
        return JSONResponse(status_code=exc.status_code, content=body.model_dump(mode="json"))

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        details = [
            ErrorDetail(
                field=".".join(str(part) for part in err.get("loc", [])),
                reason=str(err.get("msg", "validation_error")),
            )
            for err in exc.errors()
        ]
        body = make_error_response(
            code=ErrorCode.VALIDATION_ERROR,
            message="Request validation failed",
            service=service_name,
            request_id=get_request_id(request),
            details=details,
        )
        return JSONResponse(status_code=422, content=body.model_dump(mode="json"))

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        code = _map_http_status_to_error_code(exc.status_code)
        body = make_error_response(
            code=code,
            message=str(exc.detail),
            service=service_name,
            request_id=get_request_id(request),
        )
        return JSONResponse(status_code=exc.status_code, content=body.model_dump(mode="json"))

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled exception in %s", service_name, exc_info=exc)
        body = make_error_response(
            code=ErrorCode.INTERNAL_ERROR,
            message="Internal server error",
            service=service_name,
            request_id=get_request_id(request),
        )
        return JSONResponse(status_code=500, content=body.model_dump(mode="json"))
