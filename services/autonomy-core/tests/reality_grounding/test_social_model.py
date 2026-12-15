"""Phase 4.3 — SocialModel (A↔O Grounding) tests (G2 gate).

Covers the acceptance criteria of task t_2533738c:
- Intent classification on known patterns (4.3.2)
- Outcome observation updates stats correctly (4.3.4, exponential smoothing)
- A↔O coupling quality prediction (4.3.3)
- PRER-2/PRER-6 modulation affects predictions (4.3.7)
- Intent reliability for RealityTest gating (4.3.5)
- Monitoring report (4.3.6)
- Persistence roundtrip + atomic snapshot (4.3.8, G1 §7)
- Config integration hook (Phase 4.1 thresholds.yaml)

Test layout follows REALITY_GROUNDING_TESTS_PLAN.md §4.3 (~80 tests target:
SocialModel 20, Intent Classification 20, Outcome Observation 15, A↔O
coupling 15, PRER-2/6 integration 10).
"""

from __future__ import annotations

import json
import os

import pytest
from eidos_shared.types import PRERS_DIMENSIONS, IntentType

from autonomy_core.governance.types import ActionPlan
from autonomy_core.social_model import (
    DEFAULT_ALPHA,
    DEFAULT_PRERS_MODULATION_GAIN,
    INTENT_PRIORS,
    PARTNER_TRUST_WEIGHT,
    SNAPSHOT_VERSION,
    IntentStats,
    SocialModel,
)

ALL_INTENTS = list(IntentType)


def make_plan(
    action_type: str = "", description: str = "", tool_name: str = "", **kwargs
) -> ActionPlan:
    """Build a minimal ActionPlan for classification tests."""
    return ActionPlan(
        action_id=kwargs.pop("action_id", "test-action"),
        action_type=action_type,
        coupling_type=kwargs.pop("coupling_type", "tactical_A_W"),
        tool_name=tool_name,
        description=description,
        **kwargs,
    )


@pytest.fixture
def model(tmp_path) -> SocialModel:
    """Fresh SocialModel with an isolated snapshot dir (G1 §7 convention)."""
    return SocialModel(state_dir=tmp_path, session_id="test")


class _FakeConfig:
    """Minimal config stub exposing load_thresholds()."""

    def __init__(self, thresholds):
        self._thresholds = thresholds

    def load_thresholds(self):
        return self._thresholds


# ============================================================================
# IntentType taxonomy (eidos_shared.types — G1 §274 single source)
# ============================================================================


class TestIntentTypeTaxonomy:
    def test_all_seven_card_intents_present(self):
        values = {intent.value for intent in IntentType}
        assert values == {
            "coordinate", "request", "inform", "delegate",
            "negotiate", "social_bond", "unknown",
        }

    def test_member_count(self):
        assert len(IntentType) == 7

    def test_value_roundtrip(self):
        for intent in ALL_INTENTS:
            assert IntentType(intent.value) is intent

    def test_string_enum_behavior(self):
        assert IntentType.COORDINATE == "coordinate"
        assert isinstance(IntentType.SOCIAL_BOND, str)

    def test_prers_dimensions_single_source(self):
        # G1 §274: 11 dimensions, PRER-2/PRER-6 are the A↔O modulation dims.
        assert len(PRERS_DIMENSIONS) == 11
        assert PRERS_DIMENSIONS[1] == "PRER-2"
        assert PRERS_DIMENSIONS[5] == "PRER-6"


# ============================================================================
# 4.3.2 — Intent classification (test_intent_classification.py lane)
# ============================================================================


class TestIntentClassification:
    def test_coordinate_from_action_type(self, model):
        plan = make_plan(action_type="coordinate_meeting")
        assert model.classify_intent(plan) == IntentType.COORDINATE

    def test_request_from_action_type(self, model):
        plan = make_plan(action_type="request_resource")
        assert model.classify_intent(plan) == IntentType.REQUEST

    def test_inform_from_action_type(self, model):
        plan = make_plan(action_type="inform_user")
        assert model.classify_intent(plan) == IntentType.INFORM

    def test_delegate_from_action_type(self, model):
        plan = make_plan(action_type="delegate_task")
        assert model.classify_intent(plan) == IntentType.DELEGATE

    def test_negotiate_from_action_type(self, model):
        plan = make_plan(action_type="negotiate_terms")
        assert model.classify_intent(plan) == IntentType.NEGOTIATE

    def test_social_bond_from_action_type(self, model):
        plan = make_plan(action_type="greet_user")
        assert model.classify_intent(plan) == IntentType.SOCIAL_BOND

    def test_coordinate_from_description(self, model):
        plan = make_plan(action_type="chat", description="Let's synchronize our sprint plans")
        assert model.classify_intent(plan) == IntentType.COORDINATE

    def test_request_from_description(self, model):
        plan = make_plan(action_type="chat", description="Could you fetch the build log?")
        assert model.classify_intent(plan) == IntentType.REQUEST

    def test_inform_from_description(self, model):
        plan = make_plan(action_type="chat", description="Reporting the build status now")
        assert model.classify_intent(plan) == IntentType.INFORM

    def test_negotiate_from_description(self, model):
        plan = make_plan(action_type="chat", description="Time to compromise on the deadline")
        assert model.classify_intent(plan) == IntentType.NEGOTIATE

    def test_social_bond_from_description(self, model):
        plan = make_plan(action_type="chat", description="Thanks for all your support!")
        assert model.classify_intent(plan) == IntentType.SOCIAL_BOND

    def test_delegate_from_tool_name(self, model):
        plan = make_plan(action_type="send", tool_name="task_delegate")
        assert model.classify_intent(plan) == IntentType.DELEGATE

    def test_metadata_override_wins(self, model):
        plan = make_plan(action_type="coordinate_everything", metadata={"intent": "negotiate"})
        assert model.classify_intent(plan) == IntentType.NEGOTIATE

    def test_metadata_override_case_insensitive(self, model):
        plan = make_plan(action_type="chat", metadata={"intent": "Social_Bond"})
        assert model.classify_intent(plan) == IntentType.SOCIAL_BOND

    def test_invalid_metadata_label_falls_through_to_keywords(self, model):
        plan = make_plan(action_type="coordinate_meeting", metadata={"intent": "nonsense"})
        assert model.classify_intent(plan) == IntentType.COORDINATE

    def test_none_plan_is_unknown(self, model):
        assert model.classify_intent(None) == IntentType.UNKNOWN

    def test_irrelevant_plan_is_unknown(self, model):
        plan = make_plan(action_type="compute", description="Run the numerical integration")
        assert model.classify_intent(plan) == IntentType.UNKNOWN

    def test_mapping_input(self, model):
        plan = {"action_type": "request_data", "description": "please fetch the log"}
        assert model.classify_intent(plan) == IntentType.REQUEST

    def test_separator_normalization_hyphen(self, model):
        plan = make_plan(action_type="task-delegate")
        assert model.classify_intent(plan) == IntentType.DELEGATE

    def test_separator_normalization_dot(self, model):
        plan = make_plan(action_type="hand.off.protocol")
        assert model.classify_intent(plan) == IntentType.DELEGATE

    def test_word_boundary_no_false_positive(self, model):
        # "informant" must NOT match the "inform" keyword.
        plan = make_plan(action_type="informant_check")
        assert model.classify_intent(plan) == IntentType.UNKNOWN

    def test_tie_break_prefers_specific_intent(self, model):
        # DELEGATE (1 hit) vs INFORM (1 hit) → specificity order wins.
        plan = make_plan(action_type="chat", description="delegate the report")
        assert model.classify_intent(plan) == IntentType.DELEGATE

    def test_multi_hit_beats_single_hit(self, model):
        plan = make_plan(
            action_type="chat",
            description="coordinate and synchronize the meeting; someone ask a question",
        )
        assert model.classify_intent(plan) == IntentType.COORDINATE

    def test_params_are_not_scanned(self, model):
        # Arbitrary param payloads must not leak into classification.
        plan = make_plan(action_type="chat", params={"note": "negotiate everything"})
        assert model.classify_intent(plan) == IntentType.UNKNOWN

    def test_non_plan_input_raises_type_error(self, model):
        with pytest.raises(TypeError):
            model.classify_intent(42)


# ============================================================================
# 4.3.4 — Outcome observation (test_outcome_observation.py lane)
# ============================================================================


class TestOutcomeObservation:
    def test_first_observation_seeds_from_prior(self, model):
        stats = model.observe_outcome(IntentType.REQUEST, True)
        expected = DEFAULT_ALPHA * 1.0 + (1 - DEFAULT_ALPHA) * INTENT_PRIORS[IntentType.REQUEST]
        assert stats.ewma_rate == pytest.approx(expected)
        assert stats.total_count == 1
        assert stats.success_count == 1
        assert stats.failure_count == 0

    def test_ewma_math_over_sequence(self, model):
        for outcome in (True, False, True, True, False):
            model.observe_outcome(IntentType.NEGOTIATE, outcome)
        stats = model.intent_success_rates[IntentType.NEGOTIATE]
        rate = INTENT_PRIORS[IntentType.NEGOTIATE]
        for outcome in (True, False, True, True, False):
            rate = DEFAULT_ALPHA * float(outcome) + (1 - DEFAULT_ALPHA) * rate
        assert stats.ewma_rate == pytest.approx(rate)

    def test_counts_tracked(self, model):
        model.observe_outcome(IntentType.INFORM, True)
        model.observe_outcome(IntentType.INFORM, True)
        model.observe_outcome(IntentType.INFORM, False)
        stats = model.intent_success_rates[IntentType.INFORM]
        assert (stats.success_count, stats.failure_count, stats.total_count) == (2, 1, 3)

    def test_failure_lowers_rate(self, model):
        before = model.predict_coupling_quality(IntentType.COORDINATE)
        model.observe_outcome(IntentType.COORDINATE, False)
        after = model.predict_coupling_quality(IntentType.COORDINATE)
        assert after < before

    def test_none_outcome_is_noop(self, model):
        assert model.observe_outcome(IntentType.REQUEST, None) is None
        assert len(model.intent_success_rates) == 0
        model.observe_outcome(IntentType.REQUEST, True)
        snapshot = model.intent_success_rates[IntentType.REQUEST].to_dict()
        assert model.observe_outcome(IntentType.REQUEST, None).to_dict() == snapshot

    def test_string_outcomes(self, model):
        assert model.observe_outcome(IntentType.REQUEST, "success").last_outcome is True
        assert model.observe_outcome(IntentType.REQUEST, "ERROR").last_outcome is False
        assert model.observe_outcome(IntentType.REQUEST, "ok").last_outcome is True
        assert model.observe_outcome(IntentType.REQUEST, "denied").last_outcome is False

    def test_dict_outcome_success_key(self, model):
        stats = model.observe_outcome(IntentType.REQUEST, {"success": True})
        assert stats.last_outcome is True

    def test_dict_outcome_missing_key_fail_closed(self, model):
        stats = model.observe_outcome(IntentType.REQUEST, {"detail": "no flag"})
        assert stats.last_outcome is False
        assert stats.failure_count == 1

    def test_int_outcome_zero_one(self, model):
        assert model.observe_outcome(IntentType.REQUEST, 1).last_outcome is True
        assert model.observe_outcome(IntentType.REQUEST, 0).last_outcome is False

    def test_unrecognized_outcome_raises(self, model):
        with pytest.raises(ValueError):
            model.observe_outcome(IntentType.REQUEST, "maybe")
        with pytest.raises(ValueError):
            model.observe_outcome(IntentType.REQUEST, 2.5)

    def test_metadata_stored_as_copy(self, model):
        meta = {"interaction_id": "i-1"}
        stats = model.observe_outcome(IntentType.REQUEST, True, metadata=meta)
        meta["interaction_id"] = "mutated"
        assert stats.last_metadata == {"interaction_id": "i-1"}

    def test_invalid_metadata_raises(self, model):
        with pytest.raises(TypeError):
            model.observe_outcome(IntentType.REQUEST, True, metadata="not-a-mapping")

    def test_invalid_intent_raises(self, model):
        with pytest.raises(ValueError):
            model.observe_outcome("not_an_intent", True)
        with pytest.raises(ValueError):
            model.observe_outcome(None, True)

    def test_prediction_and_actual_recorded_for_ao_error(self, model):
        stats = model.observe_outcome(IntentType.REQUEST, True)
        assert stats.last_prediction is not None
        assert stats.last_actual == 1.0
        assert 0.0 <= abs(stats.last_prediction - stats.last_actual) <= 1.0

    def test_unknown_intent_tracked_separately(self, model):
        model.observe_outcome(IntentType.UNKNOWN, False)
        model.observe_outcome(IntentType.REQUEST, True)
        assert len(model.intent_success_rates) == 2
        assert model.intent_success_rates[IntentType.UNKNOWN].failure_count == 1

    def test_string_intent_coercion(self, model):
        stats = model.observe_outcome("social_bond", True)
        assert stats.intent_type is IntentType.SOCIAL_BOND


# ============================================================================
# 4.3.3 — A↔O coupling quality prediction (test_ao_coupling.py lane)
# ============================================================================


class TestCouplingQualityPrediction:
    def test_zero_history_returns_prior(self, model):
        assert model.predict_coupling_quality(IntentType.COORDINATE) == \
            INTENT_PRIORS[IntentType.COORDINATE]
        assert model.predict_coupling_quality(IntentType.UNKNOWN) == 0.5

    def test_default_prers_factor_is_neutral(self, model):
        # Without a profile the modulation factor is 1.0 → prediction == reliability.
        assert model.get_prers_modulation()["factor"] == pytest.approx(1.0)
        assert model.predict_coupling_quality(IntentType.REQUEST) == pytest.approx(
            model.get_intent_reliability(IntentType.REQUEST)
        )

    def test_history_moves_prediction_toward_ewma(self, model):
        for _ in range(5):
            model.observe_outcome(IntentType.NEGOTIATE, False)
        pred = model.predict_coupling_quality(IntentType.NEGOTIATE)
        stats = model.intent_success_rates[IntentType.NEGOTIATE]
        assert pred < INTENT_PRIORS[IntentType.NEGOTIATE]
        # Confidence weight w = 5/15 → strictly between prior and ewma.
        weight = stats.total_count / (stats.total_count + model.confidence_samples)
        expected = weight * stats.ewma_rate + (1 - weight) * INTENT_PRIORS[IntentType.NEGOTIATE]
        assert pred == pytest.approx(expected)

    def test_prediction_converges_with_more_history(self, model):
        for _ in range(50):
            model.observe_outcome(IntentType.INFORM, True)
        pred = model.predict_coupling_quality(IntentType.INFORM)
        stats = model.intent_success_rates[IntentType.INFORM]
        weight = stats.total_count / (stats.total_count + model.confidence_samples)
        expected = weight * stats.ewma_rate + (1 - weight) * INTENT_PRIORS[IntentType.INFORM]
        assert pred == pytest.approx(expected, abs=0.02)

    def test_context_penalties_only_lower(self, model):
        base = model.predict_coupling_quality(IntentType.REQUEST)
        penalized = model.predict_coupling_quality(IntentType.REQUEST, {"ambiguity": 1.0})
        assert penalized == pytest.approx(base - 0.15)
        assert penalized < base

    def test_all_context_weights_apply(self, model):
        base = model.predict_coupling_quality(IntentType.REQUEST)
        penalized = model.predict_coupling_quality(
            IntentType.REQUEST, {"ambiguity": 1.0, "urgency": 1.0, "novelty": 1.0}
        )
        assert penalized == pytest.approx(base - 0.35)

    def test_out_of_range_context_values_clamped(self, model):
        base = model.predict_coupling_quality(IntentType.REQUEST)
        clamped = model.predict_coupling_quality(IntentType.REQUEST, {"ambiguity": 5.0})
        assert clamped == pytest.approx(base - 0.15)

    def test_non_numeric_context_ignored(self, model):
        base = model.predict_coupling_quality(IntentType.REQUEST)
        same = model.predict_coupling_quality(IntentType.REQUEST, {"ambiguity": "high", "x": None})
        assert same == pytest.approx(base)

    def test_non_mapping_context_raises(self, model):
        with pytest.raises(TypeError):
            model.predict_coupling_quality(IntentType.REQUEST, "complex")

    def test_partner_reliability_raises_prediction(self, model):
        for _ in range(5):
            model.observe_outcome(IntentType.REQUEST, True)
        base = model.predict_coupling_quality(IntentType.REQUEST)
        boosted = model.predict_coupling_quality(
            IntentType.REQUEST, {"partner_reliability": 1.0}
        )
        assert boosted > base

    def test_partner_reliability_lowers_prediction(self, model):
        for _ in range(5):
            model.observe_outcome(IntentType.REQUEST, True)
        base = model.predict_coupling_quality(IntentType.REQUEST)
        lowered = model.predict_coupling_quality(
            IntentType.REQUEST, {"partner_reliability": 0.0}
        )
        assert lowered < base

    def test_partner_blend_weight(self, model):
        model.observe_outcome(IntentType.REQUEST, True)
        base = model.predict_coupling_quality(IntentType.REQUEST)
        blended = model.predict_coupling_quality(
            IntentType.REQUEST, {"partner_reliability": 0.5}
        )
        expected = (1 - PARTNER_TRUST_WEIGHT) * base + PARTNER_TRUST_WEIGHT * 0.5
        assert blended == pytest.approx(expected)

    def test_prediction_always_within_unit_interval(self, model):
        model.observe_outcome(IntentType.NEGOTIATE, False)
        model.observe_outcome(IntentType.NEGOTIATE, False)
        for context in (None, {"ambiguity": 1.0, "urgency": 1.0, "novelty": 1.0},
                        {"partner_reliability": 1.0}):
            pred = model.predict_coupling_quality(IntentType.NEGOTIATE, context)
            assert 0.0 <= pred <= 1.0

    def test_invalid_intent_raises(self, model):
        with pytest.raises(ValueError):
            model.predict_coupling_quality("bogus")


# ============================================================================
# 4.3.7 — PRER-2 / PRER-6 modulation (test_prer2_6_integration.py lane)
# ============================================================================


class TestPRERSModulation:
    def test_default_profile_neutral(self, model):
        modulation = model.get_prers_modulation()
        assert modulation["PRER-2"] == 0.5
        assert modulation["PRER-6"] == 0.5
        assert modulation["average"] == pytest.approx(0.5)
        assert modulation["factor"] == pytest.approx(1.0)

    def test_high_profile_raises_factor(self, model):
        model.update_prers({"PRER-2": 1.0, "PRER-6": 1.0})
        assert model.get_prers_modulation()["factor"] == pytest.approx(
            1.0 + DEFAULT_PRERS_MODULATION_GAIN * 0.5
        )

    def test_low_profile_lowers_factor(self, model):
        model.update_prers({"PRER-2": 0.0, "PRER-6": 0.0})
        assert model.get_prers_modulation()["factor"] == pytest.approx(
            1.0 - DEFAULT_PRERS_MODULATION_GAIN * 0.5
        )

    def test_high_profile_raises_prediction(self, tmp_path):
        base_model = SocialModel(state_dir=tmp_path)
        high_model = SocialModel(state_dir=tmp_path, prers_profile={"PRER-2": 1.0, "PRER-6": 1.0})
        assert high_model.predict_coupling_quality(IntentType.REQUEST) > \
            base_model.predict_coupling_quality(IntentType.REQUEST)

    def test_low_profile_lowers_prediction(self, tmp_path):
        base_model = SocialModel(state_dir=tmp_path)
        low_model = SocialModel(state_dir=tmp_path, prers_profile={"PRER-2": 0.0, "PRER-6": 0.0})
        assert low_model.predict_coupling_quality(IntentType.REQUEST) < \
            base_model.predict_coupling_quality(IntentType.REQUEST)

    def test_single_dimension_partial_modulation(self, model):
        model.update_prers({"PRER-2": 1.0})  # PRER-6 stays at neutral 0.5
        assert model.get_prers_modulation()["average"] == pytest.approx(0.75)
        assert model.get_prers_modulation()["factor"] == pytest.approx(1.125)

    def test_modulation_clamped_to_unit_interval(self, tmp_path):
        # High prior (0.85 INFORM) + max factor must not exceed 1.0.
        model = SocialModel(state_dir=tmp_path, prers_profile={"PRER-2": 1.0, "PRER-6": 1.0})
        assert model.predict_coupling_quality(IntentType.INFORM) <= 1.0

    def test_other_dimensions_do_not_modulate(self, model):
        model.update_prers({"PRER-9": 1.0, "PRER-11": 0.0})
        assert model.get_prers_modulation()["factor"] == pytest.approx(1.0)

    def test_update_prers_merge_semantics(self, model):
        model.update_prers({"PRER-2": 0.9, "PRER-6": 0.2})
        model.update_prers({"PRER-6": 0.8})
        assert model.prers_profile == {"PRER-2": 0.9, "PRER-6": 0.8}

    def test_update_prers_unknown_dimension_raises(self, model):
        with pytest.raises(ValueError):
            model.update_prers({"PRER-99": 0.5})

    def test_update_prers_invalid_score_raises(self, model):
        with pytest.raises(ValueError):
            model.update_prers({"PRER-2": 1.5})
        with pytest.raises(ValueError):
            model.update_prers({"PRER-2": "high"})
        with pytest.raises(ValueError):
            model.update_prers({"PRER-2": True})

    def test_update_prers_non_mapping_raises(self, model):
        with pytest.raises(TypeError):
            model.update_prers([("PRER-2", 0.5)])

    def test_constructor_profile_validated(self, tmp_path):
        with pytest.raises(ValueError):
            SocialModel(state_dir=tmp_path, prers_profile={"NOT_A_DIM": 0.5})

    def test_gain_parameter_controls_range(self, tmp_path):
        model = SocialModel(state_dir=tmp_path, prers_modulation_gain=1.0)
        model.update_prers({"PRER-2": 1.0, "PRER-6": 1.0})
        assert model.get_prers_modulation()["factor"] == pytest.approx(1.5)

    def test_invalid_gain_raises(self, tmp_path):
        with pytest.raises(ValueError):
            SocialModel(state_dir=tmp_path, prers_modulation_gain=0.0)
        with pytest.raises(ValueError):
            SocialModel(state_dir=tmp_path, prers_modulation_gain=1.5)

    def test_report_contains_prers_breakdown(self, model):
        model.update_prers({"PRER-2": 0.7, "PRER-6": 0.3})
        modulation = model.get_social_coupling_report()["prers_modulation"]
        assert modulation["PRER-2"] == 0.7
        assert modulation["PRER-6"] == 0.3
        assert modulation["factor"] == pytest.approx(1.0)  # average 0.5 → neutral


# ============================================================================
# 4.3.5 — Intent reliability for RealityTest gating
# ============================================================================


class TestIntentReliability:
    def test_zero_history_returns_prior(self, model):
        assert model.get_intent_reliability(IntentType.COORDINATE) == \
            INTENT_PRIORS[IntentType.COORDINATE]
        assert model.get_intent_reliability(IntentType.UNKNOWN) == 0.5

    def test_confidence_weighting_single_observation(self, model):
        model.observe_outcome(IntentType.REQUEST, True)
        stats = model.intent_success_rates[IntentType.REQUEST]
        weight = 1 / (1 + model.confidence_samples)
        expected = weight * stats.ewma_rate + (1 - weight) * INTENT_PRIORS[IntentType.REQUEST]
        assert model.get_intent_reliability(IntentType.REQUEST) == pytest.approx(expected)

    def test_reliability_converges_to_ewma(self, model):
        for _ in range(100):
            model.observe_outcome(IntentType.NEGOTIATE, True)
        stats = model.intent_success_rates[IntentType.NEGOTIATE]
        weight = stats.total_count / (stats.total_count + model.confidence_samples)
        expected = weight * stats.ewma_rate + (1 - weight) * INTENT_PRIORS[IntentType.NEGOTIATE]
        assert model.get_intent_reliability(IntentType.NEGOTIATE) == \
            pytest.approx(expected, abs=0.01)

    def test_repeated_failures_yield_low_reliability(self, model):
        for _ in range(20):
            model.observe_outcome(IntentType.NEGOTIATE, False)
        assert model.get_intent_reliability(IntentType.NEGOTIATE) < 0.3

    def test_reliability_within_unit_interval(self, model):
        for intent in ALL_INTENTS:
            assert 0.0 <= model.get_intent_reliability(intent) <= 1.0

    def test_invalid_intent_raises(self, model):
        with pytest.raises(ValueError):
            model.get_intent_reliability("nope")

    def test_custom_confidence_samples_changes_weighting(self, tmp_path):
        model = SocialModel(state_dir=tmp_path, confidence_samples=2)
        model.observe_outcome(IntentType.REQUEST, False)
        stats = model.intent_success_rates[IntentType.REQUEST]
        weight = 1 / (1 + 2)
        expected = weight * stats.ewma_rate + (1 - weight) * INTENT_PRIORS[IntentType.REQUEST]
        assert model.get_intent_reliability(IntentType.REQUEST) == pytest.approx(expected)


# ============================================================================
# 4.3.6 — Social coupling report
# ============================================================================


class TestSocialCouplingReport:
    def test_empty_report_structure(self, model):
        report = model.get_social_coupling_report()
        assert report["intent_types_tracked"] == 0
        assert report["total_observations"] == 0
        assert report["overall_raw_rate"] is None
        assert report["mean_reliability"] is None
        assert report["mean_ao_error"] is None
        assert report["intents"] == {}
        assert report["least_reliable"] == []
        assert "generated_at" in report and "prers_modulation" in report

    def test_aggregates_after_observations(self, model):
        for _ in range(3):
            model.observe_outcome(IntentType.REQUEST, True)
        model.observe_outcome(IntentType.REQUEST, False)
        report = model.get_social_coupling_report()
        assert report["intent_types_tracked"] == 1
        assert report["total_observations"] == 4
        assert report["total_successes"] == 3
        assert report["overall_raw_rate"] == pytest.approx(0.75)

    def test_per_intent_entry_fields(self, model):
        model.observe_outcome(IntentType.INFORM, True, metadata={"src": "tick"})
        entry = model.get_social_coupling_report()["intents"]["inform"]
        for key in ("success_count", "failure_count", "total_count", "raw_rate",
                    "ewma_rate", "reliability", "prior", "last_outcome",
                    "last_prediction", "last_actual", "ao_error", "last_metadata",
                    "last_updated"):
            assert key in entry
        assert entry["last_metadata"] == {"src": "tick"}
        assert entry["ao_error"] == pytest.approx(abs(entry["last_prediction"] - 1.0))

    def test_least_reliable_sorted_ascending(self, model):
        for _ in range(5):
            model.observe_outcome(IntentType.NEGOTIATE, False)
        for _ in range(5):
            model.observe_outcome(IntentType.INFORM, True)
        for _ in range(5):
            model.observe_outcome(IntentType.REQUEST, True)
        least = model.get_social_coupling_report()["least_reliable"]
        reliabilities = [entry["reliability"] for entry in least]
        assert reliabilities == sorted(reliabilities)
        assert least[0]["intent"] == "negotiate"

    def test_least_reliable_capped_at_three(self, model):
        for i, intent in enumerate((IntentType.NEGOTIATE, IntentType.REQUEST,
                                    IntentType.INFORM, IntentType.COORDINATE)):
            for _ in range(3):
                model.observe_outcome(intent, i % 2 == 0)
        least = model.get_social_coupling_report()["least_reliable"]
        assert len(least) == 3

    def test_mean_ao_error_computed(self, model):
        model.observe_outcome(IntentType.REQUEST, True)
        report = model.get_social_coupling_report()
        assert report["mean_ao_error"] == pytest.approx(
            abs(model.intent_success_rates[IntentType.REQUEST].last_prediction - 1.0)
        )

    def test_report_is_json_serializable(self, model):
        model.observe_outcome(IntentType.SOCIAL_BOND, True, metadata={"voice": "pixie"})
        payload = json.dumps(model.get_social_coupling_report())
        assert "social_bond" in payload


# ============================================================================
# 4.3.8 — Persistence (G1 §7 Atomic Snapshot)
# ============================================================================


class TestPersistence:
    def test_save_state_returns_metadata(self, model):
        model.observe_outcome(IntentType.REQUEST, True)
        result = model.save_state()
        assert result["path"].endswith("snapshot_test.json")
        assert result["intent_types_tracked"] == 1
        assert "written_at" in result
        assert os.path.exists(result["path"])

    def test_roundtrip_restores_stats(self, model):
        for _ in range(4):
            model.observe_outcome(IntentType.COORDINATE, True)
        model.observe_outcome(IntentType.NEGOTIATE, False, metadata={"round": 2})
        model.save_state()

        restored = SocialModel(state_dir=model._state_dir, session_id="test")
        assert restored.load_state() is True
        assert restored.load_error is None
        assert restored.intent_success_rates.keys() == model.intent_success_rates.keys()
        for intent in model.intent_success_rates:
            assert restored.intent_success_rates[intent].to_dict() == \
                model.intent_success_rates[intent].to_dict()

    def test_roundtrip_restores_config_fields(self, tmp_path):
        model = SocialModel(
            state_dir=tmp_path,
            alpha=0.25,
            confidence_samples=7,
            prers_modulation_gain=0.8,
            prers_profile={"PRER-2": 0.9, "PRER-6": 0.4},
        )
        model.observe_outcome(IntentType.REQUEST, True)
        model.save_state()

        restored = SocialModel(state_dir=tmp_path)
        assert restored.load_state() is True
        assert restored.alpha == 0.25
        assert restored.confidence_samples == 7
        assert restored.prers_modulation_gain == 0.8
        assert restored.prers_profile == {"PRER-2": 0.9, "PRER-6": 0.4}

    def test_roundtrip_preserves_reliability(self, model):
        for _ in range(6):
            model.observe_outcome(IntentType.REQUEST, True)
        before = model.get_intent_reliability(IntentType.REQUEST)
        model.save_state()
        restored = SocialModel(state_dir=model._state_dir, session_id="test")
        restored.load_state()
        assert restored.get_intent_reliability(IntentType.REQUEST) == pytest.approx(before)

    def test_foreign_sections_preserved(self, model):
        model.save_state()
        # Simulate another reality-grounding module writing its section.
        with open(model._state_dir / "snapshot_test.json", encoding="utf-8") as handle:
            snapshot = json.load(handle)
        snapshot["reality_testing"] = {"tool_success_rates": {"terminal": {}}}
        snapshot["soul_manager"] = {"signature": [0.5] * 11}
        with open(model._state_dir / "snapshot_test.json", "w", encoding="utf-8") as handle:
            json.dump(snapshot, handle)

        model.observe_outcome(IntentType.REQUEST, True)
        model.save_state()
        with open(model._state_dir / "snapshot_test.json", encoding="utf-8") as handle:
            merged = json.load(handle)
        assert "reality_testing" in merged
        assert "soul_manager" in merged
        assert merged["social_model"]["intent_success_rates"]["request"]["total_count"] == 1

    def test_snapshot_envelope_keys(self, model):
        model.save_state()
        with open(model._state_dir / "snapshot_test.json", encoding="utf-8") as handle:
            snapshot = json.load(handle)
        assert snapshot["session_id"] == "test"
        assert isinstance(snapshot["timestamp"], float)
        assert snapshot["social_model"]["version"] == SNAPSHOT_VERSION
        assert "saved_at" in snapshot["social_model"]

    def test_atomic_write_leaves_no_temp_files(self, model):
        model.save_state()
        leftovers = list(model._state_dir.glob(".snapshot_*.tmp"))
        assert leftovers == []

    def test_missing_snapshot_fail_soft(self, tmp_path):
        model = SocialModel(state_dir=tmp_path, session_id="absent")
        assert model.load_state() is False
        assert "no snapshot found" in model.load_error

    def test_corrupt_snapshot_fail_soft(self, model):
        model._state_dir.mkdir(parents=True, exist_ok=True)
        (model._state_dir / "snapshot_test.json").write_text("{not json!!", encoding="utf-8")
        assert model.load_state() is False
        assert "unreadable" in model.load_error
        assert len(model.intent_success_rates) == 0

    def test_missing_section_fail_soft(self, tmp_path):
        (tmp_path / "snapshot_test.json").write_text('{"session_id": "x"}', encoding="utf-8")
        model = SocialModel(state_dir=tmp_path, session_id="test")
        assert model.load_state() is False
        assert "no social_model section" in model.load_error

    def test_invalid_stats_fail_soft_state_untouched(self, model):
        model.observe_outcome(IntentType.REQUEST, True)
        before = model.intent_success_rates[IntentType.REQUEST].to_dict()
        with open(model._state_dir / "snapshot_test.json", "w", encoding="utf-8") as handle:
            json.dump({"social_model": {"intent_success_rates": {
                "request": {"intent_type": "request", "success_count": -3,
                            "failure_count": 0, "total_count": 1},
            }}}, handle)
        assert model.load_state() is False
        assert "invalid" in model.load_error
        assert model.intent_success_rates[IntentType.REQUEST].to_dict() == before

    def test_invalid_prers_profile_fail_soft(self, model):
        model.observe_outcome(IntentType.REQUEST, True)
        model.update_prers({"PRER-2": 0.9})
        before = model.to_dict()
        with open(model._state_dir / "snapshot_test.json", "w", encoding="utf-8") as handle:
            json.dump({"social_model": {"intent_success_rates": {},
                                        "alpha": 0.9,
                                        "prers_profile": {"PRER-99": 0.5}}}, handle)
        assert model.load_state() is False
        assert "prers_profile invalid" in model.load_error
        # Fail-soft contract: a rejected snapshot leaves state untouched —
        # not even alpha/intents committed before the profile check failed.
        assert model.to_dict() == before
        assert model.alpha == DEFAULT_ALPHA

    def test_explicit_path_takes_precedence(self, model, tmp_path):
        other_dir = tmp_path / "other"
        other = SocialModel(state_dir=other_dir, session_id="test")
        other.observe_outcome(IntentType.INFORM, True)
        other.save_state()
        model.load_state(path=other_dir / "snapshot_test.json")
        assert IntentType.INFORM in model.intent_success_rates

    def test_latest_snapshot_fallback(self, model):
        old = SocialModel(state_dir=model._state_dir, session_id="old")
        old.observe_outcome(IntentType.REQUEST, True)
        old.save_state(path=model._state_dir / "snapshot_old.json")
        newer = SocialModel(state_dir=model._state_dir, session_id="new")
        newer.observe_outcome(IntentType.INFORM, True)
        newer.save_state(path=model._state_dir / "snapshot_new.json")
        os.utime(model._state_dir / "snapshot_old.json", (1000000000, 1000000000))

        fresh = SocialModel(state_dir=model._state_dir, session_id="no-such-session")
        assert fresh.load_state() is True
        # Newest snapshot (snapshot_new.json) wins over the session default.
        assert IntentType.INFORM in fresh.intent_success_rates

    def test_to_dict_from_dict_roundtrip(self, model):
        for _ in range(3):
            model.observe_outcome(IntentType.DELEGATE, True)
        model.update_prers({"PRER-6": 0.6})
        exported = model.to_dict()
        restored = SocialModel.from_dict(exported, state_dir=model._state_dir)
        assert restored.intent_success_rates[IntentType.DELEGATE].total_count == 3
        assert restored.prers_profile == {"PRER-6": 0.6}
        assert restored.alpha == model.alpha

    def test_from_dict_rejects_bad_rates(self, model):
        with pytest.raises(ValueError):
            SocialModel.from_dict({"intent_success_rates": "nope"})
        with pytest.raises(ValueError):
            SocialModel.from_dict({"intent_success_rates": {"request": "nope"}})
        with pytest.raises(ValueError):
            SocialModel.from_dict({"intent_success_rates": {
                "request": {"intent_type": "inform", "success_count": 0,
                            "failure_count": 0, "total_count": 0},
            }})

    def test_hindsight_payload_prepared(self, model):
        for _ in range(2):
            model.observe_outcome(IntentType.REQUEST, True)
        result = model.save_state()
        hindsight = result["hindsight"]
        assert hindsight is not None
        assert "Social Model Snapshot" in hindsight["content"]
        assert "request" in hindsight["content"].lower()
        assert "social_model" in hindsight["tags"]
        assert hindsight["context"] == "social_model"
        assert model._hindsight_content == hindsight["content"]


# ============================================================================
# Config integration (Phase 4.1 — thresholds.yaml hook)
# ============================================================================


class TestConfigIntegration:
    def test_section_overrides_defaults(self, tmp_path):
        config = _FakeConfig({"social_model": {
            "alpha": 0.3,
            "confidence_samples": 4,
            "intent_priors": {"negotiate": 0.9},
            "context_weights": {"ambiguity": 0.5},
            "prers_modulation_gain": 0.2,
        }})
        model = SocialModel(state_dir=tmp_path, config=config)
        assert model.alpha == 0.3
        assert model.confidence_samples == 4
        assert model.priors[IntentType.NEGOTIATE] == 0.9
        assert model.context_weights["ambiguity"] == 0.5
        assert model.prers_modulation_gain == 0.2
        assert model.config_warnings == []

    def test_invalid_section_fail_soft(self, tmp_path):
        config = _FakeConfig({"social_model": {
            "alpha": 5.0, "confidence_samples": -1, "intent_priors": {"bogus": 0.5},
        }})
        model = SocialModel(state_dir=tmp_path, config=config)
        assert model.alpha == DEFAULT_ALPHA
        assert model.confidence_samples == 10
        assert model.config_warnings  # reasons recorded

    def test_missing_section_no_warning(self, tmp_path):
        model = SocialModel(state_dir=tmp_path, config=_FakeConfig({}))
        assert model.config_warnings == []
        assert model.alpha == DEFAULT_ALPHA

    def test_thresholds_load_failure_fail_soft(self, tmp_path):
        class _BrokenConfig:
            def load_thresholds(self):
                raise RuntimeError("boom")

        model = SocialModel(state_dir=tmp_path, config=_BrokenConfig())
        assert "thresholds load failed" in model.config_warnings[0]
        assert model.alpha == DEFAULT_ALPHA


# ============================================================================
# IntentStats serialization + misc
# ============================================================================


class TestIntentStatsAndMisc:
    def test_stats_dict_roundtrip(self):
        stats = IntentStats(
            intent_type=IntentType.SOCIAL_BOND,
            success_count=3, failure_count=1, total_count=4,
            ewma_rate=0.72, last_outcome=True, last_prediction=0.7,
            last_actual=1.0, last_metadata={"k": "v"}, last_updated=123.0,
        )
        restored = IntentStats.from_dict(stats.to_dict())
        assert restored == stats

    def test_stats_validation_rejects_bad_payloads(self):
        base = {"intent_type": "request", "success_count": 1,
                "failure_count": 0, "total_count": 1}
        with pytest.raises(ValueError):
            IntentStats.from_dict({**base, "intent_type": "bogus"})
        with pytest.raises(ValueError):
            IntentStats.from_dict({**base, "success_count": -1})
        with pytest.raises(ValueError):
            IntentStats.from_dict({**base, "success_count": 2})  # > total
        with pytest.raises(ValueError):
            IntentStats.from_dict({**base, "failure_count": 1})  # sum != total
        with pytest.raises(ValueError):
            IntentStats.from_dict({**base, "ewma_rate": 1.5})
        with pytest.raises(ValueError):
            IntentStats.from_dict({**base, "last_metadata": "nope"})
        with pytest.raises(ValueError):
            IntentStats.from_dict({"success_count": 0, "failure_count": 0, "total_count": 0})

    def test_stats_raw_rate(self):
        stats = IntentStats(intent_type=IntentType.REQUEST)
        assert stats.raw_rate is None
        stats.success_count, stats.total_count = 2, 4
        assert stats.raw_rate == 0.5

    def test_reset_clears_stats_keeps_priors(self, model):
        model.observe_outcome(IntentType.REQUEST, True)
        model.reset()
        assert len(model.intent_success_rates) == 0
        assert model.priors[IntentType.REQUEST] == INTENT_PRIORS[IntentType.REQUEST]

    def test_len_and_contains(self, model):
        assert len(model) == 0
        model.observe_outcome(IntentType.REQUEST, True)
        assert len(model) == 1
        assert IntentType.REQUEST in model
        assert "request" in model
        assert IntentType.INFORM not in model
        assert "bogus" not in model  # invalid intent → not contained, no raise

    def test_get_intent_stats(self, model):
        assert model.get_intent_stats(IntentType.REQUEST) is None
        stats = model.observe_outcome(IntentType.REQUEST, True)
        assert model.get_intent_stats("request") is stats
        with pytest.raises(ValueError):
            model.get_intent_stats("bogus")

    def test_custom_alpha_accepted(self, tmp_path):
        model = SocialModel(state_dir=tmp_path, alpha=0.5)
        model.observe_outcome(IntentType.REQUEST, False)
        # alpha=0.5 → ewma = 0.5*0 + 0.5*prior
        assert model.intent_success_rates[IntentType.REQUEST].ewma_rate == pytest.approx(
            0.5 * INTENT_PRIORS[IntentType.REQUEST]
        )

    def test_invalid_alpha_raises(self, tmp_path):
        with pytest.raises(ValueError):
            SocialModel(state_dir=tmp_path, alpha=0.0)
        with pytest.raises(ValueError):
            SocialModel(state_dir=tmp_path, alpha=1.5)

    def test_invalid_prior_raises(self, tmp_path):
        with pytest.raises(ValueError):
            SocialModel(state_dir=tmp_path, priors={"request": 1.5})
        with pytest.raises(ValueError):
            SocialModel(state_dir=tmp_path, priors={"bogus": 0.5})
