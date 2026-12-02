from typing import Annotated

from contracts.api import HealthResponse
from fastapi import APIRouter, Depends, Request
from sqlalchemy import text

from footage_service.config import Settings, get_settings

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health_check(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> HealthResponse:
    db_status = "not_configured"
    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory is not None:
        try:
            async with session_factory() as session:
                await session.execute(text("SELECT 1"))
            db_status = "ok"
        except Exception:
            db_status = "unavailable"

    return HealthResponse(
        status="ok",
        service=settings.service_name,
        details={"database": db_status},
    )
