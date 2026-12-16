"""GAP1-P1-4 — PRERS-11 constants + ``prer11_activation`` tracking.

Task t_8e2049fd (phase1_gap_report_desire.md §7.2 / §12, priority matrix P1 #4).

Coverage:
- ``PRERS_DIMENSIONS`` constant: 11 dimensions, exact names/order, PRER-11 last
- ``PRERS11Tracker``: baseline 1.0, EWMA updates from the PRERS baseline
  (``PRER-11`` score) and the curiosity service drive, hold-on-no-signal,
  clamping to [0, 1], exploration threshold (> 0.5), persistence bridge
  (``sync_from`` / ``sync_to_state_vector``), observability history
- Per-motive PRERS profile structure: ``CouplingSignature.prers_profile``
  (11 dims, values in [0, 1]) + ``MotiveHierarchy._compute_prers_profile``
- Meaning-integration wiring: STRATEGIC_INSIGHT / VALUE_CLARIFICATION boost
  the profile dimensions (+0.02, cap 1.0); other meaning types do not
- ``_source_to_prers`` mapping: every IntrinsicDesire source that reaches
  ``Episode.goal_source`` is covered by ``config/prers_mapping.yaml``
  (GAP1-P1-4 completes 7 family-analogue entries); unknown sources fall
  back to ``["PRER-11"]``
- Tick integration: curiosity drive RPC → PERCEIVE update → persisted via
  SYNC-OUT. Persistence assertions are skip-guarded until the
  ``StateVector.prer11_activation`` field lands with GAP1-P0-2 (t_edd89fff);
  the EWMA-consistency assertions are version-independent (they cross-check
  against the tracker's own observation record).

Run under plain pytest (no pytest-cov: numpy+coverage are incompatible on
this toolchain; coverage is measured separately with ``coverage run``).
"""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace
from typing import Any

import pytest

from eidos_shared.types import PRERS_DIMENSIONS, SystemState

from autonomy_core.config import AutonomyConfig
from autonomy_core.goal import AutonomousGoalGenerator
from autonomy_core.goal_monitor import GoalPursuitMonitor
from autonomy_core.meaning import (
    Meaning,
    MeaningGenerationEngine,
    MeaningType,
    _source_to_prers,
    integrate_meaning_into_hierarchy,
)
from autonomy_core.motive import CouplingSignature, MotiveHierarchy
from autonomy_core.phase4_tick import Phase4TickLoop
from autonomy_core.prers_activation import (
    DEFAULT_EWMA_ALPHA,
    EXPLORATION_THRESHOLD,
    PRER11_BASELINE,
    PRERS11Tracker,
    clamp01,
)
from autonomy_core.state import StateVector, StateVectorPersistence
from autonomy_core.teleological_config import get_prers_mapping
from autonomy_core.teleological_persistence import create_teleological_persistence

# ---------------------------------------------------------------------------
# Version guards: the StateVector.prer11_activation field + to_system_state()
# passthrough land with GAP1-P0-2 (t_edd89fff). Tests that depend on that
# plumbing are skip-guarded so this module is safe to land before it.
# ---------------------------------------------------------------------------

_SV_FIELD_NAMES = {f.name for f in dataclasses.fields(StateVector)}
_SV_HAS_PRER11 = "prer11_activation" in _SV_FIELD_NAMES
_SystemState_FIELD_NAMES = {f.name for f in dataclasses.fields(SystemState)}
_SS_HAS_PRER11 = "prer11_activation" in _SystemState_FIELD_NAMES

needs_sv_prer11 = pytest.mark.skipif(
    not _SV_HAS_PRER11,
    reason="StateVector.prer11_activation lands with GAP1-P0-2 (t_edd89fff)",
)

#: The gap report §7.2 constant, verbatim — indices are load-bearing.
EXPECTED_DIMENSIONS = [
    "PRER-1",  # Objectness
    "PRER-2",  # Agentness
    "PRER-3",  # Geometry
    "PRER-4",  # Topology
    "PRER-5",  # Numbers
    "PRER-6",  # Social
    "PRER-7",  # Compositionality
    "PRER-8",  # Abstraction
    "PRER-9",  # Causal
    "PRER-10",  # Meta-learning / Continual
    "PRER-11",  # Recursive Self-Modeling
]

#: Sources added to prers_mapping.yaml by GAP1-P1-4 (IntrinsicDesire sources
#: reaching Episode.goal_source via desire.py GoalSpec(source=desire.source)).
NEWLY_MAPPED_SOURCES = [
    "curiosity",
    "ethical_drive",
    "valence_gap",
    "valence_stagnation",
    "mastery_refinement",
    "meaning_gap",
    "motive_alignment",
]


# ============================================================================
# 1. PRERS_DIMENSIONS constant
# ============================================================================


class TestPrersDimensions:
    def test_exact_eleven_dimensions(self):
        assert PRERS_DIMENSIONS == EXPECTED_DIMENSIONS

    def test_length_and_uniqueness(self):
        assert len(PRERS_DIMENSIONS) == 11
        assert len(set(PRERS_DIMENSIONS)) == 11

    def test_prer11_is_last(self):
        # Recursive Self-Modeling closes the list (ARC-AGI-4 mapping).
        assert PRERS_DIMENSIONS[-1] == "PRER-11"

    def test_all_entries_prefixed(self):
        assert all(dim.startswith("PRER-") for dim in PRERS_DIMENSIONS)

    def test_exported_from_shared_package(self):
        import eidos_shared

        assert eidos_shared.PRERS_DIMENSIONS is PRERS_DIMENSIONS


# ============================================================================
# 2. SystemState / StateVector activation plumbing
# ============================================================================


class TestActivationState:
    def test_system_state_has_prer11_field(self):
        # Committed on main since Phase 3; the 1.0 baseline default arrives
        # with GAP1-P0-2 — this test only pins the field's existence.
        assert _SS_HAS_PRER11

    @needs_sv_prer11
    def test_state_vector_default_is_baseline(self):
        assert StateVector().prer11_activation == PRER11_BASELINE == 1.0

    @needs_sv_prer11
    def test_to_system_state_carries_value(self):
        sv = StateVector()
        sv.prer11_activation = 0.42
        assert sv.to_system_state().prer11_activation == pytest.approx(0.42)

    @needs_sv_prer11
    def test_update_from_system_state_roundtrip(self):
        sv = StateVector()
        ss = sv.to_system_state()
        ss.prer11_activation = 0.33
        sv.update_from_system_state(ss)
        assert sv.prer11_activation == pytest.approx(0.33)

    @needs_sv_prer11
    def test_serialization_roundtrip(self):
        sv = StateVector()
        sv.prer11_activation = 0.77
        restored = StateVector.from_dict(sv.to_dict())
        assert restored.prer11_activation == pytest.approx(0.77)


# ============================================================================
# 3. PRERS11Tracker — pure computation (no I/O)
# ============================================================================


class TestPRERS11Tracker:
    def test_default_baseline_and_readiness(self):
        tracker = PRERS11Tracker()
        assert tracker.activation == PRER11_BASELINE == 1.0
        # At baseline the system is exploration-ready (gap report §7.2).
        assert tracker.exploration_ready() is True

    def test_ewma_from_prers_scores(self):
        tracker = PRERS11Tracker()
        value = tracker.observe(prers_scores={"PRER-11": 0.2})
        # (1 - 0.3) * 1.0 + 0.3 * 0.2 = 0.76
        assert value == pytest.approx(0.76)

    def test_ewma_from_curiosity_drive_payload(self):
        tracker = PRERS11Tracker()
        value = tracker.observe(curiosity_drive={"drive_value": 0.8})
        # (1 - 0.3) * 1.0 + 0.3 * 0.8 = 0.94
        assert value == pytest.approx(0.94)

    def test_both_signals_average_targets(self):
        tracker = PRERS11Tracker()
        value = tracker.observe(
            prers_scores={"PRER-11": 0.4}, curiosity_drive={"drive_value": 0.8}
        )
        # target = mean(0.4, 0.8) = 0.6 → 0.7 * 1.0 + 0.3 * 0.6 = 0.88
        assert value == pytest.approx(0.88)
        assert tracker.history[-1].source == "prers_scores+curiosity"

    def test_no_signal_holds(self):
        tracker = PRERS11Tracker()
        assert tracker.observe() == pytest.approx(1.0)
        assert tracker.observe(prers_scores={}) == pytest.approx(1.0)
        assert tracker.history[-1].source == "hold"
        assert tracker.history[-1].previous == tracker.history[-1].activation

    def test_clamping_high_and_low(self):
        tracker = PRERS11Tracker(alpha=1.0)
        assert tracker.observe(prers_scores={"PRER-11": 5.0}) == 1.0
        tracker.sync_from(0.5)
        assert tracker.observe(curiosity_drive=-3.0) == 0.0

    def test_exploration_threshold_is_strict(self):
        tracker = PRERS11Tracker()
        tracker.sync_from(EXPLORATION_THRESHOLD)
        assert tracker.exploration_ready() is False  # 0.5 is NOT ready
        tracker.sync_from(0.51)
        assert tracker.exploration_ready() is True

    def test_extract_curiosity_drive(self):
        extract = PRERS11Tracker.extract_curiosity_drive
        assert extract({"drive_value": 0.7}) == pytest.approx(0.7)
        assert extract({"novelty": 0.4}) == pytest.approx(0.4)  # legacy alias
        assert extract(0.25) == pytest.approx(0.25)  # bare numeric
        assert extract(2.0) == 1.0  # clamped
        assert extract({}) is None
        assert extract(None) is None
        assert extract(True) is None  # bools rejected
        assert extract("high") is None

    def test_extract_prers11(self):
        extract = PRERS11Tracker.extract_prers11
        assert extract({"PRER-11": 0.6}) == pytest.approx(0.6)
        assert extract({"PRER-10": 0.9}) is None  # wrong dimension
        assert extract({}) is None
        assert extract(None) is None
        # Negative case: non-numeric payload must be rejected, not crash.
        malformed: dict = {"PRER-11": "x"}
        assert extract(malformed) is None
        assert extract({"PRER-11": True}) is None

    def test_sync_bridge_duck_typed(self):
        sv = SimpleNamespace(prer11_activation=0.0)
        tracker = PRERS11Tracker()
        tracker.sync_from(0.42)
        assert tracker.activation == pytest.approx(0.42)
        tracker.sync_to_state_vector(sv)
        assert sv.prer11_activation == pytest.approx(0.42)

    def test_sync_from_clamps_adopted_value(self):
        tracker = PRERS11Tracker()
        assert tracker.sync_from(9.9) == 1.0
        assert tracker.sync_from(-1.0) == 0.0

    def test_history_and_stats(self):
        tracker = PRERS11Tracker()
        tracker.observe(curiosity_drive=0.5)
        obs = tracker.history[-1]
        assert obs.source == "curiosity"
        assert obs.targets == (0.5,)
        assert obs.previous == pytest.approx(1.0)
        # 0.7 * 1.0 + 0.3 * 0.5 = 0.85
        assert obs.activation == pytest.approx(0.85)
        stats = tracker.get_stats()
        assert stats["activation"] == pytest.approx(0.85)
        assert stats["exploration_ready"] is True
        assert stats["baseline"] == 1.0
        assert stats["alpha"] == DEFAULT_EWMA_ALPHA

    def test_custom_baseline_and_alpha(self):
        tracker = PRERS11Tracker(baseline=0.8, alpha=0.5)
        assert tracker.activation == pytest.approx(0.8)
        value = tracker.observe(curiosity_drive=0.0)
        # 0.5 * 0.8 + 0.5 * 0.0 = 0.4
        assert value == pytest.approx(0.4)
        assert tracker.exploration_ready() is False

    def test_sequential_updates_converge_to_signal(self):
        tracker = PRERS11Tracker()
        for _ in range(50):
            tracker.observe(curiosity_drive=0.2)
        assert tracker.activation < 0.25  # converged toward 0.2
        assert tracker.exploration_ready() is False

    def test_clamp01_helper(self):
        assert clamp01(1.7) == 1.0
        assert clamp01(-0.2) == 0.0
        assert clamp01(0.5) == pytest.approx(0.5)


# ============================================================================
# 4. Per-motive PRERS profile structure
# ============================================================================


def _make_signature(sig_id: str = "strategic_A_W", level: float = 0.5) -> CouplingSignature:
    return CouplingSignature(
        id=sig_id,
        activation=0.8,
        valence=0.3,
        ethical_weight=0.2,
        prers_profile={dim: level for dim in PRERS_DIMENSIONS},
        stress_triggers={},
        last_fired_hours_ago=1.0,
    )


class TestPrersProfileStructure:
    def test_signature_profile_covers_all_dimensions(self):
        sig = _make_signature()
        assert set(sig.prers_profile) == set(PRERS_DIMENSIONS)
        assert all(isinstance(v, float) for v in sig.prers_profile.values())
        assert all(0.0 <= v <= 1.0 for v in sig.prers_profile.values())

    def test_compute_prers_profile_structure(self):
        hierarchy = MotiveHierarchy(soul_manager=None, coupling_monitor=None, auto_load=False)
        evolution = {dim: 0.4 for dim in PRERS_DIMENSIONS}
        profile = hierarchy._compute_prers_profile("strategic_A_W", evolution)
        assert set(profile) == set(PRERS_DIMENSIONS)
        assert all(isinstance(v, float) and 0.0 <= v <= 1.0 for v in profile.values())

    def test_compute_prers_profile_clamps_extremes(self):
        hierarchy = MotiveHierarchy(soul_manager=None, coupling_monitor=None, auto_load=False)
        profile = hierarchy._compute_prers_profile(
            "strategic_A_W", {"PRER-11": 9.0, "PRER-1": -5.0}
        )
        assert profile["PRER-11"] <= 1.0
        assert profile["PRER-1"] >= 0.0


# ============================================================================
# 5. Meaning-integration PRERS wiring (integrate_meaning_into_hierarchy)
# ============================================================================


def _make_meaning(meaning_type: MeaningType, dimensions: list[str]) -> Meaning:
    return Meaning(
        id="m-test",
        type=meaning_type,
        description="test meaning",
        abstraction_level=2,
        supporting_episodes=["g1"],
        applicable_contexts=[],
        confidence=0.8,
        valence_impact={"strategic_A_W": 0.1},
        prers_dimensions=dimensions,
    )


def _duck_hierarchy(sig: CouplingSignature) -> Any:
    """Duck-typed hierarchy: ``_find_signature`` only reads ``.signatures``.

    A real MotiveHierarchy needs a SOULManager to load signatures; the
    integration function under test is signature-source agnostic (GAP1-P1-1).
    """
    return SimpleNamespace(signatures={sig.id: sig})


class TestMeaningIntegrationPrers:
    def test_strategic_insight_boosts_profile(self):
        sig = _make_signature()
        integrate_meaning_into_hierarchy(
            _duck_hierarchy(sig),
            _make_meaning(MeaningType.STRATEGIC_INSIGHT, ["PRER-11", "PRER-7"]),
        )
        assert sig.prers_profile["PRER-11"] == pytest.approx(0.52)
        assert sig.prers_profile["PRER-7"] == pytest.approx(0.52)
        # Untouched dimensions stay put.
        assert sig.prers_profile["PRER-1"] == pytest.approx(0.5)

    def test_value_clarification_also_boosts(self):
        sig = _make_signature()
        integrate_meaning_into_hierarchy(
            _duck_hierarchy(sig),
            _make_meaning(MeaningType.VALUE_CLARIFICATION, ["PRER-6"]),
        )
        assert sig.prers_profile["PRER-6"] == pytest.approx(0.52)

    def test_other_meaning_types_do_not_boost(self):
        sig = _make_signature()
        integrate_meaning_into_hierarchy(
            _duck_hierarchy(sig),
            _make_meaning(MeaningType.PATTERN, ["PRER-11"]),
        )
        assert sig.prers_profile["PRER-11"] == pytest.approx(0.5)

    def test_boost_is_capped_at_one(self):
        sig = _make_signature(level=1.0)
        integrate_meaning_into_hierarchy(
            _duck_hierarchy(sig),
            _make_meaning(MeaningType.STRATEGIC_INSIGHT, ["PRER-11"]),
        )
        assert sig.prers_profile["PRER-11"] == pytest.approx(1.0)

    def test_valence_trend_updated_alongside(self):
        sig = _make_signature()
        integrate_meaning_into_hierarchy(
            _duck_hierarchy(sig),
            _make_meaning(MeaningType.STRATEGIC_INSIGHT, ["PRER-11"]),
        )
        # EMA alpha=0.3 toward the +0.1 impact from a 0.0 trend.
        assert sig.valence_trend == pytest.approx(0.03)


# ============================================================================
# 6. _source_to_prers mapping coverage (config/prers_mapping.yaml)
# ============================================================================


class TestSourceMapping:
    def test_newly_mapped_sources_present(self):
        mapping = get_prers_mapping()
        for source in NEWLY_MAPPED_SOURCES:
            assert source in mapping, f"{source} missing from prers_mapping.yaml"

    def test_predefined_sources_still_present(self):
        mapping = get_prers_mapping()
        for source in (
            "atrophy",
            "ethical_idle",
            "self_diagnostic",
            "valence",
            "error_pressure",
            "prer11",
            "epistemic",
            "intrinsic_desire",
            "letter_scheduled",
            "verification_report",
            "meaning_sharing",
        ):
            assert source in mapping

    def test_all_mapped_dimensions_are_valid(self):
        mapping = get_prers_mapping()
        for source, dimensions in mapping.items():
            assert set(dimensions) <= set(PRERS_DIMENSIONS), (
                f"{source} maps unknown dimensions: {set(dimensions) - set(PRERS_DIMENSIONS)}"
            )

    def test_source_to_prers_reads_mapping(self):
        mapping = get_prers_mapping()
        assert _source_to_prers("curiosity") == mapping["curiosity"]
        assert _source_to_prers("motive_alignment") == mapping["motive_alignment"]

    def test_unknown_source_falls_back_to_prer11(self):
        assert _source_to_prers("unknown_source_xyz") == ["PRER-11"]


# ============================================================================
# 7. Tick integration — curiosity drive → PERCEIVE → persistence
# ============================================================================


class StubCuriosityClient:
    """Minimal ``CuriosityClient`` double (service 8790 surface)."""

    def __init__(self, drive_value: float = 0.9, fail: bool = False):
        self.drive_value = drive_value
        self.fail = fail
        self.calls = 0

    async def get_drive(self):
        self.calls += 1
        if self.fail:
            raise RuntimeError("curiosity service unreachable")
        return {
            "drive_value": self.drive_value,
            "baseline": 0.3,
            "safety_gate_open": True,
            "timestamp": "2026-12-16T00:00:00+00:00",
        }


def _make_loop(tmp_path, curiosity=None, tracker=None):
    """Phase4TickLoop with tmp-isolated FS surfaces and fail-soft defaults."""
    config = AutonomyConfig(state_vector_path=tmp_path / "state_vector.json")
    persistence = StateVectorPersistence(config)
    teleological = create_teleological_persistence(
        storage_path=tmp_path / "teleological.json",
        motive_hierarchy=MotiveHierarchy(),
        goal_generator=AutonomousGoalGenerator(),
        goal_monitor=GoalPursuitMonitor(),
        meaning_engine=MeaningGenerationEngine(),
    )
    loop = Phase4TickLoop(
        config=config,
        state_vector=StateVector(),
        state_persistence=persistence,
        teleological_persistence=teleological,
        curiosity_client=curiosity,
        prers_tracker=tracker,
    )
    return loop, persistence


class TestTickIntegration:
    @pytest.mark.asyncio
    async def test_curiosity_drive_updates_activation(self, tmp_path):
        stub = StubCuriosityClient(drive_value=0.9)
        loop, persistence = _make_loop(tmp_path, curiosity=stub)
        result = await loop.run_tick()

        assert result.error is None
        assert stub.calls == 1
        perceive = result.step_outcome("perceive")
        assert perceive is not None and perceive.status == "completed"
        detail = perceive.detail
        assert "prer11_activation" in detail
        assert "prer11_exploration_ready" in detail

        # EWMA consistency, cross-checked against the tracker's own
        # observation record — version-independent: the adopted baseline
        # depends on the GAP1-P0-2 state plumbing (0.0 vs 1.0).
        obs = loop.prers_tracker.history[-1]
        assert obs.source == "curiosity"
        assert obs.targets == (0.9,)
        expected = (1 - DEFAULT_EWMA_ALPHA) * obs.previous + DEFAULT_EWMA_ALPHA * 0.9
        assert detail["prer11_activation"] == pytest.approx(expected)
        assert detail["prer11_exploration_ready"] == (
            detail["prer11_activation"] > EXPLORATION_THRESHOLD
        )

        # Persistence round-trip (field lands with GAP1-P0-2).
        if _SV_HAS_PRER11:
            reloaded = persistence.load()
            assert reloaded.prer11_activation == pytest.approx(
                detail["prer11_activation"]
            )

    @pytest.mark.asyncio
    async def test_curiosity_rpc_failure_is_failsoft(self, tmp_path):
        stub = StubCuriosityClient(fail=True)
        loop, _ = _make_loop(tmp_path, curiosity=stub)
        result = await loop.run_tick()

        assert result.error is None
        perceive = result.step_outcome("perceive")
        assert "curiosity_drive_error" in perceive.detail
        # No drive signal → activation held (history source == "hold").
        obs = loop.prers_tracker.history[-1]
        assert obs.source == "hold"
        assert perceive.detail["prer11_activation"] == pytest.approx(obs.previous)

    @pytest.mark.asyncio
    async def test_tick_without_curiosity_client_holds(self, tmp_path):
        loop, _ = _make_loop(tmp_path, curiosity=None)
        result = await loop.run_tick()

        assert result.error is None
        obs = loop.prers_tracker.history[-1]
        assert obs.source == "hold"
        perceive = result.step_outcome("perceive")
        assert perceive.detail["prer11_activation"] == pytest.approx(obs.activation)

    @pytest.mark.asyncio
    @pytest.mark.skipif(
        not _SV_HAS_PRER11,
        reason="needs StateVector.prer11_activation persistence (GAP1-P0-2)",
    )
    async def test_tracker_adopts_persisted_value_across_restart(self, tmp_path):
        # First process: track toward 0.9 and persist.
        loop1, persistence = _make_loop(tmp_path, curiosity=StubCuriosityClient(0.9))
        result1 = await loop1.run_tick()
        assert result1.error is None
        first_value = result1.step_outcome("perceive").detail["prer11_activation"]

        # "Restart": a fresh loop with a fresh tracker over the same storage.
        loop2, _ = _make_loop(tmp_path, curiosity=StubCuriosityClient(0.9))
        result2 = await loop2.run_tick()
        assert result2.error is None
        obs = loop2.prers_tracker.history[-1]
        # The tracker adopted the persisted value — it did NOT jump back to
        # the 1.0 baseline (G1 §4 single source of truth).
        assert obs.previous == pytest.approx(first_value)
        assert obs.previous != pytest.approx(PRER11_BASELINE) or first_value == pytest.approx(
            PRER11_BASELINE
        )