from __future__ import annotations

import asyncio
import io
import json
import shutil
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import aio_pika
import httpx
import pytest
import pytest_asyncio
from agent_service.agent_runner import AgentRunner
from agent_service.config import Settings as AgentSettings
from agent_service.config import get_settings as get_agent_settings
from agent_service.db import Base as AgentBase
from agent_service.db import get_db as get_agent_db
from agent_service.main import create_app as create_agent_app
from agent_service.routers.agent import get_agent_runner
from botocore.exceptions import ClientError
from contracts.events import MAX_INGEST_RETRIES, FootageIngestJob
from contracts.models import FootageMetadataV0
from core_api import clients as core_api_clients
from core_api.clients import (
    AgentServiceClient,
    FootageServiceClient,
    get_agent_client,
    get_footage_client,
)
from core_api.config import Settings as CoreSettings
from core_api.config import get_settings as get_core_settings
from core_api.db import get_db_session as get_core_db_session
from core_api.db import get_session_factory as get_core_session_factory
from core_api.main import create_app as create_core_app
from core_api.models import Base as CoreBase
from fastapi import FastAPI
from footage_service.config import Settings as FootageSettings
from footage_service.config import get_settings as get_footage_settings
from footage_service.db import get_db as get_footage_db
from footage_service.main import create_app as create_footage_app
from footage_service.models import FootageItem, build_search_text
from footage_service.mq import get_mq
from footage_service.s3 import S3Storage as FootageS3Storage
from footage_service.s3 import get_s3
from media_worker.config import Settings as WorkerSettings
from media_worker.s3 import S3Storage as WorkerS3Storage
from media_worker.worker import MediaIngestWorker
from sqlalchemy import event
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

INTEGRATION_INTERNAL_TOKEN = "integration-internal-token-xyz"
MOCK_AI_ASSET_URI = "s3://footage-proxy/mock/placeholder.mp4"


# ---------------------------------------------------------------------------
# In-memory S3 Backend & Boto3 Client Stub (shared across footage & worker)
# ---------------------------------------------------------------------------
class InMemoryS3Backend:
    """Shared in-memory S3 object store keyed by (bucket, key)."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {
            ("footage-proxy", "mock/placeholder.mp4"): b"mock-ai-placeholder-mp4",
        }
        self.content_types: dict[tuple[str, str], str | None] = {
            ("footage-proxy", "mock/placeholder.mp4"): "video/mp4",
        }

    def put_bytes(
        self, bucket: str, key: str, data: bytes, content_type: str | None = None
    ) -> None:
        clean_key = key.lstrip("/")
        self.objects[(bucket, clean_key)] = data
        self.content_types[(bucket, clean_key)] = content_type

    def get_bytes(self, bucket: str, key: str) -> bytes:
        clean_key = key.lstrip("/")
        if (bucket, clean_key) not in self.objects:
            raise ClientError(
                {"Error": {"Code": "NoSuchKey", "Message": f"Not found: {bucket}/{clean_key}"}},
                "GetObject",
            )
        return self.objects[(bucket, clean_key)]


class InMemoryBoto3Client:
    """Boto3-compatible subset used by footage_service.s3 and media_worker.s3."""

    def __init__(self, backend: InMemoryS3Backend, endpoint_url: str) -> None:
        self._backend = backend
        self._endpoint_url = endpoint_url.rstrip("/")

    def upload_fileobj(
        self,
        file_obj: io.BufferedIOBase,
        bucket: str,
        key: str,
        ExtraArgs: dict[str, Any] | None = None,
    ) -> None:
        file_obj.seek(0)
        data = file_obj.read()
        ct = ExtraArgs.get("ContentType") if ExtraArgs else None
        self._backend.put_bytes(bucket, key, data, content_type=ct)

    def upload_file(
        self,
        filename: str,
        bucket: str,
        key: str,
        ExtraArgs: dict[str, Any] | None = None,
    ) -> None:
        data = Path(filename).read_bytes()
        ct = ExtraArgs.get("ContentType") if ExtraArgs else None
        self._backend.put_bytes(bucket, key, data, content_type=ct)

    def download_file(self, bucket: str, key: str, filename: str) -> None:
        data = self._backend.get_bytes(bucket, key)
        dest = Path(filename)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)

    def delete_object(self, Bucket: str, Key: str) -> None:
        clean_key = Key.lstrip("/")
        self._backend.objects.pop((Bucket, clean_key), None)
        self._backend.content_types.pop((Bucket, clean_key), None)

    def head_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        data = self._backend.get_bytes(Bucket, Key)
        return {"ContentLength": len(data)}

    def generate_presigned_url(
        self,
        ClientMethod: str,
        Params: dict[str, str],
        ExpiresIn: int = 3600,
    ) -> str:
        bucket = Params["Bucket"]
        key = Params["Key"].lstrip("/")
        return f"{self._endpoint_url}/{bucket}/{key}?X-Amz-Expires={ExpiresIn}&X-Amz-Signature=mem"


# ---------------------------------------------------------------------------
# In-memory RabbitMQ Publisher & Exchange (captures jobs, retries & DLQ nacks)
# ---------------------------------------------------------------------------
class InMemoryMQPublisher:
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


class InMemoryMediaExchange:
    """Mock aio_pika AbstractExchange capturing republished retry messages."""

    def __init__(self) -> None:
        self.republished: list[tuple[aio_pika.Message, str]] = []

    async def publish(self, message: aio_pika.Message, routing_key: str) -> None:
        self.republished.append((message, routing_key))


# ---------------------------------------------------------------------------
# In-memory Footage DB Session (evaluates FootageSearchEngine & CRUD queries)
# ---------------------------------------------------------------------------
class _ExecuteResult:
    def __init__(self, *, scalar_val: Any = None, rows: list[Any] | None = None) -> None:
        self._scalar_val = scalar_val
        self._rows = rows or []

    def scalar_one(self) -> Any:
        return self._scalar_val

    def scalars(self) -> _ExecuteResult:
        return self

    def all(self) -> list[Any]:
        return self._rows


class InMemoryFootageSession:
    """In-memory async SQLAlchemy-like session for footage-service."""

    def __init__(self) -> None:
        self.items: dict[str, FootageItem] = {}
        self.pending_added: list[FootageItem] = []

    def add(self, obj: Any) -> None:
        if isinstance(obj, FootageItem):
            if obj.created_at is None:
                obj.created_at = datetime.now(UTC)
            if obj.source is None:
                obj.source = "library"
            if obj.is_active is None:
                obj.is_active = True
            self.pending_added.append(obj)
            self.items[obj.id] = obj

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        self.pending_added.clear()

    async def rollback(self) -> None:
        for obj in self.pending_added:
            self.items.pop(obj.id, None)
        self.pending_added.clear()

    async def get(self, model: type[Any], ident: str) -> Any:
        if model is FootageItem:
            return self.items.get(ident)
        return None

    async def execute(self, stmt: Any) -> _ExecuteResult:
        compiled = stmt.compile(dialect=postgresql.dialect())
        sql = str(compiled)
        params = compiled.params

        if "fts_rank" in sql:
            return _ExecuteResult(rows=self._execute_search(sql, params))

        filtered = self._filter_list_rows(sql, params)
        if "count(*)" in sql.lower():
            return _ExecuteResult(scalar_val=len(filtered))

        offset_val = 0
        limit_val = None
        # Extract explicit LIMIT/OFFSET by inspecting stmt attributes safely
        limit_clause = getattr(stmt, "_limit_clause", None)
        offset_clause = getattr(stmt, "_offset_clause", None)
        if offset_clause is not None and hasattr(offset_clause, "value"):
            offset_val = int(offset_clause.value)
        if limit_clause is not None and hasattr(limit_clause, "value"):
            limit_val = int(limit_clause.value)

        sliced = filtered[offset_val : offset_val + limit_val if limit_val is not None else None]
        return _ExecuteResult(rows=sliced)

    def _filter_list_rows(self, sql: str, params: dict[str, Any]) -> list[FootageItem]:
        rows = list(self.items.values())
        if "items.status =" in sql:
            vals = [v for k, v in params.items() if k.startswith("status")]
            if vals:
                rows = [r for r in rows if r.status == vals[0]]
        if "items.orientation =" in sql:
            vals = [v for k, v in params.items() if k.startswith("orientation")]
            if vals:
                rows = [r for r in rows if r.orientation == vals[0]]
        rows.sort(key=lambda r: r.created_at, reverse=True)
        return rows

    def _execute_search(self, sql: str, params: dict[str, Any]) -> list[tuple[FootageItem, float]]:
        rows = list(self.items.values())
        # Hard filters matching FootageSearchEngine
        rows = [r for r in rows if (r.is_active is not False) and r.status == "ready"]

        if "items.duration_s >=" in sql:
            dur_vals = [v for k, v in params.items() if k.startswith("duration_s")]
            if dur_vals:
                min_dur = float(dur_vals[0])
                rows = [r for r in rows if r.duration_s is not None and r.duration_s >= min_dur]

        if "items.orientation =" in sql:
            ori_vals = [v for k, v in params.items() if k.startswith("orientation")]
            if ori_vals:
                rows = [r for r in rows if r.orientation == ori_vals[0]]

        # Extract tsquery tokens ("tok1 | tok2 ...") and ILIKE patterns ("%term%")
        ts_tokens: list[str] = []
        ilike_terms: list[str] = []
        for k, v in params.items():
            if not isinstance(v, str):
                continue
            if k.startswith("to_tsquery"):
                ts_tokens.extend(t.strip().lower() for t in v.split("|") if t.strip())
            elif v.startswith("%") and v.endswith("%"):
                term = v.strip("%").lower()
                if term:
                    ilike_terms.append(term)

        scored: list[tuple[FootageItem, float]] = []
        for item in rows:
            meta = FootageMetadataV0.model_validate(item.metadata_json)
            haystack = build_search_text(meta).lower()
            token_hits = sum(1 for tok in ts_tokens if tok in haystack)
            if token_hits > 0 and ts_tokens:
                fts_rank = round(0.15 + 0.15 * (token_hits / len(ts_tokens)), 4)
                scored.append((item, fts_rank))
            elif any(term in haystack for term in ilike_terms):
                scored.append((item, 0.0))

        scored.sort(key=lambda pair: (pair[1], pair[0].created_at), reverse=True)
        return scored


# ---------------------------------------------------------------------------
# Cross-Service HTTP ASGI Routing Transport
# ---------------------------------------------------------------------------
class MultiServiceTransport(httpx.AsyncBaseTransport):
    """Routes outbound httpx calls by hostname to the corresponding ASGI app."""

    def __init__(self, host_to_app: dict[str, FastAPI]) -> None:
        self._transports = {
            host: httpx.ASGITransport(app=app) for host, app in host_to_app.items()
        }

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        transport = self._transports.get(host)
        if transport is None:
            raise httpx.ConnectError(f"Unrouted test host: {host}", request=request)
        return await transport.handle_async_request(request)

    async def aclose(self) -> None:
        for transport in self._transports.values():
            await transport.aclose()


# ---------------------------------------------------------------------------
# Helper: Invoke in-process content_tools MCP server directly
# ---------------------------------------------------------------------------
async def call_content_tool(
    options: Any, tool_name: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    """Invoke a tool on AgentRunner's in-process `content_tools` MCP server."""
    mcp_cfg = options.mcp_servers["content_tools"]
    server = mcp_cfg["instance"]
    handler_entry = server._request_handlers["tools/call"]
    call_result = await handler_entry.handler(
        None,
        SimpleNamespace(name=tool_name, arguments=arguments),
    )
    content = [
        {"type": "text", "text": getattr(block, "text", str(block))}
        for block in call_result.content
    ]
    is_error = bool(
        getattr(call_result, "isError", getattr(call_result, "is_error", False))
    )
    return {"content": content, "is_error": is_error}


def parse_sse_frames(raw_text: str) -> list[tuple[str, dict[str, Any]]]:
    frames: list[tuple[str, dict[str, Any]]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = ""
        data_json: dict[str, Any] = {}
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_json = json.loads(line[len("data:") :].strip())
        frames.append((event_name, data_json))
    return frames


async def create_synthetic_mp4(
    dest_path: Path,
    *,
    duration_s: float = 1.5,
    width: int = 1080,
    height: int = 1920,
) -> bool:
    """Create a valid MP4 via ffmpeg if installed; returns True if real ffmpeg was used."""
    ffmpeg_bin = shutil.which("ffmpeg")
    ffprobe_bin = shutil.which("ffprobe")
    if ffmpeg_bin is None or ffprobe_bin is None:
        dest_path.write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom")
        return False

    proc = await asyncio.create_subprocess_exec(
        ffmpeg_bin,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=duration={duration_s}:size={width}x{height}:rate=24",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration_s}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(dest_path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await proc.communicate()
    if proc.returncode != 0:
        err = stderr.decode("utf-8", "replace")
        raise RuntimeError(f"ffmpeg failed generating test video: {err}")
    return True


def make_rmq_incoming_message(
    body: bytes,
    headers: dict[str, Any] | None = None,
) -> Any:
    msg = AsyncMock()
    msg.body = body
    msg.headers = headers or {}
    msg.content_type = "application/json"
    msg.ack = AsyncMock()
    msg.nack = AsyncMock()
    return msg


# ---------------------------------------------------------------------------
# Integrated Cross-Service Test Harness Fixture
# ---------------------------------------------------------------------------
@dataclass
class IntegrationHarness:
    core_app: FastAPI
    agent_app: FastAPI
    footage_app: FastAPI
    core_client: httpx.AsyncClient
    agent_client: httpx.AsyncClient
    footage_client: httpx.AsyncClient
    core_settings: CoreSettings
    agent_settings: AgentSettings
    footage_settings: FootageSettings
    worker_settings: WorkerSettings
    s3_backend: InMemoryS3Backend
    mq_publisher: InMemoryMQPublisher
    footage_db: InMemoryFootageSession
    core_session_factory: async_sessionmaker[AsyncSession]
    agent_session_factory: async_sessionmaker[AsyncSession]
    recorded_sdk_calls: list[dict[str, Any]] = field(default_factory=list)
    set_sdk_query_handler: Callable[[Callable[..., AsyncIterator[Any]]], None] = field(
        default=lambda _fn: None
    )

    def build_media_worker(
        self, media_exchange: InMemoryMediaExchange | None = None
    ) -> tuple[MediaIngestWorker, InMemoryMediaExchange, httpx.AsyncClient]:
        exchange = media_exchange or InMemoryMediaExchange()
        worker_s3 = WorkerS3Storage(
            endpoint_url="http://minio.test:9000",
            access_key="minioadmin",
            secret_key="minioadmin",
            client=InMemoryBoto3Client(self.s3_backend, "http://minio.test:9000"),
        )
        worker_http = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.footage_app),
            base_url="http://footage-service.test",
        )
        worker = MediaIngestWorker(
            settings=self.worker_settings,
            s3=worker_s3,
            http_client=worker_http,
            media_exchange=exchange,
        )
        return worker, exchange, worker_http


@pytest_asyncio.fixture
async def integration_harness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[IntegrationHarness]:
    get_core_settings.cache_clear()
    get_agent_settings.cache_clear()
    get_footage_settings.cache_clear()

    # 1. Isolated SQLite DBs for core-api and agent-service
    core_engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        execution_options={"schema_translate_map": {"core": None}},
    )
    agent_engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        execution_options={"schema_translate_map": {"agent": None}},
    )

    for eng in (core_engine, agent_engine):

        @event.listens_for(eng.sync_engine, "connect")
        def _fk_on(dbapi_connection, _connection_record):  # type: ignore[no-untyped-def]
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    async with core_engine.begin() as conn:
        await conn.run_sync(CoreBase.metadata.create_all)
    async with agent_engine.begin() as conn:
        await conn.run_sync(AgentBase.metadata.create_all)

    core_session_factory = async_sessionmaker(
        bind=core_engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
    )
    agent_session_factory = async_sessionmaker(
        bind=agent_engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
    )

    # 2. Settings aligned across all 4 services
    workspace_dir = tmp_path / "agent_content_workspace"
    worker_tmp = tmp_path / "media_worker_tmp"

    core_settings = CoreSettings(
        database_url="sqlite+aiosqlite:///:memory:",
        internal_service_token=INTEGRATION_INTERNAL_TOKEN,
        agent_service_url="http://agent-service.test",
        footage_service_url="http://footage-service.test",
        mock_ai_asset_uri=MOCK_AI_ASSET_URI,
        minio_bucket_proxy="footage-proxy",
    )
    agent_settings = AgentSettings(
        database_url="sqlite+aiosqlite:///:memory:",
        internal_service_token=INTEGRATION_INTERNAL_TOKEN,
        core_api_url="http://core-api.test",
        anthropic_api_key="sk-ant-integration-test",
        claude_model="claude-opus-5-5",
        agent_workspace_dir=workspace_dir,
        agent_max_turns=8,
    )
    footage_settings = FootageSettings(
        app_env="test",
        internal_service_token=INTEGRATION_INTERNAL_TOKEN,
        database_url="postgresql+asyncpg://unused",
        rabbitmq_url="amqp://unused",
        minio_endpoint="http://minio.test:9000",
        minio_public_endpoint="http://localhost:9000",
        footage_service_url="http://footage-service.test",
    )
    worker_settings = WorkerSettings(
        app_env="test",
        internal_service_token=INTEGRATION_INTERNAL_TOKEN,
        temp_work_dir=worker_tmp,
        media_worker_max_retries=MAX_INGEST_RETRIES,
        media_worker_prefetch=2,
    )

    # 3. Shared In-Memory S3 + MQ + Footage DB
    s3_backend = InMemoryS3Backend()
    mq_publisher = InMemoryMQPublisher()
    footage_db = InMemoryFootageSession()

    footage_s3 = FootageS3Storage(footage_settings)
    footage_s3._internal_client = InMemoryBoto3Client(s3_backend, footage_settings.minio_endpoint)
    footage_s3._public_client = InMemoryBoto3Client(
        s3_backend, footage_settings.minio_public_endpoint
    )

    # 4. Instantiate FastAPI apps
    core_app = create_core_app()
    agent_app = create_agent_app()
    footage_app = create_footage_app()

    # Configurable claude_agent_sdk.query mock
    recorded_sdk_calls: list[dict[str, Any]] = []

    async def _default_sdk_query(*, prompt: str, options: Any) -> AsyncIterator[Any]:
        raise RuntimeError("No mock claude_agent_sdk.query handler configured for this test")
        yield  # pragma: no cover

    active_query_holder: list[Callable[..., AsyncIterator[Any]]] = [_default_sdk_query]

    async def _dispatch_query(*, prompt: str, options: Any) -> AsyncIterator[Any]:
        recorded_sdk_calls.append({"prompt": prompt, "options": options})
        async for item in active_query_holder[0](prompt=prompt, options=options):
            yield item

    def _set_sdk_query_handler(fn: Callable[..., AsyncIterator[Any]]) -> None:
        active_query_holder[0] = fn

    # 5. Wire FastAPI dependencies
    async def _override_core_db() -> AsyncIterator[AsyncSession]:
        async with core_session_factory() as session:
            yield session

    async def _override_agent_db() -> AsyncIterator[AsyncSession]:
        async with agent_session_factory() as session:
            yield session

    async def _override_footage_db() -> AsyncIterator[InMemoryFootageSession]:
        yield footage_db

    core_app.dependency_overrides[get_core_db_session] = _override_core_db
    core_app.dependency_overrides[get_core_session_factory] = lambda: core_session_factory
    core_app.dependency_overrides[get_core_settings] = lambda: core_settings
    core_app.dependency_overrides[get_agent_client] = lambda: AgentServiceClient(core_settings)
    core_app.dependency_overrides[get_footage_client] = lambda: FootageServiceClient(core_settings)

    agent_app.dependency_overrides[get_agent_db] = _override_agent_db
    agent_app.dependency_overrides[get_agent_settings] = lambda: agent_settings
    agent_app.dependency_overrides[get_agent_runner] = lambda: AgentRunner(
        settings=agent_settings,
        query_fn=_dispatch_query,
        core_api_client_factory=lambda: httpx.AsyncClient(
            transport=httpx.ASGITransport(app=core_app),
            base_url="http://core-api.test",
        ),
    )

    footage_app.dependency_overrides[get_footage_settings] = lambda: footage_settings
    footage_app.dependency_overrides[get_footage_db] = _override_footage_db
    footage_app.dependency_overrides[get_s3] = lambda: footage_s3
    footage_app.dependency_overrides[get_mq] = lambda: mq_publisher

    # Route core_api.clients.httpx.AsyncClient calls directly to ASGI apps in-process
    multi_transport = MultiServiceTransport(
        {
            "core-api.test": core_app,
            "agent-service.test": agent_app,
            "footage-service.test": footage_app,
        }
    )
    real_async_client_cls = httpx.AsyncClient

    def _routed_async_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        if "transport" not in kwargs:
            kwargs["transport"] = multi_transport
        return real_async_client_cls(*args, **kwargs)

    monkeypatch.setattr(core_api_clients.httpx, "AsyncClient", _routed_async_client)

    async with (
        real_async_client_cls(
            transport=httpx.ASGITransport(app=core_app),
            base_url="http://core-api.test",
        ) as core_client,
        real_async_client_cls(
            transport=httpx.ASGITransport(app=agent_app),
            base_url="http://agent-service.test",
        ) as agent_client,
        real_async_client_cls(
            transport=httpx.ASGITransport(app=footage_app),
            base_url="http://footage-service.test",
        ) as footage_client,
    ):
        yield IntegrationHarness(
            core_app=core_app,
            agent_app=agent_app,
            footage_app=footage_app,
            core_client=core_client,
            agent_client=agent_client,
            footage_client=footage_client,
            core_settings=core_settings,
            agent_settings=agent_settings,
            footage_settings=footage_settings,
            worker_settings=worker_settings,
            s3_backend=s3_backend,
            mq_publisher=mq_publisher,
            footage_db=footage_db,
            core_session_factory=core_session_factory,
            agent_session_factory=agent_session_factory,
            recorded_sdk_calls=recorded_sdk_calls,
            set_sdk_query_handler=_set_sdk_query_handler,
        )

    await multi_transport.aclose()
    core_app.dependency_overrides.clear()
    agent_app.dependency_overrides.clear()
    footage_app.dependency_overrides.clear()
    get_core_settings.cache_clear()
    get_agent_settings.cache_clear()
    get_footage_settings.cache_clear()
    await core_engine.dispose()
    await agent_engine.dispose()
