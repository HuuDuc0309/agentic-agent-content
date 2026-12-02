import hmac
from typing import Annotated

from contracts.enums import ErrorCode
from fastapi import Depends, Header

from agent_service.config import Settings, get_settings
from agent_service.errors import AppError


async def verify_internal_token(
    x_internal_service_token: Annotated[
        str | None, Header(alias="X-Internal-Service-Token")
    ] = None,
    settings: Annotated[Settings, Depends(get_settings)] = ...,
) -> str:
    expected = settings.internal_service_token
    if not x_internal_service_token or not expected:
        raise AppError(
            code=ErrorCode.UNAUTHORIZED_INTERNAL,
            status_code=401,
            message="Missing or invalid X-Internal-Service-Token.",
        )
    if not hmac.compare_digest(x_internal_service_token, expected):
        raise AppError(
            code=ErrorCode.UNAUTHORIZED_INTERNAL,
            status_code=401,
            message="Invalid X-Internal-Service-Token.",
        )
    return x_internal_service_token
