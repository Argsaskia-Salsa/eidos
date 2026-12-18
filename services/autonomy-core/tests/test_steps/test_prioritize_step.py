"""Unit tests for PrioritizeStep (Epic 7.2.6) — mocked coupling monitor."""

from unittest.mock import MagicMock

import pytest

from autonomy_core.steps import PrioritizeResult, PrioritizeStep


class TestPrioritizeStepConstruction:
    def test_requires_monitor_or_fn(self):
        with pytest.raises(ValueError, match="coupling_monitor"):
            PrioritizeStep()

    def test_accepts_resolve_priority_fn(self):
        step = PrioritizeStep(resolve_priority_fn=lambda couplings: couplings[0])
        assert step.resolve_priority_fn is not None


class TestPrioritizeStepExecution:
    def test_uses_duck_typed_resolve_priority(self):
        """Source pattern: monitor.resolve_priority when available.
        (Leading motive deliberately NOT among stressed couplings so the
        override does not fire — tested separately.)"""
        monitor = MagicMock()
        monitor.resolve_priority.return_value = "ethical_A_O"
        step = PrioritizeStep(coupling_monitor=monitor)

        result = step.execute(["ethical_A_O", "strategic_A_W"], "adaptive_A_A", {})

        monitor.resolve_priority.assert_called_once_with(["ethical_A_O", "strategic_A_W"])
        assert result.priority_coupling == "ethical_A_O"

    def test_falls_back_to_priority_score_ranking(self):
        """eidos CouplingMonitor exposes priority_score, not resolve_priority."""
        monitor = MagicMock(spec=["priority_score"])
        monitor.priority_score.side_effect = lambda c: {
            "ethical_A_O": 0.2,
            "strategic_A_W": 0.9,
        }[c]
        step = PrioritizeStep(coupling_monitor=monitor)

        result = step.execute(["ethical_A_O", "strategic_A_W"], "adaptive_A_A", {})

        assert result.priority_coupling == "strategic_A_W"  # max score

    def test_leading_motive_override(self):
        """Source semantics: leading motive among stressed couplings wins."""
        monitor = MagicMock(spec=["priority_score"])
        monitor.priority_score.return_value = 0.9
        step = PrioritizeStep(coupling_monitor=monitor)

        result = step.execute(
            ["ethical_A_O", "strategic_A_W"], "strategic_A_W", {}
        )

        assert result.priority_coupling == "strategic_A_W"

    def test_context_updated_with_resolution(self):
        monitor = MagicMock()
        monitor.resolve_priority.return_value = "pattern_A_W"
        step = PrioritizeStep(coupling_monitor=monitor)
        context = {"existing": True}

        result = step.execute(["pattern_A_W"], "pattern_A_W", context)

        assert context["priority_coupling"] == "pattern_A_W"
        assert context["leading_motive"] == "pattern_A_W"
        assert context["existing"] is True
        assert result.updated_context is context

    def test_empty_stress_couplings(self):
        step = PrioritizeStep(resolve_priority_fn=lambda c: "never")
        context = {}

        result = step.execute([], "strategic_A_W", context)

        assert result.priority_coupling == ""
        assert context["priority_coupling"] == ""

    def test_resolve_priority_exception_falls_back_to_scores(self):
        monitor = MagicMock()
        monitor.resolve_priority.side_effect = RuntimeError("boom")
        monitor.priority_score.side_effect = lambda c: 0.5 if c == "exploratory_A_W" else 0.1
        step = PrioritizeStep(coupling_monitor=monitor)

        result = step.execute(["strategic_A_W", "exploratory_A_W"], "adaptive_A_A", {})

        assert result.priority_coupling == "exploratory_A_W"

    def test_no_monitor_no_fn_last_resort_first_coupling(self):
        step = PrioritizeStep(resolve_priority_fn=lambda c: "")  # returns empty
        # monitor absent → score path unavailable → first coupling
        result = step.execute(["tactical_A_W", "pattern_A_W"], "tactical_A_W", {})
        assert result.priority_coupling == "tactical_A_W"