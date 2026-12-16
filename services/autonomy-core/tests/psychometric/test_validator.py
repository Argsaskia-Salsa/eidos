"""5.6.8 — PsychometricValidator: T10.2 conditional execution + integration."""

from __future__ import annotations

import json

import pytest
from eidos_shared.types import PRERS_DIMENSIONS

from autonomy_core.psychometric import (
    FairnessResult,
    IRTResult,
    PsychometricValidator,
    ReliabilityResult,
    ValidityResult,
    build_item_matrix,
)


@pytest.fixture
def validator(default_config) -> PsychometricValidator:
    return PsychometricValidator(config=default_config)


class TestReliabilityAlwaysRuns:
    def test_ctt_present_without_flags(self, validator, make_records):
        records = make_records(n_participants=10, n_items=11)
        matrix, _ = build_item_matrix(records)
        report = validator.validate(records, matrix)
        assert report.reliability is not None
        assert report.reliability.n_participants == 10
        assert report.reliability.cronbach_alpha >= 0.0
        assert report.irt is None
        assert report.fairness.dif_results == []
        assert report.fairness.impact_ratio == 1.0
        assert not report.fairness.adverse_impact

    def test_report_is_json_safe(self, validator, make_records):
        records = make_records(n_participants=8, n_items=11)
        matrix, _ = build_item_matrix(records)
        payload = validator.validate(records, matrix).to_dict()
        json.dumps(payload)

    def test_timestamp_utc_aware(self, validator, make_records):
        records = make_records(n_participants=5, n_items=5)
        matrix, _ = build_item_matrix(records)
        report = validator.validate(records, matrix)
        assert "+00:00" in report.timestamp


class TestIRTGateT102:
    def test_flag_off_skips_even_with_enough_participants(self, validator, make_records):
        records = make_records(n_participants=50, n_items=5)
        matrix, _ = build_item_matrix(records)
        report = validator.validate(records, matrix, run_irt=False)
        assert report.irt is None

    def test_flag_on_but_below_minimum_skips(self, validator, make_records):
        records = make_records(n_participants=49, n_items=5)
        matrix, _ = build_item_matrix(records)
        report = validator.validate(records, matrix, run_irt=True)
        assert report.irt is None  # T10.2: 49 < 50

    def test_flag_on_at_minimum_runs(self, validator, make_records):
        records = make_records(n_participants=50, n_items=5)
        matrix, _ = build_item_matrix(records)
        report = validator.validate(records, matrix, run_irt=True)
        assert report.irt is not None
        assert report.irt.model == "2PL"

    def test_too_few_items_skips(self, validator, make_records):
        records = make_records(n_participants=50, n_items=3)
        matrix, _ = build_item_matrix(records)
        report = validator.validate(records, matrix, run_irt=True)
        assert report.irt is None  # needs >= 4 items

    def test_config_min_participants_override(self, make_records):
        from autonomy_core.psychometric import PsychometricConfig

        config = PsychometricConfig(irt_min_participants=5)
        validator = PsychometricValidator(config=config)
        records = make_records(n_participants=6, n_items=5)
        matrix, _ = build_item_matrix(records)
        report = validator.validate(records, matrix, run_irt=True)
        assert report.irt is not None

    def test_explicit_override_parameter(self, validator, make_records):
        records = make_records(n_participants=10, n_items=5)
        matrix, _ = build_item_matrix(records)
        report = validator.validate(
            records, matrix, run_irt=True, min_participants_for_irt=10
        )
        assert report.irt is not None


class TestDIFFairnessGateT102:
    def test_flag_off_skips(self, validator, make_records):
        records = make_records(n_participants=20, n_items=5)
        matrix, _ = build_item_matrix(records)
        report = validator.validate(records, matrix, run_dif=False)
        assert report.fairness.dif_results == []

    def test_groups_below_minimum_skip(self, validator, make_records):
        # 5 voices × 4 records each < 10
        records = make_records(n_participants=20, n_items=5)
        matrix, _ = build_item_matrix(records)
        report = validator.validate(records, matrix, run_dif=True)
        assert report.fairness.dif_results == []

    def test_groups_at_minimum_run(self, validator, make_records):
        # 2 voices × 10 records each == dif_min_group_size
        voices = ["a"] * 10 + ["b"] * 10
        records = make_records(n_participants=20, n_items=5, voices=voices)
        matrix, _ = build_item_matrix(records)
        report = validator.validate(records, matrix, run_dif=True)
        assert len(report.fairness.dif_results) == 5
        assert report.fairness.dif_analysis is not None
        assert "mantel_haenszel" in report.fairness.dif_analysis
        assert "logistic_regression" in report.fairness.dif_analysis

    def test_groups_one_below_minimum_skip(self, validator, make_records):
        voices = ["a"] * 10 + ["b"] * 9
        records = make_records(n_participants=19, n_items=5, voices=voices)
        matrix, _ = build_item_matrix(records)
        report = validator.validate(records, matrix, run_dif=True)
        assert report.fairness.dif_results == []

    def test_cutoff_forwarded_to_fairness(self, validator, make_records):
        # Port fix: source dropped the cutoff parameter; validate() must pass it
        voices = ["a"] * 10 + ["b"] * 10
        records = make_records(n_participants=20, n_items=5, voices=voices)
        matrix, _ = build_item_matrix(records)
        low = validator.validate(records, matrix, run_dif=True, cutoff=0.05)
        high = validator.validate(records, matrix, run_dif=True, cutoff=0.95)
        assert sum(low.fairness.pass_rate_by_group.values()) > sum(
            high.fairness.pass_rate_by_group.values()
        )


class TestStandardSettingConditional:
    def test_angoff_requires_expert_judgments(self, validator, make_records):
        records = make_records(n_participants=8, n_items=11)
        matrix, _ = build_item_matrix(records)
        report = validator.validate(records, matrix)
        assert report.standard_setting is None

    def test_angoff_runs_with_judgments(self, validator, make_records):
        records = make_records(n_participants=8, n_items=11)
        matrix, _ = build_item_matrix(records)
        report = validator.validate(
            records, matrix, expert_judgments={"PRER-1": 0.6, "PRER-2": 0.5}
        )
        assert report.standard_setting is not None
        assert report.standard_setting["angoff_cut_score"] == pytest.approx(0.55)
        assert "performance_levels" in report.standard_setting


class TestOverallScoreAndWeights:
    def test_overall_score_bounded(self, validator, make_records):
        records = make_records(n_participants=10, n_items=11)
        matrix, _ = build_item_matrix(records)
        report = validator.validate(records, matrix)
        assert 0.0 <= report.overall_score <= 1.0

    def test_weight_redistribution_without_components(self, validator, make_records):
        records = make_records(n_participants=6, n_items=11)
        matrix, _ = build_item_matrix(records)
        report = validator.validate(records, matrix)
        # No IRT, no fairness → reliability+validity carry more weight;
        # score must still be produced from real components
        assert report.irt is None
        assert report.fairness.dif_results == []
        assert 0.0 <= report.overall_score <= 1.0


class TestRecommendations:
    def test_low_alpha_triggers_recommendation(self, make_records):
        from autonomy_core.psychometric import PsychometricConfig

        config = PsychometricConfig(cronbach_alpha_min=0.99, mcdonald_omega_min=0.99)
        validator = PsychometricValidator(config=config)
        records = make_records(n_participants=10, n_items=11)
        matrix, _ = build_item_matrix(records)
        report = validator.validate(records, matrix)
        text = " ".join(report.recommendations)
        assert "internal consistency" in text or "omega" in text

    def test_all_good_when_indicators_pass(self, validator, make_records):
        records = make_records(n_participants=15, n_items=11)
        matrix, _ = build_item_matrix(records)
        report = validator.validate(records, matrix)
        assert any("acceptable ranges" in r or "Low" not in r for r in report.recommendations)

    def test_irt_misfit_recommendation_fires_when_irt_available(self, validator):
        # Port fix: validate() must forward has_irt to recommendations;
        # exercise _generate_recommendations directly with synthetic IRT.
        irt = IRTResult(
            model="2PL",
            item_parameters={"PRER-1": {"difficulty": 0.0, "discrimination": 1.0}},
            person_parameters={},
            test_information={},
            fit_statistics={
                "PRER-1": {"infit_mnsq": 1.6, "outfit_mnsq": 1.0},
            },
        )
        rel = ReliabilityResult(0.9, 0.9, 0.9)
        validity = ValidityResult({}, {}, {}, {})
        fairness = FairnessResult([], 1.0, False, {})
        recs = validator._generate_recommendations(
            rel, irt, validity, fairness, has_irt=True
        )
        assert any("Misfitting items" in r for r in recs)

    def test_irt_misfit_silent_when_irt_unavailable(self, validator):
        irt = IRTResult(
            model="2PL",
            item_parameters={},
            person_parameters={},
            test_information={},
            fit_statistics={"PRER-1": {"infit_mnsq": 1.6, "outfit_mnsq": 1.0}},
        )
        rel = ReliabilityResult(0.9, 0.9, 0.9)
        validity = ValidityResult({}, {}, {}, {})
        fairness = FairnessResult([], 1.0, False, {})
        recs = validator._generate_recommendations(
            rel, irt, validity, fairness, has_irt=False
        )
        assert not any("Misfitting items" in r for r in recs)

    def test_adverse_impact_recommendation(self, validator):
        rel = ReliabilityResult(0.9, 0.9, 0.9)
        validity = ValidityResult({}, {}, {}, {})
        from autonomy_core.psychometric import DIFResult

        fairness = FairnessResult(
            dif_results=[DIFResult("PRER-1", "uniform", 0.5, 0.01, True)],
            impact_ratio=0.5,
            adverse_impact=True,
            pass_rate_by_group={},
        )
        recs = validator._generate_recommendations(
            rel, None, validity, fairness, has_fairness=True
        )
        assert any("Adverse impact" in r for r in recs)
        assert any("Significant DIF items" in r for r in recs)


class TestRobustness:
    def test_ragged_records_do_not_crash_validator(self, validator, make_records):
        records = make_records(n_participants=8, n_items=11)
        for rec in records[:3]:
            rec.responses = rec.responses[:6]
        matrix, _ = build_item_matrix(records)
        report = validator.validate(records, matrix)
        assert report.reliability.n_items == 11

    def test_unknown_dimension_record_rejected_at_construction(self):
        from autonomy_core.psychometric import PRERSItemResponse

        with pytest.raises(ValueError):
            PRERSItemResponse(voice="v", dimension="PRER-42", score=0.5)

    def test_prers11_dimensions_supported(self, validator, make_records):
        records = make_records(n_participants=6, n_items=11)
        matrix, dims = build_item_matrix(records)
        assert dims == list(PRERS_DIMENSIONS)
        report = validator.validate(records, matrix)
        assert report.reliability.n_items == 11
