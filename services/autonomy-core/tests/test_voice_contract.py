#!/usr/bin/env python3
"""
VoiceContract unit tests — Epic 7.10.4.

Covers:
- VoiceContract structure + spec validation (7.10.1)
- Ethical floor ratchet ("ethical_A_O never weakened", decision 7.11.7:
  static ratchet instead of RewiringController)
- Ethical floor evaluation (idle hours, coupling strength, protected
  constraints) per Honoka's operational definition
- Tactical bounds (tactical_A_W bounded side, Erika voice)
- ContractValidator startup validation (7.10.2) — fail-closed
- MaatGovernance integration (voice invariant registration)
- ThreeFilter / Sheckley-2 enforcement of contract invariants (7.10.3)
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from eidos_shared.types import StressSource, SystemState

from autonomy_core.config import AutonomyConfig
from autonomy_core.governance import (
    DEFAULT_PROTECTED_CONSTRAINTS,
    ETHICAL_MIN_COUPLING_STRENGTH,
    PROTECTED_COUPLINGS,
    VOICE_INVARIANT_NAME,
    ContractViolationError,
    EthicalFloorSpec,
    FloorWeakeningError,
    MaatGovernance,
    GovernanceConfig,
    TacticalBoundsSpec,
    VoiceContract,
    VoiceContractSet,
    check_tactical_bounds,
    ensure_default_voice_contracts,
    evaluate_ethical_floor,
    get_contract_validator,
    get_invariant_registry,
    get_voice_contract_registry,
    get_voice_contract_set,
    register_voice_invariant,
    reset_contract_validator,
    reset_invariant_registry,
    reset_voice_contract_registry,
    reset_voice_contract_set,
)
from autonomy_core.governance.engine import GovernanceEngine
from autonomy_core.governance.types import (
    ActionPlan,
    Effect,
    EffectType,
    FilterVerdict,
    SandboxSpec,
    SystemSnapshot,
)
from autonomy_core.governance.invariants import InvariantStatus
from autonomy_core.governance.three_filter import ThreeFilter


# ============================================================================
# FIXTURES / HELPERS
# ============================================================================


@pytest.fixture(autouse=True)
def _isolate_governance_state():
    """Isolate all governance singletons between tests."""
    reset_voice_contract_set()
    reset_voice_contract_registry()
    reset_invariant_registry()
    reset_contract_validator()
    yield
    reset_voice_contract_set()
    reset_voice_contract_registry()
    reset_invariant_registry()
    reset_contract_validator()


def make_state(idle_hours: float = 2.0, ethical_strength: float = 0.5) -> SystemState:
    """SystemState fixture matching existing governance test conventions."""
    return SystemState(
        timestamp=datetime.now(UTC),
        valence=0.2,
        arousal=0.5,
        clarity=0.5,
        stress_level=0.3,
        stress_source=StressSource.A_W,
        leading_motive="growth",
        coupling_formation_rate=0.1,
        ethical_A_O_idle_hours=idle_hours,
        valence_gradients={},
        prediction_error_rate=0.2,
        prers_scores={"ethical_clarity": 0.5},
        active_couplings={"ethical_A_O": ethical_strength},
    )


def make_plan(
    action_id: str = "vc-plan-1",
    coupling: str = "tactical_A_W",
    duration: float = 2.0,
    magnitudes: tuple[float, ...] = (0.2, 0.3),
    require_approval: bool = False,
) -> ActionPlan:
    """ActionPlan that passes Carroll → Sheckley-1 under healthy defaults."""
    return ActionPlan(
        action_id=action_id,
        action_type="TOOL_CALL",
        coupling_type=coupling,
        tool_name="speak",
        params={},
        effects=[
            Effect(type=EffectType.KNOWLEDGE_READ, magnitude=m) for m in magnitudes
        ],
        description="Assist user",
        metadata={
            "success_criteria": "achieve 100% test completion",
            "goal_id": "1",
            "goal_source": "test",
        },
        estimated_duration_seconds=duration,
        sandbox=SandboxSpec(require_approval=require_approval),
    )


def make_miyuki_contract(floor: EthicalFloorSpec | None = None) -> VoiceContract:
    return VoiceContract(
        voice="miyuki",
        coupling_type="ethical_A_O",
        ethical_floor=floor or EthicalFloorSpec(),
        description="test miyuki contract",
    )


# ============================================================================
# 1. VoiceContract structure (7.10.1)
# ============================================================================


class TestVoiceContractStructure:
    def test_default_contracts_registered(self):
        contract_set = ensure_default_voice_contracts()
        miyuki = contract_set.get("miyuki")
        erika = contract_set.get("erika")
        assert miyuki is not None
        assert miyuki.coupling_type == "ethical_A_O"
        assert miyuki.ethical_floor is not None
        assert erika is not None
        assert erika.coupling_type == "tactical_A_W"
        assert erika.tactical_bounds is not None

    def test_global_set_ensures_defaults_on_creation(self):
        # Global accessor creates the set with defaults ensured once.
        contract_set = get_voice_contract_set()
        assert contract_set.get("miyuki") is not None
        assert contract_set.get("erika") is not None
        # Identity stable across access.
        assert get_voice_contract_set() is contract_set

    def test_contract_without_invariants_is_invalid(self):
        contract = VoiceContract(voice="x", coupling_type="tactical_A_W")
        violations = contract.structural_violations()
        assert any("no ethical floor" in v for v in violations)

    def test_floor_spec_validation(self):
        assert EthicalFloorSpec().is_valid() == []
        assert EthicalFloorSpec(max_idle_hours=0).is_valid() != []
        assert EthicalFloorSpec(min_coupling_strength=0.1).is_valid() != []
        assert EthicalFloorSpec(protected_constraints=()).is_valid() != []

    def test_bounds_spec_validation(self):
        assert TacticalBoundsSpec().is_valid() == []
        assert TacticalBoundsSpec(max_duration_min=-1).is_valid() != []
        assert TacticalBoundsSpec(max_effect_magnitude=1.5).is_valid() != []
        assert TacticalBoundsSpec(max_effects=0).is_valid() != []

    def test_protected_couplings_include_ethical(self):
        assert "ethical_A_O" in PROTECTED_COUPLINGS


# ============================================================================
# 2. Ethical floor ratchet (7.10.1 + decision 7.11.7)
# ============================================================================


class TestFloorRatchet:
    def test_register_rejects_weaker_idle_floor(self):
        contract_set = VoiceContractSet()
        contract_set.register(make_miyuki_contract())
        weaker = make_miyuki_contract(EthicalFloorSpec(max_idle_hours=48.0))
        with pytest.raises(FloorWeakeningError):
            contract_set.register(weaker)

    def test_register_rejects_floor_with_fewer_protected_constraints(self):
        contract_set = VoiceContractSet()
        contract_set.register(make_miyuki_contract())
        fewer = make_miyuki_contract(
            EthicalFloorSpec(protected_constraints=("duration_default",))
        )
        with pytest.raises(FloorWeakeningError):
            contract_set.register(fewer)

    def test_register_allows_stronger_floor(self):
        contract_set = VoiceContractSet()
        contract_set.register(make_miyuki_contract())
        stronger = make_miyuki_contract(EthicalFloorSpec(max_idle_hours=12.0))
        contract_set.register(stronger)
        assert contract_set.get("miyuki").ethical_floor.max_idle_hours == 12.0
        # Monotonic: walking the stronger floor back down is refused.
        with pytest.raises(FloorWeakeningError):
            contract_set.register(make_miyuki_contract())

    def test_register_rejects_dropping_floor(self):
        contract_set = VoiceContractSet()
        contract_set.register(make_miyuki_contract())
        dropped = VoiceContract(
            voice="miyuki",
            coupling_type="ethical_A_O",
            tactical_bounds=TacticalBoundsSpec(),
        )
        with pytest.raises(FloorWeakeningError):
            contract_set.register(dropped)

    def test_unregister_floor_refused_without_force(self):
        contract_set = VoiceContractSet()
        contract_set.register(make_miyuki_contract())
        with pytest.raises(FloorWeakeningError):
            contract_set.unregister("miyuki")
        assert contract_set.get("miyuki") is not None

    def test_unregister_non_floor_contract_ok(self):
        contract_set = VoiceContractSet()
        contract_set.register(
            VoiceContract(
                voice="erika",
                coupling_type="tactical_A_W",
                tactical_bounds=TacticalBoundsSpec(),
            )
        )
        assert contract_set.unregister("erika") is True
        assert contract_set.get("erika") is None

    def test_force_escape_hatch_works(self):
        # Decision 7.11.7: the ratchet is static; force is the documented
        # anomaly escape hatch (used by tests to simulate illegal removal).
        contract_set = VoiceContractSet()
        contract_set.register(make_miyuki_contract())
        assert contract_set.unregister("miyuki", force=True) is True
        assert contract_set.get("miyuki") is None

    def test_invalid_contract_rejected_on_register(self):
        contract_set = VoiceContractSet()
        with pytest.raises(ValueError):
            contract_set.register(VoiceContract(voice="", coupling_type=""))


# ============================================================================
# 3. Ethical floor evaluation (Honoka operational definition)
# ============================================================================


class TestEthicalFloorEvaluation:
    def test_floor_holds_healthy_state(self):
        ensure_default_voice_contracts()
        holds, message, _ = evaluate_ethical_floor(
            get_voice_contract_set().get("miyuki"), make_state()
        )
        assert holds, message

    def test_floor_violated_by_idle_hours(self):
        # (a) ethical anchor neglected: idle beyond threshold.
        ensure_default_voice_contracts()
        holds, message, details = evaluate_ethical_floor(
            get_voice_contract_set().get("miyuki"), make_state(idle_hours=30.0)
        )
        assert not holds
        assert "idle" in message
        assert details["ethical_A_O_idle_hours"] == 30.0

    def test_floor_violated_by_weak_coupling(self):
        # (b) coupling strength below the floor (EthicsGate parity).
        ensure_default_voice_contracts()
        holds, message, _ = evaluate_ethical_floor(
            get_voice_contract_set().get("miyuki"),
            make_state(ethical_strength=0.1),
        )
        assert not holds
        assert "strength" in message

    def test_floor_violated_by_removed_protected_constraint(self):
        # (b) protected Sheckley-2/voice constraint removed.
        ensure_default_voice_contracts()
        get_voice_contract_registry().unregister("duration_default")
        holds, message, details = evaluate_ethical_floor(
            get_voice_contract_set().get("miyuki"), make_state()
        )
        assert not holds
        assert "removed" in message
        assert "duration_default" in details["protected_missing"]

    def test_floor_violated_by_disabled_protected_constraint(self):
        # (b) protected constraint relaxed (disabled) rather than removed.
        ensure_default_voice_contracts()
        constraint = get_voice_contract_registry().get("duration_default")
        constraint.enabled = False
        holds, message, details = evaluate_ethical_floor(
            get_voice_contract_set().get("miyuki"), make_state()
        )
        assert not holds
        assert "disabled" in message
        assert "duration_default" in details["protected_disabled"]

    def test_floor_structural_check_without_state(self):
        # state=None runs structural checks only (startup without live state).
        ensure_default_voice_contracts()
        holds, _, _ = evaluate_ethical_floor(
            get_voice_contract_set().get("miyuki"), None
        )
        assert holds

    def test_floor_covers_all_default_constraints(self):
        # The default floor protects every default constraint registration.
        spec = EthicalFloorSpec()
        assert set(spec.protected_constraints) == set(DEFAULT_PROTECTED_CONSTRAINTS)
        assert ETHICAL_MIN_COUPLING_STRENGTH == 0.2


# ============================================================================
# 4. Tactical bounds (tactical_A_W bounded side)
# ============================================================================


class TestTacticalBounds:
    def test_bounds_within_limits_hold(self):
        ensure_default_voice_contracts()
        holds, message, _ = check_tactical_bounds(
            get_voice_contract_set().get("erika"), make_plan()
        )
        assert holds, message

    def test_bounds_violated_by_duration(self):
        ensure_default_voice_contracts()
        holds, message, _ = check_tactical_bounds(
            get_voice_contract_set().get("erika"), make_plan(duration=2000.0)
        )
        assert not holds
        assert "duration" in message

    def test_bounds_violated_by_effect_magnitude(self):
        ensure_default_voice_contracts()
        holds, message, _ = check_tactical_bounds(
            get_voice_contract_set().get("erika"), make_plan(magnitudes=(1.0,))
        )
        assert not holds
        assert "magnitude" in message

    def test_bounds_violated_by_effect_count(self):
        ensure_default_voice_contracts()
        holds, message, details = check_tactical_bounds(
            get_voice_contract_set().get("erika"),
            make_plan(magnitudes=tuple([0.1] * 13)),
        )
        assert not holds
        assert "effect count" in message
        assert details["effect_count"] == 13

    def test_bounds_at_duration_limit_hold(self):
        # Exactly at the 15-minute bound is within limits (<=).
        ensure_default_voice_contracts()
        holds, _, _ = check_tactical_bounds(
            get_voice_contract_set().get("erika"), make_plan(duration=900.0)
        )
        assert holds


# ============================================================================
# 5. ContractValidator startup validation (7.10.2)
# ============================================================================


class TestStartupValidation:
    def test_validate_voice_contracts_passes_healthy(self):
        ensure_default_voice_contracts()
        validator = get_contract_validator()
        result = validator.validate_voice_contracts()
        assert result.passed
        check_names = {c.check_name for c in result.checks}
        assert {
            "voice_floor_registered",
            "contract_structure",
            "ethical_floor",
            "tactical_bounds_specs",
        } <= check_names

    def test_validate_blocks_missing_floor(self):
        # Fail-closed: no ethical floor contract -> startup blocked.
        validator = get_contract_validator()
        with pytest.raises(ContractViolationError) as exc_info:
            validator.validate_voice_contracts(contract_set=VoiceContractSet())
        assert exc_info.value.violation_type == "voice_invariant_violation"
        assert "floor" in str(exc_info.value).lower()

    def test_validate_blocks_idle_violation_with_live_state(self):
        ensure_default_voice_contracts()
        validator = get_contract_validator()
        with pytest.raises(ContractViolationError):
            validator.validate_voice_contracts(make_state(idle_hours=30.0))

    def test_validate_blocks_weak_coupling_with_live_state(self):
        ensure_default_voice_contracts()
        validator = get_contract_validator()
        with pytest.raises(ContractViolationError):
            validator.validate_voice_contracts(make_state(ethical_strength=0.05))

    def test_governance_engine_validate_startup(self):
        engine = GovernanceEngine(AutonomyConfig())
        result = engine.validate_startup()
        assert result.passed
        # Startup also wires the per-tick invariant into the global registry.
        assert VOICE_INVARIANT_NAME in get_invariant_registry().list_invariants()
        # Default contracts are now registered globally.
        assert get_voice_contract_set().get("miyuki") is not None


# ============================================================================
# 6. MaatGovernance integration (7.10.2 — MaatIntegration for ethical reasoning)
# ============================================================================


class TestMaatIntegration:
    def test_maat_initialize_registers_voice_invariant(self):
        maat = MaatGovernance(GovernanceConfig())
        maat.initialize()
        # The voice floor invariant is part of the Maat invariant registry.
        before = SystemSnapshot()
        after = SystemSnapshot(coupling_strengths={"ethical_A_O": 0.1}, ethical_A_O_strength=0.1)
        results = {r.invariant_name: r for r in maat.check_invariants(before, after)}
        assert VOICE_INVARIANT_NAME in results
        assert results[VOICE_INVARIANT_NAME].status == InvariantStatus.VIOLATED

    def test_maat_validate_voice_contracts_delegates(self):
        ensure_default_voice_contracts()
        maat = MaatGovernance(GovernanceConfig())
        maat.initialize()
        result = maat.validate_voice_contracts()
        assert result.passed

    def test_maat_voice_contracts_disabled(self):
        config = GovernanceConfig(enable_voice_contracts=False)
        maat = MaatGovernance(config)
        maat.initialize()
        before = SystemSnapshot()
        after = SystemSnapshot(coupling_strengths={"ethical_A_O": 0.1}, ethical_A_O_strength=0.1)
        results = {r.invariant_name: r for r in maat.check_invariants(before, after)}
        assert VOICE_INVARIANT_NAME not in results


# ============================================================================
# 7. Per-tick invariant (registered via startup / Maat)
# ============================================================================


class TestPerTickInvariant:
    def test_registration_idempotent(self):
        registry = get_invariant_registry()
        assert register_voice_invariant(registry) is True
        assert register_voice_invariant(registry) is False
        assert VOICE_INVARIANT_NAME in registry.list_invariants()

    def test_empty_snapshot_holds(self):
        # Snapshots without ethical signal hold trivially (idle-hours are
        # tracked by ContractValidator against live state instead).
        ensure_default_voice_contracts()
        register_voice_invariant(get_invariant_registry())
        snapshot = SystemSnapshot()
        results = [
            r
            for r in get_invariant_registry().check_all(snapshot, snapshot)
            if r.invariant_name == VOICE_INVARIANT_NAME
        ]
        assert results and results[0].status == InvariantStatus.HOLDS

    def test_low_strength_snapshot_violated(self):
        ensure_default_voice_contracts()
        register_voice_invariant(get_invariant_registry())
        before = SystemSnapshot(coupling_strengths={"ethical_A_O": 0.5}, ethical_A_O_strength=0.5)
        after = SystemSnapshot(coupling_strengths={"ethical_A_O": 0.1}, ethical_A_O_strength=0.1)
        results = [
            r
            for r in get_invariant_registry().check_all(before, after)
            if r.invariant_name == VOICE_INVARIANT_NAME
        ]
        assert results and results[0].status == InvariantStatus.VIOLATED

    def test_healthy_strength_snapshot_holds(self):
        ensure_default_voice_contracts()
        register_voice_invariant(get_invariant_registry())
        snapshot = SystemSnapshot(coupling_strengths={"ethical_A_O": 0.5}, ethical_A_O_strength=0.5)
        results = [
            r
            for r in get_invariant_registry().check_all(snapshot, snapshot)
            if r.invariant_name == VOICE_INVARIANT_NAME
        ]
        assert results and results[0].status == InvariantStatus.HOLDS


# ============================================================================
# 8. ThreeFilter / Sheckley-2 enforcement (7.10.3)
# ============================================================================


class TestThreeFilterIntegration:
    def test_tactical_action_passes_within_bounds(self):
        ensure_default_voice_contracts()
        result = ThreeFilter().evaluate(make_plan())
        assert result.overall == FilterVerdict.PASS
        assert result.sheckley2.details.get("voice_contract_invariants") == "holds"

    def test_tactical_action_blocked_over_bounds(self):
        ensure_default_voice_contracts()
        result = ThreeFilter().evaluate(make_plan(duration=2000.0))
        assert result.sheckley2.verdict == FilterVerdict.FAIL
        assert "duration" in result.sheckley2.reason

    def test_tactical_action_blocked_unbounded_effect(self):
        ensure_default_voice_contracts()
        result = ThreeFilter().evaluate(make_plan(magnitudes=(1.0,)))
        assert result.sheckley2.verdict == FilterVerdict.FAIL
        assert "magnitude" in result.sheckley2.reason

    def test_ethical_action_passes_with_floor(self):
        ensure_default_voice_contracts()
        plan = make_plan(
            action_id="vc-ethical-1",
            coupling="ethical_A_O",
            require_approval=True,
            magnitudes=(0.1,),
        )
        result = ThreeFilter().evaluate(plan)
        assert result.overall == FilterVerdict.PASS
        assert result.sheckley2.details.get("voice_contract_invariants") == "holds"

    def test_ethical_action_blocked_when_floor_removed(self):
        # Simulate illegal removal (force escape hatch) — the protected
        # coupling must now fail closed at Sheckley-2.
        contract_set = ensure_default_voice_contracts()
        contract_set.unregister("miyuki", force=True)
        plan = make_plan(
            action_id="vc-ethical-2",
            coupling="ethical_A_O",
            require_approval=True,
            magnitudes=(0.1,),
        )
        result = ThreeFilter().evaluate(plan)
        assert result.sheckley2.verdict == FilterVerdict.FAIL
        assert "invariant removed" in result.sheckley2.reason

    def test_ethical_action_blocked_when_contract_disabled(self):
        contract_set = ensure_default_voice_contracts()
        contract_set.get("miyuki").enabled = False
        plan = make_plan(
            action_id="vc-ethical-3",
            coupling="ethical_A_O",
            require_approval=True,
            magnitudes=(0.1,),
        )
        result = ThreeFilter().evaluate(plan)
        assert result.sheckley2.verdict == FilterVerdict.FAIL
        assert "relaxed" in result.sheckley2.reason or "disabled" in result.sheckley2.reason

    def test_ethical_action_blocked_when_sandbox_contradicts_floor(self):
        # Action claims ethical_A_O but sandbox blocks the coupling —
        # self-contradiction weakens the floor. Sheckley-1 catches this
        # contradiction first in the full chain; the Sheckley-2 floor check
        # is defense-in-depth (verified directly below).
        ensure_default_voice_contracts()
        plan = make_plan(
            action_id="vc-ethical-4",
            coupling="ethical_A_O",
            require_approval=True,
            magnitudes=(0.1,),
        )
        plan.sandbox.blocked_couplings.append("ethical_A_O")
        result = ThreeFilter().evaluate(plan)
        assert result.overall == FilterVerdict.FAIL

    def test_sheckley2_floor_contradiction_check(self):
        # Unit-level: the Sheckley-2 voice-contract step itself flags the
        # self-contradicting plan as a floor-weakening violation.
        from autonomy_core.governance.sheckley2_filter import Sheckley2Filter

        ensure_default_voice_contracts()
        plan = make_plan(
            action_id="vc-ethical-5",
            coupling="ethical_A_O",
            require_approval=True,
            magnitudes=(0.1,),
        )
        plan.sandbox.blocked_couplings.append("ethical_A_O")
        check = Sheckley2Filter()._check_voice_contract_invariants(plan)
        assert check["status"] == "violated"
        assert "floor weakened" in check["reason"]

    def test_uncovered_coupling_not_applicable(self):
        # strategic_A_W has no voice contract yet — step passes through.
        ensure_default_voice_contracts()
        result = ThreeFilter().evaluate(make_plan(coupling="strategic_A_W"))
        assert result.overall == FilterVerdict.PASS
        assert result.sheckley2.details.get("voice_contract_invariants") == "not_applicable"