"""Epic 7.9 — MasteryAdapter unit tests (7.9.1 / 7.9.2 / 7.9.3 / 7.9.4).

Covers:
- Adapter wiring: the adapter wraps the EXISTING SelfEfficacyTracker and owns
  no duplicate efficacy state (7.9.1 critical rule).
- All four Bandura sources functional through the adapter.
- Mastery detection (acceptor comparison / git commit / hindsight pattern),
  ported from the coupling-architecture MasteryDetector (detection only).
- Decay wiring (7.9.2): pull-to-prior exponential decay, configurable
  half-life, config hook, validation, composition.
- Coupling-specific efficacy + goal-generation modulation (7.9.2/7.9.3).
- Phase 4 GOAL-step integration (7.9.3): goal-evaluation feedback into the
  existing tracker, decay call, priority modulation.

NO duplicate tracker tests: tracker behaviour itself is covered by
``tests/reality_grounding/test_self_efficacy.py``; this file only tests the
adapter surface and its wiring.

Run under plain pytest (no pytest-cov: numpy+coverage are incompatible on
this toolchain).
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from eidos_shared.types import GoalPriority, StressSource, SystemState

from autonomy_core.agenda import AgendaGoal, compute_priority
from autonomy_core.config import AutonomyConfig
from autonomy_core.goal_monitor import GoalEvaluation, GoalStatus
from autonomy_core.mastery_adapter import (
    COUPLING_DOMAIN_PREFIX,
    MasteryAdapter,
    MasteryEvent,
    create_mastery_adapter,
)
from autonomy_core.self_efficacy import (
    DEFAULT_EFFICACY_PRIOR,
    SelfEfficacyTracker,
)

# ======================================================================
# FIXTURES / HELPERS
# ======================================================================


@pytest.fixture
def tracker() -> SelfEfficacyTracker:
    return SelfEfficacyTracker(alpha=0.1, prior=0.5)


@pytest.fixture
def adapter(tracker: SelfEfficacyTracker) -> MasteryAdapter:
    return MasteryAdapter(tracker)


def _make_goal(goal_id: str, description: str = "", motive: str = "structure"):
    return SimpleNamespace(id=goal_id, name="", description=description, motive=motive)


def _make_agenda_goal(goal_id: str, motive: str) -> AgendaGoal:
    return AgendaGoal(
        goal_id=goal_id,
        description=f"goal {goal_id}",
        motive=motive,
        priority=GoalPriority.HIGH,
        valence="growth",
        prers_dimensions=[],
        estimated_effort=0.5,
        success_criteria="done",
        source="valence",
    )


def _make_system_state() -> SystemState:
    return SystemState(
        timestamp=datetime.now(UTC),
        valence=0.0,
        arousal=0.5,
        clarity=0.5,
        stress_level=0.0,
        stress_source=StressSource.A_A,
        leading_motive="adaptive_A_A",
        coupling_formation_rate=1.0,
        ethical_A_O_idle_hours=0.0,
        valence_gradients={},
        prediction_error_rate=0.0,
        prers_scores={},
        active_couplings={},
    )


def _make_evaluation(goal_id: str, status: GoalStatus) -> GoalEvaluation:
    return GoalEvaluation(
        goal_id=goal_id,
        status=status,
        progress_score=1.0 if status is GoalStatus.COMPLETED else 0.0,
        coupling_indicators={},
        recommendation="continue",
        rationale="test",
        valence_change=0.0,
    )


class _StubGenerator:
    """Goal generator stub: produces no goals (isolates the GOAL step)."""

    def generate_goals(self, state):
        return []


class _StubMonitor:
    """GoalPursuitMonitor stub returning canned evaluations."""

    def __init__(self, evaluations):
        self._evaluations = evaluations
        self.evaluate_all_calls = 0

    def evaluate_all(self, goals, state):
        self.evaluate_all_calls += 1
        return self._evaluations

    def evaluate_and_decide(self, goals, state):
        return {"continue": [], "modify": [], "abandon": []}


def _make_loop(**kwargs: Any):
    from autonomy_core.phase4_tick import Phase4TickLoop

    defaults: dict[str, Any] = {
        "config": AutonomyConfig(),
        "goal_generator": _StubGenerator(),
    }
    defaults.update(kwargs)
    return Phase4TickLoop(**defaults)


def _make_ctx(loop):
    from autonomy_core.phase4_tick import _TickContext
    from autonomy_core.state import StateVector

    return _TickContext(
        sv=StateVector(),
        system_state=_make_system_state(),
        external_input=None,
    )


# ======================================================================
# 7.9.1 — ADAPTER WIRING (no duplicate tracker)
# ======================================================================


class TestAdapterWiring:
    def test_wraps_existing_tracker_instance(self, tracker):
        adapter = MasteryAdapter(tracker)
        # The adapter holds the SAME tracker object — no duplicate state.
        assert adapter.tracker is tracker
        adapter.record_mastery(True, domain="tool_x")
        assert "tool_x" in tracker  # state lives in the existing tracker

    def test_factory_returns_adapter_over_given_tracker(self, tracker):
        adapter = create_mastery_adapter(tracker)
        assert isinstance(adapter, MasteryAdapter)
        assert adapter.tracker is tracker

    def test_rejects_object_without_tracker_surface(self):
        with pytest.raises(ValueError, match="adapter pattern"):
            MasteryAdapter(object())

    def test_rejects_tracker_missing_single_source(self):
        broken = SelfEfficacyTracker()
        broken.update_vicarious = None  # type: ignore[assignment]
        with pytest.raises(ValueError, match="update_vicarious"):
            MasteryAdapter(broken)

    def test_invalid_learning_weight_rejected(self, tracker):
        with pytest.raises(ValueError):
            MasteryAdapter(tracker, learning_weight=1.5)
        with pytest.raises(ValueError):
            MasteryAdapter(tracker, learning_weight="high")

    def test_invalid_coupling_prefix_rejected(self, tracker):
        with pytest.raises(ValueError):
            MasteryAdapter(tracker, coupling_prefix="")

    def test_event_history_is_observability_only(self, adapter, tracker):
        event = MasteryEvent(
            axis="structure", signal=1.0, source="test", timestamp="t"
        )
        adapter.apply_mastery_events([event])
        assert len(adapter.event_history) == 1
        # Belief lives in the tracker, not the adapter.
        assert "structure" in tracker
        snapshot = adapter.snapshot()
        assert snapshot["events_recorded"] == 1
        assert snapshot["tracker"] == "SelfEfficacyTracker"


# ======================================================================
# 7.9.1 — SIGNAL MAPPING ([-1, +1] → [0, 1])
# ======================================================================


class TestSignalMapping:
    @pytest.mark.parametrize(
        ("signal", "expected"),
        [(-1.0, 0.0), (-0.5, 0.25), (0.0, 0.5), (0.5, 0.75), (1.0, 1.0)],
    )
    def test_signal_to_outcome(self, signal, expected):
        assert MasteryAdapter.signal_to_outcome(signal) == pytest.approx(expected)

    def test_signal_clamped(self):
        assert MasteryAdapter.signal_to_outcome(-5.0) == 0.0
        assert MasteryAdapter.signal_to_outcome(5.0) == 1.0


# ======================================================================
# 7.9.1 — DETECTION (ported MasteryDetector logic, stateless)
# ======================================================================


class TestDetection:
    def test_acceptor_comparison_positive_signal(self, adapter):
        goal = _make_goal("g1", description="refactor the architecture design")
        errors = {"g1": {"total_error": 0.1, "learning_rate_scale": 1.5}}
        events = adapter.detect_from_acceptor_comparison(errors, [goal])
        assert events, "expected mastery events"
        # accuracy = 0.9 → signal = (0.9*1.5 - 0.5)*2 = 1.7 → clamped to 1.0
        assert all(e.signal == pytest.approx(1.0) for e in events)
        assert all(e.source == "acceptor_comparison" for e in events)
        assert all(e.goal_id == "g1" for e in events)
        # "refactor/architecture/design" → structure axis present
        assert "structure" in {e.axis for e in events}

    def test_acceptor_comparison_negative_signal(self, adapter):
        goal = _make_goal("g1", description="optimize the cache performance")
        errors = {"g1": {"total_error": 0.9, "learning_rate_scale": 0.5}}
        events = adapter.detect_from_acceptor_comparison(errors, [goal])
        # accuracy = 0.1 → signal = (0.1*0.5 - 0.5)*2 = -0.9
        assert all(e.signal == pytest.approx(-0.9) for e in events)
        assert "optimization" in {e.axis for e in events}

    def test_acceptor_comparison_default_axis_fallback(self, adapter):
        goal = _make_goal("g1", description="xyzzy blorf")
        events = adapter.detect_from_acceptor_comparison(
            {"g1": {"total_error": 0.5, "learning_rate_scale": 1.0}}, [goal]
        )
        assert {e.axis for e in events} == {"structure"}

    def test_acceptor_comparison_unknown_goal_skipped(self, adapter):
        goal = _make_goal("other")
        events = adapter.detect_from_acceptor_comparison(
            {"g1": {"total_error": 0.0}}, [goal]
        )
        assert events == []

    def test_acceptor_comparison_defaults(self, adapter):
        goal = _make_goal("g1", description="plan the roadmap")
        events = adapter.detect_from_acceptor_comparison({"g1": {}}, [goal])
        # total_error default 1.0 → accuracy 0 → signal = (0 - 0.5)*2 = -1.0
        assert all(e.signal == pytest.approx(-1.0) for e in events)
        assert all(e.total_error == 1.0 for e in events)

    def test_git_commit_failed_no_events(self, adapter):
        assert adapter.detect_from_git_commit("refactor architecture", False) == []

    def test_git_commit_passed_events_attributed(self, adapter):
        events = adapter.detect_from_git_commit(
            "refactor architecture + validate security audit", True
        )
        axes = {e.axis for e in events}
        assert "structure" in axes and "risk" in axes
        assert all(e.signal == pytest.approx(0.3) for e in events)
        assert all(e.source == "git_commit_test_pass" for e in events)

    def test_hindsight_pattern_confidence_gate(self, adapter):
        assert (
            adapter.detect_from_hindsight_pattern({"confidence": 0.5, "context": "plan"})
            == []
        )
        events = adapter.detect_from_hindsight_pattern(
            {"confidence": 1.0, "context": "plan a strategic roadmap"}
        )
        assert events
        assert all(e.signal == pytest.approx(0.5) for e in events)
        assert all(e.source == "hindsight_pattern" for e in events)

    def test_attribute_axes_multiax_and_fallback(self, adapter):
        assert set(adapter.attribute_axes("test security audit")) == {"risk"}
        assert adapter.attribute_axes("nothing relevant here") == ["structure"]
        # "value" hits both ethics and values keyword lists
        assert {"ethics", "values"} <= set(adapter.attribute_axes("moral values"))


# ======================================================================
# 7.9.1 — APPLICATION + FOUR BANDURA SOURCES
# ======================================================================


class TestFourSources:
    def test_mastery_source_updates_existing_tracker(self, adapter, tracker):
        event = MasteryEvent(
            axis="structure", signal=1.0, source="test", timestamp="t"
        )
        beliefs = adapter.apply_mastery_events([event])
        # EWMA step: 0.5 + 0.1 * (1.0 - 0.5) = 0.55 mastery_ewma
        assert tracker.domains["structure"].mastery_ewma == pytest.approx(0.55)
        assert beliefs["structure"] == pytest.approx(tracker.get_mastery("structure"))

    def test_apply_mastery_events_coupling_domain(self, adapter, tracker):
        events = [
            MasteryEvent(axis="structure", signal=1.0, source="test", timestamp="t"),
            MasteryEvent(axis="strategy", signal=-1.0, source="test", timestamp="t"),
        ]
        beliefs = adapter.apply_mastery_events(events, coupling_id="strategic_A_W")
        # Both events collapse into ONE coupling-scoped domain.
        assert list(beliefs) == [f"{COUPLING_DOMAIN_PREFIX}:strategic_A_W"]
        assert "coupling:strategic_A_W" in tracker
        # success then failure → EWMA lands between prior and 1.0, then drops
        assert 0.0 < tracker.get_mastery("coupling:strategic_A_W") < 1.0

    def test_apply_acceptor_mastery_detect_and_apply(self, adapter, tracker):
        goal = _make_goal("g1", description="refactor architecture")
        events = adapter.apply_acceptor_mastery(
            {"g1": {"total_error": 0.0, "learning_rate_scale": 1.0}},
            [goal],
            coupling_id="strategic_A_W",
        )
        assert events
        assert "coupling:strategic_A_W" in tracker
        assert tracker.get_mastery("coupling:strategic_A_W") > DEFAULT_EFFICACY_PRIOR

    def test_feed_goal_evaluations(self, adapter, tracker):
        evals = [
            _make_evaluation("g1", GoalStatus.COMPLETED),
            _make_evaluation("g2", GoalStatus.ABANDONED),
            _make_evaluation("g3", GoalStatus.PROGRESSING),
            _make_evaluation("g4", GoalStatus.COMPLETED),
        ]
        motives = {"g1": "strategic_A_W", "g2": "ethical_A_O"}
        updates = adapter.feed_goal_evaluations(evals, motives)
        # completed/abandoned fed; progressing skipped
        assert set(updates) == {"g1", "g2", "g4"}
        # coupling-scoped domains for known motives
        assert tracker.get_mastery("coupling:strategic_A_W") > DEFAULT_EFFICACY_PRIOR
        assert tracker.get_mastery("coupling:ethical_A_O") < DEFAULT_EFFICACY_PRIOR
        # unknown motive (g4) → general domain
        assert "general" in tracker
        assert tracker.get_mastery("general") > DEFAULT_EFFICACY_PRIOR
        # history recorded with goal_evaluation source
        assert all(e.source == "goal_evaluation" for e in adapter.event_history)

    def test_vicarious_source_passthrough(self, adapter, tracker):
        adapter.record_vicarious(True, domain="tool_y", credibility=0.5)
        # EWMA scaled by credibility: 0.5 + 0.1*0.5*(1.0-0.5) = 0.525
        assert tracker.domains["tool_y"].vicarious_ewma == pytest.approx(0.525)
        assert tracker.domains["tool_y"].vicarious_count == 1

    def test_verbal_persuasion_source_passthrough(self, adapter, tracker):
        adapter.record_verbal_persuasion(True, domain="tool_y", credibility=1.0)
        assert tracker.domains["tool_y"].verbal_ewma == pytest.approx(0.55)
        adapter.record_verbal_persuasion(False, domain="tool_y", credibility=0.0)
        # zero credibility → no movement
        assert tracker.domains["tool_y"].verbal_ewma == pytest.approx(0.55)

    def test_physiological_source_passthrough(self, adapter, tracker):
        # arousal 1.0, stress 1.0 → contribution 0.0 → EWMA 0.5 + 0.1*(0-0.5)
        value = adapter.record_physiological(arousal=1.0, stress=1.0)
        assert value == pytest.approx(0.45)
        assert tracker.physio_count == 1
        assert tracker.physio_last_updated is not None
        # mapping form (SystemState-like dict)
        value = adapter.record_physiological({"arousal": 0.0, "stress": 0.0})
        assert value == pytest.approx(0.45 + 0.1 * (1.0 - 0.45))

    def test_mastery_source_direct_passthrough(self, adapter, tracker):
        belief = adapter.record_mastery(0.8, domain="tool_z")
        assert belief == pytest.approx(tracker.get_mastery("tool_z"))
        assert tracker.domains["tool_z"].mastery_ewma == pytest.approx(
            0.5 + 0.1 * (0.8 - 0.5)
        )


# ======================================================================
# 7.9.2 — DECAY WIRING (configurable half-life, pull-to-prior)
# ======================================================================


class TestDecay:
    def test_decay_disabled_by_default(self, tracker):
        tracker.update_mastery(True, domain="d")
        result = tracker.apply_decay(now=datetime.now(UTC).timestamp() + 10**9)
        assert result["applied"] is False
        assert tracker.get_mastery("d") > 0.5  # belief untouched

    def test_decay_invalid_half_life_rejected(self):
        with pytest.raises(ValueError):
            SelfEfficacyTracker(decay_half_life=0.0)
        with pytest.raises(ValueError):
            SelfEfficacyTracker(decay_half_life=-100.0)
        with pytest.raises(ValueError):
            SelfEfficacyTracker(decay_half_life=float("inf"))
        with pytest.raises(ValueError):
            SelfEfficacyTracker(decay_half_life=True)

    def test_half_life_moves_belief_to_midpoint(self):
        tracker = SelfEfficacyTracker(alpha=1.0, prior=0.5, decay_half_life=100.0)
        tracker.update_mastery(True, domain="d")  # alpha=1 → ewma exactly 1.0
        now = tracker.domains["d"].last_updated
        assert now is not None
        # One half-life later: ewma = 0.5 + (1.0 - 0.5) * 0.5 = 0.75
        result = tracker.apply_decay(now=now + 100.0)
        assert result["applied"] is True
        assert result["domains_decayed"] == 1
        assert result["factors"]["d"] == pytest.approx(0.5)
        assert tracker.domains["d"].mastery_ewma == pytest.approx(0.75)

    def test_two_half_lives_converge_to_prior(self):
        tracker = SelfEfficacyTracker(alpha=1.0, prior=0.5, decay_half_life=50.0)
        tracker.update_mastery(False, domain="d")  # ewma exactly 0.0
        now = tracker.domains["d"].last_updated
        assert now is not None
        # 100s elapsed = 2 half-lives → factor 0.25; deviation 0.5 → 0.125
        result = tracker.apply_decay(now=now + 100.0)
        assert result["factors"]["d"] == pytest.approx(0.25)
        assert tracker.domains["d"].mastery_ewma == pytest.approx(0.375)
        # Clock advanced to now+100; one more half-life pulls it halfway again.
        tracker.apply_decay(now=now + 150.0)
        assert tracker.domains["d"].mastery_ewma == pytest.approx(0.4375)

    def test_fresh_beliefs_barely_move(self):
        tracker = SelfEfficacyTracker(alpha=1.0, prior=0.5, decay_half_life=604800.0)
        tracker.update_mastery(True, domain="d")
        now = tracker.domains["d"].last_updated
        assert now is not None
        tracker.apply_decay(now=now + 10.0)  # 10s of a 7-day half-life
        assert tracker.domains["d"].mastery_ewma == pytest.approx(1.0, abs=1e-4)

    def test_decay_covers_physiological_channel(self):
        tracker = SelfEfficacyTracker(alpha=1.0, prior=0.5, decay_half_life=100.0)
        tracker.update_physiological(arousal=1.0, stress=1.0)  # ewma → 0.0
        now = tracker.physio_last_updated
        assert now is not None
        result = tracker.apply_decay(now=now + 100.0)
        assert result["physiological_decayed"] is True
        assert tracker.physio_ewma == pytest.approx(0.25)

    def test_decay_never_updated_domains_untouched(self):
        tracker = SelfEfficacyTracker(alpha=0.1, prior=0.5, decay_half_life=10.0)
        tracker.domains["seeded"] = tracker._get_or_create_domain("seeded")
        result = tracker.apply_decay(now=10**9)
        assert result["domains_decayed"] == 0
        assert tracker.domains["seeded"].mastery_ewma == DEFAULT_EFFICACY_PRIOR

    def test_config_hook_sets_half_life(self):
        config = SimpleNamespace(
            load_thresholds=lambda: {
                "self_efficacy": {"decay_half_life_seconds": 3600.0}
            }
        )
        tracker = SelfEfficacyTracker(config=config)
        assert tracker.decay_half_life == 3600.0
        assert tracker.config_warnings == []

    def test_config_hook_null_disables(self):
        config = SimpleNamespace(
            load_thresholds=lambda: {"self_efficacy": {"decay_half_life_seconds": None}}
        )
        tracker = SelfEfficacyTracker(
            config=config, decay_half_life=3600.0
        )
        assert tracker.decay_half_life is None

    def test_config_hook_invalid_warns(self):
        config = SimpleNamespace(
            load_thresholds=lambda: {
                "self_efficacy": {"decay_half_life_seconds": "fast"}
            }
        )
        tracker = SelfEfficacyTracker(config=config)
        assert tracker.decay_half_life is None
        assert any("decay_half_life_seconds" in w for w in tracker.config_warnings)

    def test_decay_roundtrip_persistence(self, tracker):
        tracker2 = SelfEfficacyTracker(alpha=0.1, prior=0.5, decay_half_life=600.0)
        tracker2.update_mastery(True, domain="d")
        tracker2.update_physiological(arousal=0.2)
        restored = SelfEfficacyTracker.from_dict(tracker2.to_dict())
        assert restored.decay_half_life == 600.0
        assert restored.physio_last_updated == pytest.approx(
            tracker2.physio_last_updated
        )
        assert restored.domains["d"].last_updated == pytest.approx(
            tracker2.domains["d"].last_updated
        )

    def test_reset_clears_physio_clock(self, tracker):
        tracker.update_physiological(arousal=0.5)
        tracker.reset()
        assert tracker.physio_last_updated is None


# ======================================================================
# 7.9.2/7.9.3 — COUPLING-SPECIFIC EFFICACY + GOAL MODULATION
# ======================================================================


class TestCouplingModulation:
    def test_coupling_domain_key(self, adapter):
        assert adapter.coupling_domain("strategic_A_W") == "coupling:strategic_A_W"
        with pytest.raises(ValueError):
            adapter.coupling_domain("")
        with pytest.raises(ValueError):
            adapter.coupling_domain(None)

    def test_get_coupling_efficacy_reads_tracker(self, adapter, tracker):
        tracker.update_mastery(True, domain="coupling:strategic_A_W")
        assert adapter.get_coupling_efficacy("strategic_A_W") == pytest.approx(
            tracker.get_mastery("coupling:strategic_A_W")
        )

    def test_unobserved_coupling_is_neutral(self, adapter):
        # Fresh tracker → prior blend 0.5 → multiplier exactly 1.0
        assert adapter.goal_priority_multiplier("ethical_A_O") == pytest.approx(1.0)

    def test_multiplier_bounds_and_direction(self, adapter, tracker):
        tracker.update_mastery(True, domain="coupling:strategic_A_W")  # > prior
        tracker.update_mastery(False, domain="coupling:ethical_A_O")  # < prior
        boost = adapter.goal_priority_multiplier("strategic_A_W")
        suppress = adapter.goal_priority_multiplier("ethical_A_O")
        assert boost > 1.0
        assert suppress < 1.0
        # custom floor/ceiling
        assert adapter.goal_priority_multiplier(
            "strategic_A_W", floor=0.8, ceiling=1.2
        ) == pytest.approx(0.8 + 0.4 * adapter.get_coupling_efficacy("strategic_A_W"))

    def test_multiplier_invalid_bounds_rejected(self, adapter):
        with pytest.raises(ValueError):
            adapter.goal_priority_multiplier("d", floor=1.5, ceiling=0.5)

    def test_apply_decay_delegates_to_tracker(self, adapter, tracker):
        tracker.decay_half_life = 100.0
        tracker.update_mastery(True, domain="d")
        now = tracker.domains["d"].last_updated
        result = adapter.apply_decay(now=now + 100.0)
        assert result["applied"] is True
        assert result["domains_decayed"] == 1


# ======================================================================
# 7.9.3 — PHASE 4 GOAL-STEP INTEGRATION
# ======================================================================


class TestPhase4Integration:
    def test_default_loop_builds_adapter_over_tracker(self, tracker):
        loop = _make_loop(self_efficacy_tracker=tracker)
        assert loop.mastery_adapter is not None
        assert loop.mastery_adapter.tracker is tracker

    def test_injected_adapter_is_used(self, tracker):
        custom = MasteryAdapter(tracker)
        loop = _make_loop(mastery_adapter=custom)
        assert loop.mastery_adapter is custom

    def test_step_goal_feeds_tracker_and_modulates_priority(self, tracker):
        loop = _make_loop(
            self_efficacy_tracker=tracker,
            goal_monitor=_StubMonitor(
                [
                    _make_evaluation("g1", GoalStatus.COMPLETED),
                    _make_evaluation("g2", GoalStatus.ABANDONED),
                ]
            ),
        )
        loop.agenda.add_goal(_make_agenda_goal("g1", "strategic_A_W"))
        loop.agenda.add_goal(_make_agenda_goal("g2", "ethical_A_O"))
        ctx = _make_ctx(loop)

        status, detail = asyncio.run(loop._step_goal(ctx))
        assert status == "completed"

        # Goal outcomes fed into the EXISTING tracker via coupling domains.
        assert "coupling:strategic_A_W" in tracker
        assert "coupling:ethical_A_O" in tracker
        assert tracker.get_mastery("coupling:strategic_A_W") > DEFAULT_EFFICACY_PRIOR
        assert tracker.get_mastery("coupling:ethical_A_O") < DEFAULT_EFFICACY_PRIOR
        assert set(detail["mastery_feedback"]) == {"g1", "g2"}
        assert "decay" in detail  # decay surface exercised (disabled → applied False)
        assert detail["decay"]["applied"] is False

        # Priority modulation: base formula x coupling efficacy multiplier.
        system_state = ctx.system_state
        for goal_id, motive in (("g1", "strategic_A_W"), ("g2", "ethical_A_O")):
            agenda_goal = loop.agenda.goals[goal_id]
            base = compute_priority(agenda_goal, system_state)
            multiplier = loop.mastery_adapter.goal_priority_multiplier(motive)
            assert agenda_goal.computed_priority == pytest.approx(
                min(1.0, max(0.0, base * multiplier))
            )

    def test_step_goal_modulation_suppresses_failed_coupling(self, tracker):
        loop = _make_loop(
            self_efficacy_tracker=tracker,
            goal_monitor=_StubMonitor([]),
        )
        # Pre-seed a sustained failure history for one coupling.
        for _ in range(10):
            tracker.update_mastery(False, domain="coupling:strategic_A_W")
        loop.agenda.add_goal(_make_agenda_goal("g1", "strategic_A_W"))
        loop.agenda.add_goal(_make_agenda_goal("g2", "ethical_A_O"))
        ctx = _make_ctx(loop)

        status, detail = asyncio.run(loop._step_goal(ctx))
        assert status == "completed"
        assert detail["priority_modulated"] == 2
        g1 = loop.agenda.goals["g1"]
        g2 = loop.agenda.goals["g2"]
        # Failed coupling suppressed; unobserved coupling untouched (x1.0).
        assert g1.computed_priority < compute_priority(g1, ctx.system_state)
        assert g2.computed_priority == pytest.approx(
            compute_priority(g2, ctx.system_state)
        )

    def test_step_goal_fail_soft_on_adapter_error(self, tracker):
        class BrokenAdapter(MasteryAdapter):
            def apply_decay(self, now=None):
                raise RuntimeError("boom")

        loop = _make_loop(
            self_efficacy_tracker=tracker,
            mastery_adapter=BrokenAdapter(tracker),
            goal_monitor=_StubMonitor([]),
        )
        loop.agenda.add_goal(_make_agenda_goal("g1", "strategic_A_W"))
        ctx = _make_ctx(loop)
        status, detail = asyncio.run(loop._step_goal(ctx))
        # Fail-soft: the GOAL step still completes; error recorded in detail.
        assert status == "completed"
        assert "mastery_error" in detail
        assert "boom" in detail["mastery_error"]
