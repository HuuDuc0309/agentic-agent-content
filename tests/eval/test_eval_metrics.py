"""Unit tests for the eval metrics and the smoke runner."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from .metrics import (
    coverage_confusion_matrix,
    hit_at_k,
    mean,
    missing_recall_precision,
    mrr_at_5,
    ndcg_at_5,
    percentile,
)
from .run_eval import (
    REPO_ROOT,
    SmokeEngine,
    build_report,
    load_config,
    load_golden,
    load_smoke_catalog,
    load_snapshot,
    main,
    score_sample,
)

LABELS = {"ft_a1": 2, "ft_c9": 1}


def test_hit_at_k_finds_relevant_clip_and_respects_cutoff() -> None:
    ranked = ["ft_k3", "ft_a1", "ft_c9"]
    assert hit_at_k(ranked, LABELS, 1) == 0.0
    assert hit_at_k(ranked, LABELS, 2) == 1.0
    assert hit_at_k(["ft_k3"], LABELS, 3) == 0.0
    assert hit_at_k(ranked, LABELS, 0) == 0.0


def test_hit_at_k_skips_missing_samples() -> None:
    assert hit_at_k(["ft_a1"], LABELS, 3, expected_coverage="missing") is None


def test_mrr_at_5_uses_first_acceptable_rank_within_top_5() -> None:
    assert mrr_at_5(["ft_k3", "ft_c9", "ft_a1"], LABELS) == pytest.approx(1 / 2)
    assert mrr_at_5(["ft_a1"], LABELS) == 1.0
    assert mrr_at_5(["ft_z1", "ft_z2", "ft_z3", "ft_z4", "ft_z5", "ft_a1"], LABELS) == 0.0
    assert mrr_at_5(["ft_a1"], LABELS, expected_coverage="missing") is None


def test_ndcg_at_5_perfect_order_is_one_and_gain_follows_label() -> None:
    perfect = ndcg_at_5(["ft_a1", "ft_c9"], LABELS)
    swapped = ndcg_at_5(["ft_c9", "ft_a1"], LABELS)
    assert perfect == pytest.approx(1.0)
    assert swapped is not None and swapped < perfect
    assert ndcg_at_5(["ft_z1"], LABELS) == 0.0
    assert ndcg_at_5(["ft_z1"], {}, expected_coverage="good") is None
    assert ndcg_at_5(["ft_a1"], LABELS, expected_coverage="missing") is None


def test_missing_recall_precision() -> None:
    preds = ["missing", "good", "missing", "weak"]
    expected = ["missing", "missing", "good", "weak"]
    stats = missing_recall_precision(preds, expected)
    assert stats["recall"] == pytest.approx(0.5)
    assert stats["precision"] == pytest.approx(0.5)


def test_missing_recall_precision_undefined_without_support() -> None:
    stats = missing_recall_precision(["good", "weak"], ["good", "weak"])
    assert stats == {"recall": None, "precision": None}
    with pytest.raises(ValueError):
        missing_recall_precision(["good"], ["good", "weak"])


def test_coverage_confusion_matrix_is_3x3() -> None:
    matrix = coverage_confusion_matrix(
        ["good", "weak", "missing", "good"],
        ["good", "good", "missing", "weak"],
    )
    assert matrix["good"]["good"] == 1
    assert matrix["good"]["weak"] == 1
    assert matrix["weak"]["good"] == 1
    assert matrix["missing"]["missing"] == 1
    assert sum(sum(row.values()) for row in matrix.values()) == 4
    with pytest.raises(ValueError):
        coverage_confusion_matrix(["good"], ["bogus"])


def test_percentile_interpolates_and_handles_edges() -> None:
    assert percentile([10, 20, 30, 40], 50) == pytest.approx(25.0)
    assert percentile([10, 20, 30, 40], 0) == pytest.approx(10.0)
    assert percentile([10, 20, 30, 40], 100) == pytest.approx(40.0)
    assert percentile([7], 95) == pytest.approx(7.0)
    assert percentile([], 50) is None
    with pytest.raises(ValueError):
        percentile([1], 101)


def test_mean_ignores_none() -> None:
    assert mean([1.0, None, 3.0]) == pytest.approx(2.0)
    assert mean([None, None]) is None


def test_configs_cover_a0_through_a7() -> None:
    flags = {}
    for index in range(8):
        config = load_config(f"A{index}", REPO_ROOT / "eval" / "configs")
        flags[config["id"]] = (
            config["ENABLE_MULTI_QUERY"],
            config["ENABLE_RERANK_A"],
            config["ENABLE_RERANK_B"],
        )
        assert config["template_variant"] in {"natural", "labeled"}
        assert config["RRF_K"] == 60
    assert flags["A0"] == (False, False, False)
    assert flags["A5"] == (True, False, False)
    assert flags["A6"] == (True, True, False)
    assert flags["A7"] == (True, True, True)
    assert load_config("A0", REPO_ROOT / "eval" / "configs")["engine_impl"] == "v0"
    with pytest.raises(ValueError):
        load_config("A8", REPO_ROOT / "eval" / "configs")


def test_smoke_golden_has_ten_queries_and_matching_catalog() -> None:
    samples = load_golden(REPO_ROOT / "tests" / "eval" / "smoke_golden.jsonl", "all")
    assert len(samples) == 10
    assert {sample["split"] for sample in samples} <= {"dev", "test"}
    catalog_ids = {
        clip.footage_id
        for clip in load_smoke_catalog(REPO_ROOT / "tests" / "eval" / "smoke_golden.jsonl")
    }
    labeled = {
        fid
        for sample in samples
        for fid in (*sample["labels"], *sample.get("hard_negatives", []))
    }
    assert labeled <= catalog_ids


def test_snapshot_restricts_ranking() -> None:
    golden = REPO_ROOT / "tests" / "eval" / "smoke_golden.jsonl"
    config = load_config("A3", REPO_ROOT / "eval" / "configs")
    engine = SmokeEngine(load_smoke_catalog(golden), config)
    sample = load_golden(golden, "all")[0]
    full = [hit["footage_id"] for hit in engine.search(sample, None)["candidates"]]
    restricted = [hit["footage_id"] for hit in engine.search(sample, ["ft_c9"])["candidates"]]
    assert "ft_a1" in full
    assert restricted == ["ft_c9"]


def test_score_sample_flags_miss_and_keeps_error_label() -> None:
    sample = {
        "id": "g_1",
        "split": "dev",
        "mode": "structured",
        "expected_coverage": "good",
        "labels": {"ft_a1": 2},
        "error_label": "R",
    }
    result = {
        "coverage": "weak",
        "candidates": [{"footage_id": "ft_z1", "score": 0.4}],
        "latency_ms": 12,
        "llm_cost_usd": 0.0,
    }
    scored = score_sample(sample, result)
    assert scored["missed"] is True
    assert scored["error_label"] == "R"
    assert scored["hit_at_3"] == 0.0
    assert scored["top3"] == [{"footage_id": "ft_z1", "score": 0.4}]


def test_smoke_run_writes_json_and_markdown(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    exit_code = main(
        [
            "--smoke",
            "--config",
            "A3",
            "--reports-dir",
            str(tmp_path),
        ]
    )
    assert exit_code == 0
    reports = list(tmp_path.glob("*.json"))
    assert len(reports) == 1
    md_reports = list(tmp_path.glob("*.md"))
    assert len(md_reports) == 1
    assert reports[0].stem == md_reports[0].stem
    assert "_" in reports[0].stem

    report = json.loads(reports[0].read_text(encoding="utf-8"))
    assert report["smoke"] is True
    assert report["config"]["id"] == "A3"
    assert report["summary"]["queries"] == 10
    assert set(report["summary"]["coverage_confusion_matrix"]) == {"good", "weak", "missing"}
    assert set(report["summary"]["errors"]) == {"M", "Q", "R", "F", "X"}
    markdown = md_reports[0].read_text(encoding="utf-8")
    assert "Hit@3" in markdown
    assert "Coverage confusion matrix" in markdown

    output = capsys.readouterr().out
    assert str(reports[0]) in output
    assert str(md_reports[0]) in output


def test_build_report_honors_split_and_snapshot(tmp_path: Path) -> None:
    golden = REPO_ROOT / "tests" / "eval" / "smoke_golden.jsonl"
    snapshot = tmp_path / "snapshot.json"
    snapshot.write_text(
        json.dumps({"footage": [{"footage_id": "ft_b2"}, {"footage_id": "ft_b4"}]}),
        encoding="utf-8",
    )
    dev_samples = load_golden(golden, "dev")
    assert len(dev_samples) < len(load_golden(golden, "all"))

    config = load_config("A2", REPO_ROOT / "eval" / "configs")
    report = build_report(
        config=config,
        samples=load_golden(golden, "all"),
        split="all",
        snapshot_ids=load_snapshot(snapshot),
        engine=SmokeEngine(load_smoke_catalog(golden), config),
        smoke=True,
    )
    assert report["snapshot_footage_ids"] == ["ft_b2", "ft_b4"]
    for row in report["per_query"]:
        assert set(row["ranked_ids"]) <= {"ft_b2", "ft_b4"}


def test_cli_rejects_unknown_config(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(["--smoke", "--config", "A8", "--reports-dir", str(tmp_path)])
    assert exit_code == 1
    assert "unknown config" in capsys.readouterr().err
    assert list(tmp_path.glob("*.json")) == []
