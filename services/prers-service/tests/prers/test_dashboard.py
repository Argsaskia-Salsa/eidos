"""Dashboard tests (Week 6.3 — 6.7).

Exercises the real dashboard stack: :class:`prers_service.dashboard.
NormativeDatabase` (persistent JSONL norms with empirical percentile
interpolation) and :class:`prers_service.dashboard.DashboardService`
(real TestBattery + Scorer + IRT EAP + ReliabilityAnalyzer per dimension).

No simulated reliability, no simulated IRT: every number in a profile is
computed by the Week 6.1/6.2 psychometric modules.
"""

from __future__ import annotations

import json
import math

import pytest
from eidos_shared.types import PRERDimension, TestItemType

from prers_service.config import PRERSConfig
from prers_service.dashboard import (
    AssessmentFileError,
    DashboardService,
    DimensionAssessment,
    NormativeDatabase,
    NormsFileError,
    PRERProfile,
    StateResponseAdapter,
)
from prers_service.items import PRERSItem, get_item_bank
from prers_service.reliability import ReliabilityAnalyzer
from prers_service.scoring import PRERSScorer
from prers_service.test_battery import load_sessions, save_session

# =============================================================================
# 6.7.3 — NormativeDatabase: persistent JSONL, incremental updates,
#          percentile interpolation (not just a normal CDF)
# =============================================================================


class TestNormativeDatabasePersistence:
    def test_update_persists_and_reloads(self, tmp_path):
        path = tmp_path / "norms.jsonl"
        db = NormativeDatabase(path)
        db.update("PRER-1", [0.8, 0.6, 0.9])

        # A fresh instance sees the same samples (persistence is on disk).
        reloaded = NormativeDatabase(path)
        assert reloaded.samples("PRER-1") == [0.6, 0.8, 0.9]

    def test_updates_are_incremental(self, tmp_path):
        path = tmp_path / "norms.jsonl"
        db = NormativeDatabase(path)
        db.update("PRER-1", [0.8, 0.6])
        db.update("PRER-1", [1.0])
        db.update("PRER-2", [0.5])

        reloaded = NormativeDatabase(path)
        assert reloaded.samples("PRER-1") == [0.6, 0.8, 1.0]
        assert reloaded.samples("PRER-2") == [0.5]

    def test_sample_cap_compacts_keeping_newest(self, tmp_path):
        path = tmp_path / "norms.jsonl"
        db = NormativeDatabase(path, max_samples_per_dim=4)
        db.update("PRER-1", [0.1, 0.2])
        db.update("PRER-1", [0.3, 0.4])  # hits the cap
        db.update("PRER-1", [0.5])       # forces compaction (newest kept)

        reloaded = NormativeDatabase(path, max_samples_per_dim=4)
        assert reloaded.samples("PRER-1") == [0.2, 0.3, 0.4, 0.5]

    def test_corrupt_header_rejected(self, tmp_path):
        path = tmp_path / "norms.jsonl"
        path.write_text('{"_version": 99}\n', encoding="utf-8")
        with pytest.raises(NormsFileError):
            NormativeDatabase(path)


class TestNormativeDatabasePercentiles:
    @pytest.fixture
    def db(self, tmp_path):
        database = NormativeDatabase(tmp_path / "norms.jsonl")
        database.update("PRER-1", [0.0, 0.25, 0.5, 0.75, 1.0])
        return database

    def test_percentile_midrank_on_sample(self, db):
        # 5 ordered samples; 0.5 sits at midrank (2 below + 0.5*1 equal)/5.
        assert db.percentile("PRER-1", 0.5) == pytest.approx(50.0)

    def test_percentile_below_and_above(self, db):
        assert db.percentile("PRER-1", 0.1) == pytest.approx(20.0)  # 1/5 below
        assert db.percentile("PRER-1", 0.9) == pytest.approx(80.0)  # 4/5 below

    def test_percentile_clamps_outside_range(self, db):
        assert db.percentile("PRER-1", -1.0) == pytest.approx(0.0)
        assert db.percentile("PRER-1", 2.0) == pytest.approx(100.0)

    def test_percentile_empty_dimension_is_neutral(self, db):
        assert db.percentile("PRER-3", 0.5) == pytest.approx(50.0)

    def test_summary_reports_n_mean_sd(self, db):
        summary = db.summary("PRER-1")
        assert summary["n_samples"] == 5
        assert summary["mean"] == pytest.approx(0.5)
        assert summary["sd"] > 0.0


class TestNormativeDatabaseValidation:
    def test_unknown_dimension_rejected(self, tmp_path):
        db = NormativeDatabase(tmp_path / "norms.jsonl")
        with pytest.raises(ValueError):
            db.update("PRER-99", [0.5])

    def test_out_of_range_scores_rejected(self, tmp_path):
        db = NormativeDatabase(tmp_path / "norms.jsonl")
        with pytest.raises(ValueError):
            db.update("PRER-1", [0.5, 1.5])

    def test_empty_score_list_rejected(self, tmp_path):
        db = NormativeDatabase(tmp_path / "norms.jsonl")
        with pytest.raises(ValueError):
            db.update("PRER-1", [])


# =============================================================================
# 6.7.1 / 6.7.2 / 6.7.4 — DashboardService.assess_agent on real components
# =============================================================================


def _config(tmp_path) -> PRERSConfig:
    """Fully isolated config: every artifact path under tmp_path."""
    return PRERSConfig(
        data_dir=tmp_path / "data",
        item_bank_path=tmp_path / "data" / "items.jsonl",
        calibration_path=tmp_path / "data" / "calibration.json",
        reliability_path=tmp_path / "data" / "reliability.json",
        normative_db_path=tmp_path / "data" / "norms.jsonl",
        test_battery_path=tmp_path / "data" / "sessions.jsonl",
    )


def _constraint_response(item, satisfy: bool):
    """Build a response that maximises (or minimises) the item score.

    Bank quirks handled explicitly: boolean items keyed by ``min_*`` score
    on response *type* (any bool → 1.0, non-bool → 0.0); categorical items
    without ``expected``/``valid_options`` score on non-empty string;
    numeric items group constraints per stem (``min_x``/``max_x``/``x_range``
    share one metrics value — overlapping bounds make a fully-failing
    response mathematically impossible, so "failing" only guarantees
    below-threshold raw scores, not exact zeros).
    """
    rtype = item.expected_response_type
    if rtype == "boolean":
        if "expected" in item.scoring_key:
            expected = bool(item.scoring_key["expected"])
            return expected if satisfy else (not expected)
        return True if satisfy else None
    if rtype == "categorical":
        if not satisfy:
            return None
        if "expected" in item.scoring_key:
            return item.scoring_key["expected"]
        options = item.scoring_key.get("valid_options") or []
        return options[0] if options else "yes"

    # numeric / ordinal: group constraints per metrics stem
    stems: dict[str, dict[str, float]] = {}
    for key, bound in item.scoring_key.items():
        if key.startswith("min_"):
            stems.setdefault(key[4:], {})["min"] = float(bound)
        elif key.startswith("max_"):
            stems.setdefault(key[4:], {})["max"] = float(bound)
        elif key.endswith("_range") and isinstance(bound, (list, tuple)):
            stem = "value" if key == "target_range" else key[: -len("_range")]
            entry = stems.setdefault(stem, {})
            entry["min"] = float(bound[0])
            entry["max"] = float(bound[1])
    metrics: dict = {}
    for stem, bounds in stems.items():
        lo = bounds.get("min")
        hi = bounds.get("max")
        if satisfy:
            if lo is not None and hi is not None:
                metrics[stem] = (lo + hi) / 2.0 if lo <= hi else lo
            elif lo is not None:
                metrics[stem] = lo
            else:
                metrics[stem] = hi - 0.5
        else:
            # Violate as many constraints as possible: below every min,
            # above every max (overlapping bounds → partial credit only).
            metrics[stem] = (lo - 1.0) if lo is not None else (hi + 1.0)
    return metrics


def _perfect(item):
    return _constraint_response(item, satisfy=True)


def _failing(item):
    return _constraint_response(item, satisfy=False)


class TestAssessAgent:
    @pytest.fixture
    def service(self, tmp_path):
        return DashboardService(_config(tmp_path))

    def test_returns_profile_with_theta_se_and_percentiles(self, service):
        profile = service.assess_agent("agent-a", response_provider=_perfect)
        assert isinstance(profile, PRERProfile)
        assert profile.agent_id == "agent-a"
        bank = get_item_bank()
        dims = {str(item.dimension) for item in bank}
        assert set(profile.dimension_scores) == dims  # all 11 dimensions
        for ds in profile.dimension_scores.values():
            assert isinstance(ds, DimensionAssessment)
            assert math.isfinite(ds.theta)
            assert 0.0 < ds.se_theta < 1.0  # real posterior SE, not prior
            assert 0.0 <= ds.percentile <= 100.0
            assert 0.0 <= ds.reliability <= 1.0
            assert ds.raw_score == pytest.approx(1.0)
            assert ds.passed
        assert profile.theta_overall > 0.0  # perfect battery -> high ability

    def test_failing_battery_gives_negative_theta_and_flags(self, service):
        profile = service.assess_agent("agent-b", response_provider=_failing)
        for ds in profile.dimension_scores.values():
            assert ds.theta < 0.0
            # Overlapping min/max bounds on some bank items make an exact
            # zero mathematically impossible; the guarantee is below the
            # lowest pass threshold (0.5) -> every dimension flagged.
            assert ds.raw_score < 0.5
            assert ds.flagged
            assert not ds.passed
        assert profile.theta_overall < 0.0
        assert profile.validity_flags  # below-threshold dimensions flagged

    def test_assess_persists_session_to_corpus(self, tmp_path):
        config = _config(tmp_path)
        service = DashboardService(config)
        service.assess_agent("agent-c", response_provider=_perfect)
        sessions = load_sessions(config.test_battery_path)
        assert len(sessions) == 1
        assert sessions[0].agent_id == "agent-c"
        assert sessions[0].responses  # real scored responses

    def test_reliability_matches_real_analyzer_on_corpus(self, tmp_path):
        """6.7.1: per-dimension reliability comes from ReliabilityAnalyzer
        over the persisted session corpus — not a placeholder constant."""
        config = _config(tmp_path)
        bank = get_item_bank()
        prer1_items = [i for i in bank if str(i.dimension) == "PRER-1"]
        from datetime import UTC, datetime  # noqa: PLC0415

        from prers_service.scoring import ScoredResponse  # noqa: PLC0415
        from prers_service.test_battery import TestSession  # noqa: PLC0415

        t0 = datetime(2026, 12, 17, 10, 0, 0, tzinfo=UTC)
        for k, agent in enumerate(("prior-x", "prior-y")):
            responses = [
                ScoredResponse(
                    item_id=item.id,
                    agent_id=agent,
                    dimension=str(item.dimension),
                    raw_response=None,
                    score=float((k + j) % 2),
                    passed=((k + j) % 2 == 1),
                    timestamp=t0,
                )
                for j, item in enumerate(prer1_items)
            ]
            save_session(
                TestSession(
                    session_id=f"prior-{k}",
                    agent_id=agent,
                    start_time=t0,
                    end_time=t0,
                    items_administered=[i.id for i in prer1_items],
                    responses=responses,
                ),
                config.test_battery_path,
            )

        service = DashboardService(config)
        profile = service.assess_agent("agent-d", response_provider=_perfect)

        # Ground-truth oracle: the real analyzer on the full corpus.
        all_sessions = load_sessions(config.test_battery_path)
        all_responses = [r for s in all_sessions for r in s.responses]
        oracle = ReliabilityAnalyzer(bootstrap_samples=0).analyze(
            all_responses, dimension="PRER-1"
        )
        expected_alpha = oracle.dimension_alphas["PRER-1"]
        assert profile.dimension_scores["PRER-1"].reliability == pytest.approx(
            expected_alpha
        )
        assert expected_alpha != 0.7  # not the legacy placeholder

    def test_percentile_uses_normative_database(self, tmp_path):
        config = _config(tmp_path)
        norms = NormativeDatabase(config.normative_db_path)
        norms.update("PRER-1", [0.0, 0.2, 0.4])  # raw 1.0 beats all samples
        service = DashboardService(config, normative_db=norms)
        profile = service.assess_agent("agent-e", response_provider=_perfect)
        assert profile.dimension_scores["PRER-1"].percentile == pytest.approx(100.0)
        # Empty norms -> neutral 50.0 elsewhere.
        assert profile.dimension_scores["PRER-3"].percentile == pytest.approx(50.0)

    def test_uses_calibration_file_parameters_when_present(self, tmp_path):
        """6.7.2: θ estimated with the committed calibration file when it
        exists (Decision 4 schema), bank defaults otherwise.

        Direction check: HARD calibrated items (b=+2) + perfect scores are
        strong evidence of high ability, so the calibrated θ must exceed the
        bank-default θ (with bank items a perfect score is weaker evidence).
        """
        config = _config(tmp_path)
        bank = get_item_bank()
        from datetime import UTC, datetime  # noqa: PLC0415

        from prers_service.calibration import (  # noqa: PLC0415
            CalibrationResult,
            PopulationNorms,
            save_calibration,
        )

        baseline = DashboardService(config)
        theta_default = baseline.assess_agent(
            "agent-f0", response_provider=_perfect
        ).dimension_scores["PRER-1"].theta

        result = CalibrationResult(
            model="2PL",
            item_parameters={i.id: {"a": 1.5, "b": 2.0, "c": 0.0} for i in bank},
            standard_errors={i.id: {"a": 0.1, "b": 0.1, "c": None} for i in bank},
            fit_statistics={},
            n_responses={i.id: 10 for i in bank},
            ability_estimates={},
            dimension_coverage={},
            item_dimensions={i.id: str(i.dimension) for i in bank},
            population_norms=PopulationNorms(mean_theta=0.0, sd_theta=1.0),
            log_likelihood=-1.0,
            iterations=1,
            converged=True,
            ll_trajectory=[],
            param_change_norms=[],
            max_gradient=0.0,
            hessian_condition=1.0,
            n_sessions=1,
            created=datetime.now(UTC),
        )
        save_calibration(result, config.calibration_path)
        calibrated = DashboardService(config)
        theta_cal = calibrated.assess_agent(
            "agent-f1", response_provider=_perfect
        ).dimension_scores["PRER-1"].theta
        assert theta_cal > theta_default


class TestStateResponseAdapter:
    """6.7.4 fallback: deterministic state-derived responses, never
    fabricated — metrics absent from state score 0, not invented values."""

    def test_state_metrics_score_correctly(self):
        item = next(i for i in get_item_bank() if i.id == "PRER1_01")
        adapter = StateResponseAdapter({"objects": 8, "stability": 0.9}, {})
        response = adapter(item)
        scored = PRERSScorer().score_response(item, response, agent_id="x")
        assert scored.score == pytest.approx(1.0)

    def test_missing_state_metrics_are_not_fabricated(self):
        item = next(i for i in get_item_bank() if i.id == "PRER1_01")
        adapter = StateResponseAdapter({}, {})
        response = adapter(item)
        assert response is None  # nothing to answer from
        scored = PRERSScorer().score_response(item, response, agent_id="x")
        assert scored.score == 0.0
        assert scored.error is None  # a legitimate zero, not an error

    def test_assess_without_provider_falls_back_to_state(self, tmp_path):
        config = _config(tmp_path)
        service = DashboardService(config)
        profile = service.assess_agent(
            "agent-g",
            system_state={"objects": 8, "stability": 0.9},
            coupling_state={},
        )
        ds = profile.dimension_scores["PRER-1"]
        # PRER1_01 scores 1.0 (state had the metrics); PRER1_02/03 score 0
        # (absent from state, not fabricated) -> mean 1/3.
        assert ds.raw_score == pytest.approx(1.0 / 3.0)
        assert math.isfinite(ds.theta)


# =============================================================================
# 6.7.5 / 6.7.6 — get_dashboard_data (trends) + export_profile
# =============================================================================


class TestDashboardData:
    def test_no_assessment_returns_status(self, tmp_path):
        service = DashboardService(_config(tmp_path))
        data = service.get_dashboard_data("nobody")
        assert data["status"] == "no_assessment"
        assert data["agent_id"] == "nobody"

    def test_trends_accumulate_chronologically(self, tmp_path):
        config = _config(tmp_path)
        service = DashboardService(config)
        service.assess_agent("agent-t", response_provider=_perfect)
        service.assess_agent("agent-t", response_provider=_failing)
        service.assess_agent("agent-other", response_provider=_perfect)

        data = service.get_dashboard_data("agent-t", n_trends=10)
        assert data["status"] == "ok"
        assert data["agent_id"] == "agent-t"
        assert len(data["trends"]) == 2  # only this agent's assessments
        assert all(t["agent_id"] == "agent-t" for t in data["trends"])
        # Chronological order: perfect first (high composite), failing last.
        assert data["trends"][0]["composite_score"] > data["trends"][1]["composite_score"]
        assert "dimension_scores" in data["trends"][0]
        assert "theta_overall" in data["trends"][0]
        # Latest profile mirrors the last assessment.
        assert data["latest"]["liveness_index"] < data["trends"][0]["liveness_index"]
        # Normative summaries are attached for the dashboard view.
        assert "norms" in data
        assert data["norms"]["PRER-1"]["n_samples"] == 0

    def test_n_trends_limits_the_window(self, tmp_path):
        config = _config(tmp_path)
        service = DashboardService(config)
        for _ in range(4):
            service.assess_agent("agent-w", response_provider=_perfect)
        data = service.get_dashboard_data("agent-w", n_trends=2)
        assert len(data["trends"]) == 2
        assert data["latest"]["agent_id"] == "agent-w"

    def test_trends_survive_service_restart(self, tmp_path):
        """Trend history lives on disk (assessments.jsonl), not in memory."""
        config = _config(tmp_path)
        DashboardService(config).assess_agent("agent-r", response_provider=_perfect)
        restarted = DashboardService(config)
        data = restarted.get_dashboard_data("agent-r")
        assert len(data["trends"]) == 1
        assert data["trends"][0]["session_id"]


class TestExportProfile:
    @pytest.fixture
    def assessed(self, tmp_path):
        config = _config(tmp_path)
        service = DashboardService(config)
        service.assess_agent("agent-x", response_provider=_perfect)
        return service

    def test_export_json_roundtrips(self, assessed):
        out = assessed.export_profile("agent-x", format="json")
        parsed = json.loads(out)
        assert parsed["agent_id"] == "agent-x"
        assert "PRER-1" in parsed["dimension_scores"]
        assert parsed["dimension_scores"]["PRER-1"]["theta"] is not None

    def test_export_csv_has_dimension_rows(self, assessed):
        import csv
        import io  # noqa: PLC0415

        out = assessed.export_profile("agent-x", format="csv")
        rows = list(csv.reader(io.StringIO(out)))
        header = rows[0]
        for col in ("dimension", "raw_score", "theta", "se_theta",
                    "reliability", "percentile", "flagged"):
            assert col in header
        assert len(rows) == 12  # header + 11 dimensions
        float(rows[1][header.index("theta")])  # values parse

    def test_export_report_is_text(self, assessed):
        out = assessed.export_profile("agent-x", format="report")
        assert isinstance(out, str)
        assert "PRERS" in out
        assert "PRER-1" in out
        assert "agent-x" in out

    def test_export_unknown_agent_raises(self, assessed):
        with pytest.raises(ValueError, match="no assessment"):
            assessed.export_profile("nobody", format="json")

    def test_export_unknown_format_raises(self, assessed):
        with pytest.raises(ValueError, match="format"):
            assessed.export_profile("agent-x", format="pdf")


# =============================================================================
# 6.13.8 — error paths & null-tolerant fallbacks (Week 6.5 extension)
# =============================================================================


class TestNormsFileErrorPaths:
    def test_rejects_invalid_max_samples(self, tmp_path):
        with pytest.raises(ValueError, match="max_samples_per_dim"):
            NormativeDatabase(tmp_path / "norms.jsonl", max_samples_per_dim=0)

    def test_rejects_empty_file(self, tmp_path):
        path = tmp_path / "norms.jsonl"
        path.write_text("", encoding="utf-8")
        with pytest.raises(NormsFileError, match="empty file"):
            NormativeDatabase(path)

    def test_rejects_corrupt_header(self, tmp_path):
        path = tmp_path / "norms.jsonl"
        path.write_text("{corrupt\n", encoding="utf-8")
        with pytest.raises(NormsFileError, match="corrupt header"):
            NormativeDatabase(path)

    def test_rejects_corrupt_record(self, tmp_path):
        path = tmp_path / "norms.jsonl"
        path.write_text(
            json.dumps({"_version": 1, "created": "2026-12-17T00:00:00+00:00"})
            + "\n{bad record\n",
            encoding="utf-8",
        )
        with pytest.raises(NormsFileError, match="corrupt record"):
            NormativeDatabase(path)

    def test_rejects_invalid_scores(self, tmp_path):
        path = tmp_path / "norms.jsonl"
        path.write_text(
            json.dumps({"_version": 1, "created": "2026-12-17T00:00:00+00:00"})
            + "\n"
            + json.dumps({"dimension": "PRER-1", "scores": ["abc"]})
            + "\n",
            encoding="utf-8",
        )
        with pytest.raises(NormsFileError, match="invalid scores"):
            NormativeDatabase(path)


class TestStateResponseAdapterFallbacks:
    @staticmethod
    def _synthetic_item(scoring_key, metric=None, response_type="numeric"):
        metadata = {"metric": metric} if metric else {}
        return PRERSItem(
            id="synthetic-1",
            dimension=PRERDimension.OBJECTNESS,  # "PRER-1"
            item_type=TestItemType.BEHAVIORAL,
            prompt="synthetic",
            expected_response_type=response_type,
            scoring_key=scoring_key,
            metadata=metadata,
        )

    def test_no_metric_fallback_when_stem_absent(self):
        # Tightened 2026-12-21 (t_c6b2dba3): metadata["metric"] fallback
        # removed — a constraint is answered only by its named stem.
        # Stem "objects" is absent from both sources → None (not fabricated).
        item = self._synthetic_item({"min_objects": 3}, metric="custom_metric")
        adapter = StateResponseAdapter(
            system_state={}, coupling_state={"custom_metric": 5}
        )
        assert adapter(item) is None

    def test_non_constraint_scoring_keys_are_skipped(self):
        # "expected"/"valid_options" name no constraint stem → nothing to
        # look up → the numeric provider returns None (never fabricated).
        item = self._synthetic_item(
            {"expected": "yes", "valid_options": ["yes", "no"]}
        )
        adapter = StateResponseAdapter(system_state={"anything": 1})
        assert adapter(item) is None


class TestCalibratedBankFallbacks:
    def test_corrupt_calibration_file_falls_back_to_bank(self, tmp_path):
        config = _config(tmp_path)
        config.calibration_path.parent.mkdir(parents=True, exist_ok=True)
        config.calibration_path.write_text("{corrupt\n", encoding="utf-8")
        service = DashboardService(config)
        bank = service._calibrated_bank()
        committed = {i.id: (i.a, i.b, i.c) for i in get_item_bank()}
        assert {i.id: (i.a, i.b, i.c) for i in bank} == committed

    def test_partial_calibration_merges_per_item(self, tmp_path):
        config = _config(tmp_path)
        bank = get_item_bank()
        target, other = bank[0], bank[1]
        config.calibration_path.parent.mkdir(parents=True, exist_ok=True)
        config.calibration_path.write_text(
            json.dumps(
                {
                    "version": 1,
                    "model": "3PL",
                    "items": {target.id: {"a": 1.2, "b": 0.5, "c": 0.05}},
                }
            ),
            encoding="utf-8",
        )
        service = DashboardService(config)
        calibrated = {i.id: (i.a, i.b, i.c) for i in service._calibrated_bank()}
        assert calibrated[target.id] == (1.2, 0.5, 0.05)
        # Items without calibrated parameters keep their bank parameters.
        assert calibrated[other.id] == (other.a, other.b, other.c)


class TestAssessmentNullTolerance:
    def test_corrupt_corpus_falls_back_to_current_session(self, tmp_path):
        config = _config(tmp_path)
        config.test_battery_path.parent.mkdir(parents=True, exist_ok=True)
        # Valid header (save_session accepts and appends) + corrupt record
        # (load_sessions raises) — the corpus-read fallback at assessment
        # time degrades reliability instead of blocking the assessment.
        config.test_battery_path.write_text(
            json.dumps({"_version": 1, "created": "2026-12-17T00:00:00+00:00"})
            + "\n{corrupt record\n",
            encoding="utf-8",
        )
        service = DashboardService(config)
        profile = service.assess_agent(
            "agent-x", system_state={"objects": 8, "stability": 0.9}
        )
        assert len(profile.dimension_scores) == 11
        assert profile.session_id

    def test_all_error_responses_produce_no_dimension_scores(self, tmp_path):
        service = DashboardService(_config(tmp_path))

        def failing_provider(item):
            raise KeyError("no response for " + item.id)

        profile = service.assess_agent("agent-x", response_provider=failing_provider)
        # Fail-closed contract: an administration where every response errored
        # yields NO dimension assessments — nothing is fabricated, not even
        # prior-backed scores. The session itself is still persisted.
        assert profile.dimension_scores == {}
        assert profile.composite_score == 0.0
        assert profile.liveness_index == 0.0
        assert profile.session_id


class TestAssessmentsFileErrorPaths:
    def test_empty_file_yields_no_records(self, tmp_path):
        config = _config(tmp_path)
        config.data_dir.mkdir(parents=True, exist_ok=True)
        (config.data_dir / "assessments.jsonl").write_text("", encoding="utf-8")
        service = DashboardService(config)
        payload = service.get_dashboard_data("agent-x")
        assert payload == {"status": "no_assessment", "agent_id": "agent-x"}

    def test_corrupt_header_raises(self, tmp_path):
        config = _config(tmp_path)
        config.data_dir.mkdir(parents=True, exist_ok=True)
        (config.data_dir / "assessments.jsonl").write_text(
            "{corrupt\n", encoding="utf-8"
        )
        service = DashboardService(config)
        with pytest.raises(AssessmentFileError, match="corrupt header"):
            service.get_dashboard_data("agent-x")

    def test_version_mismatch_raises(self, tmp_path):
        config = _config(tmp_path)
        config.data_dir.mkdir(parents=True, exist_ok=True)
        (config.data_dir / "assessments.jsonl").write_text(
            json.dumps({"_version": 99, "created": "2026-12-17T00:00:00+00:00"})
            + "\n",
            encoding="utf-8",
        )
        service = DashboardService(config)
        with pytest.raises(AssessmentFileError, match="unsupported"):
            service.get_dashboard_data("agent-x")

    def test_corrupt_record_raises(self, tmp_path):
        config = _config(tmp_path)
        config.data_dir.mkdir(parents=True, exist_ok=True)
        (config.data_dir / "assessments.jsonl").write_text(
            json.dumps({"_version": 1, "created": "2026-12-17T00:00:00+00:00"})
            + "\n{bad record\n",
            encoding="utf-8",
        )
        service = DashboardService(config)
        with pytest.raises(AssessmentFileError, match="corrupt record"):
            service.get_dashboard_data("agent-x")
