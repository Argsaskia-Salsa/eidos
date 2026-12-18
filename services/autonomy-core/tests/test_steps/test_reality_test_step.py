"""Unit tests for RealityTestStep (Epic 7.2.7) — mocked RealityTest gate."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from autonomy_core.reality_test import FactorResult, ViabilityResult
from autonomy_core.steps import RealityTestResult, RealityTestStep


def make_viability(viable: bool = True, blocking: str | None = None) -> ViabilityResult:
    factors = {
        "prerequisites": FactorResult(passed=True, score=1.0, threshold=0.5, details="ok"),
        "prers_coverage": FactorResult(passed=True, score=0.8, threshold=0.5, details="ok"),
    }
    return ViabilityResult(
        viable=viable,
        factors=factors,
        blocking_factor=blocking,
        confidence=1.0 if viable else 0.5,
        checked_at=0.0,
    )


class TestRealityTestStep:
    def test_viable_result_should_activate(self):
        """Acceptance 7.2.7: wraps RealityTest, returns ViabilityResult."""
        gate = MagicMock()
        gate.test.return_value = make_viability(True)
        step = RealityTestStep(reality_test=gate)

        result = step.execute("strategic_A_W", SimpleNamespace())

        assert isinstance(result, RealityTestResult)
        assert result.should_activate is True
        assert result.viability.viable is True

    def test_non_viable_blocks_activation(self):
        gate = MagicMock()
        gate.test.return_value = make_viable = make_viability(False, blocking="ethical")
        step = RealityTestStep(reality_test=gate)

        result = step.execute("ethical_A_O", SimpleNamespace())

        assert result.should_activate is False
        assert result.viability.blocking_factor == "ethical"

    def test_action_plan_built_from_coupling_and_context(self):
        gate = MagicMock()
        gate.test.return_value = make_viability()
        step = RealityTestStep(reality_test=gate)
        state = SimpleNamespace(leading_motive="strategic_A_W")

        step.execute(
            "strategic_A_W", state, prers_profile={"D1": 0.5}, stress_estimate=0.3
        )

        action_plan, passed_state = gate.test.call_args[0]
        assert passed_state is state
        assert action_plan.coupling_type == "strategic_A_W"
        assert action_plan.params["coupling_type"] == "strategic_A_W"
        assert action_plan.params["prers_profile"] == {"D1": 0.5}
        assert action_plan.params["stress_estimate"] == 0.3
        assert action_plan.action_type == "coupling_activation"

    def test_plan_builder_injection_overrides_default(self):
        gate = MagicMock()
        gate.test.return_value = make_viability()
        custom_plan = SimpleNamespace(coupling_type="custom")
        builder = MagicMock(return_value=custom_plan)
        step = RealityTestStep(reality_test=gate, plan_builder=builder)

        result = step.execute("strategic_A_W", SimpleNamespace())

        builder.assert_called_once()
        gate.test.assert_called_once_with(custom_plan, result.context if hasattr(result, "context") else gate.test.call_args[0][1])
        assert gate.test.call_args[0][0] is custom_plan

    def test_overrides_forwarded_to_gate(self):
        gate = MagicMock()
        gate.test.return_value = make_viability()
        rt, sm, soul, sd = MagicMock(), MagicMock(), MagicMock(), MagicMock()
        step = RealityTestStep(
            reality_test=gate,
            reality_testing=rt,
            social_model=sm,
            soul_manager=soul,
            stress_detector=sd,
        )

        step.execute("pattern_A_W", SimpleNamespace())

        kwargs = gate.test.call_args.kwargs
        assert kwargs["reality_testing"] is rt
        assert kwargs["social_model"] is sm
        assert kwargs["soul_manager"] is soul
        assert kwargs["stress_detector"] is sd

    def test_no_overrides_no_kwargs(self):
        gate = MagicMock()
        gate.test.return_value = make_viability()
        step = RealityTestStep(reality_test=gate)

        step.execute("pattern_A_W", SimpleNamespace())

        assert gate.test.call_args.kwargs == {}