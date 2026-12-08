import json
from datetime import UTC, datetime, timedelta
from typing import Any

import anthropic
import httpx
import pytest
from contracts.api import EmbedRequest, EmbedResponse, RerankRequest, RerankResponse
from pydantic import BaseModel

from footage_service.config import Settings
from footage_service.models import LlmCache
from footage_service.providers.embedding import (
    EmbeddingUnavailableError,
    HttpEmbeddingProvider,
)
from footage_service.providers.llm import (
    AnthropicLLMProvider,
    LLMUnavailableError,
    estimate_cost_usd,
    parse_json_object,
    wrap_untrusted_payload,
)
from footage_service.providers.llm_cache import LLMCache, build_cache_key, canonical_json
from footage_service.providers.rerank import (
    HttpRerankProvider,
    NoopRerankProvider,
    RerankUnavailableError,
)


def make_settings(**overrides: Any) -> Settings:
    base = {
        "app_env": "test",
        "internal_service_token": "test-internal-token",
        "inference_service_url": "http://inference.test:8003",
        "embedding_model": "gemini/gemini-embedding-001",
        "embedding_dim": 4,
        "anthropic_base_url": "http://llm.test/v1",
        "anthropic_api_key": "sk-ant-test",
    }
    base.update(overrides)
    return Settings(**base)


# --- Embedding ---


@pytest.mark.asyncio
async def test_http_embedding_provider_sends_token_and_parses_vectors() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["token"] = request.headers.get("X-Internal-Service-Token")
        body = EmbedRequest.model_validate(json.loads(request.content))
        captured["kind"] = body.kind
        captured["model"] = body.model
        captured["dimensions"] = body.dimensions
        return httpx.Response(
            200,
            json=EmbedResponse(
                vectors=[[0.1, 0.2, 0.3, 0.4] for _ in body.texts],
                model="gemini/gemini-embedding-001",
                dim=4,
            ).model_dump(),
        )

    provider = HttpEmbeddingProvider(
        make_settings(), transport=httpx.MockTransport(handler)
    )
    vectors = await provider.embed_query(["a cat on a sofa", "a dog running"])
    await provider.aclose()

    assert vectors == [[0.1, 0.2, 0.3, 0.4], [0.1, 0.2, 0.3, 0.4]]
    assert captured["url"] == "http://inference.test:8003/embed"
    assert captured["token"] == "test-internal-token"
    assert captured["kind"] == "query"
    assert captured["model"] == "gemini/gemini-embedding-001"
    assert captured["dimensions"] == 4


@pytest.mark.asyncio
async def test_http_embedding_provider_passage_kind_and_empty_short_circuit() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = EmbedRequest.model_validate(json.loads(request.content))
        seen.append(body.kind)
        return httpx.Response(
            200,
            json=EmbedResponse(
                vectors=[[0.0, 0.0, 0.0, 1.0]], model="m", dim=4
            ).model_dump(),
        )

    provider = HttpEmbeddingProvider(
        make_settings(), transport=httpx.MockTransport(handler)
    )
    assert await provider.embed_passage([]) == []
    await provider.embed_passage(["clip text"])
    await provider.aclose()
    assert seen == ["passage"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "payload"),
    [
        (503, {"error": "down"}),
        (200, {"vectors": [[0.1, 0.2]], "model": "m", "dim": 2}),
        (200, {"vectors": [], "model": "m", "dim": 4}),
    ],
)
async def test_http_embedding_provider_degrades_gracefully(
    status: int, payload: dict[str, Any]
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=payload)

    provider = HttpEmbeddingProvider(
        make_settings(), transport=httpx.MockTransport(handler)
    )
    with pytest.raises(EmbeddingUnavailableError):
        await provider.embed_query(["one text"])
    await provider.aclose()


@pytest.mark.asyncio
async def test_http_embedding_provider_timeout_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    provider = HttpEmbeddingProvider(
        make_settings(), transport=httpx.MockTransport(handler)
    )
    with pytest.raises(EmbeddingUnavailableError):
        await provider.embed_query(["one text"])
    await provider.aclose()


# --- Rerank ---


@pytest.mark.asyncio
async def test_noop_rerank_provider_raises() -> None:
    with pytest.raises(RerankUnavailableError):
        await NoopRerankProvider().rerank("query", ["doc"])


@pytest.mark.asyncio
async def test_http_rerank_provider_success_and_501() -> None:
    seen: dict[str, Any] = {}

    def ok_handler(request: httpx.Request) -> httpx.Response:
        payload = RerankRequest.model_validate(json.loads(request.content))
        seen["token"] = request.headers.get("X-Internal-Service-Token")
        seen["query"] = payload.query
        return httpx.Response(
            200,
            json=RerankResponse(scores=[0.9, 0.1], model="m").model_dump(),
        )

    provider = HttpRerankProvider(
        make_settings(), transport=httpx.MockTransport(ok_handler)
    )
    assert await provider.rerank("q", ["a", "b"]) == [0.9, 0.1]
    assert seen["token"] == "test-internal-token"
    assert seen["query"] == "q"

    def not_configured(request: httpx.Request) -> httpx.Response:
        return httpx.Response(501, json={"error": {"code": "UPSTREAM_UNAVAILABLE"}})

    provider_501 = HttpRerankProvider(
        make_settings(), transport=httpx.MockTransport(not_configured)
    )
    with pytest.raises(RerankUnavailableError):
        await provider_501.rerank("q", ["a"])
    await provider_501.aclose()
    await provider.aclose()


# --- LLM helpers ---


class EchoSchema(BaseModel):
    answer: str


def test_wrap_untrusted_payload_and_parse_json_object() -> None:
    wrapped = wrap_untrusted_payload({"b": 1, "a": "xin chào"})
    assert "<untrusted_data>" in wrapped
    assert "</untrusted_data>" in wrapped
    assert "\"a\":\"xin chào\"" in wrapped  # sorted + compact canonical json

    assert parse_json_object('{"answer": "ok"}') == {"answer": "ok"}
    assert parse_json_object('```json\n{"answer": "ok"}\n```') == {"answer": "ok"}
    assert parse_json_object('sure!\n{"answer": "ok"}\nthanks') == {"answer": "ok"}
    with pytest.raises(json.JSONDecodeError):
        parse_json_object("not json at all")


def test_estimate_cost_usd_uses_model_table_and_fast_fallback() -> None:
    assert estimate_cost_usd("claude-haiku-5-5", 1_000_000, 0) == pytest.approx(0.10)
    assert estimate_cost_usd("claude-haiku-5-5", 0, 1_000_000) == pytest.approx(0.50)
    # Unknown gateway alias "high" falls back to fast-tier pricing.
    assert estimate_cost_usd("high", 1_000_000, 0) == pytest.approx(0.10)


# --- Anthropic LLM provider ---


class FakeMessage:
    def __init__(self, text: str, *, input_tokens: int = 10, output_tokens: int = 5,
                 stop_reason: str = "end_turn") -> None:
        self.content = [type("Block", (), {"type": "text", "text": text})()]
        self.usage = type(
            "Usage", (), {"input_tokens": input_tokens, "output_tokens": output_tokens}
        )()
        self.stop_reason = stop_reason


class FakeMessages:
    def __init__(self, replies: list[FakeMessage | Exception]) -> None:
        self.replies = replies
        self.requests: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> FakeMessage:
        self.requests.append(kwargs)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class FakeAnthropicClient:
    def __init__(self, replies: list[FakeMessage | Exception]) -> None:
        self.messages = FakeMessages(replies)
        self.closed = False

    def with_options(self, **kwargs: Any) -> "FakeAnthropicClient":
        self.options = kwargs
        return self

    async def close(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_anthropic_llm_returns_validated_json_and_cost() -> None:
    client = FakeAnthropicClient([FakeMessage('{"answer": "xin chào"}')])
    provider = AnthropicLLMProvider(make_settings(), client=client)  # type: ignore[arg-type]

    result = await provider.complete_json(
        "normalize",
        "Extract the query.",
        {"text": "pin trâu"},
        EchoSchema,
        model="high",
        timeout_s=1.5,
    )

    assert result.data == EchoSchema(answer="xin chào")
    assert result.input_tokens == 10
    assert result.output_tokens == 5
    assert result.cost_usd == pytest.approx(estimate_cost_usd("high", 10, 5))

    sent = client.messages.requests[0]
    assert sent["model"] == "high"
    assert sent["temperature"] == 0
    assert "<untrusted_data>" in sent["messages"][0]["content"]
    assert client.options["timeout"] is not None


@pytest.mark.asyncio
async def test_anthropic_llm_repairs_once_then_succeeds() -> None:
    client = FakeAnthropicClient(
        [
            FakeMessage("not json", input_tokens=4, output_tokens=2),
            FakeMessage('{"answer": "fixed"}', input_tokens=3, output_tokens=1),
        ]
    )
    provider = AnthropicLLMProvider(make_settings(), client=client)  # type: ignore[arg-type]

    result = await provider.complete_json(
        "rerank_b", "Rank.", {"a": 1}, EchoSchema, model="high", timeout_s=6.0
    )

    assert result.data == EchoSchema(answer="fixed")
    assert result.input_tokens == 7
    assert result.output_tokens == 3
    assert len(client.messages.requests) == 2
    assert "did not match" in client.messages.requests[1]["messages"][0]["content"]


@pytest.mark.asyncio
async def test_anthropic_llm_twice_invalid_raises() -> None:
    client = FakeAnthropicClient([FakeMessage("nope"), FakeMessage('{"wrong": 1}')])
    provider = AnthropicLLMProvider(make_settings(), client=client)  # type: ignore[arg-type]

    with pytest.raises(LLMUnavailableError):
        await provider.complete_json(
            "translate", "Translate.", {"a": 1}, EchoSchema, model="high", timeout_s=1.5
        )
    assert len(client.messages.requests) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        anthropic.APITimeoutError(request=httpx.Request("POST", "http://llm.test/v1/messages")),
        anthropic.APIConnectionError(request=httpx.Request("POST", "http://llm.test/v1/messages")),
        anthropic.APIStatusError(
            "boom",
            response=httpx.Response(500, request=httpx.Request("POST", "http://llm.test")),
            body=None,
        ),
    ],
)
async def test_anthropic_llm_transport_errors_raise_unavailable(error: Exception) -> None:
    client = FakeAnthropicClient([error])
    provider = AnthropicLLMProvider(make_settings(), client=client)  # type: ignore[arg-type]
    with pytest.raises(LLMUnavailableError):
        await provider.complete_json(
            "normalize", "x", {"a": 1}, EchoSchema, model="high", timeout_s=1.0
        )


@pytest.mark.asyncio
async def test_anthropic_llm_refusal_and_empty_text_raise() -> None:
    refusing = FakeAnthropicClient([FakeMessage('{"answer": "x"}', stop_reason="refusal")])
    provider = AnthropicLLMProvider(make_settings(), client=refusing)  # type: ignore[arg-type]
    with pytest.raises(LLMUnavailableError):
        await provider.complete_json(
            "normalize", "x", {"a": 1}, EchoSchema, model="high", timeout_s=1.0
        )

    empty = FakeAnthropicClient([FakeMessage("   ")])
    provider_empty = AnthropicLLMProvider(make_settings(), client=empty)  # type: ignore[arg-type]
    with pytest.raises(LLMUnavailableError):
        await provider_empty.complete_json(
            "normalize", "x", {"a": 1}, EchoSchema, model="high", timeout_s=1.0
        )


# --- LLM cache ---


class FakeScalarResult:
    def __init__(self, row: Any = None) -> None:
        self._row = row

    def scalar_one_or_none(self) -> Any:
        return self._row


class FakeCacheSession:
    """Minimal in-memory AsyncSession stand-in for LLMCache tests."""

    def __init__(self) -> None:
        self.rows: dict[str, LlmCache] = {}
        self.added: list[Any] = []
        self.flushed = 0
        self.deleted = 0

    def add(self, obj: Any) -> None:
        self.added.append(obj)
        if isinstance(obj, LlmCache):
            self.rows[obj.cache_key] = obj

    async def get(self, model: type[Any], ident: str) -> Any:
        assert model is LlmCache
        return self.rows.get(ident)

    async def flush(self) -> None:
        self.flushed += 1

    async def execute(self, stmt: Any) -> Any:
        sql = str(stmt)
        if sql.startswith("DELETE"):
            cutoff = stmt.compile().params
            threshold = next(iter(cutoff.values()))
            stale = [k for k, row in self.rows.items() if row.created_at < threshold]
            for key in stale:
                self.rows.pop(key)
            self.deleted += len(stale)
            return type("Result", (), {"rowcount": len(stale)})()
        params = stmt.compile().params
        key = next(v for k, v in params.items() if k.startswith("cache_key"))
        cutoff = next(v for k, v in params.items() if k.startswith("created_at"))
        row = self.rows.get(key)
        if row is not None and row.created_at is not None and row.created_at >= cutoff:
            return FakeScalarResult(row)
        return FakeScalarResult(None)


def test_build_cache_key_is_stable_and_discriminating() -> None:
    key_a = build_cache_key("normalize", "high", "v1", {"text": "pin trâu", "b": 2, "a": 1})
    key_b = build_cache_key("normalize", "high", "v1", {"a": 1, "b": 2, "text": "pin trâu"})
    key_c = build_cache_key("normalize", "high", "v2", {"text": "pin trâu", "b": 2, "a": 1})
    assert key_a == key_b
    assert key_a != key_c
    assert len(key_a) == 64
    assert canonical_json({"b": 2, "a": 1}) == '{"a":1,"b":2}'


@pytest.mark.asyncio
async def test_llm_cache_roundtrip_ttl_and_purge() -> None:
    session = FakeCacheSession()
    cache = LLMCache(session)  # type: ignore[arg-type]

    key = build_cache_key("normalize", "high", "v1", {"text": "hello"})
    assert await cache.get(key) is None

    await cache.put(key, "normalize", {"answer": "ok"})
    assert await cache.get(key) == {"answer": "ok"}

    # Expired entries (older than 30 days) are ignored.
    session.rows[key].created_at = datetime.now(UTC) - timedelta(days=31)
    assert await cache.get(key) is None

    await cache.put(key, "normalize", {"answer": "refreshed"})
    assert await cache.get(key) == {"answer": "refreshed"}

    stale_key = "stale"
    session.rows[stale_key] = LlmCache(
        cache_key=stale_key,
        kind="translate",
        value={"x": 1},
        created_at=datetime.now(UTC) - timedelta(days=40),
    )
    removed = await cache.purge_expired()
    assert removed == 1
    assert stale_key not in session.rows
    assert key in session.rows