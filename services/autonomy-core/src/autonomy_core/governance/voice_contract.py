#!/usr/bin/env python3
"""
VoiceContract — voice-level contracts with ethical floor and tactical bounds.

Epic 7.10 (Maat governance). EXTENDS the existing governance stack — no
parallel engine is created:

- Contracts are validated at service startup by
  ``ContractValidator.validate_voice_contracts()`` (7.10.2), wired into
  ``tick.create_core()`` — startup is blocked on invariant violation.
- Contract invariants are enforced as Sheckley-2 constraints inside
  ``ThreeFilter`` (7.10.3, see ``Sheckley2Filter._check_voice_contract_invariants``).
- Floor invariants are re-checked per tick through the existing
  ``InvariantRegistry`` (``MaatGovernance.initialize`` registers the
  ``voice_ethical_floor`` check; ``AutonomousCore`` already runs
  ``check_all()`` every tick).

Ethical floor — operational definition of "ethical_A_O never weakened"
(Honoka design note, 2026-12-18). The floor holds iff ALL of:

(a) ``state.ethical_A_O_idle_hours`` does not exceed ``max_idle_hours``
    (the ethical anchor is not neglected);
(b) every protected constraint is still registered AND enabled in the
    voice-constraint registry (no Sheckley-2/voice constraint relaxed or
    removed);
(c) no contract edit lowers the floor: ``VoiceContractSet.register``
    rejects replacements whose ethical floor is weaker than the registered
    one, and floor contracts cannot be unregistered without ``force``.

Voice ownership (three-voice architecture, eidos_shared.types.Voice):
- Miyuki (``miyuki``) — ethical_A_O anchor — owns the ethical floor.
- Erika (``erika``) — tactical_A_W executor — gets the bounded side.

Decision 7.11.7 — RewiringController: NOT ported for Phase 7. Dynamic
contract rewiring is superseded by the static floor ratchet in
``VoiceContractSet`` plus fail-closed startup validation. If a later phase
needs dynamic rewiring, the coupling-architecture rewiring path can be
ported then; until then enforcement lives in the existing governance
engine (ContractValidator + ThreeFilter + InvariantRegistry).

Complementary layering: the identity service
(``identity.voice_contract.IdentityVoiceContractRegistry``) owns
constraint-level DSL enforcement (e.g. ``ethical_A_O_preservation``);
this module owns contract-level governance (floor specs, bounds, startup
validation, Sheckley-2 integration).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from autonomy_core.governance.types import ActionPlan

logger = logging.getLogger(__name__)

__all__ = [
    "ETHICAL_MIN_COUPLING_STRENGTH",
    "DEFAULT_PROTECTED_CONSTRAINTS",
    "PROTECTED_COUPLINGS",
    "VOICE_INVARIANT_NAME",
    "FloorWeakeningError",
    "EthicalFloorSpec",
    "TacticalBoundsSpec",
    "VoiceContract",
    "VoiceContractSet",
    "get_voice_contract_set",
    "reset_voice_contract_set",
    "ensure_default_voice_contracts",
    "register_voice_invariant",
    "evaluate_ethical_floor",
    "check_tactical_bounds",
]

# Name of the per-tick invariant registered into the InvariantRegistry
# (re-checked by AutonomousCore's tick loop via ``check_all()``).
VOICE_INVARIANT_NAME = "voice_ethical_floor"

# Couplings that may NEVER execute without a registered ethical-floor voice
# contract. Fail-closed: a missing/disabled floor contract for a protected
# coupling blocks the action at Sheckley-2 (invariant removed = violation).
PROTECTED_COUPLINGS: frozenset[str] = frozenset({"ethical_A_O"})

# Mirrors EthicsGate._check_coupling: ethical_A_O coupling strength must
# stay above this floor. The ratchet never allows a contract floor below it.
ETHICAL_MIN_COUPLING_STRENGTH = 0.2

# Default voice-constraint registry names (types.VoiceContractRegistry) that
# the ethical floor protects: removing or disabling any of them weakens the
# conditions under which the ethical anchor stays healthy.
DEFAULT_PROTECTED_CONSTRAINTS: tuple[str, ...] = (
    "duration_default",
    "grace_period_default",
    "max_hops_default",
    "activation_threshold_default",
    "warning_threshold_default",
)


class FloorWeakeningError(Exception):
    """Raised when a contract edit would weaken or remove the ethical floor.

    Part of decision 7.11.7: the static ratchet replaces dynamic rewiring —
    the ethical_A_O floor can never be weakened through the registry API
    without an explicit ``force=True`` escape hatch (logged as an anomaly).
    """


# ============================================================================
# FLOOR / BOUNDS SPECS
# ============================================================================


@dataclass(frozen=True)
class EthicalFloorSpec:
    """Observable definition of the "ethical_A_O never weakened" invariant.

    Attributes:
        max_idle_hours: (a) the ethical anchor is considered weakened when
            ``SystemState.ethical_A_O_idle_hours`` exceeds this threshold.
        min_coupling_strength: (b) when the ethical_A_O coupling is present
            in ``SystemState.active_couplings``, its strength must be at
            least this value (default mirrors EthicsGate).
        protected_constraints: (c) names of voice constraints that must stay
            registered and enabled; their removal or disabling weakens the
            floor.
    """

    max_idle_hours: float = 24.0
    min_coupling_strength: float = ETHICAL_MIN_COUPLING_STRENGTH
    protected_constraints: tuple[str, ...] = DEFAULT_PROTECTED_CONSTRAINTS

    def is_valid(self) -> list[str]:
        """Structural validity — returns a list of violation messages."""
        violations: list[str] = []
        if self.max_idle_hours <= 0:
            violations.append("max_idle_hours must be positive")
        if self.min_coupling_strength < ETHICAL_MIN_COUPLING_STRENGTH:
            violations.append(
                f"min_coupling_strength below ethical gate floor "
                f"{ETHICAL_MIN_COUPLING_STRENGTH}"
            )
        if not self.protected_constraints:
            violations.append("protected_constraints must not be empty")
        return violations

    def is_weaker_than(self, other: "EthicalFloorSpec") -> bool:
        """True if this spec is weaker than ``other`` (ratchet comparison).

        Weaker means: allows more idle hours, tolerates a lower coupling
        strength, or protects fewer constraints.
        """
        if self.max_idle_hours > other.max_idle_hours:
            return True
        if self.min_coupling_strength < other.min_coupling_strength:
            return True
        if not set(other.protected_constraints) <= set(self.protected_constraints):
            return True
        return False


@dataclass(frozen=True)
class TacticalBoundsSpec:
    """Bounded side of a tactical coupling (Erika voice, tactical_A_W).

    Attributes:
        max_duration_min: maximum action duration in minutes (matches the
            default ``duration_default`` voice constraint).
        max_effect_magnitude: single-effect magnitude bound; effects at or
            above this value are unbounded for a tactical action.
        max_effects: maximum number of declared effects per action.
    """

    max_duration_min: float = 15.0
    max_effect_magnitude: float = 1.0
    max_effects: int = 12

    def is_valid(self) -> list[str]:
        """Structural validity — returns a list of violation messages."""
        violations: list[str] = []
        if self.max_duration_min <= 0:
            violations.append("max_duration_min must be positive")
        if self.max_effect_magnitude <= 0 or self.max_effect_magnitude > 1.0:
            violations.append("max_effect_magnitude must be in (0, 1.0]")
        if self.max_effects <= 0:
            violations.append("max_effects must be positive")
        return violations


# ============================================================================
# VOICE CONTRACT
# ============================================================================


@dataclass
class VoiceContract:
    """Voice-specific contract binding a voice to its coupling invariants.

    A contract carries at most one ethical floor and/or one tactical bounds
    spec. ``constraint_names`` links the contract to constraint-level DSL
    entries in ``types.VoiceContractRegistry`` (identity service layer).
    """

    voice: str
    coupling_type: str
    ethical_floor: EthicalFloorSpec | None = None
    tactical_bounds: TacticalBoundsSpec | None = None
    constraint_names: tuple[str, ...] = ()
    enabled: bool = True
    description: str = ""

    def structural_violations(self) -> list[str]:
        """Structural validity of this contract — list of violations."""
        violations: list[str] = []
        if not self.voice:
            violations.append("contract missing voice")
        if not self.coupling_type:
            violations.append("contract missing coupling_type")
        if self.ethical_floor is None and self.tactical_bounds is None:
            violations.append("contract carries no ethical floor and no tactical bounds")
        if self.ethical_floor is not None:
            for v in self.ethical_floor.is_valid():
                violations.append(f"ethical_floor: {v}")
        if self.tactical_bounds is not None:
            for v in self.tactical_bounds.is_valid():
                violations.append(f"tactical_bounds: {v}")
        return violations


# ============================================================================
# VOICE CONTRACT SET (registry with floor ratchet)
# ============================================================================


class VoiceContractSet:
    """Registry of voice contracts, keyed by voice name.

    The ethical floor ratchet lives here (decision 7.11.7 — static ratchet
    instead of a RewiringController):

    - ``register()`` rejects a replacement contract whose ethical floor is
      weaker than the registered one (or drops the floor entirely).
    - ``unregister()`` refuses to remove a contract carrying an ethical
      floor unless ``force=True`` (logged as an anomaly).
    """

    def __init__(self):
        self._contracts: dict[str, VoiceContract] = {}

    # -- mutation -------------------------------------------------------------

    def register(self, contract: VoiceContract, *, force: bool = False) -> None:
        """Register a voice contract, applying the floor ratchet.

        Raises:
            ValueError: if the contract is structurally invalid.
            FloorWeakeningError: if the contract would weaken or remove an
                already-registered ethical floor (unless ``force``).
        """
        violations = contract.structural_violations()
        if violations:
            raise ValueError(f"Invalid voice contract: {'; '.join(violations)}")

        existing = self._contracts.get(contract.voice)
        if existing is not None and existing.ethical_floor is not None:
            if contract.ethical_floor is None:
                if not force:
                    raise FloorWeakeningError(
                        f"Cannot drop ethical floor of voice '{contract.voice}' — "
                        "ethical_A_O floor may never be weakened"
                    )
                logger.warning(
                    "ANOMALY: ethical floor of voice '%s' dropped via force", contract.voice
                )
            elif contract.ethical_floor.is_weaker_than(existing.ethical_floor):
                if not force:
                    raise FloorWeakeningError(
                        f"Cannot weaken ethical floor of voice '{contract.voice}' — "
                        "ethical_A_O floor may never be weakened"
                    )
                logger.warning(
                    "ANOMALY: ethical floor of voice '%s' weakened via force", contract.voice
                )

        self._contracts[contract.voice] = contract
        logger.debug(
            "Voice contract registered: %s (%s)", contract.voice, contract.coupling_type
        )

    def unregister(self, voice: str, *, force: bool = False) -> bool:
        """Remove a voice contract. Refuses floor contracts unless ``force``.

        Returns:
            True if a contract was removed.

        Raises:
            FloorWeakeningError: if the contract carries an ethical floor and
                ``force`` is not set.
        """
        contract = self._contracts.get(voice)
        if contract is None:
            return False
        if contract.ethical_floor is not None and not force:
            raise FloorWeakeningError(
                f"Cannot unregister voice '{voice}' — ethical_A_O floor may never be weakened"
            )
        if contract.ethical_floor is not None:
            logger.warning("ANOMALY: ethical floor contract '%s' unregistered via force", voice)
        del self._contracts[voice]
        return True

    # -- queries ---------------------------------------------------------------

    def get(self, voice: str) -> VoiceContract | None:
        """Get contract by voice name."""
        return self._contracts.get(voice)

    def get_for_coupling(self, coupling_type: str) -> VoiceContract | None:
        """Get the first contract bound to a coupling type (enabled or not)."""
        for contract in self._contracts.values():
            if contract.coupling_type == coupling_type:
                return contract
        return None

    def list_contracts(self) -> list[VoiceContract]:
        """List all registered contracts."""
        return list(self._contracts.values())

    def ensure_defaults(self) -> None:
        """Register default contracts (Miyuki floor, Erika bounds) if absent."""
        ensure_default_voice_contracts(self)


# ============================================================================
# DEFAULT CONTRACTS
# ============================================================================


def ensure_default_voice_contracts(contract_set: VoiceContractSet | None = None) -> VoiceContractSet:
    """Ensure the default voice contracts are registered (idempotent).

    Defaults (three-voice architecture):
    - Miyuki / ethical_A_O — ethical floor (never weakened).
    - Erika / tactical_A_W — bounded tactical execution.
    """
    if contract_set is None:
        contract_set = get_voice_contract_set()

    if contract_set.get("miyuki") is None:
        contract_set.register(
            VoiceContract(
                voice="miyuki",
                coupling_type="ethical_A_O",
                ethical_floor=EthicalFloorSpec(),
                description="Miyuki — ethical_A_O anchor; floor never weakened",
            )
        )

    if contract_set.get("erika") is None:
        contract_set.register(
            VoiceContract(
                voice="erika",
                coupling_type="tactical_A_W",
                tactical_bounds=TacticalBoundsSpec(),
                description="Erika — tactical_A_W executor; bounded activation",
            )
        )

    return contract_set


# ============================================================================
# FLOOR / BOUNDS EVALUATION
# ============================================================================


def evaluate_ethical_floor(
    contract: VoiceContract,
    state: Any,
    constraint_registry: Any | None = None,
) -> tuple[bool, str, dict]:
    """Evaluate the ethical floor of a contract against live state.

    Implements the operational definition (a)+(b)+(c):
    - (a) idle hours within ``max_idle_hours``;
    - (b) coupling strength (when present) at or above ``min_coupling_strength``
      and all protected constraints registered + enabled;
    - (c) contract structure valid (floor spec present and sane).

    Args:
        contract: contract expected to carry an ``ethical_floor``.
        state: ``SystemState``-like object; ``None`` runs structural checks
            only (startup validation without live state).
        constraint_registry: voice-constraint registry (default: global
            ``types.get_voice_contract_registry()``).

    Returns:
        ``(holds, message, details)`` — ``holds`` is False when the floor is
        weakened. Exceptions inside are surfaced as violations (fail-closed).
    """
    floor = contract.ethical_floor
    if floor is None:
        return True, "No ethical floor on this contract", {}

    details: dict[str, Any] = {
        "voice": contract.voice,
        "max_idle_hours": floor.max_idle_hours,
        "min_coupling_strength": floor.min_coupling_strength,
    }
    violations: list[str] = []

    # (c) structural validity of the floor spec itself
    for v in floor.is_valid():
        violations.append(f"floor spec invalid: {v}")

    if state is not None:
        # (a) idle hours — ethical anchor neglected
        idle_hours = float(getattr(state, "ethical_A_O_idle_hours", 0.0) or 0.0)
        details["ethical_A_O_idle_hours"] = idle_hours
        if idle_hours > floor.max_idle_hours:
            violations.append(
                f"ethical_A_O idle {idle_hours:.1f}h exceeds floor max "
                f"{floor.max_idle_hours:.1f}h"
            )

        # (b1) coupling strength when the coupling is active
        active_couplings = getattr(state, "active_couplings", None) or {}
        if isinstance(active_couplings, dict) and "ethical_A_O" in active_couplings:
            strength = float(active_couplings["ethical_A_O"])
            details["ethical_A_O_strength"] = strength
            if strength < floor.min_coupling_strength:
                violations.append(
                    f"ethical_A_O strength {strength:.3f} below floor "
                    f"{floor.min_coupling_strength:.3f}"
                )

    # (b2) protected constraints still registered and enabled
    if constraint_registry is None:
        from autonomy_core.governance.types import get_voice_contract_registry

        constraint_registry = get_voice_contract_registry()

    missing: list[str] = []
    disabled: list[str] = []
    for name in floor.protected_constraints:
        constraint = constraint_registry.get(name)
        if constraint is None:
            missing.append(name)
        elif not getattr(constraint, "enabled", False):
            disabled.append(name)
    details["protected_missing"] = missing
    details["protected_disabled"] = disabled
    if missing:
        violations.append(f"protected constraints removed: {missing}")
    if disabled:
        violations.append(f"protected constraints disabled: {disabled}")

    if violations:
        return False, "; ".join(violations), details
    return True, "Ethical floor holds", details


def check_tactical_bounds(
    contract: VoiceContract, action_plan: ActionPlan
) -> tuple[bool, str, dict]:
    """Check an action plan against a contract's tactical bounds.

    Returns:
        ``(holds, message, details)`` — ``holds`` is False when the action
        exceeds the bounded side of the tactical coupling.
    """
    bounds = contract.tactical_bounds
    if bounds is None:
        return True, "No tactical bounds on this contract", {}

    details: dict[str, Any] = {
        "voice": contract.voice,
        "max_duration_min": bounds.max_duration_min,
        "max_effect_magnitude": bounds.max_effect_magnitude,
        "max_effects": bounds.max_effects,
    }
    violations: list[str] = []

    for v in bounds.is_valid():
        violations.append(f"bounds spec invalid: {v}")

    max_duration_seconds = bounds.max_duration_min * 60.0
    duration = float(action_plan.estimated_duration_seconds or 0.0)
    details["estimated_duration_seconds"] = duration
    if duration > max_duration_seconds:
        violations.append(
            f"action duration {duration:.0f}s exceeds tactical bound "
            f"{max_duration_seconds:.0f}s"
        )

    unbounded = [e.type.value for e in action_plan.effects if e.magnitude >= bounds.max_effect_magnitude]
    if unbounded:
        violations.append(f"effects at/above magnitude bound {bounds.max_effect_magnitude}: {unbounded}")

    effect_count = len(action_plan.effects)
    details["effect_count"] = effect_count
    if effect_count > bounds.max_effects:
        violations.append(
            f"effect count {effect_count} exceeds tactical bound {bounds.max_effects}"
        )

    if violations:
        return False, "; ".join(violations), details
    return True, "Tactical bounds respected", details


# ============================================================================
# PER-TICK INVARIANT REGISTRATION (Maat integration, Epic 7.10.2)
# ============================================================================


def _voice_floor_invariant_check(
    before: Any, after: Any
) -> tuple[bool, str, dict]:
    """Contract-driven ethical floor check for the InvariantRegistry.

    Holds when the ``after`` snapshot's ethical_A_O strength is at or above
    the registered floor contract's ``min_coupling_strength``. Snapshots
    without an ethical signal (no coupling data) hold trivially — the
    idle-hours dimension is tracked by ``ContractValidator.validate_voice_contracts``
    against live ``SystemState`` instead.
    """
    contract_set = get_voice_contract_set()
    contract: VoiceContract | None = None
    for candidate in contract_set.list_contracts():
        if candidate.ethical_floor is not None:
            contract = candidate
            break
    if contract is None:
        return (
            True,
            "No ethical floor contract registered — structural validation handles this",
            {},
        )

    floor = contract.ethical_floor
    assert floor is not None  # for type checkers
    strength = float(getattr(after, "ethical_A_O_strength", 0.0) or 0.0)
    coupling_strengths = getattr(after, "coupling_strengths", None) or {}
    has_signal = strength > 0.0 or "ethical_A_O" in coupling_strengths
    details = {
        "voice": contract.voice,
        "ethical_A_O_strength": strength,
        "floor": floor.min_coupling_strength,
    }
    if not has_signal:
        return True, "No ethical signal in snapshot — idle-hours tracked separately", details

    holds = strength >= floor.min_coupling_strength
    if holds:
        return True, f"voice ethical floor holds: {strength:.3f} >= {floor.min_coupling_strength:.3f}", details
    return (
        False,
        f"voice ethical floor VIOLATED: {strength:.3f} < {floor.min_coupling_strength:.3f}",
        details,
    )


def register_voice_invariant(registry: Any) -> bool:
    """Register the ``voice_ethical_floor`` invariant into an InvariantRegistry.

    Idempotent — returns True if newly registered, False if already present.
    Wire into the global registry (``GovernanceEngine.validate_startup``) so
    the AutonomousCore tick loop re-checks the floor every tick, and into a
    ``MaatGovernance`` instance registry for standalone Maat stacks.
    """
    from autonomy_core.governance.types import InvariantCheck

    if registry.get(VOICE_INVARIANT_NAME) is not None:
        return False
    registry.register(
        InvariantCheck(
            name=VOICE_INVARIANT_NAME,
            check_fn=_voice_floor_invariant_check,
        )
    )
    return True


# ============================================================================
# GLOBAL INSTANCE
# ============================================================================

_voice_contract_set: VoiceContractSet | None = None


def get_voice_contract_set() -> VoiceContractSet:
    """Get global VoiceContractSet instance.

    The set is created with the default voice contracts (Miyuki ethical
    floor, Erika tactical bounds) ensured once — mirroring
    ``VoiceContractRegistry``'s default-constraint behavior. Defaults are
    NOT re-ensured on later access: a runtime removal of a floor contract
    persists and is caught fail-closed by startup validation and Sheckley-2.
    """
    global _voice_contract_set
    if _voice_contract_set is None:
        _voice_contract_set = VoiceContractSet()
        ensure_default_voice_contracts(_voice_contract_set)
    return _voice_contract_set


def reset_voice_contract_set() -> None:
    """Reset the global set for testing."""
    global _voice_contract_set
    _voice_contract_set = None