#!/usr/bin/env python3
"""
Phase 7.7 — Regression guards for pre-Phase-1 modules.

Ensures the Phase 1 integration (tick-loop wiring, motive.py split, ethics
gate, configs) did not break the contracts of:
  - desire.py  (IntrinsicDesireEngine: generation, goal specs, trigger dedup)
  - stress.py  (StressDetector: StressSignal contract)
  - governance.py (GovernanceEngine / ThreeFilter / goal ethics checks)
  - state.py   (StateVector serialization, incl. the last_curiosity_tick fix)
  - package surface (MotiveHierarchy moved from desire.py to motive.py)

The authoritative regression gate is the full suite run; this module pins the
public contracts most likely to drift during integration wiring.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from eidos_shared.types import GoalPriority, GoalSpec, StressSource, SystemState

from autonomy_core.config import AutonomyConfig
from autonomy_core.desire import IntrinsicDesireEngine
from autonomy_core.governance import GovernanceEngine
from autonomy_core.governance.types import ActionPlan, ActionType
from autonomy_core.state import StateVector
from autonomy_core.stress import StressDetector


@pytest.fixture
def config(tmp_path) -> AutonomyConfig:
    return AutonomyConfig(governance_enabled=True)


@pytest.fixture
def hermetic_engine(config, tmp_path):
    """Desire engine with an isolated trigger store (no ~/.config pollution)."""
    engine = IntrinsicDesireEngine(config)
    engine._triggers_path = tmp_path / "desire_triggers.json"
    engine.reset_seen_triggers()
    return engine


def make_system_state(**overrides) -> SystemState:
    """SystemState with sane defaults (mirrors tests/conftest.py fixture)."""
    base = {
        "timestamp": datetime.now(UTC),
        "valence": 0.2,
        "arousal": 0.5,
        "clarity": 0.5,
        "stress_level": 0.3,
        "stress_source": StressSource.A_W,
        "leading_motive": "growth",
        "coupling_formation_rate": 0.1,
        "ethical_A_O_idle_hours": 2.0,
        "valence_gradients": {},
        "prediction_error_rate": 0.2,
        "prers_scores": {"clarity": 0.5, "ethical_clarity": 0.5},
        "active_couplings": {
            "tactical_A_W": 0.5,
            "strategic_A_W": 0.5,
            "ethical_A_O": 0.5,
            "pattern_A_W": 0.5,
            "exploratory_A_W": 0.5,
            "intrinsic_A_A": 0.5,
            "tactical_A_A": 0.5,
        },
    }
    base.update(overrides)
    return SystemState(**base)


def make_goal(goal_id: str = "reg-1") -> GoalSpec:
    return GoalSpec(
        id=goal_id,
        letter_type="REG",
        description="Assist and support regression goal for unit testing",
        motive="ethical_A_O",
        priority=GoalPriority.HIGH,
        valence="positive",
        prers_dimensions=[],
        estimated_effort=1.0,
        success_criteria="regression passes",
        source="phase1_regression",
        trigger_hash=f"reg-{goal_id}",
        created_at=datetime.now(UTC),
    )


# ---------------------------------------------------------------------------
# desire.py
# ---------------------------------------------------------------------------


class TestDesireEngineRegression:
    def test_generate_desires_contract(self, hermetic_engine):
        state = make_system_state(valence_gradients={"ethical_A_O": 0.8})
        desires = hermetic_engine.generate_desires(state)

        assert isinstance(desires, list)
        for desire in desires:
            assert desire.id
            assert desire.desire_type is not None
            assert 0.0 <= desire.intensity <= 1.0
            assert desire.source
            assert desire.description

    def test_create_goal_specs_valid(self, hermetic_engine):
        state = make_system_state()
        desires = hermetic_engine.generate_desires(state)
        specs = hermetic_engine.create_goal_specs(desires)

        assert isinstance(specs, list)
        for spec in specs:
            assert isinstance(spec, GoalSpec)
            assert spec.id
            assert spec.motive
            assert spec.source
            assert spec.trigger_hash

    def test_trigger_dedup_persists_across_engines(self, hermetic_engine, config):
        """Permanent trigger-hash dedup survives an engine restart."""
        state = make_system_state(valence_gradients={"ethical_A_O": 0.9})
        first = hermetic_engine.generate_desires(state)
        assert hermetic_engine._triggers_path.exists()

        restarted = IntrinsicDesireEngine(config)
        restarted._triggers_path = hermetic_engine._triggers_path
        restarted._load_seen_triggers()
        second = restarted.generate_desires(state)

        # Already-seen triggers must not re-produce the same desires.
        first_ids = {d.id for d in first}
        second_ids = {d.id for d in second}
        assert not (first_ids & second_ids), "trigger dedup failed across restart"

    def test_reset_seen_triggers_clears_and_regenerates(self, hermetic_engine):
        state = make_system_state(valence_gradients={"ethical_A_O": 0.9})
        hermetic_engine.generate_desires(state)
        assert hermetic_engine._seen_triggers, "triggers should be recorded"

        hermetic_engine.reset_seen_triggers()
        assert not hermetic_engine._seen_triggers

        second = hermetic_engine.generate_desires(state)
        assert isinstance(second, list)


# ---------------------------------------------------------------------------
# stress.py
# ---------------------------------------------------------------------------


class TestStressDetectorRegression:
    def test_detect_returns_signal_contract(self, config):
        detector = StressDetector(config)
        signal = detector.detect(make_system_state())

        assert 0.0 <= signal.level <= 1.0
        assert isinstance(signal.source, StressSource)

    def test_elevated_error_rate_raises_stress(self, config):
        detector = StressDetector(config)
        calm = detector.detect(make_system_state(prediction_error_rate=0.05))
        stressed = detector.detect(
            make_system_state(prediction_error_rate=0.95, stress_level=0.9)
        )

        assert stressed.level >= calm.level


# ---------------------------------------------------------------------------
# governance.py
# ---------------------------------------------------------------------------


class TestGovernanceRegression:
    def test_check_returns_bool(self, config):
        engine = GovernanceEngine(config)
        state = make_system_state()
        action = {"tool": "speak", "parameters": {"text": "hello"}}

        result = engine.check(action, state, make_goal())
        assert isinstance(result, bool)

    def test_disabled_governance_passes(self, tmp_path):
        config = AutonomyConfig(governance_enabled=False)
        engine = GovernanceEngine(config)
        action = {"tool": "speak", "parameters": {"text": "hello"}}

        assert engine.check(action, make_system_state(), make_goal()) is True

    def test_three_filter_results_shape(self, config):
        engine = GovernanceEngine(config)
        action_plan = ActionPlan(
            action_id="reg-test-1",
            action_type=ActionType.TOOL_CALL,
            coupling_type="tactical_A_W",
            tool_name="speak",
            params={"text": "hello"},
            description="Greet user",
        )
        result = engine.three_filter.evaluate(action_plan)

        assert hasattr(result, "overall")
        assert result.overall.value in ("pass", "fail", "ask", "defer")
        assert hasattr(result, "carroll")
        assert hasattr(result, "sheckley1")
        assert hasattr(result, "sheckley2")
        assert result.action_id == "reg-test-1"

    def test_goal_ethics_check(self, config):
        engine = GovernanceEngine(config)
        result = engine.ethics_gate.check(make_goal(), make_system_state())

        assert hasattr(result, "passed")


# ---------------------------------------------------------------------------
# state.py — serialization regression (last_curiosity_tick datetime leak fix)
# ---------------------------------------------------------------------------


class TestStateSerializationRegression:
    def test_to_dict_json_serializable_with_curiosity_tick(self):
        state = StateVector(
            valence=0.2,
            active_couplings={"ethical_A_O": 0.5},
            prers_scores={"ethical_clarity": 0.5},
            last_curiosity_tick=datetime.now(UTC),
        )

        data = state.to_dict()
        # Must not raise: datetime values are serialized, not leaked raw.
        json.dumps(data)
        assert data["last_curiosity_tick"]

    def test_to_dict_without_optional_datetimes(self):
        state = StateVector(
            valence=0.2,
            active_couplings={},
            prers_scores={},
        )
        data = state.to_dict()
        json.dumps(data)
        # asdict always includes the field; unset datetimes stay None.
        assert data["last_curiosity_tick"] is None


# ---------------------------------------------------------------------------
# Package surface — Phase 1 module split
# ---------------------------------------------------------------------------


class TestPackageSurfaceRegression:
    def test_motive_hierarchy_wired_from_motive_module(self):
        """Phase 1 split: the package export must point at autonomy_core.motive.

        (desire.py keeps a legacy MotiveHierarchy class for backward compat;
        the tick loop and package surface must use the motive.py version.)
        """
        import autonomy_core
        from autonomy_core.motive import MotiveHierarchy

        assert autonomy_core.MotiveHierarchy is MotiveHierarchy
        assert MotiveHierarchy.__module__ == "autonomy_core.motive"

    def test_package_exports_motive_hierarchy(self):
        import autonomy_core

        assert hasattr(autonomy_core, "MotiveHierarchy")
        assert hasattr(autonomy_core, "AutonomousCore")

    def test_tick_create_core_importable(self):
        from autonomy_core.tick import create_core

        assert callable(create_core)
