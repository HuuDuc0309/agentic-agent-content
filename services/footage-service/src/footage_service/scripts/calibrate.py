"""``make calibrate-footage`` CLI: solve ``T_low``/``T_high`` from an eval report.

The input is the ``dev`` split of a golden-set eval run.  Two shapes are read:

* the report written by ``tests/eval/run_eval.py`` (``per_query`` rows with
  ``score``/``top3[0].score``, ``labels``, ``expected_coverage``), or
* the golden JSONL itself (``labels`` + ``expected_coverage`` per line), for a
  hand-curated dev set that already carries top-1 scores.

Example::

    make calibrate-footage ARGS='--report reports/footage/<run>.json --dev-split dev'

The solved thresholds are written to ``footage.calibration`` with
``is_active=True`` (the previous active row is deactivated in the same
transaction).  ``--dry-run`` prints them without touching the database.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from footage_service.calibration import (
    CalibrationResult,
    CalibrationSample,
    samples_from_report,
    solve_calibration,
    write_calibration,
)
from footage_service.config import Settings, get_settings
from footage_service.db import create_engine_and_sessionmaker

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[5]


def _read_rows(path: Path) -> list[dict[str, Any]]:
    """Read a report JSON object / list or a golden JSONL file into dict rows."""

    suffix = path.suffix.lower()
    if suffix == ".jsonl":
        return [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, list):
        return [dict(row) for row in payload]
    if isinstance(payload, dict):
        if "per_query" in payload:
            return [dict(row) for row in payload.get("per_query") or []]
        if "results" in payload:  # pragma: no cover - alternate report shape
            return [dict(row) for row in payload.get("results") or []]
    raise ValueError(f"unsupported calibration input: {path}")


def _default_report_path() -> Path | None:
    candidates = sorted((REPO_ROOT / "reports" / "footage").glob("*.json"))
    return candidates[-1] if candidates else None


def load_samples(path: Path, *, dev_split: str | None = "dev") -> list[CalibrationSample]:
    """Parse the dev rows of an eval report or a golden JSONL file.

    Both shapes expose the same keys, so a single filter handles them: report
    rows carry ``score``/``top3``/``labels``/``expected_coverage``, golden rows
    carry ``labels``/``expected_coverage`` (and a top-1 ``score`` when the set
    was annotated together with a ranking snapshot).
    """

    return samples_from_report(_read_rows(path), split=dev_split)


def build_result(
    samples: Sequence[CalibrationSample],
    *,
    settings: Settings,
    config_id: str,
) -> CalibrationResult:
    pipeline_config = {
        "config_id": config_id,
        "embedding_model": settings.embedding_model,
        "template_variant": settings.template_variant,
        "enable_multi_query": settings.enable_multi_query,
        "enable_rerank_a": settings.enable_rerank_a,
        "enable_rerank_b": settings.enable_rerank_b,
        "enable_visual_verify": settings.enable_visual_verify,
        "w_dense_main": settings.w_dense_main,
        "w_dense_alt": settings.w_dense_alt,
        "w_sparse_en": settings.w_sparse_en,
        "w_sparse_orig": settings.w_sparse_orig,
        "rrf_k": settings.rrf_k,
        "rerank_a_alpha": settings.rerank_a_alpha,
    }
    return solve_calibration(samples, pipeline_config=pipeline_config)


async def persist(
    session: AsyncSession,
    result: CalibrationResult,
    *,
    settings: Settings,
    config_id: str,
) -> str:
    pipeline_config = dict(result.dev_report.get("pipeline_config") or {})
    pipeline_config.setdefault("config_id", config_id)
    return await write_calibration(
        session,
        embedding_model=settings.embedding_model,
        template_variant=settings.template_variant,
        pipeline_config=pipeline_config,
        result=result,
    )


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Calibrate footage coverage thresholds T_low/T_high (TDD §12.5)."
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=None,
        help="eval report JSON or golden JSONL (default: newest reports/footage/*.json)",
    )
    parser.add_argument(
        "--dev-split",
        default="dev",
        help="split to tune on (golden/ report rows); use 'all' to disable filtering",
    )
    parser.add_argument("--config", default="active", help="pipeline config id stored with the row")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the solved thresholds without writing footage.calibration",
    )
    return parser.parse_args(argv)


async def _run(args: argparse.Namespace, settings: Settings) -> int:
    path = args.report or _default_report_path()
    if path is None:
        logger.error(
            "no calibration input: pass --report <eval report or golden JSONL> "
            "(reports/footage is empty)"
        )
        return 2
    dev_split = None if str(args.dev_split).lower() in {"", "all", "none"} else args.dev_split
    samples = load_samples(path, dev_split=dev_split)
    if not samples:
        logger.error("no samples in %s for split %r", path, args.dev_split)
        return 2

    result = build_result(samples, settings=settings, config_id=args.config)
    print(  # noqa: T201 - CLI output
        f"calibration: samples={len(samples)} t_low={result.t_low} t_high={result.t_high} "
        f"missing_precision={result.dev_report['missing_precision']} "
        f"good_label2_ratio={result.dev_report['good_label2_ratio']}"
    )
    if args.dry_run:
        print(json.dumps(result.dev_report, indent=2, ensure_ascii=False))  # noqa: T201
        return 0

    engine, session_factory = create_engine_and_sessionmaker(settings.database_url)
    try:
        async with session_factory() as session:
            calibration_id = await persist(
                session, result, settings=settings, config_id=args.config
            )
    finally:
        await engine.dispose()
    print(f"calibration: wrote footage.calibration id={calibration_id} is_active=True")  # noqa: T201
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO)
    return asyncio.run(_run(parse_args(argv), get_settings()))


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())


__all__ = [
    "build_result",
    "load_samples",
    "main",
    "parse_args",
    "persist",
]