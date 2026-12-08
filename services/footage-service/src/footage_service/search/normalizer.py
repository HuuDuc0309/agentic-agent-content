"""Layer 0 Normalizer for ``mode='free_text'`` (TDD §8.1, §8.2; T2-FT-02).

The Normalizer turns a hand typed Vietnamese sentence into a
:class:`SceneVisualQueryV2` in English.  It is deliberately conservative:

* ``smart=False`` never touches the LLM or the embedding model.  The engine
  runs the sparse channels (``tsv_en`` + ``tsv_orig``) on the raw sentence.
* ``fast_raw=True`` skips normalization entirely.  The engine embeds the raw
  sentence with one ``embed_query`` call and runs the sparse channels so the UI
  can paint results in under 0.8 s (MVP-2-CONTRACT.md §0(6)).  Both raw paths
  are branched in :meth:`Normalizer.normalize` here *and* in
  :meth:`HybridFootageEngine._prepare`, so direct callers stay consistent.
* The full path asks ``LLM_FAST_MODEL`` for a query, validates it with the
  shared ``validate_footage_query`` helper, repairs it once, and falls back to
  the raw path (``parsed_query=None``) when the LLM is unavailable, slow, or
  still invalid; the engine records ``stages_skipped['normalize']``.

Short phrases (``<= 3`` words) use a translation-only schema: the model may not
invent ``shot_type``/``mood`` (they stay ``unknown``) or extra scene details.
Longer phrases receive the topic's ``preferred_terms`` and the top-60 corpus
vocabulary terms so the generated keywords match what the library actually
contains (MVP corpus is a few hundred clips, TDD §8.5).

Successful outputs are cached in ``footage.llm_cache`` keyed by
``(text, topic_id, vocab_version, prompt_version)`` for 30 days.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from contracts.api import FootageVocabulary
from contracts.enums import MoodType, ShotType
from contracts.footage_utils import count_words, validate_footage_query
from contracts.models import SceneVisualQueryV2, SearchProfileV1
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from footage_service.config import Settings
from footage_service.models import FootageSetting
from footage_service.providers.llm import (
    AnthropicLLMProvider,
    LLMJsonResult,
    LLMProvider,
    LLMUnavailableError,
)
from footage_service.providers.llm_cache import LLMCache, build_cache_key
from footage_service.vocabulary import VOCAB_VERSION_KEY, build_vocabulary

logger = logging.getLogger(__name__)

SHORT_PROMPT_VERSION = "normalize-short-v1"
FULL_PROMPT_VERSION = "normalize-full-v1"
PROMPT_VERSION = FULL_PROMPT_VERSION  # backward-compatible alias
SHORT_WORD_LIMIT = 3
VOCAB_TERM_LIMIT = 60
TOPIC_PREFERRED_TERM_LIMIT = 40

SHORT_SYSTEM_PROMPT = """You translate a short footage search phrase into English.
Rules:
- visual is a literal English translation of the phrase. Prefix it with a neutral
  framing such as "A footage clip showing" only so it reads as one complete
  sentence of 8-40 words; never add objects, actions or details the phrase does
  not say.
- keywords are the main English words of the phrase.
- Do NOT invent shot_type, mood, objects, actions, or any detail the phrase does not say.
- Do not add dialogue, calls to action, or evaluative words.
- Return one JSON object with keys visual, keywords, subjects, actions, setting.
"""

FULL_SYSTEM_PROMPT = """You convert a user's footage search sentence into an English\
 SceneVisualQueryV2 JSON object.
Rules:
- visual describes one continuous shot a camera can see, 8-40 words, English,\
 no dialogue or calls to action.
- Do not add objects, actions, or details the user did not say.
- Keep proper nouns, brand names and product codes unchanged.
- Keep culture-specific terms bilingual, for example "motorbike (xe máy)".
- keywords are short English search terms; prefer the topic preferred terms and\
 the supplied vocabulary terms when they fit the meaning.
- Only set shot_type or mood when the user's sentence explicitly names them;\
 otherwise leave them null or "unknown".
- alt_visuals, must_have and avoid only when they follow from the sentence or\
 the topic rules.
- Return one JSON object matching SceneVisualQueryV2.
"""


class ShortNormalizeOutput(BaseModel):
    """Translation-only schema used for phrases of at most three words.

    ``shot_type`` and ``mood`` are intentionally absent so the model cannot
    invent them; the caller sets both to ``unknown``.
    """

    visual: str = Field(min_length=10, max_length=400)
    keywords: list[str] = Field(default_factory=list, max_length=8)
    subjects: list[str] = Field(default_factory=list, max_length=5)
    actions: list[str] = Field(default_factory=list, max_length=5)
    setting: str = ""


@dataclass
class NormalizerResult:
    """Outcome of one Layer 0 attempt."""

    parsed_query: SceneVisualQueryV2 | None = None
    stages_run: list[str] = field(default_factory=list)
    stages_skipped: dict[str, str] = field(default_factory=dict)
    llm_calls: list[dict[str, Any]] = field(default_factory=list)
    llm_cost_usd: float = 0.0
    raw: bool = False


def top_vocabulary_terms(
    vocab: FootageVocabulary, *, limit: int = VOCAB_TERM_LIMIT
) -> list[str]:
    """Combine the vocabulary groups into the ``limit`` most frequent terms.

    ``footage_vocabulary`` caps each group at 30, so merging the four text
    groups gives up to 120 candidates; the Normalizer prompt keeps the top 60.
    """

    counts: dict[str, int] = {}
    for group in (vocab.subjects, vocab.settings, vocab.keywords, vocab.topic_tags):
        for term, count in group:
            counts[term] = counts.get(term, 0) + int(count)
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0].casefold(), item[0]))
    return [term for term, _ in ordered[: max(1, limit)]]


class Normalizer:
    """Layer 0 LLM normalizer with cache, validation and raw fallback."""

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        *,
        llm: LLMProvider | None = None,
        cache: LLMCache | None = None,
        vocabulary_loader: Callable[[], Awaitable[list[str]]] | None = None,
    ) -> None:
        self._session = session
        self._settings = settings
        self._llm = llm
        self._cache = cache
        self._vocabulary_loader = vocabulary_loader

    # ------------------------------------------------------------------ #
    # Lazy collaborators
    # ------------------------------------------------------------------ #
    def _provider(self) -> LLMProvider:
        if self._llm is None:
            self._llm = AnthropicLLMProvider(self._settings)
        return self._llm

    def _llm_cache(self) -> LLMCache:
        if self._cache is None:
            self._cache = LLMCache(self._session)
        return self._cache

    async def _vocab_version(self) -> str:
        setting = await self._session.get(FootageSetting, VOCAB_VERSION_KEY)
        if setting is None or setting.value is None:
            return "0"
        return str(setting.value)

    async def _vocabulary_terms(self, limit: int) -> list[str]:
        if self._vocabulary_loader is not None:
            return list(await self._vocabulary_loader())[:limit]
        try:
            vocab = await build_vocabulary(self._session)
        except Exception as exc:  # pragma: no cover - DB dependent
            logger.debug("vocabulary unavailable for normalizer prompt: %s", exc)
            return []
        return top_vocabulary_terms(vocab, limit=limit)

    # ------------------------------------------------------------------ #
    # Public entry point
    # ------------------------------------------------------------------ #
    async def normalize(
        self,
        text: str,
        *,
        profile: SearchProfileV1 | None = None,
        topic_id: str | None = None,
        fast_raw: bool = False,
        smart: bool = True,
    ) -> NormalizerResult:
        """Normalize ``text`` or return a raw-path result.

        ``fast_raw`` and ``smart=False`` are handled by the engine before this
        method is called; the branches here keep direct callers safe.
        """

        if not smart:
            return NormalizerResult(
                stages_skipped={"normalize": "smart=false: sparse only"}, raw=True
            )
        if fast_raw:
            return NormalizerResult(
                stages_skipped={"normalize": "fast_raw=true: raw dense + sparse"}, raw=True
            )

        profile = profile or SearchProfileV1()
        short = count_words(text) <= SHORT_WORD_LIMIT
        prompt_version = SHORT_PROMPT_VERSION if short else FULL_PROMPT_VERSION
        vocab_version = "0" if short else await self._vocab_version()
        vocab_terms = [] if short else await self._vocabulary_terms(VOCAB_TERM_LIMIT)

        cache_key = build_cache_key(
            "normalize",
            self._settings.llm_fast_model,
            prompt_version,
            {"text": text, "topic_id": topic_id, "vocab_version": vocab_version},
        )
        cached = await self._read_cache(cache_key)
        if cached is not None:
            try:
                query = SceneVisualQueryV2.model_validate(cached)
            except ValueError:
                query = None
            if query is not None and self._is_valid(query):
                return NormalizerResult(parsed_query=query, stages_run=["normalize"])

        payload = {
            "text": text,
            "word_count": count_words(text),
            "topic_preferred_terms": (
                [] if short else list(profile.preferred_terms)[:TOPIC_PREFERRED_TERM_LIMIT]
            ),
            "vocabulary_terms": vocab_terms,
        }

        try:
            query, calls, cost = await self._request_query(
                text=text,
                prompt_version=prompt_version,
                short=short,
                payload=payload,
            )
            if not self._is_valid(query):
                query, repair_calls, repair_cost = await self._request_query(
                    text=text,
                    prompt_version=prompt_version,
                    short=short,
                    payload=payload,
                    repair_errors=self._errors(query),
                )
                calls.extend(repair_calls)
                cost += repair_cost
            if not self._is_valid(query):
                return NormalizerResult(
                    stages_skipped={
                        "normalize": "normalizer output failed validation after one repair"
                    },
                    llm_calls=calls,
                    llm_cost_usd=cost,
                    raw=True,
                )
        except (LLMUnavailableError, TimeoutError) as exc:
            return NormalizerResult(
                stages_skipped={"normalize": f"normalizer unavailable: {exc}"}, raw=True
            )
        except Exception as exc:  # noqa: BLE001 - never leak a normalizer failure
            logger.warning("normalizer failed unexpectedly: %s", exc)
            return NormalizerResult(
                stages_skipped={"normalize": f"normalizer failed: {exc}"}, raw=True
            )

        await self._write_cache(cache_key, query)
        return NormalizerResult(
            parsed_query=query,
            stages_run=["normalize"],
            llm_calls=calls,
            llm_cost_usd=cost,
        )

    # ------------------------------------------------------------------ #
    # LLM / cache helpers
    # ------------------------------------------------------------------ #
    async def _request_query(
        self,
        *,
        text: str,
        prompt_version: str,
        short: bool,
        payload: dict[str, Any],
        repair_errors: list[dict[str, Any]] | None = None,
    ) -> tuple[SceneVisualQueryV2, list[dict[str, Any]], float]:
        user_payload = dict(payload)
        system_prompt = SHORT_SYSTEM_PROMPT if short else FULL_SYSTEM_PROMPT
        schema_cls: type[BaseModel] = ShortNormalizeOutput if short else SceneVisualQueryV2
        kind = "normalize_short" if short else "normalize"
        if repair_errors:
            user_payload["validation_errors"] = repair_errors
            user_payload["instruction"] = (
                "Your previous JSON failed the listed validations. Fix exactly those "
                "problems while preserving the user's meaning and language."
            )

        timeout_s = self._settings.normalize_timeout_ms / 1000
        result = await asyncio.wait_for(
            self._provider().complete_json(
                kind,
                system_prompt,
                user_payload,
                schema_cls,
                model=self._settings.llm_fast_model,
                timeout_s=timeout_s,
            ),
            timeout=timeout_s,
        )
        query = self._to_query(result, short=short)
        call = {
            "kind": kind,
            "model": self._settings.llm_fast_model,
            "prompt_version": prompt_version,
            "input_tokens": getattr(result, "input_tokens", 0),
            "output_tokens": getattr(result, "output_tokens", 0),
            "cost_usd": getattr(result, "cost_usd", 0.0),
        }
        return query, [call], float(getattr(result, "cost_usd", 0.0) or 0.0)

    @staticmethod
    def _to_query(result: LLMJsonResult[BaseModel] | Any, *, short: bool) -> SceneVisualQueryV2:
        data = result.data
        if short:
            if isinstance(data, ShortNormalizeOutput):
                short_output = data
            else:
                short_output = ShortNormalizeOutput.model_validate(data.model_dump())
            return SceneVisualQueryV2(
                visual=short_output.visual,
                keywords=short_output.keywords,
                subjects=short_output.subjects,
                actions=short_output.actions,
                setting=short_output.setting,
                shot_type=ShotType.UNKNOWN,
                mood=MoodType.UNKNOWN,
            )
        if isinstance(data, SceneVisualQueryV2):
            return data
        return SceneVisualQueryV2.model_validate(data.model_dump())

    async def _read_cache(self, cache_key: str) -> dict[str, Any] | None:
        try:
            return await self._llm_cache().get(cache_key)
        except Exception as exc:  # pragma: no cover - DB dependent
            logger.debug("normalizer cache read failed: %s", exc)
            return None

    async def _write_cache(self, cache_key: str, query: SceneVisualQueryV2) -> None:
        try:
            await self._llm_cache().put(cache_key, "normalize", query.model_dump(mode="json"))
        except Exception as exc:  # pragma: no cover - DB dependent
            logger.debug("normalizer cache write failed: %s", exc)

    @staticmethod
    def _errors(query: SceneVisualQueryV2) -> list[dict[str, Any]]:
        return validate_footage_query(query)["errors"]

    @classmethod
    def _is_valid(cls, query: SceneVisualQueryV2) -> bool:
        return not cls._errors(query)


__all__ = [
    "FULL_PROMPT_VERSION",
    "Normalizer",
    "NormalizerResult",
    "PROMPT_VERSION",
    "SHORT_PROMPT_VERSION",
    "ShortNormalizeOutput",
    "TOPIC_PREFERRED_TERM_LIMIT",
    "VOCAB_TERM_LIMIT",
    "top_vocabulary_terms",
]