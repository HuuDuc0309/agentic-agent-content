import json
from pathlib import Path

import httpx
import pytest
from contracts.api import (
    Candidate,
    FootageItemDTO,
    FootageVocabulary,
    SceneUpsertResponse,
    ScriptValidationResult,
    ScriptVersionDTO,
    SearchBatchV2Response,
    SearchResult,
    ValidationIssue,
)
from contracts.enums import CoverageLevel, FootageStatus, Orientation, VerdictType
from contracts.models import FootageMetadataV0, SceneItem, SceneVisualQueryV2

from agent_service.mcp_tools import ScriptTurnTracker, build_content_tools

from .conftest import make_scene, make_script


@pytest.mark.asyncio
async def test_mcp_tools_call_core_api_and_track_mutations(tmp_path: Path):
    ws = tmp_path / "workspaces" / "proj_1"
    (ws / "context").mkdir(parents=True)

    calls: list[tuple[str, str, dict | None]] = []
    initial_script = make_script()
    updated_script = make_script(
        scenes=[
            make_scene("sc_1", order=1, narration="Narration updated"),
            make_scene("sc_2", order=2, narration="Scene 2 narration"),
        ],
        hook="Updated hook",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["X-Internal-Service-Token"] == "secret-tok"
        assert request.headers["X-Request-Id"] == "req_test"
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        calls.append((request.method, request.url.path, body))

        if request.method == "GET" and request.url.path == "/internal/projects/proj_1/script":
            dto = ScriptVersionDTO(
                id="sv_1",
                project_id="proj_1",
                version=1,
                status="draft",
                data=initial_script,
                created_by="system",
                created_at="2026-12-01T00:00:00Z",
            )
            return httpx.Response(200, json=dto.model_dump(mode="json"))

        if (
            request.method == "PUT"
            and request.url.path == "/internal/projects/proj_1/script/outline"
        ):
            dto = ScriptVersionDTO(
                id="sv_2",
                project_id="proj_1",
                version=2,
                status="draft",
                data=updated_script,
                created_by="agent",
                created_at="2026-12-01T00:01:00Z",
            )
            return httpx.Response(200, json=dto.model_dump(mode="json"))

        if (
            request.method == "PUT"
            and request.url.path == "/internal/projects/proj_1/script/scenes/sc_2"
        ):
            scene = make_scene("sc_2", order=2, narration="Scene 2 narration")
            resp = SceneUpsertResponse(script_version=3, script=updated_script, scene=scene)
            return httpx.Response(200, json=resp.model_dump(mode="json"))

        if (
            request.method == "DELETE"
            and request.url.path == "/internal/projects/proj_1/script/scenes/sc_2"
        ):
            dto = ScriptVersionDTO(
                id="sv_4",
                project_id="proj_1",
                version=4,
                status="draft",
                data=initial_script,
                created_by="agent",
                created_at="2026-12-01T00:02:00Z",
            )
            return httpx.Response(200, json=dto.model_dump(mode="json"))

        if (
            request.method == "PUT"
            and request.url.path == "/internal/projects/proj_1/script/reorder"
        ):
            dto = ScriptVersionDTO(
                id="sv_5",
                project_id="proj_1",
                version=5,
                status="draft",
                data=updated_script,
                created_by="agent",
                created_at="2026-12-01T00:03:00Z",
            )
            return httpx.Response(200, json=dto.model_dump(mode="json"))

        if (
            request.method == "POST"
            and request.url.path == "/internal/projects/proj_1/script/validate"
        ):
            res = ScriptValidationResult(
                valid=False,
                total_est_duration_s=8.0,
                scene_count=2,
                issues=[ValidationIssue(path="scenes", code="MIN_SCENES", message="Need 3 scenes")],
            )
            return httpx.Response(200, json=res.model_dump(mode="json"))

        return httpx.Response(404, json={"detail": "Not found"})

    transport = httpx.MockTransport(handler)
    tracker = ScriptTurnTracker(latest_script_version=1, latest_script=initial_script)
    tools_list, server_cfg = build_content_tools(
        project_id="proj_1",
        core_api_url="http://core-api.test",
        internal_service_token="secret-tok",
        request_id="req_test",
        tracker=tracker,
        workspace_dir=ws,
        client_factory=lambda: httpx.AsyncClient(
            base_url="http://core-api.test", transport=transport
        ),
    )

    assert server_cfg["name"] == "content_tools"
    tools_by_name = {t.name: t for t in tools_list}
    assert set(tools_by_name.keys()) == {
        "get_script",
        "set_outline",
        "upsert_scene",
        "delete_scene",
        "reorder_scenes",
        "validate_script",
        "footage_vocabulary",
        "probe_footage",
    }

    res_get = await tools_by_name["get_script"].handler({})
    assert not res_get["is_error"]
    assert not tracker.mutated

    res_outline = await tools_by_name["set_outline"].handler(
        {
            "hook": "Updated hook",
            "outline_items": [
                {
                    "scene_id": "sc_1",
                    "order": 1,
                    "role": "hook",
                    "key_point": "Mở đầu bằng câu hỏi",
                    "est_duration_s": 4.0,
                    "visual_hint": "Quán cà phê đông người buổi sáng",
                }
            ],
        }
    )
    assert not res_outline["is_error"]
    assert tracker.mutated
    assert tracker.latest_script_version == 2

    res_upsert = await tools_by_name["upsert_scene"].handler(
        make_scene("sc_2", order=2, narration="Scene 2 narration").model_dump(mode="json")
    )
    assert not res_upsert["is_error"]
    assert tracker.latest_script_version == 3

    res_del = await tools_by_name["delete_scene"].handler({"scene_id": "sc_2"})
    assert not res_del["is_error"]
    assert tracker.latest_script_version == 4

    res_reorder = await tools_by_name["reorder_scenes"].handler({"scene_ids": ["sc_2", "sc_1"]})
    assert not res_reorder["is_error"]
    assert tracker.latest_script_version == 5

    res_val = await tools_by_name["validate_script"].handler({})
    assert not res_val["is_error"]
    val_payload = json.loads(res_val["content"][0]["text"])
    assert val_payload["valid"] is False
    assert val_payload["issues"][0]["code"] == "MIN_SCENES"

    updates = tracker.drain_updates()
    assert updates == [
        (2, "set_outline"),
        (3, "upsert_scene:sc_2"),
        (4, "delete_scene:sc_2"),
        (5, "reorder_scenes"),
    ]

    mirror = json.loads((ws / "context" / "current_script.json").read_text(encoding="utf-8"))
    assert mirror["script_version"] == 5


@pytest.mark.asyncio
async def test_mcp_tool_validation_and_http_errors():
    initial_script = make_script()
    tracker = ScriptTurnTracker(latest_script_version=1, latest_script=initial_script)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            422,
            json={"error": {"code": "VALIDATION_ERROR", "message": "Invalid scene"}},
        )

    transport = httpx.MockTransport(handler)
    tools_list, _ = build_content_tools(
        project_id="proj_1",
        core_api_url="http://core-api.test",
        internal_service_token="secret-tok",
        request_id="req_test",
        tracker=tracker,
        client_factory=lambda: httpx.AsyncClient(
            base_url="http://core-api.test", transport=transport
        ),
    )
    tools_by_name = {t.name: t for t in tools_list}

    bad_local = await tools_by_name["upsert_scene"].handler({"scene_id": "sc_1"})
    assert bad_local["is_error"] is True

    http_err = await tools_by_name["delete_scene"].handler({"scene_id": "sc_999"})
    assert http_err["is_error"] is True
    assert "VALIDATION_ERROR" in http_err["content"][0]["text"]
    assert not tracker.mutated


def _make_vocab(version: str = "v1", clip_count: int = 12) -> FootageVocabulary:
    return FootageVocabulary(
        vocab_version=version,
        clip_count=clip_count,
        subjects=[("barista", 5), ("laptop", 3)],
        settings=[("coffee shop", 4)],
        keywords=[("morning light", 2)],
        shot_types={"medium": 4},
        moods={"calm": 3},
        topic_tags=[("productivity", 2)],
    )


def _make_footage(footage_id: str, title: str) -> FootageItemDTO:
    return FootageItemDTO(
        id=footage_id,
        status=FootageStatus.READY,
        raw_key=f"raw/{footage_id}.mp4",
        duration_s=6.0,
        orientation=Orientation.VERTICAL,
        metadata=FootageMetadataV0(title=title, description=f"{title} description"),
        created_at="2026-12-01T00:00:00Z",
    )


def _make_search_result(
    *,
    request_id: str,
    coverage: CoverageLevel,
    title: str | None = None,
    score: float = 0.82,
    missing_terms: list[str] | None = None,
) -> SearchResult:
    candidates = (
        [
            Candidate(
                footage_id="f_1",
                footage=_make_footage("f_1", title),
                score=score,
                verdict=VerdictType.UNVERIFIED,
            )
        ]
        if title is not None
        else []
    )
    return SearchResult(
        request_id=request_id,
        coverage=coverage,
        candidates=candidates,
        missing_terms=missing_terms or [],
        latency_ms=12,
    )


def _build(tracker: ScriptTurnTracker, handler, **kwargs) -> dict:
    transport = httpx.MockTransport(handler)
    tools_list, server_cfg = build_content_tools(
        project_id="proj_1",
        core_api_url="http://core-api.test",
        internal_service_token="secret-tok",
        request_id="req_test",
        tracker=tracker,
        client_factory=lambda: httpx.AsyncClient(
            base_url="http://core-api.test", transport=transport
        ),
        **kwargs,
    )
    assert server_cfg["name"] == "content_tools"
    return {t.name: t for t in tools_list}


@pytest.mark.asyncio
async def test_footage_vocabulary_caches_by_vocab_version_and_refreshes():
    calls: list[httpx.Request] = []
    versions = ["v1", "v2"]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["X-Internal-Service-Token"] == "secret-tok"
        assert request.url.path == "/internal/footage/vocabulary"
        assert request.url.params["limit_per_group"] == "30"
        version = versions[min(len(calls), len(versions) - 1)]
        calls.append(request)
        vocab = _make_vocab(version)
        return httpx.Response(200, json=vocab.model_dump(mode="json"))

    tracker = ScriptTurnTracker(latest_script_version=1, latest_script=make_script())
    tools_by_name = _build(tracker, handler)
    vocab_tool = tools_by_name["footage_vocabulary"]

    first = await vocab_tool.handler({})
    assert not first["is_error"]
    assert json.loads(first["content"][0]["text"])["vocab_version"] == "v1"
    assert len(calls) == 1

    # Cache hit: no extra HTTP call.
    second = await vocab_tool.handler({"limit_per_group": 30})
    assert not second["is_error"]
    assert json.loads(second["content"][0]["text"])["vocab_version"] == "v1"
    assert len(calls) == 1

    # refresh=True busts the cache even though the cached entry is still valid.
    third = await vocab_tool.handler({"refresh": True})
    assert not third["is_error"]
    assert json.loads(third["content"][0]["text"])["vocab_version"] == "v2"
    assert len(calls) == 2

    # Cached at the new version (no third call).
    await vocab_tool.handler({})
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_probe_footage_happy_path_and_missing_query_from_script():
    script = make_script(
        scenes=[
            make_scene("sc_1", order=1),
            SceneItem(
                scene_id="sc_2",
                order=2,
                role="body",
                narration="Người dùng mở app trên điện thoại.",
                est_duration_s=5.0,
                footage_query=SceneVisualQueryV2(
                    visual="young woman opening a productivity app on her phone indoors",
                    subjects=["woman", "phone"],
                    keywords=["app", "phone"],
                ),
            ),
        ]
    )
    tracker = ScriptTurnTracker(latest_script_version=3, latest_script=script)
    received: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/internal/footage/search_batch"
        body = json.loads(request.content.decode("utf-8"))
        received.append(body)
        results = [
            _make_search_result(
                request_id=f"req_{index}",
                coverage=CoverageLevel.GOOD if index == 0 else CoverageLevel.WEAK,
                title=f"Clip {index}",
            )
            for index in range(len(body["requests"]))
        ]
        return httpx.Response(
            200, json=SearchBatchV2Response(results=results).model_dump(mode="json")
        )

    tools_by_name = _build(tracker, handler)
    probe = tools_by_name["probe_footage"]

    # Item 1 supplies its own v0.2 query; item 2 omits it (read from the script).
    # The script's sc_1 query is v0.1 and is upgraded locally before probing.
    payload = {
        "items": [
            {
                "scene_id": "sc_1",
                "footage_query": {
                    "schema_version": "0.2",
                    "visual": (
                        "young man working on a laptop in a busy coffee shop "
                        "with warm morning light through the window"
                    ),
                    "subjects": ["man", "laptop"],
                    "keywords": ["coffee shop", "laptop"],
                },
            },
            {"scene_id": "sc_2"},
        ]
    }
    res = await probe.handler(payload)
    assert not res["is_error"]
    out = json.loads(res["content"][0]["text"])["results"]
    assert [item["scene_id"] for item in out] == ["sc_1", "sc_2"]
    assert out[0]["coverage"] == "good"
    assert out[0]["why_weak"] == ""
    assert out[0]["top_titles"] == ["Clip 0"]
    assert out[0]["top_score"] == pytest.approx(0.82)
    assert out[1]["coverage"] == "weak"

    # Batch payload carries probe profile, assign, project/version context.
    assert len(received) == 1
    batch = received[0]
    assert batch["assign"] is True
    assert batch["project_id"] == "proj_1"
    assert batch["script_version"] == 3
    assert all(req["profile"] == "probe" for req in batch["requests"])
    assert [req["context"]["scene_id"] for req in batch["requests"]] == ["sc_1", "sc_2"]


@pytest.mark.asyncio
async def test_probe_footage_invalid_query_recorded_as_query_errors():
    tracker = ScriptTurnTracker(latest_script_version=1, latest_script=make_script())
    called = False

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(500, json={"detail": "should not be called"})

    tools_by_name = _build(tracker, handler)
    probe = tools_by_name["probe_footage"]

    res = await probe.handler(
        {
            "items": [
                {
                    "scene_id": "sc_bad",
                    # Vietnamese + too short => NOT_ENGLISH / VISUAL_LEN
                    "footage_query": {
                        "schema_version": "0.2",
                        "visual": "cảnh người ngồi trong quán cà phê buổi sáng",
                    },
                }
            ]
        }
    )
    assert not res["is_error"]
    out = json.loads(res["content"][0]["text"])["results"][0]
    assert out["coverage"] == "missing"
    assert out["query_errors"]
    codes = {error["code"] for error in out["query_errors"]}
    assert "NOT_ENGLISH" in codes
    assert "không hợp lệ" in out["why_weak"]
    # No valid scene => no batch HTTP call at all.
    assert called is False


@pytest.mark.asyncio
async def test_probe_footage_why_weak_derived_from_missing_terms():
    script = make_script(
        scenes=[
            SceneItem(
                scene_id="sc_1",
                order=1,
                role="hook",
                narration="Một cảnh drone ngoài trời.",
                est_duration_s=4.0,
                footage_query=SceneVisualQueryV2(
                    visual="aerial drone shot of a coastal city at sunset with warm light",
                    subjects=["city"],
                    keywords=["drone shot", "sunset"],
                ),
            )
        ]
    )
    tracker = ScriptTurnTracker(latest_script_version=1, latest_script=script)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/internal/footage/search_batch"
        result = _make_search_result(
            request_id="req_missing",
            coverage=CoverageLevel.MISSING,
            missing_terms=["drone shot", "sunset"],
        )
        return httpx.Response(
            200, json=SearchBatchV2Response(results=[result]).model_dump(mode="json")
        )

    tools_by_name = _build(tracker, handler)
    res = await tools_by_name["probe_footage"].handler({"items": [{"scene_id": "sc_1"}]})
    assert not res["is_error"]
    out = json.loads(res["content"][0]["text"])["results"][0]
    assert out["coverage"] == "missing"
    assert out["missing_terms"] == ["drone shot", "sunset"]
    assert "drone shot" in out["why_weak"]
    assert "sunset" in out["why_weak"]
    # Vietnamese sentence, not an English echo.
    assert "Kho" in out["why_weak"]


@pytest.mark.asyncio
async def test_upsert_scene_accepts_v02_schema_and_forwards_to_core():
    initial_script = make_script()
    updated_script = make_script()
    sent: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if (
            request.method == "PUT"
            and request.url.path == "/internal/projects/proj_1/script/scenes/sc_9"
        ):
            sent.append(json.loads(request.content.decode("utf-8")))
            resp = SceneUpsertResponse(
                script_version=2,
                script=updated_script,
                scene=make_scene("sc_9", order=2),
            )
            return httpx.Response(200, json=resp.model_dump(mode="json"))
        return httpx.Response(404, json={"detail": "Not found"})

    tracker = ScriptTurnTracker(latest_script_version=1, latest_script=initial_script)
    tools_by_name = _build(tracker, handler)

    res = await tools_by_name["upsert_scene"].handler(
        {
            "scene_id": "sc_9",
            "order": 2,
            "role": "body",
            "narration": "Một người mở laptop trong quán cà phê.",
            "est_duration_s": 5.0,
            "footage_query": {
                "schema_version": "0.2",
                "visual": (
                    "young man opening a laptop in a busy coffee shop "
                    "with warm morning light through large windows"
                ),
                "alt_visuals": ["close up of laptop screen in a cafe"],
                "subjects": ["man", "laptop"],
                "actions": ["opening laptop"],
                "setting": "coffee shop",
                "keywords": ["coffee shop", "laptop"],
                "shot_type": "medium",
                "mood": "calm",
                "must_have": ["laptop"],
                "avoid": ["crowded street"],
                "min_duration_s": 3.0,
                "orientation": "vertical",
            },
        }
    )
    assert not res["is_error"]
    assert tracker.latest_script_version == 2
    assert sent and sent[0]["footage_query"]["schema_version"] == "0.2"
    assert sent[0]["footage_query"]["alt_visuals"] == ["close up of laptop screen in a cafe"]
    assert sent[0]["footage_query"]["must_have"] == ["laptop"]


@pytest.mark.asyncio
async def test_upsert_scene_propagates_detailed_422_from_core():
    tracker = ScriptTurnTracker(latest_script_version=1, latest_script=make_script())

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            422,
            json={
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "Request validation failed.",
                    "details": [
                        {
                            "field": "footage_query.visual",
                            "reason": "String should have at least 10 characters",
                            "extra": {},
                        }
                    ],
                    "service": "core-api",
                    "request_id": "req_x",
                }
            },
        )

    tools_by_name = _build(tracker, handler)
    res = await tools_by_name["upsert_scene"].handler(
        {
            "scene_id": "sc_9",
            "order": 2,
            "role": "body",
            "narration": "Narration.",
            "est_duration_s": 5.0,
            "footage_query": {"schema_version": "0.2", "visual": "a short one"},
        }
    )
    assert res["is_error"] is True
    text = res["content"][0]["text"]
    assert "VALIDATION_ERROR" in text
    # The field-level detail must survive so the Agent can self-correct.
    assert "footage_query.visual" in text
    assert "at least 10 characters" in text
    assert not tracker.mutated


@pytest.mark.asyncio
async def test_footage_vocabulary_revalidates_when_ttl_expires():
    calls: list[httpx.Request] = []
    versions = ["v1", "v2"]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/internal/footage/vocabulary"
        version = versions[min(len(calls), len(versions) - 1)]
        calls.append(request)
        return httpx.Response(200, json=_make_vocab(version).model_dump(mode="json"))

    tracker = ScriptTurnTracker(latest_script_version=1, latest_script=make_script())
    # TTL=0 means every call revalidates against core-api, so a server-side
    # vocab_version bump is observed even without an explicit refresh.
    tools_by_name = _build(tracker, handler, vocab_cache_ttl_s=0.0)
    vocab_tool = tools_by_name["footage_vocabulary"]

    first = await vocab_tool.handler({})
    assert json.loads(first["content"][0]["text"])["vocab_version"] == "v1"
    second = await vocab_tool.handler({})
    assert json.loads(second["content"][0]["text"])["vocab_version"] == "v2"
    assert len(calls) == 2
