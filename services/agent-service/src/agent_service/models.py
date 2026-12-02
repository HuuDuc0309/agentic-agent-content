from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Integer, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from agent_service.db import Base


class AgentSession(Base):
    __tablename__ = "sessions"
    __table_args__ = {"schema": "agent"}

    project_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    sdk_session_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    workspace_path: Mapped[str] = mapped_column(String(512), nullable=False)
    topic_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    topic_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_seen_script_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    last_seen_snapshot: Mapped[dict[str, Any] | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
        onupdate=lambda: datetime.now(UTC),
    )
