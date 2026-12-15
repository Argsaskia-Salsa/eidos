"""Phase 3.8 E2E — Teleological Layer tick integration.

Covers the full cycle: tick → desire sync → autonomous goal generation →
monitor evaluation → persistence → restart → continuity, plus create_core
startup wiring (load_snapshot) and StateVector teleological fields.

All teleological state is isolated to tmp_path; future-letters notes.md
access (goal.py intrinsic-desire branch) is monkeypatched out.
"""

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from eidos_shared.types import (
    ApperceptionMode,
    ApperceptionResult,
    GoalPriority,
)

from autonomy_core.agenda import AgendaEngine, AgendaGoal
from autonomy_core.config import AutonomyConfig
from autonomy_core.core import AutonomousCore
from autonomy_core.desire import IntrinsicDesireEngine
from autonomy_core.governance import GovernanceEngine
from autonomy_core.goal import AutonomousGoalGenerator
from autonomy_core.goal_monitor import GoalPursuitMonitor
from autonomy_core.meaning import MeaningGenerationEngine
from autonomy_core.mcp_client import (
    ApperceptionClient,
    PredictLearnClient,
    ReflexdClient,
    TemporalStoreClient,
)
from autonomy_core.motive import MotiveHierarchy
from autonomy_core.state import StateVector, StateVectorPersistence
from autonomy_core.stress import StressDetector
from autonomy_core.teleological_persistence import TeleologicalPersistence


# ============================================================================
# FIXTURES & HELPERS
# ============================================================================


def _mock_clients():
    """Stub MCP clients (no network) — same shape as test_core.py."""
    apperception = AsyncMock(spec=ApperceptionClient)
    apperception.apperceive.return_value = ApperceptionResult(
        mode=ApperceptionMode.NORMAL,
        coherence=0.8,
        synthesized_mass={"valence": 0.3, "arousal": 0.5, "clarity": 0.6},
        stress_level=0.2,
    )
    predict_learn = AsyncMock(spec=PredictLearnClient)
    predict_learn.predict.return_value = {"plans": []}
    predict_learn.learn.return_value = {}
    reflexd = AsyncMock(spec=ReflexdClient)
    reflexd.execute_tool.return_value = {"success": True}
    temporal_store = AsyncMock(spec=TemporalStoreClient)
    return apperception, predict_learn, reflexd, temporal_store


@pytest.fixture
def teleo_env(tmp_path, monkeypatch):
    """Isolated teleological environment.

    - storage: tmp teleological_state.json (never the real ~/.hermes path)
    - state vector: tmp path
    - future-letters side effects stubbed out:
      * parse_letters — signature-compatible (*args/**kwargs): goal.py calls
        it with config= keyword, while notes.py internals (compact_notes,
        get_pending_letters) call it with positional (content, config)
      * append_letter — desire.py's _write_desire_to_notes would otherwise
        append letters to the REAL ~/.config/eidos/future-letters/notes.md
        during the tick (and compact_notes would then parse real content)
    """
    monkeypatch.setattr("future_letters.notes.parse_letters", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        "future_letters.notes.update_letter_state", lambda *a, **k: None
    )
    monkeypatch.setattr(
        "future_letters.notes.append_letter", lambda config, letter: "stub_letter_id"
    )
    config = AutonomyConfig(state_vector_path=tmp_path / "state_vector.json")
    return SimpleNamespace(
        config=config,
        storage_path=tmp_path / "teleological_state.json",
        tmp_path=tmp_path,
    )


def _build_core(env) -> AutonomousCore:
    """Assemble an AutonomousCore with fully wired teleological layer."""
    apperception, predict_learn, reflexd, temporal_store = _mock_clients()

    motive_hierarchy = MotiveHierarchy(soul_manager=None, coupling_monitor=None)
    goal_monitor = GoalPursuitMonitor()
    goal_generator = AutonomousGoalGenerator()
    meaning_engine = MeaningGenerationEngine()
    teleo = TeleologicalPersistence(
        storage_path=env.storage_path,
        motive_hierarchy=motive_hierarchy,
        goal_generator=goal_generator,
        goal_monitor=goal_monitor,
        meaning_engine=meaning_engine,
    )

    return AutonomousCore(
        config=env.config,
        agenda_engine=AgendaEngine(config=env.config, goal_monitor=goal_monitor),
        desire_engine=IntrinsicDesireEngine(env.config),
        motive_hierarchy=motive_hierarchy,
        governance_engine=GovernanceEngine(env.config),
        stress_detector=StressDetector(env.config),
        state_vector=StateVector(),
        state_persistence=StateVectorPersistence(env.config),
        apperception_client=apperception,
        predict_learn_client=predict_learn,
        reflexd_client=reflexd,
        temporal_store_client=temporal_store,
        curiosity_client=None,
        goal_monitor=goal_monitor,
        teleological_persistence=teleo,
        goal_generator=goal_generator,
        meaning_engine=meaning_engine,
    )


def _snapshot_goals(storage_path):
    data = json.loads(storage_path.read_text())
    return data.get("active_goals", [])


# ============================================================================
# 3.8.7 — FULL TICK CYCLE
# ============================================================================


class TestFullTickCycle:
    @pytest.mark.asyncio
    async def test_tick_desire_goals_monitor_persistence(self, teleo_env):
        """tick → DESIRE SYNC → generate_goals → MONITOR evaluate_all → save_snapshot."""
        core = _build_core(teleo_env)

        result = await core.autonomous_tick()

        assert result.error is None
        # DESIRE SYNC: first tick, desire cycle is due (>6h interval gate)
        assert result.desire_cycle_run is True
        # 3.8.1: AutonomousGoalGenerator produced teleological goals
        # (formation_rate 0.0 < CRITICAL_ATROPHY_RATE → critical atrophy goal)
        assert result.autonomous_goals_generated >= 1
        assert any(
            g.source == "atrophy" for g in core.agenda.goals.values()
        ), "atrophy goal should be in agenda"
        # 3.8.2: MONITOR step evaluated the active goals this tick
        assert result.goals_evaluated >= 1
        # 3.8.3: snapshot saved at tick end
        assert result.teleological_snapshot_saved is True
        assert teleo_env.storage_path.exists()
        snapshot = json.loads(teleo_env.storage_path.read_text())
        assert snapshot["active_goals"], "snapshot should carry active goals"
        assert "motive_hierarchy" in snapshot
        assert "meaning_store" in snapshot

    @pytest.mark.asyncio
    async def test_state_vector_carries_teleological_fields(self, teleo_env):
        """3.8.6: persisted StateVector includes active_goals + meaning_stats."""
        core = _build_core(teleo_env)
        result = await core.autonomous_tick()
        assert result.error is None

        sv_data = json.loads((teleo_env.tmp_path / "state_vector.json").read_text())
        assert "active_goals" in sv_data
        assert isinstance(sv_data["active_goals"], list)
        assert "meaning_stats" in sv_data
        assert "total_meanings" in sv_data["meaning_stats"]
        # valence_gradients already existed; motive step populates it
        assert "valence_gradients" in sv_data

    @pytest.mark.asyncio
    async def test_state_vector_field_roundtrip(self):
        """3.8.6: new fields survive to_dict/from_dict and reach SystemState."""
        sv = StateVector(
            active_goals=[{"id": "g1", "source": "atrophy"}],
            meaning_stats={"total_meanings": 3, "episodes_processed": 5},
        )
        data = sv.to_dict()
        assert data["active_goals"] == [{"id": "g1", "source": "atrophy"}]
        assert data["meaning_stats"]["total_meanings"] == 3

        restored = StateVector.from_dict(data)
        assert restored.active_goals == [{"id": "g1", "source": "atrophy"}]
        assert restored.meaning_stats["total_meanings"] == 3

        ss = restored.to_system_state()
        assert ss.meaning_stats["total_meanings"] == 3
        assert ss.meaning_stats["episodes_processed"] == 5


# ============================================================================
# 3.8.2 / 3.8.5 — MONITOR DECISIONS IN TICK
# ============================================================================


class TestMonitorStepInTick:
    @pytest.mark.asyncio
    async def test_monitor_abandons_stalled_goal(self, teleo_env):
        """Monitor abandons an atrophy goal when formation rate is unrecoverable.

        Trigger: goal_monitor.should_abandon_or_modify rule 4 — source
        'atrophy' + formation_rate < 0.05 + non-CRITICAL priority → abandon.
        (StateVector.coupling_formation_rate defaults to 0.0 and nothing in
        the tick raises it; the motive step's select_leading() refreshes
        signatures, so valence-based levers do not survive the tick.)
        """
        core = _build_core(teleo_env)

        stalled = AgendaGoal(
            goal_id="stalled_goal",
            description="Atrophy recovery with unrecoverable formation rate",
            motive="strategic_A_W",  # default leading motive → rule 1 skipped
            priority=GoalPriority.HIGH,  # non-critical → abandon, not escalate
            valence="growth",
            prers_dimensions=["PRER-7"],
            estimated_effort=0.5,
            success_criteria="Formation rate > 0.5/hr",
            source="atrophy",
        )
        core.agenda.add_goal(stalled)

        result = await core.autonomous_tick()

        assert result.error is None
        assert result.goals_evaluated >= 1
        goal = core.agenda.get_goal("stalled_goal")
        assert goal is not None
        assert goal.status == "abandoned"
        # Abandoned goals are removed from teleological persistence
        assert all(
            g.id != "stalled_goal" for g in core.teleological_persistence.active_goals
        )

    @pytest.mark.asyncio
    async def test_reprioritize_runs_each_tick(self, teleo_env):
        """3.8.5: AgendaEngine.reprioritize() computes priorities in tick."""
        core = _build_core(teleo_env)
        goal = AgendaGoal(
            goal_id="prio_goal",
            description="Priority computation target",
            motive="strategic_A_W",
            priority=GoalPriority.HIGH,
            valence="growth",
            prers_dimensions=["PRER-7"],
            estimated_effort=0.5,
            success_criteria="Formation rate > 0.5/hr",
            source="atrophy",
        )
        core.agenda.add_goal(goal)

        result = await core.autonomous_tick()
        assert result.error is None
        # reprioritize() assigns computed_priority to every active goal
        assert goal.computed_priority >= 0.0


# ============================================================================
# 3.8.3 / 3.8.4 — RESTART CONTINUITY
# ============================================================================


class TestRestartContinuity:
    @pytest.mark.asyncio
    async def test_save_restart_load_continuity(self, teleo_env):
        """save → restart → load: goals survive across core instances."""
        core1 = _build_core(teleo_env)
        seed = AgendaGoal(
            goal_id="persist_goal",
            description="Continuity marker goal",
            motive="strategic_A_W",
            priority=GoalPriority.CRITICAL,
            valence="growth",
            prers_dimensions=["PRER-7"],
            estimated_effort=0.5,
            success_criteria="Formation rate > 0.5/hr",
            source="atrophy",
        )
        core1.agenda.add_goal(seed)

        r1 = await core1.autonomous_tick()
        assert r1.error is None
        assert any(
            g["id"] == "persist_goal" for g in _snapshot_goals(teleo_env.storage_path)
        ), "seeded goal must be in the saved snapshot"

        # --- restart: fresh core, same storage ---
        core2 = _build_core(teleo_env)
        assert core2.agenda.get_goal("persist_goal") is not None, (
            "loaded goal must sync into the agenda at startup"
        )
        assert any(
            g.id == "persist_goal" for g in core2.teleological_persistence.active_goals
        )

        r2 = await core2.autonomous_tick()
        assert r2.error is None
        assert r2.teleological_snapshot_saved is True

    @pytest.mark.asyncio
    async def test_meaning_store_continuity(self, teleo_env):
        """Meanings extracted in session 1 are loaded into session 2's engine."""
        core1 = _build_core(teleo_env)
        # Inject a meaning directly into the shared engine, then tick (saves)
        from autonomy_core.meaning import Meaning, MeaningType

        core1.meaning_engine.meaning_store.append(
            Meaning(
                id="m_continuity",
                type=MeaningType.STRATEGIC_INSIGHT,
                description="Cross-session meaning test",
                abstraction_level=1,
                supporting_episodes=["ep1", "ep2"],
                applicable_contexts=[],
                confidence=0.8,
                valence_impact={},
                prers_dimensions=["PRER-7"],
            )
        )
        r1 = await core1.autonomous_tick()
        assert r1.error is None

        core2 = _build_core(teleo_env)
        assert any(
            m.id == "m_continuity" for m in core2.meaning_engine.meaning_store
        ), "loaded meanings must be adopted by the new core"


# ============================================================================
# 3.8.4 — create_core() STARTUP WIRING
# ============================================================================


class TestCreateCoreWiring:
    @pytest.mark.asyncio
    async def test_create_core_wires_teleological_layer(self, monkeypatch, tmp_path):
        """create_core DI: shared monitor/generator/meaning engine + startup load."""
        from autonomy_core import tick as tick_module

        marker = {
            "timestamp": datetime.now(UTC).isoformat(),
            "motive_hierarchy": {"signatures": [], "previous_leading_id": None},
            "active_goals": [
                {
                    "id": "startup_marker",
                    "description": "Loaded from previous session",
                    "motive": "strategic_A_W",
                    "priority": "HIGH",
                    "valence": "growth",
                    "prers_dimensions": [],
                    "estimated_effort": 0.5,
                    "success_criteria": "x",
                    "source": "atrophy",
                    "timestamp": datetime.now(UTC).isoformat(),
                }
            ],
            "meaning_store": {"meanings": [], "generalized": []},
            "system_state": None,
        }
        storage = tmp_path / "teleo.json"
        storage.write_text(json.dumps(marker))

        real_factory = tick_module.create_teleological_persistence

        def factory_spy(**kwargs):
            kwargs["storage_path"] = storage
            return real_factory(**kwargs)

        monkeypatch.setattr(tick_module, "create_teleological_persistence", factory_spy)

        config = AutonomyConfig(state_vector_path=tmp_path / "sv.json")
        core = await tick_module.create_core(config)

        # Shared instances wired through DI
        assert isinstance(core.goal_generator, AutonomousGoalGenerator)
        assert isinstance(core.goal_monitor, GoalPursuitMonitor)
        assert core.agenda.goal_monitor is core.goal_monitor, (
            "agenda and core must share one GoalPursuitMonitor"
        )
        assert core.teleological_persistence.storage_path == storage

        # 3.8.4: load_snapshot() ran at service startup — previous session's
        # goal was restored and synced into the agenda
        assert core.agenda.get_goal("startup_marker") is not None
        assert any(
            g.id == "startup_marker"
            for g in core.teleological_persistence.active_goals
        )