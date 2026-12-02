from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
from contracts.events import FootageIngestJob
from sqlalchemy.dialects import postgresql

from footage_service.config import Settings, get_settings
from footage_service.db import get_db
from footage_service.main import create_app
from footage_service.models import FootageItem
from footage_service.mq import get_mq
from footage_service.s3 import S3Storage, get_s3


class FakeExecuteResult:
    def __init__(self, *, scalar_val: Any = None, rows: list[Any] | None = None) -> None:
        self._scalar_val = scalar_val
        self._rows = rows or []

    def scalar_one(self) -> Any:
        return self._scalar_val

    def scalars(self) -> "FakeExecuteResult":
        return self

    def all(self) -> list[Any]:
        return self._rows


class FakeAsyncSession:
    def __init__(self) -> None:
        self.items: dict[str, FootageItem] = {}
        self.added: list[Any] = []
        self.committed: bool = False
        self.rolled_back: bool = False
        self.executed_sql: list[str] = []
        self.search_rows_override: list[tuple[FootageItem, float]] | None = None

    def add(self, obj: Any) -> None:
        self.added.append(obj)
        if isinstance(obj, FootageItem):
            if obj.created_at is None:
                obj.created_at = datetime.now(UTC)
            if obj.source is None:
                obj.source = "library"
            if obj.is_active is None:
                obj.is_active = True
            self.items[obj.id] = obj

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        self.committed = True

    async def rollback(self) -> None:
        self.rolled_back = True
        for obj in self.added:
            if isinstance(obj, FootageItem):
                self.items.pop(obj.id, None)
        self.added.clear()

    async def get(self, model: type[Any], ident: str) -> Any:
        if model is FootageItem:
            return self.items.get(ident)
        return None

    async def execute(self, stmt: Any) -> FakeExecuteResult:
        compiled = str(
            stmt.compile(
                dialect=postgresql.dialect(),
                compile_kwargs={"literal_binds": False},
            )
        )
        self.executed_sql.append(compiled)

        if self.search_rows_override is not None and "ts_rank" in compiled:
            return FakeExecuteResult(rows=self.search_rows_override)

        if "count(*)" in compiled.lower():
            rows = self._filter_items_from_sql(stmt, compiled)
            return FakeExecuteResult(scalar_val=len(rows))

        rows = self._filter_items_from_sql(stmt, compiled)
        return FakeExecuteResult(rows=rows)

    def _filter_items_from_sql(self, stmt: Any, compiled: str) -> list[FootageItem]:
        params = stmt.compile(dialect=postgresql.dialect()).params
        rows = list(self.items.values())

        if "items.status =" in compiled:
            status_vals = [v for k, v in params.items() if k.startswith("status")]
            if status_vals:
                rows = [r for r in rows if r.status == status_vals[0]]
        if "items.orientation =" in compiled:
            ori_vals = [v for k, v in params.items() if k.startswith("orientation")]
            if ori_vals:
                rows = [r for r in rows if r.orientation == ori_vals[0]]

        rows.sort(key=lambda r: r.created_at, reverse=True)
        return rows


class FakeMQPublisher:
    def __init__(self) -> None:
        self.published_jobs: list[FootageIngestJob] = []
        self.fail_on_publish: Exception | None = None

    async def ensure_topology(self) -> None:
        return None

    async def publish_ingest_job(self, job: FootageIngestJob) -> None:
        if self.fail_on_publish is not None:
            raise self.fail_on_publish
        self.published_jobs.append(job)

    async def close(self) -> None:
        return None


def make_test_settings() -> Settings:
    return Settings(
        app_env="test",
        internal_service_token="test-internal-token",
        database_url="postgresql+asyncpg://postgres:postgres@localhost:5432/ai_content_test",
        rabbitmq_url="amqp://guest:guest@localhost:5672/",
        minio_endpoint="http://minio:9000",
        minio_public_endpoint="http://localhost:9000",
        minio_access_key="minioadmin",
        minio_secret_key="minioadmin",
        minio_region="us-east-1",
        footage_service_url="http://footage-service:8002",
    )


@pytest.fixture
def test_settings() -> Settings:
    return make_test_settings()


@pytest.fixture
def fake_db() -> FakeAsyncSession:
    return FakeAsyncSession()


@pytest.fixture
def fake_s3(test_settings: Settings) -> S3Storage:
    s3 = S3Storage(test_settings)
    s3._internal_client = MagicMock()
    return s3


@pytest.fixture
def fake_mq() -> FakeMQPublisher:
    return FakeMQPublisher()


@pytest.fixture
async def client(
    test_settings: Settings,
    fake_db: FakeAsyncSession,
    fake_s3: S3Storage,
    fake_mq: FakeMQPublisher,
) -> AsyncIterator[httpx.AsyncClient]:
    get_settings.cache_clear()
    app = create_app()

    async def _override_db() -> AsyncIterator[FakeAsyncSession]:
        yield fake_db

    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_s3] = lambda: fake_s3
    app.dependency_overrides[get_mq] = lambda: fake_mq

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac

    app.dependency_overrides.clear()
    get_settings.cache_clear()


@pytest.fixture
def auth_headers(test_settings: Settings) -> dict[str, str]:
    return {"X-Internal-Service-Token": test_settings.internal_service_token}
