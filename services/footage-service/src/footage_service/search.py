import re

from contracts.api import (
    FootageBatchSearchRequest,
    FootageBatchSearchResponse,
    FootageCandidate,
    FootageSearchItem,
    SceneSearchResult,
)
from contracts.enums import FootageStatus
from contracts.models import FootageMetadataV0, FootageQueryV0
from contracts.ports import FootageEnginePort
from sqlalchemy import Float, Text, cast, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from footage_service.models import FootageItem, footage_row_to_dto
from footage_service.s3 import S3Storage

GOOD_COVERAGE_THRESHOLD = 0.5
_TOKEN_RE = re.compile(r"[^\W_]+", flags=re.UNICODE)


def extract_tokens(text: str) -> list[str]:
    seen: set[str] = set()
    tokens: list[str] = []
    for raw in _TOKEN_RE.findall(text):
        lowered = raw.lower()
        if lowered not in seen:
            seen.add(lowered)
            tokens.append(lowered)
    return tokens


def extract_query_tokens(query: FootageQueryV0) -> tuple[list[str], list[str]]:
    visual_tokens = extract_tokens(query.visual)
    keyword_tokens: list[str] = []
    seen = set(visual_tokens)
    all_tokens = list(visual_tokens)

    for kw in query.keywords:
        for tok in extract_tokens(kw):
            keyword_tokens.append(tok)
            if tok not in seen:
                seen.add(tok)
                all_tokens.append(tok)

    return all_tokens[:24], visual_tokens


def compute_candidate_score(
    metadata: FootageMetadataV0,
    query: FootageQueryV0,
    fts_rank: float,
) -> tuple[float, list[str]]:
    haystack = " ".join(
        [
            metadata.title,
            metadata.description,
            metadata.summary,
            *metadata.tags,
        ]
    ).lower()

    visual_tokens = extract_tokens(query.visual)
    matched_visual_tokens = [tok for tok in visual_tokens if tok in haystack]
    matched_keywords = [
        kw for kw in query.keywords if kw.strip() and kw.strip().lower() in haystack
    ]

    reasons: list[str] = []
    if fts_rank > 0.0:
        reasons.append("ts_rank")
    elif matched_visual_tokens or matched_keywords:
        reasons.append("ilike_fallback")

    for kw in matched_keywords:
        reasons.append(f"keyword:{kw.strip()}")
    if query.orientation is not None:
        reasons.append(f"orientation:{query.orientation.value}")
    if query.min_duration_s is not None:
        reasons.append("min_duration_met")

    if fts_rank > 0.0:
        base = min(0.8, fts_rank * 4.0)
        if query.keywords:
            bonus = 0.2 * (len(matched_keywords) / len(query.keywords))
        elif visual_tokens:
            bonus = 0.15 * (len(matched_visual_tokens) / len(visual_tokens))
        else:
            bonus = 0.0
        score = min(1.0, round(base + bonus, 4))
    else:
        token_ratio = len(matched_visual_tokens) / len(visual_tokens) if visual_tokens else 0.0
        kw_ratio = len(matched_keywords) / len(query.keywords) if query.keywords else 0.0
        score = round(min(0.45, 0.15 + 0.15 * token_ratio + 0.15 * kw_ratio), 4)

    return score, reasons


def classify_coverage(candidates: list[FootageCandidate]) -> str:
    if not candidates:
        return "missing"
    if candidates[0].score >= GOOD_COVERAGE_THRESHOLD:
        return "good"
    return "weak"


class FootageSearchEngine(FootageEnginePort):
    def __init__(self, session: AsyncSession, s3: S3Storage) -> None:
        self.session = session
        self.s3 = s3

    async def search_batch(
        self, request: FootageBatchSearchRequest
    ) -> FootageBatchSearchResponse:
        results: list[SceneSearchResult] = []
        for item in request.queries:
            results.append(await self._search_single(item))
        return FootageBatchSearchResponse(results=results)

    async def _search_single(self, item: FootageSearchItem) -> SceneSearchResult:
        query = item.query
        all_tokens, visual_tokens = extract_query_tokens(query)
        fallback_terms: list[str] = []
        seen_terms: set[str] = set()

        for term in [*query.keywords, *visual_tokens, query.visual.strip()]:
            cleaned = term.strip()
            if cleaned and cleaned.lower() not in seen_terms:
                seen_terms.add(cleaned.lower())
                fallback_terms.append(cleaned)

        if not all_tokens and not fallback_terms:
            return SceneSearchResult(scene_id=item.scene_id, coverage="missing", candidates=[])

        hard_filters = [
            FootageItem.is_active.is_(True),
            FootageItem.status == FootageStatus.READY.value,
        ]
        if query.min_duration_s is not None:
            hard_filters.append(FootageItem.duration_s.is_not(None))
            hard_filters.append(FootageItem.duration_s >= query.min_duration_s)
        if query.orientation is not None:
            hard_filters.append(FootageItem.orientation == query.orientation.value)

        text_clauses = []
        if all_tokens:
            tsquery_expr = func.to_tsquery("simple", " | ".join(all_tokens))
            rank_expr = func.coalesce(func.ts_rank(FootageItem.search_tsv, tsquery_expr), 0.0)
            text_clauses.append(FootageItem.search_tsv.op("@@")(tsquery_expr))
        else:
            rank_expr = cast(literal(0.0), Float)

        for term in fallback_terms[:20]:
            pattern = f"%{term}%"
            text_clauses.extend(
                [
                    FootageItem.metadata_json["title"].astext.ilike(pattern),
                    FootageItem.metadata_json["description"].astext.ilike(pattern),
                    FootageItem.metadata_json["summary"].astext.ilike(pattern),
                    cast(FootageItem.metadata_json["tags"], Text).ilike(pattern),
                ]
            )

        stmt = (
            select(FootageItem, rank_expr.label("fts_rank"))
            .where(*hard_filters, or_(*text_clauses))
            .order_by(rank_expr.desc(), FootageItem.created_at.desc())
            .limit(max(item.top_k * 3, 20))
        )

        rows = (await self.session.execute(stmt)).all()
        candidates: list[FootageCandidate] = []
        for row, fts_rank_raw in rows:
            fts_rank = float(fts_rank_raw or 0.0)
            meta = FootageMetadataV0.model_validate(row.metadata_json)
            score, reasons = compute_candidate_score(meta, query, fts_rank)
            proxy_url, thumbnail_url = self.s3.presign_item_urls(
                row.proxy_key, row.thumbnail_key
            )
            dto = footage_row_to_dto(
                row, proxy_url=proxy_url, thumbnail_url=thumbnail_url
            )
            candidates.append(
                FootageCandidate(footage=dto, score=score, match_reasons=reasons)
            )

        candidates.sort(key=lambda c: (c.score, c.footage.created_at), reverse=True)
        top_candidates = candidates[: item.top_k]
        coverage = classify_coverage(top_candidates)
        return SceneSearchResult(
            scene_id=item.scene_id,
            coverage=coverage,
            candidates=top_candidates,
        )
