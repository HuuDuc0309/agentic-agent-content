import uuid
from typing import Any

from contracts.enums import ErrorCode
from contracts.errors import ErrorDetail, make_error_response
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

SERVICE_NAME = "agent-service"


class AppError(Exception):
    def __init__(
        self,
        *,
        code: ErrorCode,
        message: str,
        status_code: int,
        details: list[ErrorDetail] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or []


def get_request_id(request: Request) -> str:
    rid = getattr(request.state, "request_id", None)
    if rid:
        return str(rid)
    return request.headers.get("X-Request-Id") or f"req_{uuid.uuid4().hex[:16]}"


def _error_json_response(
    *,
    request: Request,
    status_code: int,
    code: ErrorCode,
    message: str,
    details: list[ErrorDetail] | None = None,
) -> JSONResponse:
    payload = make_error_response(
        code=code,
        message=message,
        service=SERVICE_NAME,
        request_id=get_request_id(request),
        details=details,
    )
    return JSONResponse(status_code=status_code, content=payload.model_dump(mode="json"))


def _map_http_status_to_error_code(status_code: int) -> ErrorCode:
    if status_code == 401:
        return ErrorCode.UNAUTHORIZED_INTERNAL
    if status_code == 403:
        return ErrorCode.FORBIDDEN_PATH
    if status_code == 404:
        return ErrorCode.NOT_FOUND
    if status_code == 409:
        return ErrorCode.CONFLICT_STATE_TRANSITION
    if status_code in (400, 422):
        return ErrorCode.VALIDATION_ERROR
    if status_code in (502, 503):
        return ErrorCode.UPSTREAM_UNAVAILABLE
    if status_code == 504:
        return ErrorCode.DEPENDENCY_TIMEOUT
    return ErrorCode.INTERNAL_ERROR


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return _error_json_response(
            request=request,
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            details=exc.details,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        details: list[ErrorDetail] = []
        for err in exc.errors():
            loc = ".".join(str(p) for p in err.get("loc", []))
            details.append(
                ErrorDetail(
                    field=loc or None,
                    reason=str(err.get("type", "validation_error")),
                    extra={"msg": str(err.get("msg", ""))},
                )
            )
        return _error_json_response(
            request=request,
            status_code=422,
            code=ErrorCode.VALIDATION_ERROR,
            message="Request validation failed.",
            details=details,
        )

    @app.exception_handler(HTTPException)
    async def handle_http_exception(request: Request, exc: HTTPException) -> JSONResponse:
        detail: Any = exc.detail
        message = detail if isinstance(detail, str) else "HTTP error"
        return _error_json_response(
            request=request,
            status_code=exc.status_code,
            code=_map_http_status_to_error_code(exc.status_code),
            message=message,
        )

    @app.exception_handler(Exception)
    async def handle_unhandled_error(request: Request, exc: Exception) -> JSONResponse:
        return _error_json_response(
            request=request,
            status_code=500,
            code=ErrorCode.INTERNAL_ERROR,
            message=f"Internal server error: {type(exc).__name__}",
        )
