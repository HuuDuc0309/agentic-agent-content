"""Shared text preparation for sparse indexing and free-text search.

Vietnamese has no Postgres stemmer, and single syllables such as ``tai`` are
too noisy on their own. ``prepare_orig_sparse_text`` therefore keeps the
unigrams and adds underscore-joined syllable bigrams (``tai nghe`` becomes
``tai nghe tai_nghe``) before the caller runs ``unaccent`` +
``to_tsvector('simple', ...)``.
"""

import re
import unicodedata

# Characters that have operator meaning in ``to_tsquery`` and must never reach
# a query string built by string concatenation.
_TSQUERY_OPERATORS = re.compile(r"[&|!:()*<>\\]")
_TOKEN_RE = re.compile(r"[^\W_]+", flags=re.UNICODE)


def normalize_sparse_text(text: str) -> str:
    """NFC-normalize, lowercase, and collapse whitespace."""
    if not text:
        return ""
    normalized = unicodedata.normalize("NFC", str(text)).casefold()
    return re.sub(r"\s+", " ", normalized).strip()


def tokenize(text: str) -> list[str]:
    """Split text into lowercase tokens, dropping punctuation and operators."""
    return [token.casefold() for token in _TOKEN_RE.findall(normalize_sparse_text(text))]


def prepare_orig_sparse_text(text: str) -> str:
    """Return unigrams plus adjacent syllable bigrams for ``tsv_orig``.

    ``"tai nghe bluetooth"`` becomes ``"tai nghe bluetooth tai_nghe nghe_bluetooth"``.
    Empty input and text with no tokens return an empty string.
    """
    tokens = tokenize(text)
    if not tokens:
        return ""
    bigrams = [f"{left}_{right}" for left, right in zip(tokens, tokens[1:], strict=False)]
    return " ".join([*tokens, *bigrams])


def _escape_tsquery_token(token: str) -> str:
    cleaned = _TSQUERY_OPERATORS.sub("", token).strip("'").strip()
    return cleaned.replace("'", "")


def build_tsquery_en(terms: list[str]) -> str:
    """Build an English ``to_tsquery`` string: phrases use ``<->``, terms use ``|``.

    Special characters (``& | ! : ( ) *``) are stripped so user text cannot
    change the query structure.
    """
    clauses: list[str] = []
    seen: set[str] = set()
    for term in terms:
        tokens = [_escape_tsquery_token(token) for token in tokenize(term)]
        tokens = [token for token in tokens if token]
        if not tokens:
            continue
        clause = " <-> ".join(tokens)
        if clause not in seen:
            seen.add(clause)
            clauses.append(clause)
    return " | ".join(clauses)


def build_tsquery_orig(text: str) -> str:
    """Build a ``simple`` ``to_tsquery`` string from free text, including bigrams."""
    prepared = prepare_orig_sparse_text(text)
    clauses: list[str] = []
    seen: set[str] = set()
    for token in prepared.split():
        escaped = _escape_tsquery_token(token)
        if escaped and escaped not in seen:
            seen.add(escaped)
            clauses.append(escaped)
    return " | ".join(clauses)