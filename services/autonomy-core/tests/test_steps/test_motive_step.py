"""Unit tests for MotiveStep (Epic 7.2.2) — mocked hierarchy."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

from eidos_shared.types import CouplingType, StressSignal, StressSource

from autonomy_core.motive import Context as MotiveContext
from autonomy_core.motive import CouplingSignature, LeadingMotiveResult, MotiveShift
from autonomy_core.steps import MotiveResult, MotiveStep


def make_stress(level: float = 0.5) -> StressSignal:
    return StressSignal(
        level=level,
        source=StressSource.A_W,
        coupling_type=CouplingType.STRATEGIC_A_W,
        timestamp=datetime.now(UTC),
    )


def make_signature(sig_id: str = "strategic_A_W") -> CouplingSignature:
    return CouplingSignature(
        id=sig_id,
        activation=0.8,
        valence=0.2,
        ethical_weight=0.5,
        prers_profile={},
        stress_triggers={},
        last_fired_hours_ago=1.0,
    )


def make_hierarchy(leading_id: str = "strategic_A_W", shift_event=None) -> MagicMock:
    hierarchy = MagicMock()
    hierarchy.select_leading.return_value = LeadingMotiveResult(
        leading=make_signature(leading_id),
        all_scores={leading_id: 0.9},
        shift_event=shift_event,
        rationale="test rationale",
    )
    return hierarchy


def make_state(pred_error: float = 0.3, formation: float = 1.2) -> SimpleNamespace:
    return SimpleNamespace(
        prediction_error_rate=pred_error,
        coupling_formation_rate=formation,
    )


class TestMotiveStep:
    def test_wraps_select_leading_and_returns_result(self):
        """Acceptance 7.2.2: wraps MotiveHierarchy.select_leading."""
        hierarchy = make_hierarchy("ethical_A_O")
        step = MotiveStep(hierarchy)

        result = step.execute(make_stress(), make_state())

        assert isinstance(result, MotiveResult)
        hierarchy.select_leading.assert_called_once()
        assert result.leading.id == "ethical_A_O"
        assert result.rationale == "test rationale"
        assert result.hierarchy_result is hierarchy.select_leading.return_value

    def test_context_built_from_state_and_stress_thresholds(self):
        hierarchy = make_hierarchy()
        step = MotiveStep(hierarchy)
        stress = make_stress(0.8)  # > 0.5 → immediate action

        step.execute(stress, make_state(pred_error=0.42, formation=2.0))

        context = hierarchy.select_leading.call_args[0][0]
        assert isinstance(context, MotiveContext)
        assert context.prediction_error_rate == 0.42
        assert context.coupling_formation_rate == 2.0
        assert context.requires_immediate_action is True  # level > 0.5
        assert context.requires_long_horizon is False

    def test_long_horizon_flag_below_threshold(self):
        hierarchy = make_hierarchy()
        step = MotiveStep(hierarchy)

        step.execute(make_stress(0.2), make_state())

        context = hierarchy.select_leading.call_args[0][0]
        assert context.requires_long_horizon is True
        assert context.requires_immediate_action is False

    def test_shift_event_synthesized_on_change(self):
        hierarchy = make_hierarchy("ethical_A_O")
        step = MotiveStep(hierarchy)
        step.previous_leading = make_signature("strategic_A_W")

        result = step.execute(make_stress(), make_state())

        assert isinstance(result.shift_event, MotiveShift)
        assert result.shift_event.from_motive == "strategic_A_W"
        assert result.shift_event.to_motive == "ethical_A_O"

    def test_no_shift_event_when_leading_unchanged(self):
        hierarchy = make_hierarchy("strategic_A_W")
        step = MotiveStep(hierarchy)
        step.previous_leading = make_signature("strategic_A_W")

        result = step.execute(make_stress(), make_state())

        assert result.shift_event is None

    def test_hierarchy_reported_shift_not_overwritten(self):
        reported = MotiveShift(
            from_motive="pattern_A_W", to_motive="strategic_A_W", reason="reported"
        )
        hierarchy = make_hierarchy("strategic_A_W", shift_event=reported)
        step = MotiveStep(hierarchy)
        step.previous_leading = make_signature("pattern_A_W")

        result = step.execute(make_stress(), make_state())

        assert result.shift_event is reported

    def test_previous_leading_tracked_across_ticks(self):
        hierarchy = make_hierarchy()
        step = MotiveStep(hierarchy)

        step.execute(make_stress(), make_state())
        assert step.previous_leading.id == "strategic_A_W"

        hierarchy.select_leading.return_value = LeadingMotiveResult(
            leading=make_signature("adaptive_A_A"),
            all_scores={},
            shift_event=None,
            rationale="",
        )
        step.execute(make_stress(), make_state())
        context = hierarchy.select_leading.call_args[0][0]
        assert context.previous_leading.id == "strategic_A_W"
        assert step.previous_leading.id == "adaptive_A_A"