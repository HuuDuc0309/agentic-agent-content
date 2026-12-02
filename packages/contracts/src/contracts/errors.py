from typing import Any

from pydantic import BaseModel, Field

from contracts.enums import ErrorCode


class ErrorDetail(BaseModel):
    field: str | None = None
    reason: str
    extra: dict[str, Any] = Field(default_factory=dict)


class ErrorBody(BaseModel):
    code: ErrorCode
    message: str
    details: list[ErrorDetail] = Field(default_factory=list)
    request_id: str = ""
    service: str


class ErrorResponse(BaseModel):
    error: ErrorBody


def make_error_response(
    *,
    code: ErrorCode,
    message: str,
    service: str,
    request_id: str = "",
    details: list[ErrorDetail] | None = None,
) -> ErrorResponse:
    return ErrorResponse(
        error=ErrorBody(
            code=code,
            message=message,
            details=details or [],
            request_id=request_id,
            service=service,
        )
    )
