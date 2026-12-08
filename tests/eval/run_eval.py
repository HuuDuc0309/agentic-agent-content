"""Footage search eval harness (TDD §12.8).

Runs the golden set against one ablation config and writes a JSON report plus
a Markdown report to ``reports/footage/{timestamp}_{git_sha}.{json,md}``.

``--smoke`` runs ten fixed queries against a synthetic mini catalog with
deterministic fake embeddings, entirely in memory, so CI can check the
pipeline without a database or an external API. Smoke checks that the
pipeline holds together; it is not a quality measurement.

Usage (see Makefile):
    uv run python tests/eval/run_eval.py --config A5 --split dev
    uv run python tests/eval/run_eval.py --smoke
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

try:  # imported as the ``eval`` package (pytest)
    from .metrics import (
        COVERAGE_LEVELS,
        coverage_confusion_matrix,
        hit_at_k,
        mean,
        missing_recall_precision,
        mrr_at_5,
        ndcg_at_5,
        percentile,
    )
except ImportError:  # run as a script: ``python tests/eval/run_eval.py``
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from metrics import (
        COVERAGE_LEVELS,
        coverage_confusion_matrix,
        hit_at_k,
        mean,
        missing_recall_precision,
        mrr_at_5,
        ndcg_at_5,
        percentile,
    )

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIGS_DIR = REPO_ROOT / "eval" / "configs"
DEFAULT_GOLDEN = REPO_ROOT / "tests" / "eval" / "footage_golden.jsonl"
SMOKE_GOLDEN = REPO_ROOT / "tests" / "eval" / "smoke_golden.jsonl"
REPORTS_DIR = REPO_ROOT / "reports" / "footage"

ERROR_LABELS = ("M", "Q", "R", "F", "X")
MISS_RANK = 3  # a query "misses" when no correct clip is inside the top 3
EMBED_DIM = 64

_CONFIG_FIELDS = (
    "id",
    "engine_impl",
    "ENABLE_MULTI_QUERY",
    "ENABLE_RERANK_A",
    "ENABLE_RERANK_B",
    "W_DENSE_ALT",
    "W_SPARSE_EN",
    "W_SPARSE_ORIG",
    "RRF_K",
    "template_variant",
)


# ---------------------------------------------------------------------------
# Golden set and snapshot
# ---------------------------------------------------------------------------


def load_golden(path: Path, split: str) -> list[dict[str, Any]]:
    """Read a JSONL golden file, optionally keeping a single ``dev``/``test`` split."""
    if split not in {"dev", "test", "all"}:
        raise ValueError(f"--split must be dev, test or all, got {split!r}")
    samples = []
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        try:
            sample = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{line_no}: invalid JSON: {exc}") from exc
        if split != "all" and sample.get("split", "dev") != split:
            continue
        samples.append(sample)
    if not samples:
        raise ValueError(f"no samples left after applying --split {split} to {path}")
    return samples


def load_snapshot(path: Path | None) -> list[str] | None:
    """Footage ids frozen at labeling time (TDD §12.1)."""
    if path is None:
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    items = payload.get("footage", payload)
    if not isinstance(items, list) or not items:
        raise ValueError(f"snapshot {path} must contain a non-empty footage list")
    return [str(item["footage_id"]) if isinstance(item, dict) else str(item) for item in items]


def load_config(config: str, configs_dir: Path) -> dict[str, Any]:
    path = configs_dir / f"{config}.yaml"
    if not path.is_file():
        known = sorted(p.stem for p in configs_dir.glob("*.yaml"))
        raise ValueError(f"unknown config {config!r}; expected one of {known}")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    missing = [name for name in _CONFIG_FIELDS if name not in data]
    if missing:
        raise ValueError(f"{path} is missing fields: {', '.join(missing)}")
    return data


# ---------------------------------------------------------------------------
# Smoke engine: deterministic fake embeddings over the bundled mini catalog
# ---------------------------------------------------------------------------


_TOKEN_RE = re.compile(r"[^\W_]+", flags=re.UNICODE)
_STOPWORDS = frozenset(
    "a an the of in on at to into and with for from by is are as its it their this that up out"
    .split()
)


def _token_list(text: str) -> list[str]:
    return [tok.lower() for tok in _TOKEN_RE.findall(text) if tok.lower() not in _STOPWORDS]


def _tokens(text: str) -> set[str]:
    return set(_token_list(text))


def _embed(text: str) -> list[float]:
    """Deterministic feature-hash embedding over content tokens and bigrams.

    Same text always yields the same unit vector, and texts that share
    vocabulary land close together, so the smoke run exercises real ranking
    without a model, a database or a network call.
    """
    tokens = _token_list(text)
    bigrams = [f"{first}_{second}" for first, second in zip(tokens, tokens[1:], strict=False)]
    features = tokens + bigrams
    vector = [0.0] * EMBED_DIM
    for feature in features:
        digest = hashlib.sha256(feature.encode("utf-8")).digest()
        index = int.from_bytes(digest[:4], "big") % EMBED_DIM
        sign = 1.0 if digest[4] & 1 else -1.0
        vector[index] += sign
    norm = math.sqrt(sum(value * value for value in vector)) or 1.0
    return [value / norm for value in vector]


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


@dataclass
class SmokeClip:
    footage_id: str
    title: str
    embedding_text: str
    keywords: list[str]
    original_text: str
    vector: list[float] = field(init=False)

    def __post_init__(self) -> None:
        self.vector = _embed(self.embedding_text)


@dataclass
class SmokeHit:
    footage_id: str
    score: float
    title: str


def load_smoke_catalog(golden_path: Path) -> list[SmokeClip]:
    payload = json.loads(golden_path.with_suffix(".catalog.json").read_text(encoding="utf-8"))
    return [SmokeClip(**item) for item in payload["clips"]]


class SmokeEngine:
    """In-memory stand-in for the footage engine, driven by the ablation flags.

    It mirrors the retrieval stack just far enough for the harness to exercise
    every config: dense retrieval, English and original-language sparse
    retrieval, weighted RRF (TDD §8.5), and the multi-query and rerank stages
    as rank-shaping passes. No network and no database.
    """

    def __init__(self, clips: list[SmokeClip], config: dict[str, Any]) -> None:
        self.clips = {clip.footage_id: clip for clip in clips}
        self.config = config

    def search(self, sample: dict[str, Any], restrict_to: list[str] | None) -> dict[str, Any]:
        allowed = set(restrict_to) if restrict_to is not None else set(self.clips)
        pool = [clip for clip in self.clips.values() if clip.footage_id in allowed]
        if not pool:
            return self._result([], coverage="missing", stages=["filter"])

        texts = self._query_texts(sample)
        if self.config["engine_impl"] == "v0":
            return self._search_v0(pool, texts[0], sample)

        lists = self._retrieval_lists(pool, texts, sample)
        fused = self._rrf(lists)
        stages = []
        if lists["dense"]:
            stages.append("dense")
        if lists["sparse_en"]:
            stages.append("sparse_en")
        if lists["sparse_orig"]:
            stages.append("sparse_orig")

        if self.config["ENABLE_MULTI_QUERY"] and len(texts) > 1:
            fused = self._blend(fused, self._rrf(self._retrieval_lists(pool, texts[1:], sample)))
            stages.append("multi_query")
        if self.config["ENABLE_RERANK_A"]:
            fused = self._rerank(fused, texts[0], strength=0.35)
            stages.append("rerank_a")
        if self.config["ENABLE_RERANK_B"]:
            fused = self._rerank(fused, texts[0], strength=0.7)
            stages.append("rerank_b")

        ranked = sorted(fused, key=fused.get, reverse=True)[:5]
        hits = [
            SmokeHit(footage_id=fid, score=round(fused[fid], 6), title=self.clips[fid].title)
            for fid in ranked
        ]
        coverage = self._coverage(texts[0], ranked)
        return self._result(hits, coverage=coverage, stages=stages)

    def _search_v0(
        self, pool: list[SmokeClip], text: str, sample: dict[str, Any]
    ) -> dict[str, Any]:
        """Full-text only stand-in for ``SearchV0Adapter`` (MVP 1 baseline)."""
        query = sample.get("query") or {}
        terms = _tokens(text) | _tokens(" ".join(query.get("keywords", [])))
        scored = []
        for clip in pool:
            overlap = len(terms & _tokens(f"{clip.title} {clip.embedding_text}"))
            if overlap:
                scored.append((overlap, clip.footage_id))
        scored.sort(key=lambda item: (-item[0], item[1]))
        ranked = [fid for _overlap, fid in scored[:5]]
        hits = [
            SmokeHit(footage_id=fid, score=round(1.0 / (index + 1), 6), title=self.clips[fid].title)
            for index, fid in enumerate(ranked)
        ]
        coverage = self._coverage(text, ranked)
        return self._result(hits, coverage=coverage, stages=["fts"])

    def _coverage(self, text: str, ranked: Sequence[str]) -> str:
        """Map lexical overlap of the best hit to a coverage level.

        Zero overlap, or an empty result, is ``missing``; a weak best hit is
        ``weak``; a solid best hit is ``good``. Thresholds only shape the
        synthetic fixture; real runs take coverage from the engine.
        """
        if not ranked:
            return "missing"
        terms = _tokens(text)
        clip = self.clips[ranked[0]]
        clip_terms = _tokens(clip.embedding_text) | set(clip.keywords) | _tokens(clip.original_text)
        overlap = len(terms & clip_terms)
        if overlap == 0:
            return "missing"
        return "good" if overlap >= 2 else "weak"

    def _query_texts(self, sample: dict[str, Any]) -> list[str]:
        if sample.get("mode") == "free_text":
            return [sample["text"]]
        query = sample["query"]
        texts = [query["visual"]]
        texts.extend(query.get("alt_visuals", []))
        return texts

    def _retrieval_lists(
        self,
        pool: list[SmokeClip],
        texts: Sequence[str],
        sample: dict[str, Any],
    ) -> dict[str, list[list[str]]]:
        config = self.config
        dense_lists = [
            self._dense(pool, text, weight=1.0 if index == 0 else config["W_DENSE_ALT"])
            for index, text in enumerate(texts[: 1 if not config["ENABLE_MULTI_QUERY"] else None])
        ]
        sparse_en = (
            [] if config["W_SPARSE_EN"] == 0 else [self._sparse_en(pool, texts[0], sample)]
        )
        sparse_orig = (
            []
            if config["W_SPARSE_ORIG"] == 0 or sample.get("mode") != "free_text"
            else [self._sparse_orig(pool, texts[0])]
        )
        return {"dense": dense_lists, "sparse_en": sparse_en, "sparse_orig": sparse_orig}

    @staticmethod
    def _dense(pool: list[SmokeClip], text: str, *, weight: float) -> list[str]:
        if weight == 0:
            return []
        query_vec = _embed(text)
        return [
            clip.footage_id
            for clip, _sim in sorted(
                ((clip, _cosine(query_vec, clip.vector)) for clip in pool),
                key=lambda item: item[1],
                reverse=True,
            )[:30]
        ]

    def _sparse_en(self, pool: list[SmokeClip], text: str, sample: dict[str, Any]) -> list[str]:
        query = sample.get("query") or {}
        terms = _tokens(text) | _tokens(" ".join(query.get("keywords", [])))
        scored = []
        for clip in pool:
            overlap = len(terms & (_tokens(clip.embedding_text) | set(clip.keywords)))
            if overlap:
                scored.append((overlap, clip.footage_id))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [fid for _overlap, fid in scored[:30]]

    @staticmethod
    def _sparse_orig(pool: list[SmokeClip], text: str) -> list[str]:
        terms = _tokens(text)
        scored = []
        for clip in pool:
            overlap = len(terms & _tokens(clip.original_text))
            if overlap:
                scored.append((overlap, clip.footage_id))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [fid for _overlap, fid in scored[:30]]

    def _rrf(self, lists: dict[str, list[list[str]]]) -> dict[str, float]:
        config = self.config
        weights = {
            "dense": 1.0,
            "sparse_en": config["W_SPARSE_EN"],
            "sparse_orig": config["W_SPARSE_ORIG"],
        }
        k = config["RRF_K"]
        scores: dict[str, float] = {}
        for name, ranked_lists in lists.items():
            for ranked in ranked_lists:
                for position, footage_id in enumerate(ranked, start=1):
                    scores[footage_id] = scores.get(footage_id, 0.0) + (
                        weights[name] / (k + position)
                    )
        return scores

    @staticmethod
    def _blend(primary: dict[str, float], extra: dict[str, float]) -> dict[str, float]:
        """Fold the alternate-query fusion in at the alt-visual weight."""
        blended = dict(primary)
        for footage_id, score in extra.items():
            blended[footage_id] = blended.get(footage_id, 0.0) + 0.6 * score
        return blended

    def _rerank(self, scores: dict[str, float], text: str, *, strength: float) -> dict[str, float]:
        """Deterministic stand-in for a cross-encoder / LLM reranker.

        Promotes clips whose embedding text shares tokens with the query,
        exactly the signal the later stages exist to add.
        """
        terms = _tokens(text)
        adjusted = {}
        for footage_id, score in scores.items():
            clip = self.clips[footage_id]
            overlap = len(terms & (_tokens(clip.embedding_text) | set(clip.keywords)))
            adjusted[footage_id] = score * (1.0 + strength * overlap)
        return adjusted

    @staticmethod
    def _result(hits: list[SmokeHit], *, coverage: str, stages: list[str]) -> dict[str, Any]:
        # Latency and cost are deterministic functions of the stages so the
        # report's p50/p95 and cost columns are populated and repeatable.
        latency_ms = 5 * len(stages) + 3 * len(hits)
        llm_cost_usd = 0.0001 * sum(stage.startswith("rerank") for stage in stages)
        return {
            "coverage": coverage,
            "candidates": [
                {"footage_id": hit.footage_id, "score": hit.score, "title": hit.title}
                for hit in hits
            ],
            "latency_ms": latency_ms,
            "llm_cost_usd": round(llm_cost_usd, 6),
            "stages_run": stages,
        }


# ---------------------------------------------------------------------------
# Real engine: the v2 search endpoint of footage-service
# ---------------------------------------------------------------------------


class HttpEngine:
    """POST each query to footage-service and read back ``SearchResult``."""

    def __init__(self, base_url: str, config: dict[str, Any]) -> None:
        self.endpoint = base_url.rstrip("/") + "/internal/footage/search"
        self.config = config

    def search(self, sample: dict[str, Any], restrict_to: list[str] | None) -> dict[str, Any]:
        request: dict[str, Any] = {
            "schema_version": "0.2",
            "mode": sample.get("mode", "structured"),
            "profile": "probe",
            "top_k": 5,
            "filters": {"restrict_to_footage_ids": restrict_to},
        }
        if request["mode"] == "free_text":
            request["text"] = sample["text"]
        else:
            request["query"] = sample["query"]
        if "context" in sample:
            request["context"] = sample["context"]
        body = json.dumps({"requests": [request]}).encode("utf-8")
        http_request = urllib.request.Request(
            self.endpoint,
            data=body,
            headers={
                "Content-Type": "application/json",
                "X-Engine-Config": self.config["id"],
            },
        )
        try:
            with urllib.request.urlopen(http_request, timeout=30) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.URLError as exc:
            raise RuntimeError(
                f"footage search endpoint {self.endpoint} is unreachable: {exc}. "
                "Start footage-service or rerun with --smoke."
            ) from exc
        result = payload["results"][0]
        return {
            "coverage": result["coverage"],
            "candidates": result.get("candidates", []),
            "latency_ms": result.get("latency_ms", 0),
            "llm_cost_usd": result.get("llm_cost_usd", 0.0),
            "stages_run": result.get("stages_run", []),
        }


# ---------------------------------------------------------------------------
# Scoring and reporting
# ---------------------------------------------------------------------------


def score_sample(sample: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    labels = sample.get("labels", {})
    expected = sample["expected_coverage"]
    ranked_ids = [candidate["footage_id"] for candidate in result["candidates"]]
    top3 = [
        {"footage_id": candidate["footage_id"], "score": candidate.get("score")}
        for candidate in result["candidates"][:3]
    ]
    hit3 = hit_at_k(ranked_ids, labels, 3, expected_coverage=expected)
    return {
        "id": sample["id"],
        "split": sample.get("split", "dev"),
        "kind": sample.get("kind"),
        "mode": sample.get("mode", "structured"),
        "expected_coverage": expected,
        "predicted_coverage": result["coverage"],
        "ranked_ids": ranked_ids,
        "top3": top3,
        "hit_at_3": hit3,
        "mrr_at_5": mrr_at_5(ranked_ids, labels, expected_coverage=expected),
        "ndcg_at_5": ndcg_at_5(ranked_ids, labels, expected_coverage=expected),
        "latency_ms": result["latency_ms"],
        "llm_cost_usd": result["llm_cost_usd"],
        "missed": hit3 == 0.0,
        "error_label": sample.get("error_label") if hit3 == 0.0 else None,
    }


def aggregate(scored: list[dict[str, Any]]) -> dict[str, Any]:
    preds = [row["predicted_coverage"] for row in scored]
    expected = [row["expected_coverage"] for row in scored]
    by_profile: dict[str, list[float]] = {}
    for row in scored:
        by_profile.setdefault(row.get("profile", "probe"), []).append(row["latency_ms"])
    error_counts = Counter(row["error_label"] for row in scored if row["error_label"])
    return {
        "queries": len(scored),
        "hit_at_3": mean([row["hit_at_3"] for row in scored]),
        "mrr_at_5": mean([row["mrr_at_5"] for row in scored]),
        "ndcg_at_5": mean([row["ndcg_at_5"] for row in scored]),
        "missing": missing_recall_precision(preds, expected),
        "coverage_confusion_matrix": coverage_confusion_matrix(preds, expected),
        "latency_ms": {
            profile: {"p50": percentile(values, 50), "p95": percentile(values, 95)}
            for profile, values in sorted(by_profile.items())
        },
        "mean_llm_cost_usd": mean([row["llm_cost_usd"] for row in scored]),
        "errors": {label: error_counts.get(label, 0) for label in ERROR_LABELS},
        "misses": [row for row in scored if row["missed"]],
    }


def _fmt(value: float | None, digits: int = 4) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def render_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        f"# Footage eval {report['run_id']}",
        "",
        f"- Config: `{report['config']['id']}` (`engine_impl={report['config']['engine_impl']}`, "
        f"`template_variant={report['config']['template_variant']}`)",
        f"- Split: `{report['split']}` — {summary['queries']} queries",
        f"- Git: `{report['git_sha']}`",
        f"- Smoke: {'yes' if report['smoke'] else 'no'}",
        "",
        "## Metrics",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Hit@3 | {_fmt(summary['hit_at_3'])} |",
        f"| MRR@5 | {_fmt(summary['mrr_at_5'])} |",
        f"| nDCG@5 | {_fmt(summary['ndcg_at_5'])} |",
        f"| Missing Recall | {_fmt(summary['missing']['recall'])} |",
        f"| Missing Precision | {_fmt(summary['missing']['precision'])} |",
        f"| Mean LLM cost (USD) | {_fmt(summary['mean_llm_cost_usd'], 6)} |",
        "",
        "### Latency",
        "",
        "| Profile | p50 (ms) | p95 (ms) |",
        "| --- | --- | --- |",
    ]
    for profile, stats in summary["latency_ms"].items():
        lines.append(f"| {profile} | {_fmt(stats['p50'], 1)} | {_fmt(stats['p95'], 1)} |")

    header = "| expected \\ predicted | " + " | ".join((*COVERAGE_LEVELS, "other")) + " |"
    lines += ["", "## Coverage confusion matrix", "", header, "| --- | --- | --- | --- | --- |"]
    for level in COVERAGE_LEVELS:
        row = summary["coverage_confusion_matrix"][level]
        cells = " | ".join(str(row[col]) for col in (*COVERAGE_LEVELS, "other"))
        lines.append(f"| {level} | {cells} |")

    counts = summary["errors"]
    lines += [
        "",
        "## Misses by error label",
        "",
        "| Label | Count |",
        "| --- | --- |",
        *(f"| {label} | {counts[label]} |" for label in ERROR_LABELS),
        "",
        "## Missed queries (no correct clip in top 3)",
        "",
    ]
    if summary["misses"]:
        lines += [
            "| Query | Expected | Predicted | Error | Top 3 |",
            "| --- | --- | --- | --- | --- |",
        ]
        for row in summary["misses"]:
            top3 = ", ".join(hit["footage_id"] for hit in row["top3"]) or "—"
            lines.append(
                f"| {row['id']} | {row['expected_coverage']} | {row['predicted_coverage']} "
                f"| {row['error_label'] or '—'} | {top3} |"
            )
    else:
        lines.append("None.")
    lines.append("")
    return "\n".join(lines)


def git_sha() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "unknown"
    return out.stdout.strip() or "unknown"


def build_report(
    *,
    config: dict[str, Any],
    samples: list[dict[str, Any]],
    split: str,
    snapshot_ids: list[str] | None,
    engine: Any,
    smoke: bool,
) -> dict[str, Any]:
    scored = []
    for sample in samples:
        restrict = snapshot_ids
        if restrict is not None:
            excluded = set(sample.get("exclude_footage_ids", []))
            restrict = [fid for fid in restrict if fid not in excluded]
        result = engine.search(sample, restrict)
        row = score_sample(sample, result)
        row["profile"] = sample.get("profile", "probe")
        scored.append(row)
    return {
        "run_id": "",
        "git_sha": git_sha(),
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "smoke": smoke,
        "split": split,
        "config": config,
        "snapshot_footage_ids": snapshot_ids,
        "summary": aggregate(scored),
        "per_query": scored,
    }


def write_reports(report: dict[str, Any], reports_dir: Path) -> tuple[Path, Path]:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    stem = f"{timestamp}_{report['git_sha']}"
    report["run_id"] = stem
    reports_dir.mkdir(parents=True, exist_ok=True)
    json_path = reports_dir / f"{stem}.json"
    md_path = reports_dir / f"{stem}.md"
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, md_path


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Footage search eval harness (TDD §12.8).")
    parser.add_argument("--config", default="A0", help="ablation config id, e.g. A5")
    parser.add_argument("--split", default="all", choices=["dev", "test", "all"])
    parser.add_argument("--golden", type=Path, default=None, help="golden JSONL path")
    parser.add_argument("--snapshot", type=Path, default=None, help="snapshot JSON path")
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="run the 10 fixed queries on fake embeddings, in memory",
    )
    parser.add_argument("--configs-dir", type=Path, default=DEFAULT_CONFIGS_DIR)
    parser.add_argument("--reports-dir", type=Path, default=REPORTS_DIR)
    parser.add_argument(
        "--footage-url",
        default="http://localhost:8002",
        help="footage-service base url for non-smoke runs",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        config = load_config(args.config, args.configs_dir)
        golden_path = args.golden or (SMOKE_GOLDEN if args.smoke else DEFAULT_GOLDEN)
        samples = load_golden(golden_path, args.split)
        snapshot_ids = load_snapshot(args.snapshot)
        if args.smoke:
            engine: Any = SmokeEngine(load_smoke_catalog(golden_path), config)
        else:
            engine = HttpEngine(args.footage_url, config)
        report = build_report(
            config=config,
            samples=samples,
            split=args.split,
            snapshot_ids=snapshot_ids,
            engine=engine,
            smoke=args.smoke,
        )
        json_path, md_path = write_reports(report, args.reports_dir)
    except (ValueError, RuntimeError, FileNotFoundError) as exc:
        print(f"eval failed: {exc}", file=sys.stderr)
        return 1

    summary = report["summary"]
    print(f"config={config['id']} split={args.split} queries={summary['queries']}")
    print(
        f"hit@3={_fmt(summary['hit_at_3'])} mrr@5={_fmt(summary['mrr_at_5'])} "
        f"ndcg@5={_fmt(summary['ndcg_at_5'])}"
    )
    print(f"report: {json_path}")
    print(f"report: {md_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
