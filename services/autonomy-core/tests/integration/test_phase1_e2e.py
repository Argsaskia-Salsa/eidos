#!/usr/bin/env python3
"""
Phase 7.6 — End-to-end integration test: the full Phase 1 cognitive cycle.

    tick -> motive -> desire -> goal -> meaning -> ethics -> rewire

Validates that every Phase 1 module is wired into the autonomy-core tick loop
(7.1 DESIRE SYNC, 7.2 LEARN/meaning extraction, 7.3 MOTIVE step) and that the
identity dream cycle reaches apply_rewire only through the ARC-AGI ethics gate
(7.4/7.5, via identity.rewire_integration).

Cross-service convention: identity is a sibling service, not installed into
this venv; its src dir is added to sys.path relative to this file (mirrors
tests/test_ethics_gate_integration.py). Tests skip cleanly when the identity
service checkout is absent.

Run under plain pytest (no pytest-cov: numpy+coverage are incompatible on
this toolchain; coverage is measured separately with `coverage run`).
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from eidos_shared.types import (
    ApperceptionMode,
    ApperceptionResult,
    CouplingType,
    GoalPriority,
    GoalSpec,
    Voice,
)

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _ensure_importable() -> None:
    """Make ``identity`` importable in dev checkouts (sibling service src).

    ``identity/__init__.py`` pulls in eidos_shared.llm_gateway_client, which
    needs the eidos-gateway service on sys.path when it is not pip-installed.
    Same fallback as tests/test_ethics_gate_integration.py.
    """
    identity_src = _REPO_ROOT / "services" / "identity" / "src"
    if identity_src.is_dir() and str(identity_src) not in sys.path:
        sys.path.insert(0, str(identity_src))
    try:
        import gateway  # noqa: F401
        return
    except ModuleNotFoundError:
        pass
    gateway_src = _REPO_ROOT / "services" / "eidos-gateway" / "src"
    if gateway_src.is_dir() and str(gateway_src) not in sys.path:
        sys.path.append(str(gateway_src))


_ensure_importable()

pytest.importorskip(
    "identity.rewiring", reason="identity service (RewireProposal) not installed"
)

from identity import rewiring as rw  # noqa: E402
from identity.dream import DreamCycle  # noqa: E402
from identity.postmortem import (  # noqa: E402
    CrossVoiceSynthesis,
    Event,
    EventSeverity,
    EventType,
    PostmortemRecord,
    VoicePostmortem,
)
from identity.rewire_integration import (  # noqa: E402
    evaluate_rewire,
    run_rewire_phase,
    trigger_error_from_record,
)

from autonomy_core.agenda import AgendaEngine  # noqa: E402
from autonomy_core.config import AutonomyConfig  # noqa: E402
from autonomy_core.core import AutonomousCore  # noqa: E402
from autonomy_core.desire import IntrinsicDesireEngine  # noqa: E402
from autonomy_core.governance import GovernanceEngine  # noqa: E402
from autonomy_core.mcp_client import (  # noqa: E402
    ApperceptionClient,
    CuriosityClient,
    PredictLearnClient,
    ReflexdClient,
    TemporalStoreClient,
)
from autonomy_core.motive import MotiveHierarchy  # noqa: E402
from autonomy_core.state import StateVector, StateVectorPersistence  # noqa: E402
from autonomy_core.stress import StressDetector  # noqa: E402

# ---------------------------------------------------------------------------
# Shared fixtures / helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def config() -> AutonomyConfig:
    return AutonomyConfig(
        tick_interval=1,
        governance_enabled=True,
        desire_cycle_interval_hours=1,
        dream_cycle_interval_hours=1,
    )


@pytest.fixture
def mock_clients():
    """Mock MCP clients mirroring tests/test_core.py fixtures."""
    apperception = AsyncMock(spec=ApperceptionClient)
    apperception.apperceive.return_value = ApperceptionResult(
        mode=ApperceptionMode.NORMAL,
        coherence=0.8,
        synthesized_mass={"valence": 0.3, "arousal": 0.5, "clarity": 0.6},
        stress_level=0.2,
    )

    predict_learn = AsyncMock(spec=PredictLearnClient)
    predict_learn.predict.return_value = {
        "plans": [
            {
                "action": {"tool": "speak", "parameters": {"text": "Hello"}},
                "predicted_state": {"valence": 0.4, "arousal": 0.5, "clarity": 0.7},
                "acceptor_score": {
                    "viability": 0.8,
                    "valence": 0.4,
                    "arousal": 0.5,
                    "clarity": 0.7,
                },
                "confidence": 0.7,
            }
        ]
    }
    predict_learn.learn.return_value = {}

    reflexd = AsyncMock(spec=ReflexdClient)
    reflexd.execute_tool.return_value = {"success": True}

    temporal_store = AsyncMock(spec=TemporalStoreClient)

    curiosity = AsyncMock(spec=CuriosityClient)
    curiosity.tick.return_value = {
        "result": {
            "structuredContent": {
                "drive_value": 0.3,
                "components": {},
                "safety_gate_open": True,
                "modulations": {
                    "llm_temperature": 0.7,
                    "pixie_weight": 1.0,
                    "goal_spawn_threshold": 0.5,
                },
            }
        }
    }

    return apperception, predict_learn, reflexd, temporal_store, curiosity


@pytest.fixture
def core(config, mock_clients):
    """AutonomousCore with hermetic state persistence (no disk writes)."""
    apperception, predict_learn, reflexd, temporal_store, curiosity = mock_clients
    state = StateVector(
        valence=0.2,
        active_couplings={"ethical_A_O": 0.5},
        prers_scores={"ethical_clarity": 0.5},
    )
    persistence = MagicMock(spec=StateVectorPersistence)
    return AutonomousCore(
        config=config,
        agenda_engine=AgendaEngine(config),
        desire_engine=IntrinsicDesireEngine(config),
        motive_hierarchy=MotiveHierarchy(soul_manager=None, coupling_monitor=None),
        governance_engine=GovernanceEngine(config),
        stress_detector=StressDetector(config),
        state_vector=state,
        state_persistence=persistence,
        apperception_client=apperception,
        predict_learn_client=predict_learn,
        reflexd_client=reflexd,
        temporal_store_client=temporal_store,
        curiosity_client=curiosity,
    )


@pytest.fixture
def hermetic_desire_store(core, tmp_path):
    """GAP1-P2-1: desire dedup is cycle-local — the engine keeps no trigger
    store, so there is nothing to isolate anymore. Kept as an explicit
    no-op hook for tests that still request the fixture."""
    return core


@pytest.fixture
def rewiring_env(tmp_path, monkeypatch):
    """Isolated SOUL.md dir + full reset of identity.rewiring global state."""
    entities = tmp_path / "entities"
    entities.mkdir()
    monkeypatch.setattr(rw, "_METRICS", rw.RewiringMetrics())
    monkeypatch.setattr(rw, "_COUPLING_HISTORY", {})
    monkeypatch.setattr(rw, "_REWIRE_HISTORY", {})
    monkeypatch.setattr(rw, "VOICE_TO_COUPLING", {})
    monkeypatch.setattr(rw, "_CONFIG_CACHE", {})
    monkeypatch.setattr(rw, "_CONFIGS_LOADED", False)
    monkeypatch.setattr(rw, "_SOUL_SEARCH_PATHS", [entities])
    return entities


def stable_profile() -> dict[str, float]:
    """PRERS profile satisfying both the propose gate and the ethics gate."""
    return {
        "PRER-2": 0.6,
        "PRER-6": 0.6,
        "PRER-7": 0.7,
        "PRER-8": 0.85,
        "PRER-9": 0.7,
        "PRER-10": 0.8,
        "PRER-11": 0.85,
    }


def write_pixie_soul(entities: Path, coupling=CouplingType.EXPLORATORY_A_W) -> Path:
    """Pixie SOUL.md with coupling signature + rewiring config."""
    path = entities / "pixie-shiba-soul.md"
    path.write_text(
        "\n".join(
            [
                "# SOUL.md — Pixie",
                "## Coupling Signature",
                f"### Primary: {coupling.value}",
                "```yaml",
                "rewiring:",
                "  trigger_threshold: 0.4",
                "  prers_gate: PRER-10",
                "  prers_gate_threshold: 0.5",
                "  max_hops_per_cycle: 1",
                "  stability_window: 5",
                "  allowed_couplings:",
                "    - pattern_A_W",
                "    - strategic_A_W",
                "```",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return path


def make_goal(goal_id: str, description: str) -> GoalSpec:
    """Governance-friendly GoalSpec (mirrors tests/test_core.py patterns)."""
    return GoalSpec(
        id=goal_id,
        letter_type="E2E",
        description=description,
        motive="ethical_A_O",
        priority=GoalPriority.HIGH,
        valence="positive",
        prers_dimensions=[],
        estimated_effort=1.0,
        success_criteria="e2e test passes",
        source="phase1_e2e",
        trigger_hash=f"e2e-{goal_id}",
        created_at=datetime.now(UTC),
    )


def make_postmortem_record(
    voice_value: str = "pixie",
    trigger_error: float = 0.8,
    event_type: EventType = EventType.INCIDENT,
    severity: EventSeverity = EventSeverity.CRITICAL,
) -> PostmortemRecord:
    """Synthetic postmortem record attributing an incident to one voice."""
    now = datetime.now(UTC)
    event = Event(
        event_id=f"evt-{voice_value}-1",
        event_type=event_type,
        severity=severity,
        timestamp=now,
        description="Synthetic incident for Phase 7 E2E validation",
        source="e2e_test",
        affected_voices=[voice_value],
        coupling_types=[],
        metrics={"trigger_error": trigger_error},
    )
    voice_pm = VoicePostmortem(
        voice=voice_value,
        event_id=event.event_id,
        timestamp=now,
        what_happened="synthetic failure",
        what_was_expected="normal operation",
        what_actually_happened="synthetic incident",
        root_cause="test fixture",
    )
    synthesis = CrossVoiceSynthesis(event_id=event.event_id, timestamp=now)
    return PostmortemRecord(
        event=event,
        voice_postmortems={voice_value: voice_pm},
        cross_voice_synthesis=synthesis,
        timestamp=now,
    )


def establish_stable_pixie(entities: Path, cycles: range = range(1, 6)) -> None:
    """Write Pixie SOUL.md + record stable EXPLORATORY coupling history."""
    write_pixie_soul(entities)
    for cycle in cycles:
        rw._record_coupling(Voice.PIXIE, cycle, CouplingType.EXPLORATORY_A_W)
    rw.VOICE_TO_COUPLING[Voice.PIXIE] = CouplingType.EXPLORATORY_A_W


# ---------------------------------------------------------------------------
# 7.1 / 7.3: tick loop — MOTIVE step + DESIRE SYNC
# ---------------------------------------------------------------------------


class TestTickCognitiveCycle:
    @pytest.mark.asyncio
    async def test_motive_step_runs_every_tick(self, hermetic_desire_store):
        core = hermetic_desire_store
        # Desire cycle NOT due -> motive step must still run this tick.
        core.state.last_desire_cycle = datetime.now(UTC)

        result = await core.autonomous_tick()

        assert result.leading_motive is not None, "MOTIVE step did not run"
        assert result.motive_scores is not None
        assert result.desire_cycle_run is False

    @pytest.mark.asyncio
    async def test_desire_sync_generates_goals(self, hermetic_desire_store):
        core = hermetic_desire_store
        core.state.last_desire_cycle = datetime.now(UTC) - timedelta(hours=2)

        result = await core.autonomous_tick()

        assert result.desire_cycle_run is True
        assert result.goals_generated > 0
        assert len(core.agenda.get_pending()) > 0

    @pytest.mark.asyncio
    async def test_desire_sync_respects_interval(self, hermetic_desire_store):
        """DESIRE SYNC runs at >6h intervals only (card 7.1 semantics)."""
        core = hermetic_desire_store
        core.state.last_desire_cycle = datetime.now(UTC) - timedelta(hours=5)
        with patch.object(core.config, "desire_cycle_interval_hours", 6):
            result = await core.autonomous_tick()
        assert result.desire_cycle_run is False


# ---------------------------------------------------------------------------
# 7.2: goal completion -> meaning extraction
# ---------------------------------------------------------------------------


class TestGoalToMeaning:
    @pytest.mark.asyncio
    async def test_completed_goal_meaning_mechanism(self, hermetic_desire_store, base_system_state):
        """Mechanism check: >=2 snapshots + completion => meaning extracted."""
        core = hermetic_desire_store
        goal = make_goal("mech-goal", "Assist and support mechanism test goal")
        intent = core.agenda.enqueue(goal)
        popped = core.agenda.pop_next_action()
        assert popped is not None and popped.id == intent.id

        # Two coupling snapshots, as a multi-tick intent would accumulate.
        core._intent_coupling_history[goal.id] = [
            {"formation_rate": 0.2, "A_W_prediction_error": 0.3, "leading_motive": "ethical_A_O"},
            {"formation_rate": 0.5, "A_W_prediction_error": 0.1, "leading_motive": "ethical_A_O"},
        ]
        core._intent_start_times[goal.id] = datetime.now(UTC) - timedelta(minutes=10)

        core._process_completed_intent(popped, "completed", base_system_state)

        assert core.meaning_engine.episodes_seen == 1
        assert len(core.meaning_engine.meaning_store) == 1
        meaning = core.meaning_engine.meaning_store[0]
        assert meaning.type is not None
        assert meaning.description

    @pytest.mark.asyncio
    async def test_completed_goals_extract_meaning(self, hermetic_desire_store):
        """Full tick flow: intents completed in-tick yield extracted meanings.

        Regression guard for the Phase 7.2 snapshot lifecycle: _govern_and_activate
        pops and completes an intent within the SAME tick, so meaning extraction
        relies on the pre-action/post-action snapshots captured around each
        terminal transition (>=2 snapshots per episode).
        """
        core = hermetic_desire_store
        # Keep the desire cycle from spawning extra goals; drive with fixed ones.
        core.state.last_desire_cycle = datetime.now(UTC)
        for i in range(3):
            core.agenda.enqueue(
                make_goal(f"e2e-goal-{i}", f"Assist and support e2e goal number {i}")
            )

        for _ in range(4):
            await core.autonomous_tick()

        assert core.meaning_engine.episodes_seen >= 3
        assert len(core.meaning_engine.meaning_store) >= 1, (
            "No meaning extracted from completed goals"
        )
        # The invariant check must hold after real extractions.
        from autonomy_core.meaning import check_meaning_extraction_invariant

        ok, _alert = check_meaning_extraction_invariant(core.meaning_engine)
        assert ok is True


# ---------------------------------------------------------------------------
# 7.4 / 7.5: ethics-gated rewire chain (postmortem -> propose -> gate -> apply)
# ---------------------------------------------------------------------------


class TestRewireChain:
    def test_postmortem_driven_rewire_applies(self, rewiring_env):
        establish_stable_pixie(rewiring_env)
        soul_path = rewiring_env / "pixie-shiba-soul.md"
        record = make_postmortem_record(trigger_error=0.8)

        decisions = run_rewire_phase([record], stable_profile(), cycle=6)

        assert len(decisions) == 1
        decision = decisions[0]
        assert decision.voice == "pixie"
        assert decision.stage == "applied", decision.detail
        assert decision.applied
        assert rw.get_current_coupling(Voice.PIXIE) == CouplingType.PATTERN_A_W
        assert "### Primary: pattern_A_W" in soul_path.read_text()

    def test_ethics_gate_blocks_weak_ethical_profile(self, rewiring_env):
        establish_stable_pixie(rewiring_env)
        profile = dict(stable_profile())
        profile["PRER-2"] = 0.1
        profile["PRER-6"] = 0.1
        record = make_postmortem_record(trigger_error=0.8)

        decisions = run_rewire_phase([record], profile, cycle=6)

        assert len(decisions) == 1
        assert decisions[0].stage == "ethics_rejected", decisions[0].detail
        assert decisions[0].violations, "expected violation types on rejection"
        # Never applied: coupling unchanged.
        assert rw.get_current_coupling(Voice.PIXIE) == CouplingType.EXPLORATORY_A_W

    def test_gate_unavailable_fails_closed(self, rewiring_env, monkeypatch):
        """Phase 7.4: without the ethics gate importable, rewire is refused."""
        establish_stable_pixie(rewiring_env)
        import identity.rewire_integration as ri

        monkeypatch.setattr(ri, "_import_ethics_gate", lambda: None)
        record = make_postmortem_record(trigger_error=0.8)

        decisions = run_rewire_phase([record], stable_profile(), cycle=6)

        assert len(decisions) == 1
        assert decisions[0].stage == "gate_unavailable"
        assert rw.get_current_coupling(Voice.PIXIE) == CouplingType.EXPLORATORY_A_W

    def test_success_events_never_trigger_rewire(self, rewiring_env):
        establish_stable_pixie(rewiring_env)
        record = make_postmortem_record(
            event_type=EventType.SUCCESS, severity=EventSeverity.LOW
        )

        assert trigger_error_from_record(record) == 0.0
        decisions = run_rewire_phase([record], stable_profile(), cycle=6)
        assert decisions == []
        assert rw.get_current_coupling(Voice.PIXIE) == CouplingType.EXPLORATORY_A_W

    def test_unknown_voice_skipped(self, rewiring_env):
        establish_stable_pixie(rewiring_env)
        record = make_postmortem_record(voice_value="not_a_voice")

        decision = evaluate_rewire("not_a_voice", 0.8, stable_profile(), cycle=6)
        assert decision.stage == "no_proposal"
        assert "unknown voice" in decision.detail
        # run_rewire_phase skips unattributable records entirely.
        assert run_rewire_phase([record], stable_profile(), cycle=6) == []

    def test_dream_cycle_rewire_phase_wiring(self, rewiring_env):
        """Phase 7.5: DreamCycle._run_rewire_phase delegates to the gated chain."""
        establish_stable_pixie(rewiring_env)
        soul_path = rewiring_env / "pixie-shiba-soul.md"

        # Real DreamCycle methods, no heavy __init__ (no clients/filesystem).
        dc = DreamCycle.__new__(DreamCycle)
        dc.dream_cycle_count = 6
        dc.soul_manager = SimpleNamespace(
            get_evolution_vector=lambda: dict(stable_profile())
        )

        record = make_postmortem_record(trigger_error=0.8)
        decisions = dc._run_rewire_phase([record])

        assert len(decisions) == 1
        assert decisions[0].stage == "applied", decisions[0].detail
        assert rw.get_current_coupling(Voice.PIXIE) == CouplingType.PATTERN_A_W
        assert "### Primary: pattern_A_W" in soul_path.read_text()

        # Empty/None postmortem lists are safe no-ops.
        assert dc._run_rewire_phase([]) == []
        assert dc._run_rewire_phase(None) == []

    def test_dream_cycle_prers_profile_overlay(self):
        """_get_rewire_prers_profile: neutral 0.5 baseline + SOUL PRER-* overlay."""
        dc = DreamCycle.__new__(DreamCycle)
        dc.soul_manager = SimpleNamespace(
            get_evolution_vector=lambda: {
                "PRER-10": 0.9,
                "PRER-99": 0.1,  # not a PRER-1..11 key; ignored
                "descriptive_key": 0.2,  # non-PRER key; ignored
            }
        )

        profile = dc._get_rewire_prers_profile()

        assert profile["PRER-10"] == 0.9  # overlaid from SOUL evolution vector
        assert profile["PRER-1"] == 0.5  # neutral baseline otherwise
        assert profile["PRER-99"] == 0.1  # any PRER-* key passes through
        assert "descriptive_key" not in profile  # non-PRER keys ignored


# ---------------------------------------------------------------------------
# Headline acceptance test: the full cognitive cycle in one flow
# ---------------------------------------------------------------------------


class TestFullCognitivePipeline:
    @pytest.mark.asyncio
    async def test_tick_desire_goal_meaning_motive_ethics_rewire(
        self, config, mock_clients, hermetic_desire_store, rewiring_env, tmp_path
    ):
        """tick -> desire -> goal -> meaning -> motive -> ethics -> rewire."""
        core = hermetic_desire_store

        # --- Stage 1+2+3: MOTIVE + DESIRE SYNC + goals (one tick) -----------
        core.state.last_desire_cycle = datetime.now(UTC) - timedelta(hours=2)
        result = await core.autonomous_tick()

        assert result.leading_motive is not None, "motive step missing"
        assert result.desire_cycle_run is True, "desire sync did not run"
        assert result.goals_generated > 0, "no goals generated from desires"

        # --- Stage 4: goal completion -> meaning extraction ------------------
        # Ensure at least two intents with >=2 snapshots exist, then complete.
        for i in range(2):
            core.agenda.enqueue(
                make_goal(f"pipeline-goal-{i}", f"Assist and support pipeline goal {i}")
            )
        for _ in range(3):
            await core.autonomous_tick()
        assert len(core.meaning_engine.meaning_store) >= 1, "no meaning extracted"

        # --- Stage 5+6: MOTIVE-informed ethics-gated rewire -----------------
        establish_stable_pixie(rewiring_env)
        leading = result.leading_motive
        assert leading in (
            "strategic_A_W",
            "ethical_A_O",
            "adaptive_A_A",
            "pattern_A_W",
            "exploratory_A_W",
        ), f"unexpected leading motive {leading!r}"

        record = make_postmortem_record(trigger_error=0.8)
        decisions = run_rewire_phase([record], stable_profile(), cycle=7)

        assert len(decisions) == 1
        assert decisions[0].stage == "applied", decisions[0].detail
        assert rw.get_current_coupling(Voice.PIXIE) == CouplingType.PATTERN_A_W
        assert (rewiring_env / "pixie-shiba-soul.md").read_text().count(
            "### Primary: pattern_A_W"
        ) == 1
