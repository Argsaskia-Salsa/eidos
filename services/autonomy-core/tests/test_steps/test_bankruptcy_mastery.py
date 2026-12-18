"""Unit tests for BankruptcyGate + MasteryDetector support modules."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from autonomy_core.steps import BankruptcyDecision, BankruptcyGate, MasteryDetector, MasteryEvent


class TestBankruptcyGate:
    def test_architectural_bankruptcy_triggers(self):
        """Source semantics: rate > 0.5/hr + empty store + idle > 24h."""
        gate = BankruptcyGate()
        decision = gate.evaluate(
            formation_stats={"rate_per_hour": 0.8, "idle_hours": 30.0},
            meanings_extracted=0,
        )
        assert decision.bankrupt is True
        assert "formation_rate" in decision.reason
        assert decision.formation_rate == 0.8

    def test_rate_at_threshold_does_not_trigger(self):
        gate = BankruptcyGate()
        decision = gate.evaluate(
            formation_stats={"rate_per_hour": 0.5, "idle_hours": 30.0},
            meanings_extracted=0,
        )
        assert decision.bankrupt is False  # strict > 0.5

    def test_meanings_present_does_not_trigger(self):
        gate = BankruptcyGate()
        decision = gate.evaluate(
            formation_stats={"rate_per_hour": 0.8, "idle_hours": 30.0},
            meanings_extracted=3,
        )
        assert decision.bankrupt is False

    def test_idle_below_max_does_not_trigger(self):
        gate = BankruptcyGate()
        decision = gate.evaluate(
            formation_stats={"rate_per_hour": 0.8, "idle_hours": 10.0},
            meanings_extracted=0,
        )
        assert decision.bankrupt is False

    def test_generative_fs_bankrupt_secondary_signal(self):
        gate = BankruptcyGate()
        fs = SimpleNamespace(is_bankrupt=True)
        decision = gate.evaluate(
            formation_stats={"rate_per_hour": 0.1, "idle_hours": 1.0},
            meanings_extracted=5,
            generative_fs=fs,
        )
        assert decision.bankrupt is True
        assert decision.fs_bankrupt is True
        assert "generative_fs_bankrupt" in decision.reason

    def test_providers_used_when_args_omitted(self):
        gate = BankruptcyGate(
            formation_stats_fn=lambda: {"rate_per_hour": 0.9, "idle_hours": 25.0},
            meaning_count_fn=lambda: 0,
        )
        decision = gate.evaluate()
        assert decision.bankrupt is True

    def test_provider_failure_fail_soft(self):
        def broken():
            raise RuntimeError("monitor down")

        gate = BankruptcyGate(formation_stats_fn=broken, meaning_count_fn=broken)
        decision = gate.evaluate()
        assert decision.bankrupt is False  # empty stats → no trigger

    def test_config_section_read(self):
        config = {"bankruptcy": {"formation_rate_min": 0.9, "idle_hours_max": 48.0}}
        gate = BankruptcyGate(config=config)
        assert gate.formation_rate_threshold == 0.9
        assert gate.idle_hours_max == 48.0

    def test_explicit_overrides_win(self):
        gate = BankruptcyGate(
            formation_stats_fn=lambda: {"rate_per_hour": 0.8, "idle_hours": 30.0},
            meaning_count_fn=lambda: 0,
            formation_rate_threshold=0.95,
        )
        decision = gate.evaluate()
        assert decision.bankrupt is False  # 0.8 < 0.95 override


class TestMasteryDetector:
    def test_axis_attribution_keywords(self):
        detector = MasteryDetector()
        assert "structure" in detector._attribute_axes("refactor the module design")
        assert "risk" in detector._attribute_axes("validate and test the audit path")
        assert "team" in detector._attribute_axes("coordinate the meeting")

    def test_default_axis_structure(self):
        detector = MasteryDetector()
        assert detector._attribute_axes("unrelated wibble") == ["structure"]

    def test_acceptor_comparison_detection(self):
        detector = MasteryDetector()
        state = SimpleNamespace()
        goal = SimpleNamespace(id="g1", name="refactor architecture", description="", motive="structure")
        errors = {"g1": {"total_error": 0.1, "learning_rate_scale": 1.2}}

        events = detector.detect_from_acceptor_comparison(state, errors, [goal])

        assert len(events) == 1
        event = events[0]
        assert event.axis == "structure"
        assert event.source == "acceptor_comparison"
        assert 0.0 <= event.signal <= 1.0
        # Source formula: clip((accuracy * scale - 0.5) * 2)
        # (0.9 * 1.2 - 0.5) * 2 = 1.16 → clipped to 1.0
        assert event.signal == 1.0

    def test_acceptor_comparison_unknown_goal_ignored(self):
        detector = MasteryDetector()
        events = detector.detect_from_acceptor_comparison(
            SimpleNamespace(), {"ghost": {"total_error": 0.1}}, []
        )
        assert events == []

    def test_git_commit_requires_tests_passed(self):
        detector = MasteryDetector()
        assert detector.detect_from_git_commit(SimpleNamespace(), "fix tests", tests_passed=False) == []
        events = detector.detect_from_git_commit(
            SimpleNamespace(), "optimize performance cache", tests_passed=True
        )
        assert len(events) == 1
        assert events[0].axis == "optimization"
        assert events[0].signal == 0.3

    def test_hindsight_pattern_confidence_gate(self):
        detector = MasteryDetector()
        assert detector.detect_from_hindsight_pattern(SimpleNamespace(), {"confidence": 0.5}) == []
        events = detector.detect_from_hindsight_pattern(
            SimpleNamespace(), {"confidence": 0.8, "context": "strategic roadmap decision"}
        )
        # "roadmap" attributes to BOTH strategy and long_term axes (source table)
        assert len(events) == 2
        axes = {event.axis for event in events}
        assert axes == {"strategy", "long_term"}
        assert all(event.signal == 0.4 for event in events)  # 0.8 * 0.5

    def test_apply_events_updates_efficacy(self):
        detector = MasteryDetector()
        efficacy = MagicMock()
        state = SimpleNamespace(self_efficacy=efficacy)
        event = MasteryEvent(axis="structure", signal=0.6, source="git_commit", timestamp="t")

        detector.apply_mastery_events(state, [event])

        efficacy.update.assert_called_once_with("structure", 0.6, 0.1)
        assert detector.mastery_history == [event]

    def test_apply_events_without_efficacy_records_history(self):
        detector = MasteryDetector()
        state = SimpleNamespace(self_efficacy=None)
        event = MasteryEvent(axis="risk", signal=0.5, source="hindsight", timestamp="t")

        detector.apply_mastery_events(state, [event])

        assert detector.mastery_history == [event]  # no crash, history kept

    def test_efficacy_update_failure_fail_soft(self):
        detector = MasteryDetector()
        efficacy = MagicMock()
        efficacy.update.side_effect = RuntimeError("tracker down")
        state = SimpleNamespace(self_efficacy=efficacy)
        event = MasteryEvent(axis="ethics", signal=0.5, source="git_commit", timestamp="t")

        detector.apply_mastery_events(state, [event])

        assert detector.mastery_history == [event]  # event still recorded