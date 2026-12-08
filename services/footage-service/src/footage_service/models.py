from datetime import UTC, datetime
from typing import Any

from contracts.api import FootageItemDTO
from contracts.enums import FootageStatus, IndexStatus, Orientation, SelectionSource
from contracts.models import FootageDescriptorV2, FootageMetadataV0
from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import UserDefinedType

from footage_service.db import FOOTAGE_SCHEMA, Base


class Vector(UserDefinedType):
    """pgvector type used by ``footage.index_rows.embedding``."""

    cache_ok = True

    def __init__(self, dim: int) -> None:
        self.dim = dim

    def get_col_spec(self, **kw: Any) -> str:
        return f"vector({self.dim})"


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

    # --- MVP 2 descriptor & index state ---
    descriptor: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    descriptor_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    index_status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default=IndexStatus.NONE.value,
        server_default=text("'none'"),
    )
    needs_review: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    metadata_suspect: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    completeness: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    usage_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )


class IndexRow(Base):
    """Derived search row built by IndexingService (vector + sparse)."""

    __tablename__ = "index_rows"
    __table_args__ = (
        Index("idx_ir_tsv_en", "tsv_en", postgresql_using="gin"),
        Index("idx_ir_tsv_orig", "tsv_orig", postgresql_using="gin"),
        Index("idx_ir_tags", "topic_tags", postgresql_using="gin"),
        Index("idx_ir_filter", "is_active", "orientation", "duration_s"),
        Index("idx_ir_footage", "footage_id"),
        {"schema": FOOTAGE_SCHEMA},
    )

    row_id: Mapped[str] = mapped_column(Text, primary_key=True)
    footage_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(f"{FOOTAGE_SCHEMA}.items.id", ondelete="CASCADE"),
        nullable=False,
    )
    kind: Mapped[str] = mapped_column(
        Text, nullable=False, default="primary", server_default=text("'primary'")
    )
    segment_start_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    segment_end_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    contract_version: Mapped[str] = mapped_column(Text, nullable=False)
    embedding_model: Mapped[str] = mapped_column(Text, nullable=False)
    template_variant: Mapped[str] = mapped_column(Text, nullable=False)
    embedding_text: Mapped[str] = mapped_column(Text, nullable=False)
    # pgvector column (vector(1024)); DDL + HNSW index owned by Alembic migration 0002.
    embedding: Mapped[list[float]] = mapped_column(Vector(1024), nullable=False)
    tsv_en: Mapped[Any] = mapped_column(TSVECTOR, nullable=False)
    tsv_orig: Mapped[Any] = mapped_column(TSVECTOR, nullable=False)
    shot_type: Mapped[str] = mapped_column(Text, nullable=False)
    mood: Mapped[str] = mapped_column(Text, nullable=False)
    orientation: Mapped[str] = mapped_column(Text, nullable=False)
    duration_s: Mapped[float] = mapped_column(Float, nullable=False)
    topic_tags: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default=text("'{}'::text[]")
    )
    facets: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    source: Mapped[str] = mapped_column(Text, nullable=False)
    needs_review: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    indexed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SearchEvent(Base):
    """One row per search request, for observability and eval."""

    __tablename__ = "search_events"
    __table_args__ = (
        Index("idx_se_scene", "project_id", "scene_id", "created_at"),
        {"schema": FOOTAGE_SCHEMA},
    )

    request_id: Mapped[str] = mapped_column(Text, primary_key=True)
    mode: Mapped[str] = mapped_column(Text, nullable=False)
    profile: Mapped[str] = mapped_column(Text, nullable=False)
    project_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    scene_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    topic_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    request: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    parsed_query: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    candidates: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    coverage: Mapped[str] = mapped_column(Text, nullable=False)
    stages_run: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    stages_skipped: Mapped[dict[str, str]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    llm_calls: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    llm_cost_usd: Mapped[float] = mapped_column(
        Numeric(10, 5), nullable=False, default=0, server_default=text("0")
    )
    index_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    calibration_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SearchFeedback(Base):
    __tablename__ = "search_feedback"
    __table_args__ = ({"schema": FOOTAGE_SCHEMA},)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    request_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(f"{FOOTAGE_SCHEMA}.search_events.request_id"),
        nullable=False,
    )
    project_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    scene_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    feedback_type: Mapped[str] = mapped_column(Text, nullable=False)
    mode: Mapped[str] = mapped_column(Text, nullable=False)
    chosen_footage_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    rank_of_chosen: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rejected_footage_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    raw_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PrefetchResult(Base):
    __tablename__ = "prefetch_results"
    __table_args__ = ({"schema": FOOTAGE_SCHEMA},)

    project_id: Mapped[str] = mapped_column(Text, primary_key=True)
    script_version: Mapped[int] = mapped_column(Integer, primary_key=True)
    scene_id: Mapped[str] = mapped_column(Text, primary_key=True)
    request_id: Mapped[str] = mapped_column(Text, nullable=False)
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    index_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class LlmCache(Base):
    __tablename__ = "llm_cache"
    __table_args__ = ({"schema": FOOTAGE_SCHEMA},)

    cache_key: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    value: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Calibration(Base):
    __tablename__ = "calibration"
    __table_args__ = ({"schema": FOOTAGE_SCHEMA},)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    embedding_model: Mapped[str] = mapped_column(Text, nullable=False)
    template_variant: Mapped[str] = mapped_column(Text, nullable=False)
    pipeline_config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    t_low: Mapped[float] = mapped_column(Float, nullable=False)
    t_high: Mapped[float] = mapped_column(Float, nullable=False)
    dev_report: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ReindexRun(Base):
    __tablename__ = "reindex_runs"
    __table_args__ = ({"schema": FOOTAGE_SCHEMA},)

    run_id: Mapped[str] = mapped_column(Text, primary_key=True)
    scope: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    total: Mapped[int] = mapped_column(Integer, nullable=False)
    done: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    failed: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class FootageSetting(Base):
    """Key/value JSONB settings such as ``index_epoch`` and ``vocab_version``."""

    __tablename__ = "settings"
    __table_args__ = ({"schema": FOOTAGE_SCHEMA},)

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)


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
    descriptor = (
        FootageDescriptorV2.model_validate(row.descriptor) if row.descriptor else None
    )
    index_status = (
        IndexStatus(row.index_status) if row.index_status else IndexStatus.NONE
    )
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
        descriptor=descriptor,
        index_status=index_status,
        needs_review=False if row.needs_review is None else row.needs_review,
        metadata_suspect=(
            False if row.metadata_suspect is None else row.metadata_suspect
        ),
        completeness=row.completeness,
        usage_count=0 if row.usage_count is None else row.usage_count,
        is_active=True if row.is_active is None else row.is_active,
        created_at=row.created_at,
    )
