from datetime import UTC, datetime
from typing import Any

from contracts.api import FootageItemDTO
from contracts.enums import FootageStatus, Orientation, SelectionSource
from contracts.models import FootageMetadataV0
from sqlalchemy import Boolean, DateTime, Float, Index, Integer, String, func, text
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from footage_service.db import FOOTAGE_SCHEMA, Base


class FootageItem(Base):
    __tablename__ = "items"
    __table_args__ = (
        Index("ix_footage_items_search_tsv", "search_tsv", postgresql_using="gin"),
        Index("ix_footage_items_status_active", "status", "is_active"),
        Index("ix_footage_items_created_at", "created_at"),
        {"schema": FOOTAGE_SCHEMA},
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=FootageStatus.PROCESSING.value
    )
    raw_key: Mapped[str] = mapped_column(String(512), nullable=False)
    proxy_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    thumbnail_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    duration_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    orientation: Mapped[str | None] = mapped_column(String(16), nullable=True)
    source: Mapped[str] = mapped_column(
        String(32), nullable=False, default=SelectionSource.LIBRARY.value
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column("metadata", JSONB, nullable=False)
    search_tsv: Mapped[Any] = mapped_column(TSVECTOR, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )


def build_search_text(metadata: FootageMetadataV0) -> str:
    parts = [
        metadata.title.strip(),
        metadata.description.strip(),
        metadata.summary.strip(),
        *(tag.strip() for tag in metadata.tags if tag and tag.strip()),
    ]
    return " ".join(part for part in parts if part)


def footage_row_to_dto(
    row: FootageItem,
    *,
    proxy_url: str | None = None,
    thumbnail_url: str | None = None,
) -> FootageItemDTO:
    return FootageItemDTO(
        id=row.id,
        status=FootageStatus(row.status),
        raw_key=row.raw_key,
        proxy_key=row.proxy_key,
        thumbnail_key=row.thumbnail_key,
        proxy_url=proxy_url,
        thumbnail_url=thumbnail_url,
        duration_s=row.duration_s,
        width=row.width,
        height=row.height,
        orientation=Orientation(row.orientation) if row.orientation else None,
        source=SelectionSource(row.source) if row.source else SelectionSource.LIBRARY,
        metadata=FootageMetadataV0.model_validate(row.metadata_json),
        is_active=True if row.is_active is None else row.is_active,
        created_at=row.created_at,
    )
