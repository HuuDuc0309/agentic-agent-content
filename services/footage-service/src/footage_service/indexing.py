"""Single indexing path for live updates and batch reindex (TDD §7.5, §7.7)."""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from contracts.api import IndexStatusDTO, ReindexRunDTO, ReindexScope
from contracts.enums import FootageStatus, IndexStatus
from contracts.events import FootageIndexJob, FootageReindexJob
from contracts.footage_utils import (
    compute_completeness,
    compute_descriptor_hash,
    lint_descriptor,
    render_embedding_text,
)
from contracts.models import FootageDescriptorV2
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from footage_service.config import Settings
from footage_service.models import (
    FOOTAGE_SCHEMA,
    FootageItem,
    FootageSetting,
    IndexRow,
    ReindexRun,
)
from footage_service.providers.embedding import EmbeddingProvider, EmbeddingUnavailableError
from footage_service.text_prep import prepare_orig_sparse_text

CONTRACT_VERSION = "0.2"
REINDEX_BATCH_SIZE = 16
INDEX_ROWS_NEXT = "index_rows_next"


@dataclass
class IndexingDependencies:
    session: AsyncSession
    settings: Settings
    embedding: EmbeddingProvider
    publish_index_job: Any
    publish_reindex_job: Any


def weighted_tsvector(config: str, chunks: list[tuple[str, str]]) -> Any:
    """Build ``setweight(...) || setweight(...)`` for the given config."""
    expression = None
    for content, weight in chunks:
        piece = func.setweight(
            func.to_tsvector(config, content),
            weight,
        )
        expression = piece if expression is None else expression.op("||")(piece)
    return expression


def english_tsvector(descriptor: FootageDescriptorV2) -> Any:
    canonical = descriptor.canonical
    return weighted_tsvector(
        "english",
        [
            (" ".join(canonical.keywords), "A"),
            (" ".join([*canonical.subjects, *canonical.actions]), "B"),
            (canonical.visual, "C"),
            (canonical.setting, "D"),
        ],
    )


def original_tsvector(descriptor: FootageDescriptorV2) -> Any:
    original = descriptor.original
    return weighted_tsvector(
        "simple",
        [
            (func.unaccent(prepare_orig_sparse_text(" ".join(original.keywords))), "A"),
            (
                func.unaccent(
                    prepare_orig_sparse_text(
                        " ".join([original.title, descriptor.on_screen_text])
                    )
                ),
                "B",
            ),
            (
                func.unaccent(
                    prepare_orig_sparse_text(" ".join([original.visual, original.summary]))
                ),
                "C",
            ),
        ],
    )


class IndexingService:
    def __init__(self, deps: IndexingDependencies) -> None:
        self.session = deps.session
        self.settings = deps.settings
        self.embedding = deps.embedding
        self._publish_index_job = deps.publish_index_job
        self._publish_reindex_job = deps.publish_reindex_job

    async def maybe_index(self, footage_id: str) -> IndexStatusDTO | None:
        row = await self.session.get(FootageItem, footage_id)
        if row is None or row.status != FootageStatus.READY.value or not row.descriptor:
            return None
        return await self.index(footage_id)

    async def index(
        self,
        footage_id: str,
        *,
        force: bool = False,
        run_id: str | None = None,
    ) -> IndexStatusDTO:
        row = await self.session.get(FootageItem, footage_id)
        if row is None or not row.descriptor:
            return IndexStatusDTO(
                footage_id=footage_id,
                index_status=IndexStatus.NONE,
                error="descriptor missing",
            )
        descriptor = FootageDescriptorV2.model_validate(row.descriptor)
        descriptor_hash = compute_descriptor_hash(descriptor)
        if (
            not force
            and row.index_status == IndexStatus.INDEXED.value
            and row.descriptor_hash == descriptor_hash
            and await self._current_row_matches(footage_id, descriptor_hash)
        ):
            return IndexStatusDTO(
                footage_id=footage_id,
                index_status=IndexStatus.INDEXED,
                descriptor_hash=descriptor_hash,
                skipped=True,
            )

        embedding_text = render_embedding_text(
            descriptor.canonical.visual,
            descriptor.canonical.subjects,
            descriptor.canonical.actions,
            descriptor.canonical.setting,
            variant=self.settings.template_variant,
        )
        try:
            vectors = await self.embedding.embed_passage([embedding_text])
        except EmbeddingUnavailableError as exc:
            row.index_status = IndexStatus.PENDING.value
            await self.session.flush()
            await self._publish_index_job(
                FootageIndexJob(
                    job_id=f"job_{uuid4().hex[:16]}",
                    footage_id=footage_id,
                    descriptor_hash=descriptor_hash,
                    contract_version=CONTRACT_VERSION,
                    embedding_model=self.settings.embedding_model,
                    template_variant=self.settings.template_variant,
                    force=force,
                )
            )
            return IndexStatusDTO(
                footage_id=footage_id,
                index_status=IndexStatus.PENDING,
                descriptor_hash=descriptor_hash,
                error=str(exc),
            )

        await self._replace_primary_row(
            row,
            descriptor,
            descriptor_hash,
            embedding_text,
            vectors[0],
        )
        await self._increment_settings()
        if run_id is not None:
            await self._increment_run(run_id, failed=False)
        await self.session.flush()
        return IndexStatusDTO(
            footage_id=footage_id,
            index_status=IndexStatus.INDEXED,
            descriptor_hash=descriptor_hash,
        )

    async def record_failed(self, run_id: str) -> None:
        """Count a failed clip towards ``reindex_runs.failed`` for ``run_id``."""
        await self._increment_run(run_id, failed=True)
        await self.session.flush()

    async def start_reindex(self, scope: ReindexScope) -> ReindexRunDTO:
        ids = await self._resolve_scope(scope)
        run = ReindexRun(
            run_id=f"re_{uuid4().hex[:16]}",
            scope=scope.model_dump(mode="json"),
            total=len(ids),
            done=0,
            failed=0,
            started_at=datetime.now(UTC),
        )
        self.session.add(run)
        await self.session.flush()
        for footage_id in ids:
            await self._publish_reindex_job(
                FootageReindexJob(
                    run_id=run.run_id,
                    footage_id=footage_id,
                    contract_version=CONTRACT_VERSION,
                    embedding_model=self.settings.embedding_model,
                    template_variant=self.settings.template_variant,
                )
            )
        return self._run_dto(run)

    async def prepare_next_index_table(self, dimensions: int) -> None:
        """Create ``footage.index_rows_next`` when the vector dimension changes.

        The live table is left untouched. Swapping names is a separate operation
        after the next table has been fully populated.
        """
        if dimensions == self.settings.embedding_dim:
            return
        await self.session.execute(
            text(
                f"CREATE TABLE IF NOT EXISTS {FOOTAGE_SCHEMA}.{INDEX_ROWS_NEXT} "
                f"(LIKE {FOOTAGE_SCHEMA}.index_rows INCLUDING ALL)"
            )
        )
        await self.session.execute(
            text(
                f"ALTER TABLE {FOOTAGE_SCHEMA}.{INDEX_ROWS_NEXT} "
                f"ALTER COLUMN embedding TYPE vector({int(dimensions)})"
            )
        )

    async def _current_row_matches(self, footage_id: str, descriptor_hash: str) -> bool:
        stmt = select(IndexRow).where(
            IndexRow.footage_id == footage_id,
            IndexRow.kind == "primary",
            IndexRow.contract_version == CONTRACT_VERSION,
            IndexRow.embedding_model == self.settings.embedding_model,
            IndexRow.template_variant == self.settings.template_variant,
        )
        current = (await self.session.execute(stmt)).scalar_one_or_none()
        if current is None:
            return False
        row = await self.session.get(FootageItem, footage_id)
        if row is None or not row.descriptor:
            return False
        descriptor = FootageDescriptorV2.model_validate(row.descriptor)
        expected = render_embedding_text(
            descriptor.canonical.visual,
            descriptor.canonical.subjects,
            descriptor.canonical.actions,
            descriptor.canonical.setting,
            variant=self.settings.template_variant,
        )
        return row.descriptor_hash == descriptor_hash and current.embedding_text == expected

    async def _replace_primary_row(
        self,
        row: FootageItem,
        descriptor: FootageDescriptorV2,
        descriptor_hash: str,
        embedding_text: str,
        vector: list[float],
    ) -> None:
        existing = (
            await self.session.execute(
                select(IndexRow).where(
                    IndexRow.footage_id == row.id,
                    IndexRow.kind == "primary",
                )
            )
        ).scalars().all()
        for old in existing:
            await self.session.delete(old)
        await self.session.flush()

        completeness, _missing = compute_completeness(descriptor)
        lint = lint_descriptor(descriptor)
        index_row = IndexRow(
            row_id=f"ir_{uuid4().hex[:16]}",
            footage_id=row.id,
            kind="primary",
            contract_version=CONTRACT_VERSION,
            embedding_model=self.settings.embedding_model,
            template_variant=self.settings.template_variant,
            embedding_text=embedding_text,
            embedding=vector,
            tsv_en=english_tsvector(descriptor),
            tsv_orig=original_tsvector(descriptor),
            shot_type=descriptor.shot_type.value,
            mood=descriptor.mood.value,
            orientation=row.orientation or "unknown",
            duration_s=row.duration_s or 0.0,
            topic_tags=list(descriptor.topic_tags),
            facets=descriptor.facets,
            source=row.source,
            needs_review=not descriptor.canonical_reviewed or bool(lint.get("warnings")),
            is_active=row.is_active,
            indexed_at=datetime.now(UTC),
        )
        self.session.add(index_row)
        row.descriptor_hash = descriptor_hash
        row.index_status = IndexStatus.INDEXED.value
        row.completeness = completeness
        row.needs_review = index_row.needs_review

    async def _increment_settings(self) -> None:
        for key in ("index_epoch", "vocab_version"):
            setting = await self.session.get(FootageSetting, key)
            current = int(setting.value) if setting is not None else 0
            if setting is None:
                self.session.add(FootageSetting(key=key, value=current + 1))
            else:
                setting.value = current + 1

    async def _increment_run(self, run_id: str, *, failed: bool) -> None:
        run = await self.session.get(ReindexRun, run_id)
        if run is None:
            return
        if failed:
            run.failed += 1
        else:
            run.done += 1
        if run.done + run.failed >= run.total:
            run.finished_at = datetime.now(UTC)

    async def _resolve_scope(self, scope: ReindexScope) -> list[str]:
        if scope.scope == "ids":
            return list(scope.footage_ids)
        filters = [FootageItem.descriptor.is_not(None)]
        if scope.scope == "stale":
            filters.append(FootageItem.index_status == IndexStatus.STALE.value)
        rows = (
            await self.session.execute(select(FootageItem.id).where(*filters))
        ).scalars().all()
        return [str(item) for item in rows]

    @staticmethod
    def _run_dto(run: ReindexRun) -> ReindexRunDTO:
        return ReindexRunDTO(
            run_id=run.run_id,
            scope=run.scope,
            total=run.total,
            done=run.done,
            failed=run.failed,
            started_at=run.started_at,
            finished_at=run.finished_at,
        )