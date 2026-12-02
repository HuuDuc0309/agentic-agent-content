import hmac
from typing import Annotated

from contracts.enums import ErrorCode
from fastapi import Depends, Header

from footage_service.config import Settings, get_settings
from footage_service.errors import AppError


async def require_internal_token(
    settings: Annotated[Settings, Depends(get_settings)],
    x_internal_service_token: Annotated[
        str | None, Header(alias="X-Internal-Service-Token")
    ] = None,
) -> None:
    if not x_internal_service_token or not hmac.compare_digest(
        x_internal_service_token, settings.internal_service_token
    ):
        raise AppError(
            code=ErrorCode.UNAUTHORIZED_INTERNAL,
            status_code=401,
            message="Missing or invalid X-Internal-Service-Token",
        )
