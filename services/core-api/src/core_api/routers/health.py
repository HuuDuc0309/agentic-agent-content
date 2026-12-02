from typing import Annotated

from contracts.api import HealthResponse
from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from core_api.config import Settings, get_settings
from core_api.db import get_db_session

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health_check(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> HealthResponse:
    db_status = "ok"
    try:
        await session.execute(text("SELECT 1"))
    except Exception as exc:
        db_status = f"error: {type(exc).__name__}"

    overall = "ok" if db_status == "ok" else "degraded"
    return HealthResponse(
        status=overall,
        service=settings.service_name,
        details={"database": db_status},
    )
