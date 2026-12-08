"""Canonical English text for a descriptor (TDD §7.4).

English input is normalized locally. Vietnamese input is translated by the fast
LLM, with the result cached in ``footage.llm_cache``.
"""

from typing import Literal

from contracts.footage_utils import count_words, normalize_keywords, normalize_text
from contracts.models import CanonicalText, OriginalText
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from footage_service.config import Settings
from footage_service.providers.llm import LLMProvider, LLMUnavailableError
from footage_service.providers.llm_cache import LLMCache, build_cache_key
from footage_service.text_prep import tokenize

CANONICAL_PROMPT_VERSION = "canonicalize-v1"
CANONICAL_SYSTEM_PROMPT = """You translate footage metadata into English CanonicalText JSON.
Rules:
- Describe only what the original text says. Do not add objects, actions, or claims.
- Keep proper nouns, brand names, and product codes unchanged.
- Keep culture-specific terms bilingual, for example "motorbike (xe máy)".
- Remove evaluative or advertising words.
- visual is one or two sentences describing the visible frame.
- Return JSON with keys visual, subjects, actions, setting, keywords.
"""


class CanonicalizeResult(BaseModel):
    canonical: CanonicalText
    canonical_source: Literal["user", "auto_translated", "vlm_suggested"]
    canonical_reviewed: bool
    warnings: list[dict[str, str]] = Field(default_factory=list)


def _pad_keywords(keywords: list[str], title: str) -> list[str]:
    padded = list(keywords)
    for token in tokenize(title):
        if len(padded) >= 2:
            break
        if token not in padded:
            padded.append(token)
    for filler in ("footage", "clip"):
        if len(padded) >= 2:
            break
        if filler not in padded:
            padded.append(filler)
    return padded[:15]


def canonicalize_english(original: OriginalText) -> CanonicalText:
    """Normalize already-English input without calling an LLM."""
    visual = normalize_text(original.visual or original.summary or original.title)
    if len(visual) < 15:
        visual = normalize_text(f"{visual} clip footage")
    keywords = _pad_keywords(normalize_keywords(original.keywords), original.title)
    return CanonicalText(
        visual=visual[:600],
        subjects=[],
        actions=[],
        setting="",
        keywords=keywords[:15],
    )


class Canonicalizer:
    def __init__(
        self,
        settings: Settings,
        llm: LLMProvider,
        session: AsyncSession,
    ) -> None:
        self._settings = settings
        self._llm = llm
        self._cache = LLMCache(session)

    async def canonicalize(
        self,
        original: OriginalText,
        topic_tags: list[str],
        top_keywords: list[str],
    ) -> CanonicalizeResult:
        if original.lang == "en":
            return CanonicalizeResult(
                canonical=canonicalize_english(original),
                canonical_source="user",
                canonical_reviewed=True,
            )

        payload = {
            "original": original.model_dump(mode="json"),
            "topic_tags": topic_tags,
            "top_keywords": top_keywords,
        }
        cache_key = build_cache_key(
            "translate",
            self._settings.llm_fast_model,
            CANONICAL_PROMPT_VERSION,
            payload,
        )
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return CanonicalizeResult(
                canonical=CanonicalText.model_validate(cached),
                canonical_source="auto_translated",
                canonical_reviewed=False,
            )

        try:
            result = await self._llm.complete_json(
                "translate",
                CANONICAL_SYSTEM_PROMPT,
                payload,
                CanonicalText,
                model=self._settings.llm_fast_model,
                timeout_s=self._settings.normalize_timeout_ms / 1000,
            )
        except LLMUnavailableError:
            raise

        canonical = result.data
        if not isinstance(canonical, CanonicalText):
            canonical = CanonicalText.model_validate(canonical.model_dump())
        warnings: list[dict[str, str]] = []
        if count_words(canonical.visual) < 8:
            warnings.append(
                {
                    "code": "VISUAL_LEN",
                    "message": "Translated visual is shorter than 8 words",
                }
            )
        await self._cache.put(cache_key, "translate", canonical.model_dump(mode="json"))
        return CanonicalizeResult(
            canonical=canonical,
            canonical_source="auto_translated",
            canonical_reviewed=False,
            warnings=warnings,
        )