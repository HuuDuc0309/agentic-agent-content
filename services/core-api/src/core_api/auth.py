import hmac
from typing import Annotated

from contracts.enums import ErrorCode
from fastapi import Depends, Header

from core_api.config import Settings, get_settings
from core_api.errors import AppError


async def verify_internal_token(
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
            message="Invalid or missing X-Internal-Service-Token.",
        )


async def get_actor_id(
    x_actor_id: Annotated[str | None, Header(alias="X-Actor-Id")] = None,
) -> str:
    if x_actor_id and x_actor_id.strip():
        return x_actor_id.strip()
    return "local-user"
