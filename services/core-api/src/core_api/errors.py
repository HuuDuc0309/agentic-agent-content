import logging
import uuid
from contextvars import ContextVar

from contracts.enums import ErrorCode
from contracts.errors import ErrorDetail, make_error_response
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

SERVICE_NAME = "core-api"
request_id_ctx: ContextVar[str] = ContextVar("request_id", default="")


def get_request_id(request: Request | None = None) -> str:
    if request is not None:
        rid = getattr(request.state, "request_id", None)
        if rid:
            return str(rid)
    return request_id_ctx.get() or f"req_{uuid.uuid4().hex[:16]}"


class AppError(Exception):
    def __init__(
        self,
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


def _status_to_error_code(status_code: int) -> ErrorCode:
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


def _error_json_response(
    *,
    status_code: int,
    code: ErrorCode,
    message: str,
    request_id: str,
    details: list[ErrorDetail] | None = None,
) -> JSONResponse:
    payload = make_error_response(
        code=code,
        message=message,
        service=SERVICE_NAME,
        request_id=request_id,
        details=details,
    )
    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(mode="json"),
        headers={"X-Request-Id": request_id},
    )


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return _error_json_response(
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            request_id=get_request_id(request),
            details=exc.details,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        details = [
            ErrorDetail(
                field=".".join(str(part) for part in err.get("loc", [])),
                reason=str(err.get("type", "validation_error")),
                extra={"msg": str(err.get("msg", ""))},
            )
            for err in exc.errors()
        ]
        return _error_json_response(
            status_code=422,
            code=ErrorCode.VALIDATION_ERROR,
            message="Request validation failed.",
            request_id=get_request_id(request),
            details=details,
        )

    @app.exception_handler(ValidationError)
    async def handle_pydantic_validation(
        request: Request, exc: ValidationError
    ) -> JSONResponse:
        details = [
            ErrorDetail(
                field=".".join(str(part) for part in err.get("loc", [])),
                reason=str(err.get("type", "validation_error")),
                extra={"msg": str(err.get("msg", ""))},
            )
            for err in exc.errors()
        ]
        return _error_json_response(
            status_code=422,
            code=ErrorCode.VALIDATION_ERROR,
            message="Validation failed.",
            request_id=get_request_id(request),
            details=details,
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        code = _status_to_error_code(exc.status_code)
        detail_msg = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        return _error_json_response(
            status_code=exc.status_code,
            code=code,
            message=detail_msg,
            request_id=get_request_id(request),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_exception(request: Request, exc: Exception) -> JSONResponse:
        rid = get_request_id(request)
        logger.exception("Unhandled exception [request_id=%s]", rid, exc_info=exc)
        return _error_json_response(
            status_code=500,
            code=ErrorCode.INTERNAL_ERROR,
            message="Internal server error.",
            request_id=rid,
        )
