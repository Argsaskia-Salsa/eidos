"""Tests for prers_service.test_battery (6.6.1-6.6.8).

TDD slices:
- J: TestSession / DimensionScore / TestSessionResult / compute_session_result
- K: PRERSTestBattery (generate_test_battery / administer_test)
- L: TestSessionRunner (timing + progress)
- M: JSONL persistence (save_session / load_sessions)
- N: compute_reliability_from_sessions / compute_calibration_from_sessions
- O: CLI entry points (6.4.8 / 6.5.9)
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime

import pytest

from prers_service.calibration import CalibrationResult
from prers_service.items import get_item_bank
from prers_service.reliability import ReliabilityAnalyzer, ReliabilityResult
from prers_service.scoring import PRERSScorer, ScoredResponse, ScoringRegistry
from prers_service.test_battery import (
    SESSION_FILE_VERSION,
    DimensionScore,
    PRERSTestBattery,
    SessionFileError,
    TestSession,
    TestSessionResult,
    TestSessionRunner,
    compute_calibration_from_sessions,
    compute_reliability_from_sessions,
    compute_session_result,
    load_sessions,
    save_session,
)

_T0 = datetime(2026, 12, 17, 12, 0, 0, tzinfo=UTC)


def _resp(
    item_id: str,
    score: float,
    dimension: str = "PRER-1",
    agent_id: str = "a1",
    error: str | None = None,
) -> ScoredResponse:
    return ScoredResponse(
        item_id=item_id,
        agent_id=agent_id,
        dimension=dimension,
        raw_response=None,
        score=score,
        passed=score >= 0.5,
        error=error,
    )


def _session(
    responses: list[ScoredResponse] | None = None,
    session_id: str = "s1",
    agent_id: str = "a1",
) -> TestSession:
    responses = responses or []
    return TestSession(
        session_id=session_id,
        agent_id=agent_id,
        start_time=_T0,
        end_time=_T0,
        items_administered=[r.item_id for r in responses],
        responses=responses,
        metadata={},
    )


# =============================================================================
# 6.6.1 — TestSession dataclass + serialization
# =============================================================================


class TestSessionDataclass:
    def test_roundtrip_preserves_all_fields(self):
        session = TestSession(
            session_id="s42",
            agent_id="agent-7",
            start_time=_T0,
            end_time=_T0.replace(minute=12),
            items_administered=["p1r1", "p1r2"],
            responses=[
                _resp("p1r1", 1.0),
                _resp("p1r2", 0.0, error="scorer raised: boom"),
            ],
            metadata={"group": "ref", "nested": {"k": [1, 2]}},
        )
        restored = TestSession.from_dict(session.to_dict())
        assert restored.session_id == "s42"
        assert restored.agent_id == "agent-7"
        assert restored.start_time == _T0
        assert restored.end_time == _T0.replace(minute=12)
        assert restored.items_administered == ["p1r1", "p1r2"]
        assert len(restored.responses) == 2
        assert restored.responses[0].item_id == "p1r1"
        assert restored.responses[0].score == 1.0
        assert restored.responses[1].error == "scorer raised: boom"
        assert restored.metadata == {"group": "ref", "nested": {"k": [1, 2]}}

    def test_session_defaults_are_empty(self):
        session = TestSession(
            session_id="s1", agent_id="a1", start_time=_T0, end_time=_T0
        )
        assert session.responses == []
        assert session.items_administered == []
        assert session.metadata == {}

    def test_to_dict_is_json_compatible(self):
        session = _session([_resp("p1r1", 0.5)])
        payload = json.loads(json.dumps(session.to_dict()))
        assert payload["session_id"] == "s1"
        assert payload["responses"][0]["timestamp"].startswith("2026-")


# =============================================================================
# 6.6.2 — DimensionScore / TestSessionResult / compute_session_result
# =============================================================================


class TestComputeSessionResult:
    def test_raw_scores_and_passed_against_threshold(self):
        session = _session(
            [_resp("p1r1", 1.0), _resp("p1r2", 0.5), _resp("p1r3", 0.0)]
        )
        result = compute_session_result(session, thresholds={"PRER-1": 0.6})
        ds = result.dimension_scores["PRER-1"]
        assert ds.raw_score == pytest.approx(0.5)
        assert ds.n_items == 3
        assert ds.n_responses == 3
        assert ds.passed is False  # 0.5 < 0.6

    def test_passed_when_at_or_above_threshold(self):
        session = _session([_resp("p1r1", 0.7), _resp("p1r2", 0.7)])
        result = compute_session_result(session, thresholds={"PRER-1": 0.6})
        assert result.dimension_scores["PRER-1"].passed is True

    def test_default_thresholds_come_from_config(self):
        # PRERSConfig defaults: PRER-1 = 0.6.
        session = _session([_resp("p1r1", 0.7)])
        result = compute_session_result(session)
        assert result.dimension_scores["PRER-1"].passed is True
        session_low = _session([_resp("p1r1", 0.5)])
        result_low = compute_session_result(session_low)
        assert result_low.dimension_scores["PRER-1"].passed is False

    def test_error_responses_are_excluded(self):
        session = _session(
            [
                _resp("p1r1", 1.0),
                _resp("p1r2", 0.0, error="scorer raised: boom"),
                _resp("p1r3", 1.0),
            ]
        )
        result = compute_session_result(session, thresholds={"PRER-1": 0.6})
        ds = result.dimension_scores["PRER-1"]
        assert ds.raw_score == pytest.approx(1.0)  # errored cell dropped
        assert ds.n_responses == 2

    def test_last_response_per_item_wins(self):
        session = _session(
            [_resp("p1r1", 0.0), _resp("p1r1", 1.0), _resp("p1r2", 0.0)]
        )
        result = compute_session_result(session, thresholds={"PRER-1": 0.6})
        ds = result.dimension_scores["PRER-1"]
        assert ds.raw_score == pytest.approx(0.5)  # (1.0 + 0.0) / 2
        assert ds.n_items == 2
        assert ds.n_responses == 3

    def test_composite_is_normalized_weighted_mean(self):
        # Legacy weights: PRER-5 = 0.05, others 0.1 (sum 1.05); the canonical
        # composite normalises them to sum 1.
        session = _session(
            [_resp("p1r1", 1.0), _resp("p5r1", 0.5, dimension="PRER-5")]
        )
        result = compute_session_result(session, thresholds={"PRER-1": 0.6, "PRER-5": 0.7})
        expected = (0.1 * 1.0 + 0.05 * 0.5) / (0.1 + 0.05)
        assert result.composite == pytest.approx(expected, abs=1e-9)
        assert 0.0 <= result.composite <= 1.0

    def test_liveness_penalizes_flagged_dimensions(self):
        session = _session(
            [
                _resp("p1r1", 0.2),  # PRER-1 below 0.6 → flagged
                _resp("p2r1", 0.9, dimension="PRER-2"),  # passes
            ]
        )
        result = compute_session_result(
            session, thresholds={"PRER-1": 0.6, "PRER-2": 0.6}
        )
        # composite = (0.1*0.2 + 0.1*0.9) / 0.2 = 0.55
        # penalty = 1/2 → liveness = 0.55 * (1 - 0.5*0.5) = 0.4125
        assert result.composite == pytest.approx(0.55, abs=1e-9)
        assert result.liveness == pytest.approx(0.4125, abs=1e-9)
        assert result.validity_flags == ["PRER-1: below threshold (0.20)"]

    def test_liveness_is_one_when_nothing_flagged(self):
        session = _session(
            [_resp("p1r1", 0.9), _resp("p2r1", 0.9, dimension="PRER-2")]
        )
        result = compute_session_result(
            session, thresholds={"PRER-1": 0.6, "PRER-2": 0.6}
        )
        assert result.liveness == pytest.approx(result.composite, abs=1e-9)
        assert result.validity_flags == []

    def test_empty_session_yields_zero_result(self):
        result = compute_session_result(_session([]))
        assert result.dimension_scores == {}
        assert result.composite == 0.0
        assert result.liveness == 0.0
        assert result.validity_flags == []
        assert result.session_id == "s1"

    def test_non_canonical_dimensions_are_skipped(self):
        session = _session(
            [_resp("p1r1", 1.0), _resp("bogus", 1.0, dimension="PRER-99")]
        )
        result = compute_session_result(session, thresholds={"PRER-1": 0.6})
        assert set(result.dimension_scores) == {"PRER-1"}

    def test_result_is_a_test_session_result(self):
        result = compute_session_result(_session([_resp("p1r1", 1.0)]))
        assert isinstance(result, TestSessionResult)
        assert isinstance(result.dimension_scores["PRER-1"], DimensionScore)


# =============================================================================
# 6.6.3 — PRERSTestBattery
# =============================================================================


def _trivial_battery(scorer_fn=None) -> PRERSTestBattery:
    """Battery wired to a trivial registry scorer (no bank-shape coupling)."""
    registry = ScoringRegistry()
    fn = scorer_fn or (lambda _item, response: (1.0 if response == "good" else 0.0, response == "good"))
    registry.register("PRER-1", fn)
    return PRERSTestBattery(scorer=PRERSScorer(registry=registry))


class TestPRERSTestBattery:
    def test_generate_returns_full_bank_without_dimension(self):
        items = PRERSTestBattery().generate_test_battery()
        assert len(items) >= 30  # committed bank is 34 items
        dims = {str(i.dimension) for i in items}
        assert "PRER-1" in dims
        assert "PRER-11" in dims

    def test_generate_filters_by_dimension(self):
        items = PRERSTestBattery().generate_test_battery("PRER-1")
        assert items
        assert all(str(i.dimension) == "PRER-1" for i in items)

    def test_generate_rejects_unknown_dimension(self):
        with pytest.raises(ValueError, match="unknown dimension"):
            PRERSTestBattery().generate_test_battery("PRER-99")

    def test_administer_scores_all_items_via_provider(self):
        battery = _trivial_battery()
        items = battery.generate_test_battery("PRER-1")
        session = battery.administer_test(
            "a1", items, lambda _item: "good", session_id="s-test"
        )
        assert session.session_id == "s-test"
        assert session.agent_id == "a1"
        assert len(session.responses) == len(items)
        assert all(r.score == 1.0 and r.passed for r in session.responses)
        assert all(r.agent_id == "a1" for r in session.responses)
        assert session.items_administered == [str(i.id) for i in items]
        assert session.end_time >= session.start_time

    def test_administer_metadata_passthrough(self):
        battery = _trivial_battery()
        items = battery.generate_test_battery("PRER-1")[:1]
        session = battery.administer_test(
            "a1", items, lambda _item: "good", metadata={"group": "ref"}
        )
        assert session.metadata == {"group": "ref"}

    def test_administer_provider_exception_becomes_error_response(self):
        def bad_provider(_item):
            raise RuntimeError("boom")

        battery = _trivial_battery()
        items = battery.generate_test_battery("PRER-1")[:2]
        session = battery.administer_test("a1", items, bad_provider)
        assert len(session.responses) == 2
        assert all(r.error is not None and "provider raised" in r.error for r in session.responses)
        assert all(r.score == 0.0 and not r.passed for r in session.responses)

    def test_administer_records_latency(self):
        def slow_provider(_item):
            time.sleep(0.005)
            return "good"

        battery = _trivial_battery()
        items = battery.generate_test_battery("PRER-1")[:1]
        session = battery.administer_test("a1", items, slow_provider)
        assert session.responses[0].latency_ms > 1.0

    def test_administer_default_session_id_format(self):
        battery = _trivial_battery()
        items = battery.generate_test_battery("PRER-1")[:1]
        session = battery.administer_test("agent-9", items, lambda _item: "good")
        assert session.session_id.startswith("prers_agent-9_")

    def test_administer_empty_items_yields_empty_session(self):
        battery = _trivial_battery()
        session = battery.administer_test("a1", [], lambda _item: None)
        assert session.responses == []
        assert session.items_administered == []
        assert session.end_time >= session.start_time

    def test_real_bank_with_none_provider_completes_with_zero_scores(self):
        # Real registry + malformed (None) responses: scorers fail closed to
        # 0.0 (score_response never raises) and the battery completes.
        battery = PRERSTestBattery()
        items = battery.generate_test_battery("PRER-1")[:3]
        session = battery.administer_test("a1", items, lambda _item: None)
        assert len(session.responses) == 3
        assert all(r.score == 0.0 for r in session.responses)

    def test_bank_item_ids_are_unique_across_generation(self):
        assert len({i.id for i in get_item_bank()}) == len(get_item_bank())


# =============================================================================
# 6.6.4 — TestSessionRunner (timing + progress)
# =============================================================================


class TestRunnerOrchestration:
    def test_runner_returns_session_and_result(self):
        runner = TestSessionRunner(
            battery=_trivial_battery(), thresholds={"PRER-1": 0.6}
        )
        session, result = runner.run("a1", lambda _item: "good", dimension="PRER-1")
        assert isinstance(session, TestSession)
        assert result.session_id == session.session_id
        assert "PRER-1" in result.dimension_scores
        assert result.dimension_scores["PRER-1"].passed is True

    def test_runner_progress_fires_per_item_in_order(self):
        runner = TestSessionRunner(battery=_trivial_battery())
        calls: list[tuple[int, int, str]] = []
        session, _ = runner.run(
            "a1",
            lambda _item: "good",
            dimension="PRER-1",
            progress=lambda i, n, iid: calls.append((i, n, iid)),
        )
        n_items = len(session.responses)
        assert n_items >= 2
        assert len(calls) == n_items
        assert [c[0] for c in calls] == list(range(n_items))
        assert all(c[1] == n_items for c in calls)
        assert [c[2] for c in calls] == [str(r.item_id) for r in session.responses]

    def test_runner_progress_fires_even_when_provider_raises(self):
        runner = TestSessionRunner(battery=_trivial_battery())
        calls: list[tuple[int, int, str]] = []

        def bad_provider(_item):
            raise RuntimeError("boom")

        session, _ = runner.run(
            "a1",
            bad_provider,
            dimension="PRER-1",
            progress=lambda i, n, iid: calls.append((i, n, iid)),
        )
        assert len(calls) == len(session.responses)
        assert all(r.error is not None for r in session.responses)

    def test_runner_default_thresholds_come_from_config(self):
        runner = TestSessionRunner(battery=_trivial_battery())
        _, result = runner.run("a1", lambda _item: "good", dimension="PRER-1")
        # trivial scorer yields 1.0 ≥ config threshold 0.6
        assert result.dimension_scores["PRER-1"].passed is True

    def test_runner_propagates_unknown_dimension(self):
        runner = TestSessionRunner(battery=_trivial_battery())
        with pytest.raises(ValueError, match="unknown dimension"):
            runner.run("a1", lambda _item: "good", dimension="PRER-99")

    def test_runner_timing_is_monotonic(self):
        runner = TestSessionRunner(battery=_trivial_battery())
        session, _ = runner.run("a1", lambda _item: "good", dimension="PRER-1")
        assert session.end_time >= session.start_time
        assert all(r.latency_ms >= 0.0 for r in session.responses)

    def test_runner_session_id_passthrough(self):
        runner = TestSessionRunner(battery=_trivial_battery())
        session, result = runner.run(
            "a1", lambda _item: "good", dimension="PRER-1", session_id="s-fixed"
        )
        assert session.session_id == "s-fixed"
        assert result.session_id == "s-fixed"

    def test_runner_metadata_passthrough(self):
        runner = TestSessionRunner(battery=_trivial_battery())
        session, _ = runner.run(
            "a1",
            lambda _item: "good",
            dimension="PRER-1",
            metadata={"group": "focal"},
        )
        assert session.metadata == {"group": "focal"}


# =============================================================================
# 6.6.5 — JSONL persistence (save_session / load_sessions)
# =============================================================================


def _full_session(session_id: str = "s1") -> TestSession:
    return TestSession(
        session_id=session_id,
        agent_id="agent-7",
        start_time=_T0,
        end_time=_T0.replace(minute=12, second=30),
        items_administered=["p1r1", "p1r2"],
        responses=[
            _resp("p1r1", 1.0),
            _resp("p1r2", 0.0, error="scorer raised: boom"),
        ],
        metadata={"group": "ref", "nested": {"k": [1, 2]}},
    )


class TestSessionPersistence:
    def test_roundtrip_preserves_all_fields(self, tmp_path):
        path = tmp_path / "sessions.jsonl"
        save_session(_full_session(), path)
        loaded = load_sessions(path)
        assert len(loaded) == 1
        s = loaded[0]
        assert s.session_id == "s1"
        assert s.agent_id == "agent-7"
        assert s.start_time == _T0
        assert s.end_time == _T0.replace(minute=12, second=30)
        assert s.items_administered == ["p1r1", "p1r2"]
        assert len(s.responses) == 2
        assert s.responses[1].error == "scorer raised: boom"
        assert s.metadata == {"group": "ref", "nested": {"k": [1, 2]}}

    def test_header_written_once_with_version(self, tmp_path):
        path = tmp_path / "sessions.jsonl"
        save_session(_full_session("s1"), path)
        save_session(_full_session("s2"), path)
        lines = path.read_text(encoding="utf-8").splitlines()
        header = json.loads(lines[0])
        assert header["_version"] == SESSION_FILE_VERSION
        assert "created" in header
        # Exactly one header; remaining lines are session records.
        assert sum(1 for ln in lines if '"_version"' in ln) == 1
        assert len(lines) == 3

    def test_append_mode_accumulates_in_order(self, tmp_path):
        path = tmp_path / "sessions.jsonl"
        for sid in ("s1", "s2", "s3"):
            save_session(_full_session(sid), path)
        loaded = load_sessions(path)
        assert [s.session_id for s in loaded] == ["s1", "s2", "s3"]

    def test_unsupported_version_raises_on_save_and_load(self, tmp_path):
        path = tmp_path / "sessions.jsonl"
        path.write_text(
            json.dumps({"_version": 999, "created": "2026-01-01T00:00:00+00:00"}) + "\n",
            encoding="utf-8",
        )
        with pytest.raises(SessionFileError, match="version"):
            save_session(_full_session(), path)
        with pytest.raises(SessionFileError, match="version"):
            load_sessions(path)

    def test_corrupt_record_raises_session_file_error(self, tmp_path):
        path = tmp_path / "sessions.jsonl"
        save_session(_full_session(), path)
        with path.open("a", encoding="utf-8") as fh:
            fh.write("not-json{{\n")
        with pytest.raises(SessionFileError, match="corrupt"):
            load_sessions(path)

    def test_invalid_session_record_raises(self, tmp_path):
        path = tmp_path / "sessions.jsonl"
        save_session(_full_session(), path)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"no_session_id": True}) + "\n")
        with pytest.raises(SessionFileError, match="invalid session record"):
            load_sessions(path)

    def test_blank_lines_are_skipped(self, tmp_path):
        path = tmp_path / "sessions.jsonl"
        save_session(_full_session("s1"), path)
        save_session(_full_session("s2"), path)
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("\n", "\n\n", 1), encoding="utf-8")
        assert len(load_sessions(path)) == 2

    def test_missing_file_raises_file_not_found(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_sessions(tmp_path / "nope.jsonl")

    def test_save_creates_parent_dirs(self, tmp_path):
        path = tmp_path / "deep" / "nested" / "sessions.jsonl"
        save_session(_full_session(), path)
        assert path.exists()
        assert len(load_sessions(path)) == 1


# =============================================================================
# 6.6.6 / 6.6.7 — compute_reliability_from_sessions /
#                  compute_calibration_from_sessions
# =============================================================================

# Hand-computed reference matrix: α = (3/2)·(1 − (1/3 + 1/4 + 1/4)/(5/3)) = 0.75.
_REF_SCORES = [
    [1.0, 1.0, 1.0],
    [1.0, 1.0, 0.0],
    [0.0, 1.0, 0.0],
    [0.0, 0.0, 0.0],
]


def _session_of(session_id: str, agent_id: str, scores: list[float], items=("p1r1", "p1r2", "p1r3")) -> TestSession:
    return TestSession(
        session_id=session_id,
        agent_id=agent_id,
        start_time=_T0,
        end_time=_T0,
        items_administered=list(items),
        responses=[_resp(iid, s, agent_id=agent_id) for iid, s in zip(items, scores, strict=True)],
    )


class TestComputeFromSessions:
    def test_reliability_flattens_sessions_equivalently(self):
        s1 = _session_of("s1", "a1", [1.0, 0.0, 1.0])
        s2 = _session_of("s2", "a2", [0.0, 1.0, 0.0])
        result = compute_reliability_from_sessions([s1, s2], bootstrap_samples=0)
        direct = ReliabilityAnalyzer(bootstrap_samples=0).analyze(
            s1.responses + s2.responses
        )
        assert isinstance(result, ReliabilityResult)
        assert result.cronbach_alpha == pytest.approx(direct.cronbach_alpha, abs=1e-12)

    def test_reliability_reference_alpha(self):
        session = TestSession(
            session_id="sref",
            agent_id="corpus",
            start_time=_T0,
            end_time=_T0,
            items_administered=["p1r1", "p1r2", "p1r3"],
            responses=[
                _resp(f"p1r{j + 1}", _REF_SCORES[i][j], agent_id=f"a{i + 1}")
                for i in range(4)
                for j in range(3)
            ],
        )
        result = compute_reliability_from_sessions([session], bootstrap_samples=0)
        assert result.cronbach_alpha == pytest.approx(0.75, abs=1e-9)

    def test_reliability_empty_corpus_is_degenerate(self):
        result = compute_reliability_from_sessions([], bootstrap_samples=0)
        assert result.cronbach_alpha == 0.0
        assert result.mcdonald_omega == 0.0

    def test_reliability_groups_enable_dif(self):
        # Wiring-level check: groups flow through to the analyzer and
        # dif_results is populated. Detection POWER is covered by the
        # probe-validated simulation in test_reliability.py (single source).
        responses: list[ScoredResponse] = []
        for i in range(12):
            group = "ref" if i % 2 == 0 else "focal"
            for j in range(4):
                score = 1.0 if ((i * 7 + j * 3) % 10) / 10.0 < (0.3 + 0.15 * j) else 0.0
                responses.append(
                    _resp(f"d{j + 1}", score, agent_id=f"{group}_{i}", dimension="PRER-1")
                )
        items = ["d1", "d2", "d3", "d4"]
        groups = {r.agent_id: ("ref" if r.agent_id.startswith("ref") else "focal") for r in responses}
        s_ref = TestSession(
            session_id="sr", agent_id="ref-group", start_time=_T0, end_time=_T0,
            items_administered=items,
            responses=[r for r in responses if groups[r.agent_id] == "ref"],
        )
        s_focal = TestSession(
            session_id="sf", agent_id="focal-group", start_time=_T0, end_time=_T0,
            items_administered=items,
            responses=[r for r in responses if groups[r.agent_id] == "focal"],
        )
        result = compute_reliability_from_sessions(
            [s_ref, s_focal], groups=groups, bootstrap_samples=0
        )
        assert result.dif_results is not None
        assert set(result.dif_results) == set(items)

    def test_calibration_wiring(self):
        items = ("c1", "c2", "c3", "c4")
        sessions = []
        for s in range(6):
            agent = f"agent-{s}"
            sessions.append(
                TestSession(
                    session_id=f"s{s}",
                    agent_id=agent,
                    start_time=_T0,
                    end_time=_T0,
                    items_administered=list(items),
                    responses=[
                        _resp(iid, float((s + j) % 3 != 0), agent_id=agent)
                        for j, iid in enumerate(items)
                    ],
                    metadata={},
                )
            )
        result = compute_calibration_from_sessions(sessions, model="2PL", max_iterations=30)
        assert isinstance(result, CalibrationResult)
        assert result.n_sessions == 6
        assert result.model == "2PL"
        assert set(result.item_parameters) == set(items)
        assert result.item_dimensions["c1"] == "PRER-1"

    def test_calibration_default_model_is_3pl(self):
        sessions = [_session_of("s1", "a1", [1.0, 0.0, 1.0])]
        result = compute_calibration_from_sessions(sessions, max_iterations=5)
        assert result.model == "3PL"

    def test_calibration_empty_corpus_raises(self):
        with pytest.raises(ValueError, match="at least one session"):
            compute_calibration_from_sessions([])


# =============================================================================
# 6.13.8 — session-file guard paths (Week 6.5 extension)
# =============================================================================


class TestSessionFileGuardPaths:
    def test_load_rejects_corrupt_header(self, tmp_path):
        path = tmp_path / "sessions.jsonl"
        path.write_text("{corrupt\n", encoding="utf-8")
        with pytest.raises(SessionFileError, match="corrupt header"):
            load_sessions(path)

    def test_load_rejects_non_object_header(self, tmp_path):
        path = tmp_path / "sessions.jsonl"
        path.write_text("[1, 2]\n", encoding="utf-8")
        with pytest.raises(SessionFileError, match="not a JSON object"):
            load_sessions(path)

    def test_save_rejects_empty_existing_file(self, tmp_path):
        path = tmp_path / "sessions.jsonl"
        path.write_text("", encoding="utf-8")
        session = TestSession(
            session_id="s-guard",
            agent_id="a-guard",
            start_time=_T0,
            end_time=_T0,
            items_administered=["item-1"],
            responses=[_resp("item-1", 1.0)],
        )
        with pytest.raises(SessionFileError, match="empty file"):
            save_session(session, path)
