from typing import Annotated

from contracts.api import HealthResponse
from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from agent_service.config import Settings, get_settings
from agent_service.db import get_db

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health_check(
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> HealthResponse:
    db_status = "ok"
    try:
        await db.execute(text("SELECT 1"))
    except Exception:
        db_status = "unavailable"

    return HealthResponse(
        status="ok",
        service=settings.service_name,
        details={
            "database": db_status,
            "model": settings.claude_model,
            "workspaces_root": str(settings.agent_workspaces_root),
        },
    )
