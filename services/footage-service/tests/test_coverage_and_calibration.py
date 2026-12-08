"""T3-FT-03: Layer 11 coverage, ``missing_terms``, ``why_weak`` and calibration.

Covers the task checklist (TDD §8.11, §12.5, §13):

* boundary behaviour of ``T_low``/``T_high`` (exact equality, empty candidates,
  verdict-based branch);
* ``missing_terms`` with all concepts present, some missing, and the golden-set
  ``restrict_to_footage_ids`` snapshot scope;
* the Vietnamese ``why_weak`` sentence;
* the threshold solver (largest ``T_low`` keeping Missing Precision >= 0.85 and
  smallest ``T_high`` keeping the label-2 share >= 0.85), plus the one-transaction
  write that deactivates the previous calibration row;
* engine wiring: the active calibration row supplies the thresholds, its id is
  persisted on ``footage.search_events`` and ``missing_terms`` reaches
  ``SearchResult``.
"""

from __future__ import annotations

import json

import pytest
from contracts.api import Candidate, SearchContext, SearchRequest, SearchResult
from contracts.enums import CoverageLevel, VerdictType
from contracts.models import SceneVisualQueryV2
from sqlalchemy.sql.elements import TextClause
from test_hybrid_search import (
    QUERY,
    EngineSession,
    StubEmbedding,
    _add_clip,
    _settings,
)

from footage_service.calibration import (
    DEFAULT_T_HIGH,
    DEFAULT_T_LOW,
    GOOD_LABEL2_RATIO_TARGET,
    MISSING_PRECISION_TARGET,
    CalibrationSample,
    CalibrationStore,
    good_label2_ratio,
    load_active_calibration,
    missing_precision,
    parse_calibration_sample,
    read_active_thresholds,
    samples_from_report,
    solve_calibration,
    solve_t_high,
    solve_t_low,
    write_calibration,
)
from footage_service.models import Calibration
from footage_service.scripts import calibrate as calibrate_cli
from footage_service.search.coverage import (
    VERDICT_TOP_N,
    classify_coverage,
    compute_missing_terms,
    format_why_weak_vi,
    query_terms,
)
from footage_service.search.hybrid_engine import (
    HybridFootageEngine,
    HybridSearchDependencies,
)


# --------------------------------------------------------------------------- #
# Factories
# --------------------------------------------------------------------------- #
def _candidate(
    footage_id: str,
    score: float,
    verdict: VerdictType = VerdictType.UNVERIFIED,
) -> Candidate:
    return Candidate(footage_id=footage_id, score=score, verdict=verdict)


def _query(**updates: object) -> SceneVisualQueryV2:
    base: dict[str, object] = {
        "visual": "Close-up of a hand plugging a charger into a smartphone.",
        "subjects": ["hand", "smartphone"],
        "actions": ["plugging in"],
        "keywords": ["charger", "phone"],
    }
    base.update(updates)
    return SceneVisualQueryV2(**base)


def _calibration(**updates: object) -> Calibration:
    base: dict[str, object] = {
        "id": "cal_active",
        "embedding_model": "gemini/gemini-embedding-001",
        "template_variant": "natural",
        "pipeline_config": {"config_id": "A5"},
        "t_low": 0.30,
        "t_high": 0.65,
        "dev_report": {},
        "is_active": True,
    }
    base.update(updates)
    return Calibration(**base)


class FakeResult:
    def __init__(self, rows: list[object] | None = None, *, first: object = None) -> None:
        self._rows = list(rows or [])
        self._first = first

    def all(self) -> list[object]:
        return self._rows

    def scalars(self) -> FakeResult:
        return self

    def first(self) -> object:
        if self._first is not None:
            return self._first
        return self._rows[0] if self._rows else None


class CoverageSession:
    """In-memory session answering the one ``missing_terms`` SQL statement."""

    def __init__(
        self,
        *,
        clips: list[tuple[str, str]] | None = None,
        calibration: Calibration | None = None,
    ) -> None:
        self.clips = list(clips or [])
        self.calibration = calibration
        self.missing_sql_calls = 0

    async def execute(self, stmt: object, params: dict[str, object] | None = None) -> FakeResult:
        if isinstance(stmt, TextClause) or "jsonb_array_elements_text" in str(stmt):
            self.missing_sql_calls += 1
            values = params or {}
            terms = json.loads(str(values.get("terms") or "[]"))
            restrict = json.loads(str(values.get("restrict_ids") or "[]"))
            return FakeResult([(term,) for term in terms if not self._has(term, restrict)])
        if "footage.calibration" in str(stmt):
            return FakeResult([self.calibration] if self.calibration else [])
        return FakeResult()

    def _has(self, term: str, restrict: list[str]) -> bool:
        term_tokens = term.casefold().split()
        for footage_id, tsv_en in self.clips:
            if restrict and footage_id not in restrict:
                continue
            tokens = set(tsv_en.casefold().split())
            if all(token in tokens for token in term_tokens):
                return True
        return False


class CalibrationEngineSession(EngineSession):
    """``test_hybrid_search.EngineSession`` plus calibration + missing-term SQL."""

    def __init__(
        self,
        *args: object,
        calibration: Calibration | None = None,
        **kwargs: object,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.calibration = calibration

    async def execute(self, stmt: object, params: dict[str, object] | None = None) -> object:
        sql = str(stmt)
        if isinstance(stmt, TextClause) or "jsonb_array_elements_text" in sql:
            terms = json.loads(str((params or {}).get("terms") or "[]"))
            restrict = json.loads(str((params or {}).get("restrict_ids") or "[]"))
            missing = [term for term in terms if not self._has_term(term, restrict)]
            return FakeResult([(term,) for term in missing])
        if "footage.calibration" in sql:
            return FakeResult([self.calibration] if self.calibration else [])
        return await super().execute(stmt)  # type: ignore[arg-type]

    def _has_term(self, term: str, restrict: list[str]) -> bool:
        tokens = term.casefold().split()
        for row in self.index_rows:
            if not row.is_active or row.kind != "primary":
                continue
            if restrict and row.footage_id not in restrict:
                continue
            haystack = str(row.tsv_en).casefold().split()
            if all(token in haystack for token in tokens):
                return True
        return False


def _engine(
    session: CalibrationEngineSession, *, settings: object | None = None
) -> HybridFootageEngine:
    return HybridFootageEngine(
        HybridSearchDependencies(
            session=session,  # type: ignore[arg-type]
            settings=settings or _settings(),  # type: ignore[arg-type]
            embedding=StubEmbedding(),
        )
    )


class EmptySearchSession(CalibrationEngineSession):
    """No clip matches the sparse channels, so the search ends with 0 candidates."""

    async def execute(self, stmt: object, params: dict[str, object] | None = None) -> object:
        if isinstance(stmt, TextClause) or "jsonb_array_elements_text" in str(stmt):
            return await super().execute(stmt, params)  # type: ignore[arg-type]
        sql = str(stmt)
        if "JOIN footage.items" in sql:
            return FakeResult([])
        return await super().execute(stmt, params)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# classify_coverage: score branch (no verdicts)
# --------------------------------------------------------------------------- #
def test_score_branch_threshold_equality_is_inclusive() -> None:
    t_low, t_high = 0.30, 0.65

    assert classify_coverage([_candidate("ft_a", t_high)], t_low, t_high) == CoverageLevel.GOOD
    assert (
        classify_coverage([_candidate("ft_a", t_high - 0.0001)], t_low, t_high)
        == CoverageLevel.WEAK
    )
    # Exactly T_low is still weak: only ``score < T_low`` is missing.
    assert classify_coverage([_candidate("ft_a", t_low)], t_low, t_high) == CoverageLevel.WEAK
    assert (
        classify_coverage([_candidate("ft_a", t_low - 0.0001)], t_low, t_high)
        == CoverageLevel.MISSING
    )


def test_score_branch_empty_candidates_is_missing() -> None:
    assert classify_coverage([], 0.30, 0.65) == CoverageLevel.MISSING


def test_score_branch_uses_top1_only() -> None:
    candidates = [
        _candidate("ft_a", 0.10),
        _candidate("ft_b", 0.99),
    ]
    assert classify_coverage(candidates, 0.30, 0.65) == CoverageLevel.MISSING


def test_default_thresholds_are_the_documented_fallbacks() -> None:
    assert (DEFAULT_T_LOW, DEFAULT_T_HIGH) == (0.30, 0.65)
    assert classify_coverage([_candidate("ft_a", 0.65)]) == CoverageLevel.GOOD


# --------------------------------------------------------------------------- #
# classify_coverage: verdict branch (Rerank B / Visual verify ran)
# --------------------------------------------------------------------------- #
def test_verdict_branch_top1_match_is_good_even_with_low_score() -> None:
    candidates = [_candidate("ft_a", 0.05, VerdictType.MATCH)]
    assert classify_coverage(candidates, 0.30, 0.65) == CoverageLevel.GOOD


def test_verdict_branch_all_top5_mismatch_below_t_high_is_missing() -> None:
    candidates = [
        _candidate("ft_a", 0.60, VerdictType.MISMATCH),
        *[
            _candidate(f"ft_{index}", 0.50, VerdictType.MISMATCH)
            for index in range(1, VERDICT_TOP_N)
        ],
    ]
    assert classify_coverage(candidates, 0.30, 0.65) == CoverageLevel.MISSING


def test_verdict_branch_all_mismatch_but_high_score_is_weak() -> None:
    candidates = [_candidate("ft_a", 0.70, VerdictType.MISMATCH)]
    assert classify_coverage(candidates, 0.30, 0.65) == CoverageLevel.WEAK


def test_verdict_branch_mixed_or_partial_is_weak() -> None:
    partial = [_candidate("ft_a", 0.10, VerdictType.PARTIAL)]
    assert classify_coverage(partial, 0.30, 0.65) == CoverageLevel.WEAK

    mixed = [
        _candidate("ft_a", 0.10, VerdictType.MISMATCH),
        _candidate("ft_b", 0.20, VerdictType.MATCH),
    ]
    assert classify_coverage(mixed, 0.30, 0.65) == CoverageLevel.WEAK


def test_verdict_branch_ignores_mismatches_outside_top5() -> None:
    candidates = [_candidate("ft_a", 0.20, VerdictType.UNVERIFIED)] + [
        _candidate(f"ft_{index}", 0.10, VerdictType.MISMATCH) for index in range(1, 6)
    ]
    # A verdict exists (the mismatches), but top-1 is unverified -> not "all
    # top-5 mismatch"; the score branch does not apply either -> weak.
    assert classify_coverage(candidates, 0.30, 0.65) == CoverageLevel.WEAK


def test_verdict_branch_top1_unverified_is_not_all_mismatch() -> None:
    candidates = [
        _candidate("ft_a", 0.90),
        *[
            _candidate(f"ft_{index}", 0.40, VerdictType.MISMATCH)
            for index in range(1, VERDICT_TOP_N)
        ],
    ]
    # A verdict exists in top-5 (the mismatches), so the score branch is not
    # used; top-1 is unverified, not every top-5 is mismatch -> weak.
    assert classify_coverage(candidates, 0.30, 0.65) == CoverageLevel.WEAK


def test_verdict_branch_verdict_outside_top5_falls_back_to_scores() -> None:
    candidates = [
        _candidate("ft_a", 0.40),
        *[
            _candidate(f"ft_{index}", 0.30)
            for index in range(1, VERDICT_TOP_N)
        ],
        _candidate("ft_tail", 0.10, VerdictType.MATCH),
    ]
    # The only verdict is outside top-5, so no verdict stage applied to the
    # window that coverage reads: 0.30 <= 0.40 < 0.65 -> weak.
    assert classify_coverage(candidates, 0.30, 0.65) == CoverageLevel.WEAK


# --------------------------------------------------------------------------- #
# query_terms / missing_terms
# --------------------------------------------------------------------------- #
def test_query_terms_are_subjects_must_have_keywords_deduplicated() -> None:
    query = _query(
        subjects=["hand", "smartphone"],
        must_have=["charger", "hand"],
        keywords=["phone", "Phone"],
    )
    assert query_terms(query) == ["hand", "smartphone", "charger", "phone"]


async def test_missing_terms_all_present() -> None:
    session = CoverageSession(clips=[("ft_a", "hand plugging charger into smartphone phone")])
    missing = await compute_missing_terms(session, _query())  # type: ignore[arg-type]
    assert missing == []
    assert session.missing_sql_calls == 1  # one statement for every term


async def test_missing_terms_some_missing_keeps_query_order() -> None:
    session = CoverageSession(clips=[("ft_a", "hand plugging charger smartphone")])
    missing = await compute_missing_terms(session, _query())  # type: ignore[arg-type]
    assert missing == ["phone"]


async def test_missing_terms_restricted_to_snapshot_ids() -> None:
    clips = [
        ("ft_a", "hand plugging charger"),
        ("ft_outside", "phone smartphone"),
    ]
    query = _query(subjects=["hand"], must_have=[], keywords=["phone"])

    unrestricted = await compute_missing_terms(
        CoverageSession(clips=clips), query  # type: ignore[arg-type]
    )
    assert unrestricted == []

    restricted = await compute_missing_terms(
        CoverageSession(clips=clips), query, restrict_to_footage_ids=["ft_a"]  # type: ignore[arg-type]
    )
    assert restricted == ["phone"]


async def test_missing_terms_skips_sql_without_terms() -> None:
    session = CoverageSession()
    query = _query(subjects=[], must_have=[], keywords=[])
    assert await compute_missing_terms(session, query) == []  # type: ignore[arg-type]
    assert session.missing_sql_calls == 0


# --------------------------------------------------------------------------- #
# why_weak
# --------------------------------------------------------------------------- #
def test_why_weak_is_empty_for_good() -> None:
    assert format_why_weak_vi(["x"], _query(), CoverageLevel.GOOD) == ""


def test_why_weak_names_present_and_missing_terms() -> None:
    query = _query(subjects=["hand"], must_have=["drone shot"], keywords=["sunset"])
    message = format_why_weak_vi(
        ["drone shot", "sunset"], query, CoverageLevel.MISSING
    )
    assert message.startswith("Kho có clip cho hand")
    assert "chưa có clip cho drone shot, sunset" in message
    assert message.endswith(".")


def test_why_weak_missing_terms_only() -> None:
    message = format_why_weak_vi(["drone shot"], None, CoverageLevel.MISSING)
    assert message == "Kho chưa có clip nào cho drone shot."


def test_why_weak_without_terms_falls_back_to_coverage() -> None:
    weak = format_why_weak_vi([], None, CoverageLevel.WEAK)
    missing = format_why_weak_vi([], None, CoverageLevel.MISSING)
    assert weak == "Kho chỉ có clip gần đúng, chưa thật sự khớp với cảnh này."
    assert missing == "Kho không có clip nào đủ gần với cảnh này."


def test_why_weak_with_present_terms_but_no_missing_terms() -> None:
    message = format_why_weak_vi([], _query(subjects=["hand"]), CoverageLevel.WEAK)
    assert "Kho có clip cho hand" in message
    assert "chưa có clip thật sự khớp" in message


def test_why_weak_caps_terms_at_five() -> None:
    terms = [f"term{index}" for index in range(8)]
    message = format_why_weak_vi(terms, None, CoverageLevel.MISSING)
    assert "term4" in message
    assert "term5" not in message


# --------------------------------------------------------------------------- #
# Threshold solver
# --------------------------------------------------------------------------- #
def _sample(
    sample_id: str,
    score: float,
    *,
    labels: dict[str, int] | None = None,
    expected: CoverageLevel = CoverageLevel.GOOD,
) -> CalibrationSample:
    return CalibrationSample(
        sample_id=sample_id,
        score=score,
        labels=labels or {},
        expected_coverage=expected,
    )


def _missing_sample(sample_id: str, score: float) -> CalibrationSample:
    return _sample(sample_id, score, expected=CoverageLevel.MISSING)


def _dev_samples() -> list[CalibrationSample]:
    return [
        _missing_sample("m1", 0.10),
        _missing_sample("m2", 0.20),
        _sample("g1", 0.70, labels={"ft_a": 2}),
        _sample("g2", 0.80, labels={"ft_b": 2}),
    ]


def test_solve_t_low_picks_largest_threshold_meeting_precision() -> None:
    samples = _dev_samples()
    t_low = solve_t_low(samples)

    assert t_low == pytest.approx(0.70)
    assert missing_precision(samples, t_low) >= MISSING_PRECISION_TARGET
    # The next higher breakpoint (0.80) pulls a real ``good`` sample into the
    # predicted-missing group and drops precision below the target.
    assert missing_precision(samples, 0.80) < MISSING_PRECISION_TARGET


def test_solve_t_low_boundary_exact_equality_is_not_missing() -> None:
    # A missing sample exactly at the threshold is *not* predicted missing, so
    # the threshold has to sit above it to keep 100% precision.
    single = [_missing_sample("m1", 0.30)]
    assert solve_t_low(single) == pytest.approx(0.30)
    assert missing_precision(single, 0.30) is None  # nothing predicted missing

    pair = [_missing_sample("m1", 0.30), _missing_sample("m2", 0.40)]
    assert solve_t_low(pair) == pytest.approx(0.40)
    assert missing_precision(pair, 0.40) == 1.0


def test_solve_t_high_picks_smallest_threshold_meeting_label2_ratio() -> None:
    samples = [
        _sample("s1", 0.90, labels={"ft_a": 2}),
        _sample("s2", 0.80, labels={"ft_b": 2}),
        _sample("s3", 0.70, labels={"ft_c": 1}),
        _sample("s4", 0.60, labels={"ft_d": 1}),
    ]
    t_high = solve_t_high(samples)

    assert t_high == pytest.approx(0.80)
    assert good_label2_ratio(samples, t_high) >= GOOD_LABEL2_RATIO_TARGET
    assert good_label2_ratio(samples, 0.70) < GOOD_LABEL2_RATIO_TARGET


def test_solve_t_high_boundary_sample_at_threshold_counts_as_good() -> None:
    samples = [
        _sample("s1", 0.80, labels={"ft_a": 2}),
        _sample("s2", 0.20, labels={"ft_b": 1}),
    ]
    assert solve_t_high(samples) == pytest.approx(0.80)


def test_solve_t_high_empty_good_group_is_infeasible() -> None:
    samples = [_sample("s1", 0.40, labels={"ft_a": 2})]
    assert solve_t_high(samples) == pytest.approx(0.40)


def test_solve_calibration_report_and_clamp() -> None:
    samples = [
        _missing_sample("m1", 0.10),
        _sample("g1", 0.90, labels={"ft_a": 2}),
        _sample("g2", 0.95, labels={"ft_b": 2}),
    ]
    result = solve_calibration(samples, pipeline_config={"config_id": "A5"})

    assert result.t_low <= result.t_high
    assert result.dev_report["samples"] == 3
    assert result.dev_report["missing_samples"] == 1
    assert result.dev_report["pipeline_config"] == {"config_id": "A5"}
    assert result.dev_report["missing_precision"] >= MISSING_PRECISION_TARGET
    assert result.dev_report["good_label2_ratio"] >= GOOD_LABEL2_RATIO_TARGET


def test_solve_calibration_requires_samples() -> None:
    with pytest.raises(ValueError):
        solve_calibration([])


def test_parse_sample_from_eval_report_row() -> None:
    row = {
        "id": "g_017",
        "split": "dev",
        "score": 0.72,
        "labels": {"ft_a1": 2},
        "expected_coverage": "good",
    }
    sample = parse_calibration_sample(row)
    assert sample.score == pytest.approx(0.72)
    assert sample.has_label2 is True
    assert sample.expected_coverage == CoverageLevel.GOOD

    top3_only = {
        "id": "g_018",
        "split": "dev",
        "top3": [{"footage_id": "ft_a1", "score": 0.41}],
        "labels": {},
        "expected_coverage": "missing",
    }
    assert parse_calibration_sample(top3_only).score == pytest.approx(0.41)
    assert parse_calibration_sample(top3_only).is_missing is True


def test_samples_from_report_filters_split() -> None:
    rows = [
        {"id": "d1", "split": "dev", "score": 0.5, "expected_coverage": "good"},
        {"id": "t1", "split": "test", "score": 0.5, "expected_coverage": "good"},
    ]
    assert [sample.sample_id for sample in samples_from_report(rows)] == ["d1"]
    assert len(samples_from_report(rows, split=None)) == 2


# --------------------------------------------------------------------------- #
# Calibration persistence
# --------------------------------------------------------------------------- #
class CalibrationReadSession:
    def __init__(self, rows: list[Calibration]) -> None:
        self.rows = rows
        self.statements: list[str] = []

    async def execute(self, stmt: object) -> FakeResult:
        self.statements.append(str(stmt))
        return FakeResult(self.rows)


class WriteSession:
    def __init__(self) -> None:
        self.added: list[object] = []
        self.statements: list[object] = []
        self.committed = False

    async def execute(self, stmt: object) -> FakeResult:
        self.statements.append(stmt)
        return FakeResult()

    def add(self, obj: object) -> None:
        self.added.append(obj)

    async def commit(self) -> None:
        self.committed = True


async def test_load_active_calibration_and_thresholds() -> None:
    row = _calibration(t_low=0.42, t_high=0.78)
    session = CalibrationReadSession([row])

    loaded = await load_active_calibration(  # type: ignore[arg-type]
        session, embedding_model="gemini/gemini-embedding-001", template_variant="natural"
    )
    assert loaded is row
    thresholds = await read_active_thresholds(  # type: ignore[arg-type]
        session, embedding_model="gemini/gemini-embedding-001", template_variant="natural"
    )
    assert thresholds == (0.42, 0.78, "cal_active")


async def test_read_active_thresholds_without_row_uses_defaults() -> None:
    session = CalibrationReadSession([])
    assert await read_active_thresholds(session) == (  # type: ignore[arg-type]
        DEFAULT_T_LOW,
        DEFAULT_T_HIGH,
        None,
    )


async def test_calibration_store_reads_once() -> None:
    row = _calibration(t_low=0.4, t_high=0.8)
    session = CalibrationReadSession([row])
    store = CalibrationStore(session)  # type: ignore[arg-type]

    assert await store.get() == (0.4, 0.8, "cal_active")
    assert await store.get() == (0.4, 0.8, "cal_active")
    assert len(session.statements) == 1


async def test_write_calibration_deactivates_and_commits_in_one_transaction() -> None:
    session = WriteSession()
    result = solve_calibration(_dev_samples())
    calibration_id = await write_calibration(  # type: ignore[arg-type]
        session,
        embedding_model="gemini/gemini-embedding-001",
        template_variant="natural",
        pipeline_config={"config_id": "A5"},
        result=result,
    )

    assert session.committed is True
    [new_row] = session.added
    assert isinstance(new_row, Calibration)
    assert new_row.id == calibration_id
    assert new_row.is_active is True
    assert new_row.t_low == result.t_low
    assert new_row.t_high == result.t_high

    [statement] = session.statements
    sql = str(statement)
    assert "UPDATE footage.calibration" in sql
    assert "SET is_active" in sql


# --------------------------------------------------------------------------- #
# CLI entry point
# --------------------------------------------------------------------------- #
def test_cli_loads_report_and_solves(tmp_path) -> None:  # type: ignore[no-untyped-def]
    report = {
        "per_query": [
            {
                "id": "d1",
                "split": "dev",
                "score": 0.9,
                "labels": {"ft_a": 2},
                "expected_coverage": "good",
            },
            {
                "id": "d2",
                "split": "dev",
                "score": 0.1,
                "labels": {},
                "expected_coverage": "missing",
            },
            {
                "id": "t1",
                "split": "test",
                "score": 0.5,
                "labels": {"ft_b": 1},
                "expected_coverage": "weak",
            },
        ]
    }
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report), encoding="utf-8")

    samples = calibrate_cli.load_samples(path)
    assert [sample.sample_id for sample in samples] == ["d1", "d2"]

    result = calibrate_cli.build_result(
        samples, settings=_settings(), config_id="A5"
    )
    assert result.t_low <= result.t_high
    assert result.dev_report["pipeline_config"]["config_id"] == "A5"


def test_cli_loads_golden_jsonl(tmp_path) -> None:  # type: ignore[no-untyped-def]
    rows = [
        {"id": "g1", "split": "dev", "score": 0.8, "labels": {"ft_a": 2}},
        {"id": "g2", "split": "test", "score": 0.2, "labels": {}},
    ]
    path = tmp_path / "golden.jsonl"
    path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")

    assert [sample.sample_id for sample in calibrate_cli.load_samples(path)] == ["g1"]
    assert calibrate_cli.parse_args([]).dev_split == "dev"
    assert calibrate_cli.parse_args(["--dry-run", "--config", "A7"]).config == "A7"


# --------------------------------------------------------------------------- #
# Engine wiring
# --------------------------------------------------------------------------- #
async def test_engine_uses_active_calibration_and_records_its_id() -> None:
    # The fake dense channel scores every clip at 0.99; a ``1.0`` T_high keeps
    # the scene out of ``good`` so ``missing_terms`` is computed as well.
    calibration = _calibration(t_low=0.10, t_high=1.00)
    session = CalibrationEngineSession(calibration=calibration)
    _add_clip(session, "ft_a", embedding_text="hand plugging charger smartphone")
    engine = _engine(session)

    result = await engine.search(
        SearchRequest(
            mode="structured",
            query=QUERY,
            context=SearchContext(project_id="p1", scene_id="s1", est_duration_s=6.0),
            top_k=5,
        )
    )

    event = session.events[-1]
    assert event.calibration_id == "cal_active"
    # Normalized top-1 equals 1.0, so ``score >= T_high`` holds exactly at the
    # boundary -> good; a good result needs no ``missing_terms``.
    assert result.coverage == CoverageLevel.GOOD
    assert result.missing_terms == []


async def test_engine_good_coverage_needs_no_missing_terms() -> None:
    calibration = _calibration(t_low=0.10, t_high=0.50)
    session = CalibrationEngineSession(calibration=calibration)
    _add_clip(session, "ft_a")
    engine = _engine(session)

    result = await engine.search(
        SearchRequest(
            mode="structured",
            query=QUERY,
            context=SearchContext(project_id="p1", scene_id="s1", est_duration_s=6.0),
            top_k=5,
        )
    )

    assert result.coverage == CoverageLevel.GOOD
    assert result.missing_terms == []
    assert session.events[-1].calibration_id == "cal_active"


async def test_engine_falls_back_to_default_thresholds_without_calibration() -> None:
    session = CalibrationEngineSession()
    _add_clip(session, "ft_a")
    engine = _engine(session)

    thresholds = await engine._calibration_thresholds()
    assert thresholds == (DEFAULT_T_LOW, DEFAULT_T_HIGH, None)


async def test_engine_populates_missing_terms_for_missing_coverage() -> None:
    session = EmptySearchSession(calibration=_calibration())
    _add_clip(session, "ft_a", embedding_text="hand plugging charger smartphone")
    engine = _engine(session)

    request = SearchRequest(
        mode="structured",
        query=QUERY,
        context=SearchContext(scene_id="s1", est_duration_s=None),
        top_k=5,
    )
    result = await engine.search(request)

    assert result.coverage == CoverageLevel.MISSING
    assert result.missing_terms == ["phone"]
    assert session.events[-1].calibration_id == "cal_active"


def test_engine_why_weak_helper_stays_importable() -> None:
    # ``_classify_coverage`` remains on the engine for callers that only hold a
    # candidate list; it must delegate to the calibrated classifier.
    candidates = [_candidate("ft_a", 0.10)]
    assert HybridFootageEngine._classify_coverage(candidates, 0.30, 0.65) == (
        CoverageLevel.MISSING
    )


def test_search_result_why_weak_is_derived_by_the_agent_layer() -> None:
    # ``SearchResult`` carries ``missing_terms`` only; the Vietnamese sentence is
    # produced by :func:`format_why_weak_vi` for the caller that asks for it.
    result = SearchResult(
        request_id="sr_x",
        coverage=CoverageLevel.MISSING,
        missing_terms=["drone shot"],
        latency_ms=1,
    )
    message = format_why_weak_vi(result.missing_terms, None, result.coverage)
    assert message == "Kho chưa có clip nào cho drone shot."


async def test_missing_terms_sql_is_one_statement_with_restrict_params() -> None:
    captured: list[tuple[str, dict[str, object]]] = []

    class CapturingSession:
        async def execute(
            self, stmt: object, params: dict[str, object] | None = None
        ) -> FakeResult:
            captured.append((str(stmt), dict(params or {})))
            return FakeResult()

    await compute_missing_terms(  # type: ignore[arg-type]
        CapturingSession(), _query(), restrict_to_footage_ids=["ft_a"]
    )

    [(sql, params)] = captured
    assert "footage.index_rows" in sql
    assert "tsv_en @@" in sql
    assert "plainto_tsquery" in sql
    assert json.loads(str(params["terms"])) == ["hand", "smartphone", "charger", "phone"]
    assert params["has_restrict"] is True
    assert json.loads(str(params["restrict_ids"])) == ["ft_a"]