from typing import Any, Literal

from pydantic import BaseModel, Field

from contracts.enums import ErrorCode, Orientation, SSEEventType

# --- RabbitMQ Topology Constants (MVP 1 & MVP 2) ---
RMQ_EXCHANGE_MEDIA = "media.direct"
RMQ_DLX_MEDIA = "media.dlx"
RMQ_QUEUE_FOOTAGE_INGEST = "footage.ingest"
RMQ_ROUTING_FOOTAGE_INGEST = "footage.ingest"
RMQ_QUEUE_FOOTAGE_INGEST_DLQ = "footage.ingest.dlq"
RMQ_ROUTING_FOOTAGE_INGEST_DLQ = "footage.ingest.dlq"
MAX_INGEST_RETRIES = 3

RMQ_QUEUE_FOOTAGE_INDEX = "footage.index"
RMQ_ROUTING_FOOTAGE_INDEX = "footage.index"
RMQ_QUEUE_FOOTAGE_INDEX_DLQ = "footage.index.dlq"
RMQ_ROUTING_FOOTAGE_INDEX_DLQ = "footage.index.dlq"
MAX_INDEX_RETRIES = 3
INDEX_RETRY_BACKOFFS_S: tuple[int, ...] = (10, 60, 300)

RMQ_QUEUE_FOOTAGE_REINDEX = "footage.reindex"
RMQ_ROUTING_FOOTAGE_REINDEX = "footage.reindex"
RMQ_QUEUE_FOOTAGE_REINDEX_DLQ = "footage.reindex.dlq"
RMQ_ROUTING_FOOTAGE_REINDEX_DLQ = "footage.reindex.dlq"


class FootageIngestJob(BaseModel):
    job_id: str
    footage_id: str
    raw_s3_key: str
    callback_url: str


class FootageIndexJob(BaseModel):
    job_id: str
    footage_id: str
    descriptor_hash: str
    contract_version: str
    embedding_model: str
    template_variant: str
    force: bool = False


class FootageReindexJob(BaseModel):
    run_id: str
    footage_id: str
    contract_version: str
    embedding_model: str
    template_variant: str


class FootageIngestResultEvent(BaseModel):
    job_id: str
    footage_id: str
    status: Literal["ready", "failed"]
    proxy_s3_key: str | None = None
    thumbnail_s3_key: str | None = None
    duration_s: float | None = Field(default=None, gt=0.0)
    width: int | None = Field(default=None, gt=0)
    height: int | None = Field(default=None, gt=0)
    orientation: Orientation | None = None
    error: str | None = None


# --- Typed SSE Event Payloads ---
class SSETextDeltaData(BaseModel):
    delta: str


class SSEToolStartData(BaseModel):
    tool_name: str
    tool_use_id: str


class SSEToolResultData(BaseModel):
    tool_name: str
    tool_use_id: str
    ok: bool
    summary: str = ""


class SSEScriptUpdatedData(BaseModel):
    script_version: int
    reason: str


class SSEDoneData(BaseModel):
    message_id: str = ""  # agent-service emits ""; core-api injects persisted ID before forwarding
    script_version: int
    sdk_session_id: str = ""


class SSEErrorData(BaseModel):
    code: ErrorCode
    message: str


class SSEEvent(BaseModel):
    event: SSEEventType
    data: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def text_delta(cls, delta: str) -> "SSEEvent":
        return cls(event=SSEEventType.TEXT_DELTA, data=SSETextDeltaData(delta=delta).model_dump())

    @classmethod
    def tool_start(cls, tool_name: str, tool_use_id: str) -> "SSEEvent":
        return cls(
            event=SSEEventType.TOOL_START,
            data=SSEToolStartData(tool_name=tool_name, tool_use_id=tool_use_id).model_dump(),
        )

    @classmethod
    def tool_result(
        cls, tool_name: str, tool_use_id: str, ok: bool, summary: str = ""
    ) -> "SSEEvent":
        return cls(
            event=SSEEventType.TOOL_RESULT,
            data=SSEToolResultData(
                tool_name=tool_name, tool_use_id=tool_use_id, ok=ok, summary=summary
            ).model_dump(),
        )

    @classmethod
    def script_updated(cls, script_version: int, reason: str) -> "SSEEvent":
        return cls(
            event=SSEEventType.SCRIPT_UPDATED,
            data=SSEScriptUpdatedData(script_version=script_version, reason=reason).model_dump(),
        )

    @classmethod
    def done(
        cls, script_version: int, sdk_session_id: str = "", message_id: str = ""
    ) -> "SSEEvent":
        return cls(
            event=SSEEventType.DONE,
            data=SSEDoneData(
                message_id=message_id, script_version=script_version, sdk_session_id=sdk_session_id
            ).model_dump(),
        )

    @classmethod
    def error(cls, code: ErrorCode, message: str) -> "SSEEvent":
        return cls(
            event=SSEEventType.ERROR,
            data=SSEErrorData(code=code, message=message).model_dump(mode="json"),
        )

    def format_sse(self) -> str:
        import json

        return f"event: {self.event.value}\ndata: {json.dumps(self.data, ensure_ascii=False)}\n\n"
