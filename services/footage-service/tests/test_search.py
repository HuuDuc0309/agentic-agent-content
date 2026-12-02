from datetime import UTC, datetime

import httpx
import pytest
from conftest import FakeAsyncSession
from contracts.api import FootageCandidate, FootageItemDTO
from contracts.enums import FootageStatus, Orientation
from contracts.models import FootageMetadataV0, FootageQueryV0

from footage_service.models import FootageItem
from footage_service.search import (
    classify_coverage,
    compute_candidate_score,
    extract_query_tokens,
    extract_tokens,
)


def test_extract_tokens_preserves_vietnamese_and_english_without_operators() -> None:
    tokens = extract_tokens("Đầu bếp đang xào rau (pan-fry) & nấu ăn!")
    assert tokens == ["đầu", "bếp", "đang", "xào", "rau", "pan", "fry", "nấu", "ăn"]

    q = FootageQueryV0(
        visual="Barista pouring latte art",
        keywords=["coffee", "morning", "latte"],
    )
    all_tokens, visual_tokens = extract_query_tokens(q)
    assert visual_tokens == ["barista", "pouring", "latte", "art"]
    assert all_tokens == ["barista", "pouring", "latte", "art", "coffee", "morning"]


def test_compute_candidate_score_and_coverage() -> None:
    meta = FootageMetadataV0(
        title="Barista pouring morning coffee",
        description="Close-up shot of barista pouring latte art into ceramic cup",
        summary="Morning coffee prep",
        tags=["coffee", "barista", "morning"],
    )
    query = FootageQueryV0(
        visual="barista pouring coffee",
        keywords=["coffee", "morning"],
        orientation=Orientation.VERTICAL,
        min_duration_s=5.0,
    )

    strong_score, strong_reasons = compute_candidate_score(meta, query, fts_rank=0.18)
    assert strong_score >= 0.5
    assert "ts_rank" in strong_reasons
    assert "keyword:coffee" in strong_reasons
    assert "orientation:vertical" in strong_reasons
    assert "min_duration_met" in strong_reasons

    # ILIKE fallback only (fts_rank == 0.0) always scores < 0.5 => weak coverage
    fallback_score, fallback_reasons = compute_candidate_score(meta, query, fts_rank=0.0)
    assert 0.0 < fallback_score < 0.5
    assert "ilike_fallback" in fallback_reasons

    # Low ts_rank without keyword hits => weak coverage
    weak_meta = FootageMetadataV0(
        title="City street evening",
        description="Cars passing by at night",
        tags=["urban"],
    )
    weak_score, _ = compute_candidate_score(weak_meta, query, fts_rank=0.04)
    assert weak_score < 0.5

    dummy_dto = FootageItemDTO(
        id="ft_1",
        status=FootageStatus.READY,
        raw_key="ft_1/raw.mp4",
        metadata=meta,
        created_at=datetime.now(UTC),
    )
    assert classify_coverage([]) == "missing"
    assert classify_coverage([FootageCandidate(footage=dummy_dto, score=strong_score)]) == "good"
    assert classify_coverage([FootageCandidate(footage=dummy_dto, score=fallback_score)]) == "weak"


@pytest.mark.asyncio
async def test_search_endpoint_hard_filters_ranking_and_missing_coverage(
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    fake_db: FakeAsyncSession,
) -> None:
    strong_item = FootageItem(
        id="ft_strong",
        status=FootageStatus.READY.value,
        raw_key="ft_strong/raw.mp4",
        proxy_key="ft_strong/proxy.mp4",
        thumbnail_key="ft_strong/thumb.jpg",
        duration_s=10.0,
        width=1080,
        height=1920,
        orientation=Orientation.VERTICAL.value,
        metadata_json=FootageMetadataV0(
            title="Barista pha cà phê sáng",
            description="Cảnh quay barista rót sữa tạo hình latte art",
            tags=["coffee", "barista", "morning"],
        ).model_dump(),
        is_active=True,
        created_at=datetime.now(UTC),
    )
    fallback_item = FootageItem(
        id="ft_fallback",
        status=FootageStatus.READY.value,
        raw_key="ft_fallback/raw.mp4",
        proxy_key="ft_fallback/proxy.mp4",
        thumbnail_key="ft_fallback/thumb.jpg",
        duration_s=8.0,
        width=1080,
        height=1920,
        orientation=Orientation.VERTICAL.value,
        metadata_json=FootageMetadataV0(
            title="Quán nhỏ buổi sáng",
            description="Không gian quán cà phê yên tĩnh",
            tags=["cafe"],
        ).model_dump(),
        is_active=True,
        created_at=datetime.now(UTC),
    )

    fake_db.search_rows_override = [
        (fallback_item, 0.0),
        (strong_item, 0.22),
    ]

    resp = await client.post(
        "/internal/footage/search",
        headers=auth_headers,
        json={
            "queries": [
                {
                    "scene_id": "scene_1",
                    "query": {
                        "visual": "barista pha cà phê",
                        "keywords": ["coffee", "barista"],
                        "min_duration_s": 6.0,
                        "orientation": "vertical",
                    },
                    "top_k": 5,
                }
            ]
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["results"]) == 1
    result = data["results"][0]
    assert result["scene_id"] == "scene_1"
    assert result["coverage"] == "good"
    assert [c["footage"]["id"] for c in result["candidates"]] == ["ft_strong", "ft_fallback"]
    assert result["candidates"][0]["score"] > result["candidates"][1]["score"]
    assert result["candidates"][0]["footage"]["proxy_url"].startswith(
        "http://localhost:9000/footage-proxy/ft_strong/proxy.mp4?"
    )

    # Verify compiled PostgreSQL query contains required hard filters, simple tsvector, and ILIKE
    sql = fake_db.executed_sql[-1]
    assert "items.is_active IS true" in sql
    assert "items.status =" in sql
    assert "items.duration_s IS NOT NULL" in sql
    assert "items.duration_s >=" in sql
    assert "items.orientation =" in sql
    assert "to_tsquery" in sql
    assert "ts_rank" in sql
    assert "ILIKE" in sql

    # Missing coverage when 0 candidates returned
    fake_db.search_rows_override = []
    missing_resp = await client.post(
        "/internal/footage/search",
        headers=auth_headers,
        json={
            "queries": [
                {
                    "scene_id": "scene_missing",
                    "query": {"visual": "underwater volcano eruption"},
                    "top_k": 5,
                }
            ]
        },
    )
    assert missing_resp.status_code == 200
    missing_res = missing_resp.json()["results"][0]
    assert missing_res["scene_id"] == "scene_missing"
    assert missing_res["coverage"] == "missing"
    assert missing_res["candidates"] == []

    # Fallback-only match yields weak coverage
    fake_db.search_rows_override = [(fallback_item, 0.0)]
    weak_resp = await client.post(
        "/internal/footage/search",
        headers=auth_headers,
        json={
            "queries": [
                {
                    "scene_id": "scene_weak",
                    "query": {"visual": "quán cà phê"},
                    "top_k": 5,
                }
            ]
        },
    )
    assert weak_resp.status_code == 200
    weak_res = weak_resp.json()["results"][0]
    assert weak_res["coverage"] == "weak"
    assert len(weak_res["candidates"]) == 1
