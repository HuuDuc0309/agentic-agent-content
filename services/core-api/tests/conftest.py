from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import pytest
from contracts.api import (
    AgentChatRequest,
    CanonicalizeRequest,
    CanonicalizeResponse,
    FootageBatchSearchRequest,
    FootageBatchSearchResponse,
    FootageCandidate,
    FootageItemDTO,
    FootageListResponse,
    FootageMetadataPatchRequest,
    FootagePresignRequest,
    FootagePresignResponse,
    PrefetchStatusResponse,
    ReindexRunDTO,
    ReindexScope,
    SceneSearchResult,
    SearchBatchV2Request,
    SearchBatchV2Response,
    SearchFeedback,
    SearchRequest,
    SearchResult,
    UsageIncrementRequest,
)
from contracts.enums import ErrorCode, FootageStatus, Orientation, SelectionSource
from contracts.models import (
    CanonicalText,
    FootageDescriptorV2,
    FootageMetadataV0,
    OriginalText,
)
from httpx import ASGITransport, AsyncClient
from pydantic import TypeAdapter
from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from core_api.clients import get_agent_client, get_footage_client
from core_api.config import Settings, get_settings
from core_api.db import get_db_session, get_session_factory
from core_api.errors import AppError
from core_api.main import create_app
from core_api.models import Base

TEST_INTERNAL_TOKEN = "test-internal-token-123"

_FOOTAGE_PAYLOAD = TypeAdapter(FootageDescriptorV2 | FootageMetadataV0)


def _metadata_from_payload(payload: FootageDescriptorV2 | FootageMetadataV0) -> FootageMetadataV0:
    if isinstance(payload, FootageMetadataV0):
        return payload
    original = payload.original
    return FootageMetadataV0(
        title=original.title,
        description=original.visual or original.title,
        summary=original.summary,
        tags=original.keywords,
    )


class FakeAgentClient:
    def __init__(self) -> None:
        self.received_requests: list[tuple[str, AgentChatRequest, str]] = []
        self.events_to_emit: list[tuple[str, dict[str, Any]]] = []

    async def stream_chat(
        self,
        project_id: str,
        payload: AgentChatRequest,
        request_id: str,
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        self.received_requests.append((project_id, payload, request_id))
        for event_name, data in self.events_to_emit:
            yield (event_name, dict(data))


class FakeFootageClient:
    def __init__(self) -> None:
        self.proxy_timeout_s = 5.0
        now = datetime.now(UTC)
        self.items: dict[str, FootageItemDTO] = {
            "ft_ready_1": FootageItemDTO(
                id="ft_ready_1",
                status=FootageStatus.READY,
                raw_key="ft_ready_1/raw.mp4",
                proxy_key="ft_ready_1/proxy.mp4",
                thumbnail_key="ft_ready_1/thumb.jpg",
                proxy_url="http://minio:9000/footage-proxy/ft_ready_1/proxy.mp4",
                thumbnail_url="http://minio:9000/footage-thumb/ft_ready_1/thumb.jpg",
                duration_s=12.0,
                width=1080,
                height=1920,
                orientation=Orientation.VERTICAL,
                source=SelectionSource.LIBRARY,
                metadata=FootageMetadataV0(
                    title="Coffee pour vertical",
                    description="Close-up pouring black coffee in morning sunlight",
                    summary="Morning coffee pour",
                    tags=["coffee", "morning"],
                ),
                is_active=True,
                created_at=now,
            ),
            "ft_processing_1": FootageItemDTO(
                id="ft_processing_1",
                status=FootageStatus.PROCESSING,
                raw_key="ft_processing_1/raw.mp4",
                proxy_key=None,
                thumbnail_key=None,
                duration_s=None,
                metadata=FootageMetadataV0(
                    title="Processing clip",
                    description="Clip still transcoding in worker",
                    tags=[],
                ),
                is_active=True,
                created_at=now,
            ),
        }
        self.presign_calls: list[FootagePresignRequest] = []
        self.search_calls: list[FootageBatchSearchRequest] = []
        self.search_batch_v2_calls: list[SearchBatchV2Request] = []
        self.search_v2_calls: list[SearchRequest] = []
        self.feedback_calls: list[SearchFeedback] = []
        self.usage_increment_calls: list[UsageIncrementRequest] = []
        self.prefetch_status_calls: list[tuple[str, int]] = []
        self.fail_search_batch_v2 = False
        self.fail_search_v2 = False
        self.fail_feedback = False
        self.fail_usage_increment = False
        self.next_search_result: SearchResult | None = None
        self.next_prefetch_status: PrefetchStatusResponse | None = None
        self.last_upload: dict[str, Any] | None = None
        self.last_list_params: dict[str, Any] | None = None
        self.last_descriptor_put: tuple[str, FootageDescriptorV2] | None = None
        self.reindex_runs: dict[str, ReindexRunDTO] = {}

    async def list_footage(
        self,
        *,
        status: FootageStatus | None = None,
        orientation: Orientation | None = None,
        index_status: Any = None,
        needs_review: bool | None = None,
        metadata_suspect: bool | None = None,
        completeness_lt: int | None = None,
        shot_type: Any = None,
        mood: Any = None,
        topic_tag: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> FootageListResponse:
        self.last_list_params = {
            "status": status,
            "orientation": orientation,
            "index_status": index_status,
            "needs_review": needs_review,
            "metadata_suspect": metadata_suspect,
            "completeness_lt": completeness_lt,
            "shot_type": shot_type,
            "mood": mood,
            "topic_tag": topic_tag,
            "limit": limit,
            "offset": offset,
        }
        items = list(self.items.values())
        if status is not None:
            items = [i for i in items if i.status == status]
        if orientation is not None:
            items = [i for i in items if i.orientation == orientation]
        if index_status is not None:
            items = [i for i in items if i.index_status == index_status]
        if needs_review is not None:
            items = [i for i in items if i.needs_review is needs_review]
        if metadata_suspect is not None:
            items = [i for i in items if i.metadata_suspect is metadata_suspect]
        if completeness_lt is not None:
            items = [
                i
                for i in items
                if i.completeness is not None and i.completeness < completeness_lt
            ]
        if shot_type is not None:
            items = [
                i
                for i in items
                if i.descriptor is not None and i.descriptor.shot_type == shot_type
            ]
        if mood is not None:
            items = [
                i
                for i in items
                if i.descriptor is not None and i.descriptor.mood == mood
            ]
        if topic_tag is not None:
            items = [
                i
                for i in items
                if i.descriptor is not None and topic_tag in i.descriptor.topic_tags
            ]
        sliced = items[offset : offset + limit]
        return FootageListResponse(items=sliced, total=len(items))

    async def upload_footage(
        self,
        *,
        filename: str,
        content: bytes,
        content_type: str | None,
        metadata_json: str,
    ) -> FootageItemDTO:
        payload = _FOOTAGE_PAYLOAD.validate_json(metadata_json)
        self.last_upload = {
            "filename": filename,
            "size": len(content),
            "content_type": content_type,
            "metadata_json": metadata_json,
            "payload_type": type(payload).__name__,
        }
        item = FootageItemDTO(
            id="ft_uploaded_1",
            status=FootageStatus.PROCESSING,
            raw_key="ft_uploaded_1/raw.mp4",
            metadata=_metadata_from_payload(payload),
            descriptor=payload if isinstance(payload, FootageDescriptorV2) else None,
            created_at=datetime.now(UTC),
        )
        self.items[item.id] = item
        return item

    async def get_footage(self, footage_id: str) -> FootageItemDTO:
        item = self.items.get(footage_id)
        if item is None:
            raise AppError(
                code=ErrorCode.NOT_FOUND,
                status_code=404,
                message=f"Footage '{footage_id}' not found.",
            )
        return item

    async def patch_footage(
        self, footage_id: str, patch: FootageMetadataPatchRequest
    ) -> FootageItemDTO:
        item = await self.get_footage(footage_id)
        meta_data = item.metadata.model_dump()
        if patch.title is not None:
            meta_data["title"] = patch.title
        if patch.description is not None:
            meta_data["description"] = patch.description
        if patch.summary is not None:
            meta_data["summary"] = patch.summary
        if patch.tags is not None:
            meta_data["tags"] = patch.tags
        updated = item.model_copy(
            update={
                "metadata": FootageMetadataV0.model_validate(meta_data),
                "is_active": patch.is_active if patch.is_active is not None else item.is_active,
            }
        )
        self.items[footage_id] = updated
        return updated

    async def search_batch(
        self, request: FootageBatchSearchRequest
    ) -> FootageBatchSearchResponse:
        self.search_calls.append(request)
        ready = [i for i in self.items.values() if i.status == FootageStatus.READY]
        results = [
            SceneSearchResult(
                scene_id=q.scene_id,
                coverage="good" if ready else "missing",
                candidates=[
                    FootageCandidate(
                        footage=item,
                        score=0.95,
                        match_reasons=["mock_match"],
                    )
                    for item in ready[: q.top_k]
                ],
            )
            for q in request.queries
        ]
        return FootageBatchSearchResponse(results=results)

    async def search_batch_v2(self, request: SearchBatchV2Request) -> SearchBatchV2Response:
        if self.fail_search_batch_v2:
            raise AppError(
                code=ErrorCode.UPSTREAM_UNAVAILABLE,
                status_code=503,
                message="footage-service search_batch unavailable.",
            )
        self.search_batch_v2_calls.append(request)
        return SearchBatchV2Response(results=[], accepted=request.async_prefetch)

    async def search_v2(
        self, request: SearchRequest, *, timeout_s: float | None = None
    ) -> SearchResult:
        if self.fail_search_v2:
            raise AppError(
                code=ErrorCode.UPSTREAM_UNAVAILABLE,
                status_code=503,
                message="footage-service search unavailable.",
            )
        self.search_v2_calls.append(request)
        if self.next_search_result is not None:
            return self.next_search_result
        return SearchResult(
            request_id="req_mock_1",
            coverage="good",
            latency_ms=7,
        )

    async def submit_feedback(self, feedback: SearchFeedback) -> dict[str, Any]:
        if self.fail_feedback:
            raise AppError(
                code=ErrorCode.UPSTREAM_UNAVAILABLE,
                status_code=503,
                message="footage-service feedback unavailable.",
            )
        self.feedback_calls.append(feedback)
        return {"id": f"fb_{len(self.feedback_calls)}", "request_id": feedback.request_id}

    async def usage_increment(self, request: UsageIncrementRequest) -> dict[str, Any]:
        if self.fail_usage_increment:
            raise AppError(
                code=ErrorCode.UPSTREAM_UNAVAILABLE,
                status_code=503,
                message="footage-service usage-increment unavailable.",
            )
        self.usage_increment_calls.append(request)
        return {"updated": len(request.footage_ids)}

    async def get_prefetch_status(
        self, project_id: str, script_version: int
    ) -> PrefetchStatusResponse:
        self.prefetch_status_calls.append((project_id, script_version))
        if self.next_prefetch_status is not None:
            return self.next_prefetch_status
        return PrefetchStatusResponse(
            project_id=project_id,
            script_version=script_version,
            ready=False,
            total_scenes=0,
            completed_scenes=0,
            current_index_epoch=1,
        )

    async def presign(self, request: FootagePresignRequest) -> FootagePresignResponse:
        self.presign_calls.append(request)
        urls = {
            uri: f"http://localhost:9000/presigned/{uri.removeprefix('s3://')}"
            for uri in request.s3_uris
        }
        return FootagePresignResponse(urls=urls)

    async def get_descriptor(self, footage_id: str) -> FootageDescriptorV2:
        item = await self.get_footage(footage_id)
        if item.descriptor is not None:
            return item.descriptor
        return FootageDescriptorV2(
            canonical=CanonicalText(
                visual=item.metadata.description,
                subjects=[],
                actions=[],
                setting="",
                keywords=item.metadata.tags or ["clip", "footage"],
            ),
            original=OriginalText(
                lang="vi",
                title=item.metadata.title,
                visual=item.metadata.description,
                summary=item.metadata.summary,
                keywords=item.metadata.tags,
            ),
        )

    async def put_descriptor(
        self, footage_id: str, descriptor: FootageDescriptorV2
    ) -> FootageItemDTO:
        item = await self.get_footage(footage_id)
        self.last_descriptor_put = (footage_id, descriptor)
        updated = item.model_copy(update={"descriptor": descriptor})
        self.items[footage_id] = updated
        return updated

    async def canonicalize(
        self, footage_id: str, request: CanonicalizeRequest
    ) -> CanonicalizeResponse:
        await self.get_footage(footage_id)
        original = request.original
        return CanonicalizeResponse(
            canonical=CanonicalText(
                visual=original.visual or f"{original.title} clip footage placeholder",
                subjects=[],
                actions=[],
                setting="",
                keywords=original.keywords or ["clip", "footage"],
            ),
            canonical_source="auto_translated",
            warnings=[],
        )

    async def trigger_reindex(self, scope: ReindexScope) -> ReindexRunDTO:
        run = ReindexRunDTO(
            run_id=f"ridx_{len(self.reindex_runs) + 1}",
            scope=scope.model_dump(mode="json"),
            total=len(self.items),
            done=0,
            failed=0,
            started_at=datetime.now(UTC),
        )
        self.reindex_runs[run.run_id] = run
        return run

    async def get_reindex_run(self, run_id: str) -> ReindexRunDTO:
        run = self.reindex_runs.get(run_id)
        if run is None:
            raise AppError(
                code=ErrorCode.NOT_FOUND,
                status_code=404,
                message=f"Reindex run '{run_id}' not found.",
            )
        return run


@pytest.fixture
def test_settings() -> Settings:
    return Settings(
        database_url="sqlite+aiosqlite:///:memory:",
        internal_service_token=TEST_INTERNAL_TOKEN,
        mock_ai_asset_uri="s3://footage-proxy/mock/placeholder.mp4",
        minio_bucket_proxy="footage-proxy",
    )


@pytest.fixture
async def db_session_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        execution_options={"schema_translate_map": {"core": None}},
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_sqlite_fk(dbapi_connection, _connection_record):  # type: ignore[no-untyped-def]
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    yield session_factory

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.fixture
def fake_agent_client() -> FakeAgentClient:
    return FakeAgentClient()


@pytest.fixture
def fake_footage_client() -> FakeFootageClient:
    return FakeFootageClient()


@pytest.fixture
async def client(
    db_session_factory: async_sessionmaker[AsyncSession],
    test_settings: Settings,
    fake_agent_client: FakeAgentClient,
    fake_footage_client: FakeFootageClient,
) -> AsyncIterator[AsyncClient]:
    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with db_session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_session_factory] = lambda: db_session_factory
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_agent_client] = lambda: fake_agent_client
    app.dependency_overrides[get_footage_client] = lambda: fake_footage_client

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as ac:
        yield ac


@pytest.fixture
def internal_headers() -> dict[str, str]:
    return {"X-Internal-Service-Token": TEST_INTERNAL_TOKEN}
