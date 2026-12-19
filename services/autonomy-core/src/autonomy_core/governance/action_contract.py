#!/usr/bin/env python3
"""
Action Contract Registry — pattern-matched action contracts.

Migrated from ``coupling_architecture/governance/contract_loader.py`` under
Captain Decision #2 (docs/decisions/phase8/01-captain-decisions.md @ 2f92b14).

Scope boundary (Sheckley-1 gate, see kanban t_29656bcd):
  * Component-level YAML loading stays with ``ComponentContractRegistry``.
  * Per-plan fail-closed enforcement stays with ``ContractValidator``.
  * What this module adds is the missing layer: contracts keyed by *action
    pattern* (op / coupling_type / tool / goal_source) that are matched against
    an ``ActionPlan`` and merged by specificity before enforcement.

Contract sources (dual-schema ingest, no duplication):
  * ``pattern:`` key  — legacy action-contract schema, ported as-is.
  * ``subsystem:`` key — the existing eidos ``config/contracts/*.yaml`` family
    (terminal / git / llm / network / file_ops), mapped via documented field
    correspondence. These files were previously validated structurally by
    ``scripts/config_validate.py`` (LB-01) but loaded by no runtime code; this
    registry is what makes them consumable without creating a second source of
    truth.
  * ``components.yaml`` is skipped on purpose — ``ComponentContractRegistry``
    owns it (single-source principle).

Legacy defects fixed during the port (not copied):
  #5  ``ActionContract.matches`` called ``.value`` on action_type/coupling_type;
      eidos ``ActionPlan`` carries plain ``str`` — the call raised AttributeError.
  #6  the builtin fallback invented check names and hard-coded limits
      (``max_tokens=4000``, ``max_cpu_seconds=300``) with no eidos source. The
      port emits only checks ``ContractValidator`` actually implements and
      takes limits from the plan itself.
  #7  limit merging used a bare ``min()``, raising TypeError on non-numeric
      limits. ``_merge_limit`` now type-guards.
  #10 unknown pattern keys were silently ignored, so a typo'd key made a
      contract match *every* action. Unknown keys now fail closed.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from autonomy_core.governance.types import (
    ActionPlan,
    ReversibilityLevel,
)
from autonomy_core.governance.voice_contract import VOICE_INVARIANT_NAME

logger = logging.getLogger(__name__)

#: Base precondition checks for the builtin fail-closed contract.
#:
#: Mirrors ``ContractValidator.builtin_checks`` (contract_validator.py) — the
#: only checks eidos actually implements. Kept as a literal so this module does
#: not import the validator at module load; ``tests/test_action_contract.py``
#: asserts the two stay in sync.
BUILTIN_BASE_CHECKS: tuple[str, ...] = (
    "effects_contract",
    "success_criteria",
    "rollback_spec",
    "approval_requirements",
    "resource_limits",
    "sandbox_constraints",
    "coupling_readiness",
    "goal_alignment",
)

#: Contract files owned by another registry — skipped to preserve single-source.
_OWNED_ELSEWHERE: frozenset[str] = frozenset({"components.yaml"})

#: Pattern keys understood by :meth:`ActionContract.matches`.
_PATTERN_KEYS: frozenset[str] = frozenset(
    {"op", "coupling_type", "tool", "tools", "goal_source", "subsystem"}
)


def _default_contracts_dir() -> Path:
    """Resolve the service contract directory.

    ``governance -> autonomy_core -> src -> <service root>``, matching
    ``ComponentContractRegistry``.
    """
    return Path(__file__).resolve().parents[3] / "config" / "contracts"


def _as_str_list(value: Any) -> list[str]:
    """Normalise a YAML scalar/list into a list of strings."""
    if value is None:
        return []
    if isinstance(value, (list, tuple, set, frozenset)):
        return [str(item) for item in value]
    return [str(value)]


def _values_compatible(left: Any, right: Any) -> bool:
    """Compare two pattern values for compatibility.

    Sets/lists intersect; a scalar matches a list that contains it; anything
    else must be equal.
    """
    left_list = isinstance(left, (list, tuple, set, frozenset))
    right_list = isinstance(right, (list, tuple, set, frozenset))

    if left_list and right_list:
        return bool(set(map(str, left)) & set(map(str, right)))
    if left_list:
        return str(right) in {str(item) for item in left}
    if right_list:
        return str(left) in {str(item) for item in right}
    return left == right


def _extend_unique(target: list[str], items: Any) -> None:
    """Append ``items`` to ``target``, preserving order and skipping dupes."""
    for item in _as_str_list(items):
        if item not in target:
            target.append(item)


def _merge_limit(current: Any, incoming: Any) -> Any:
    """Merge two values for the same limit key, keeping the stricter one.

    Numbers take the minimum, booleans take OR (``True`` is stricter), and
    anything else keeps the more-specific contract's value (defect #7 guard).
    """
    if isinstance(current, bool) or isinstance(incoming, bool):
        return bool(current) or bool(incoming)
    if isinstance(current, (int, float)) and isinstance(incoming, (int, float)):
        return min(current, incoming)
    return current


# ============================================================================
# ACTION CONTRACT
# ============================================================================


@dataclass
class ActionContract:
    """Contract for an action pattern.

    Attributes:
        name: unique contract identifier.
        pattern: matching criteria. Understood keys: ``op``, ``coupling_type``,
            ``tool``, ``tools`` (list), ``goal_source``, ``subsystem``. An
            empty pattern matches every action plan.
        pre: precondition check names.
        post: postcondition check names.
        invariants: invariant names the contract upholds.
        limits: resource limits (numeric values merge by minimum).
        approval: approval requirements (boolean values merge by OR).
        coupling_gates: ``{"allowed": [...], "blocked": [...]}`` — eidos
            subsystem-contract extension; merging intersects ``allowed`` and
            unions ``blocked`` (both most-restrictive).
        health_checks: subsystem health-check names (eidos extension).
        description: human-readable summary.
        version: contract version string.
        source: ``"contracts"`` | ``"subsystem"`` | ``"builtin"`` | ``"merged"``.
    """

    name: str
    pattern: dict[str, Any] = field(default_factory=dict)
    pre: list[str] = field(default_factory=list)
    post: list[str] = field(default_factory=list)
    invariants: list[str] = field(default_factory=list)
    limits: dict[str, Any] = field(default_factory=dict)
    approval: dict[str, Any] = field(default_factory=dict)
    coupling_gates: dict[str, Any] = field(default_factory=dict)
    health_checks: list[str] = field(default_factory=list)
    description: str = ""
    version: str = "1.0"
    source: str = "contracts"

    @property
    def specificity(self) -> int:
        """Number of pattern fields — more fields means a more specific match."""
        return len(self.pattern)

    def matches(self, action_plan: ActionPlan) -> bool:
        """Return whether ``action_plan`` satisfies every pattern key.

        Fail-closed on unrecognised keys (defect #10): a pattern this module
        cannot evaluate must never silently widen to "match everything".
        """
        for key, expected in self.pattern.items():
            if key not in _PATTERN_KEYS:
                logger.warning(
                    "Contract %s has unsupported pattern key %r — treating as no match",
                    self.name,
                    key,
                )
                return False

            if key == "op":
                if action_plan.action_type != expected:
                    return False
            elif key == "coupling_type":
                if action_plan.coupling_type != expected:
                    return False
            elif key == "tool":
                if action_plan.tool_name != expected:
                    return False
            elif key == "tools":
                if action_plan.tool_name not in _as_str_list(expected):
                    return False
            elif key == "goal_source":
                if action_plan.metadata.get("goal_source", "") != expected:
                    return False
            elif key == "subsystem":
                if action_plan.metadata.get("subsystem", "") != expected:
                    return False

        return True

    def pattern_compatible(self, other: ActionContract) -> bool:
        """Return whether both contracts could apply to the same action plan.

        Shared pattern keys must agree (lists intersect). Contracts that are
        incompatible can never co-apply, so conflict checks skip them.
        """
        for key, value in self.pattern.items():
            if key not in other.pattern:
                continue
            if not _values_compatible(value, other.pattern[key]):
                return False
        return True


# ============================================================================
# REGISTRY
# ============================================================================


class ActionContractRegistry:
    """Registry of action contracts loaded from YAML.

    Loads every ``*.yaml``/``*.yml`` in the contracts directory (plus an
    optional ``actions/`` subdirectory), skipping files owned by
    :class:`~autonomy_core.governance.types.ComponentContractRegistry`.
    """

    def __init__(self, contracts_dir: str | Path | None = None):
        self.contracts_dir = (
            Path(contracts_dir) if contracts_dir is not None else _default_contracts_dir()
        )
        self._contracts: list[ActionContract] = []
        self._load_contracts()

    # -- loading -----------------------------------------------------------

    def _candidate_files(self) -> list[Path]:
        """YAML files in the contracts dir plus the optional actions/ subdir."""
        files = sorted(self.contracts_dir.glob("*.yaml")) + sorted(self.contracts_dir.glob("*.yml"))
        actions_dir = self.contracts_dir / "actions"
        if actions_dir.is_dir():
            files += sorted(actions_dir.glob("*.yaml")) + sorted(actions_dir.glob("*.yml"))
        return files

    def _load_contracts(self) -> None:
        """Load every recognised contract file; never abort on a bad file."""
        if not self.contracts_dir.exists():
            logger.warning("Contracts directory not found: %s", self.contracts_dir)
            return

        for path in self._candidate_files():
            if path.name in _OWNED_ELSEWHERE:
                logger.debug(
                    "Skipping %s — owned by ComponentContractRegistry (single-source)", path.name
                )
                continue

            try:
                with open(path) as handle:
                    data = yaml.safe_load(handle)
            except Exception as exc:
                logger.error("Failed to read contract file %s: %s", path, exc)
                continue

            if not data:
                continue

            items = data if isinstance(data, list) else [data]
            for item in items:
                if not isinstance(item, dict):
                    logger.warning("Skipping non-mapping contract entry in %s", path)
                    continue
                self._contracts.extend(self._parse_item(item, path))

        logger.info(
            "Loaded %d action contracts from %s", len(self._contracts), self.contracts_dir
        )

    def _parse_item(self, data: dict, path: Path) -> list[ActionContract]:
        """Dispatch one YAML mapping to the schema it declares."""
        if "pattern" in data:
            contract = self._parse_action_contract(data)
            return [contract] if contract is not None else []
        if "subsystem" in data:
            return [self._parse_subsystem_contract(data)]
        logger.warning("Unrecognised contract schema in %s (no 'pattern'/'subsystem' key)", path)
        return []

    def _parse_action_contract(self, data: dict) -> ActionContract | None:
        """Parse a legacy-schema action contract."""
        try:
            gates = data.get("coupling_gates") or {}
            return ActionContract(
                name=str(data.get("name") or "unnamed"),
                pattern=dict(data.get("pattern") or {}),
                pre=_as_str_list(data.get("pre")),
                post=_as_str_list(data.get("post")),
                invariants=_as_str_list(data.get("invariants")),
                limits=dict(data.get("limits") or {}),
                approval=dict(data.get("approval") or {}),
                coupling_gates={
                    "allowed": _as_str_list(gates.get("allowed")),
                    "blocked": _as_str_list(gates.get("blocked")),
                },
                health_checks=_as_str_list(data.get("health_checks")),
                description=str(data.get("description") or ""),
                version=str(data.get("version") or "1.0"),
                source="contracts",
            )
        except Exception as exc:
            logger.error("Failed to parse action contract: %s", exc)
            return None

    def _parse_subsystem_contract(self, data: dict) -> ActionContract:
        """Map an eidos subsystem-contract file onto an :class:`ActionContract`.

        Field correspondence: ``tools`` → match pattern, ``invariants`` →
        invariants, ``resource_limits`` → limits, ``approval_required`` →
        ``approval.requires_human``, ``coupling_gates`` → coupling gates,
        ``health_checks`` → health checks. The subsystem name lives in
        ``name``/``description``, never in the match pattern, so matching stays
        tool-driven.
        """
        subsystem = str(data.get("subsystem") or "unnamed")
        tools = _as_str_list(data.get("tools"))
        gates = data.get("coupling_gates") or {}

        return ActionContract(
            name=f"subsystem_{subsystem}",
            pattern={"tools": tools} if tools else {},
            pre=[],
            post=[],
            invariants=_as_str_list(data.get("invariants")),
            limits=dict(data.get("resource_limits") or {}),
            approval={"requires_human": bool(data.get("approval_required", False))},
            coupling_gates={
                "allowed": _as_str_list(gates.get("allowed")),
                "blocked": _as_str_list(gates.get("blocked")),
            },
            health_checks=_as_str_list(data.get("health_checks")),
            description=str(data.get("description") or f"{subsystem} subsystem contract"),
            version=str(data.get("version") or "1.0"),
            source="subsystem",
        )

    # -- queries -----------------------------------------------------------

    def get_contracts_for_action(self, action_plan: ActionPlan) -> list[ActionContract]:
        """Return every contract whose pattern matches ``action_plan``."""
        return [c for c in self._contracts if c.matches(action_plan)]

    def get_contract(self, name: str) -> ActionContract | None:
        """Return the contract called ``name``, or ``None``."""
        for contract in self._contracts:
            if contract.name == name:
                return contract
        return None

    def list_contracts(self) -> list[ActionContract]:
        """Return all loaded contracts."""
        return list(self._contracts)


# ============================================================================
# BUILDER
# ============================================================================


class ActionContractBuilder:
    """Build the effective contract for an action plan.

    Matching contracts are ordered by specificity (most pattern fields first);
    the most specific becomes the base and the rest are merged in. With no
    match, a builtin fail-closed contract is emitted instead of an empty one.
    """

    def __init__(self, registry: ActionContractRegistry | None = None):
        self.registry = registry if registry is not None else get_action_contract_registry()

    def build(self, action_plan: ActionPlan) -> ActionContract:
        """Return the merged contract governing ``action_plan``."""
        matches = self.registry.get_contracts_for_action(action_plan)

        if not matches:
            logger.warning(
                "No action contract matched %s — using builtin fail-closed contract",
                action_plan.action_id,
            )
            return self._builtin_contract(action_plan)

        # Stable sort: equal specificity keeps registry load order.
        ordered = sorted(matches, key=lambda c: c.specificity, reverse=True)
        base = ordered[0]

        merged = ActionContract(
            name=f"merged_{base.name}",
            pattern=dict(base.pattern),
            pre=list(base.pre),
            post=list(base.post),
            invariants=list(base.invariants),
            limits=dict(base.limits),
            approval=dict(base.approval),
            coupling_gates={
                "allowed": list(base.coupling_gates.get("allowed") or []),
                "blocked": list(base.coupling_gates.get("blocked") or []),
            },
            health_checks=list(base.health_checks),
            description=f"Merged from {[c.name for c in ordered]}",
            version=base.version,
            source="merged",
        )

        for other in ordered[1:]:
            _extend_unique(merged.pre, other.pre)
            _extend_unique(merged.post, other.post)
            _extend_unique(merged.invariants, other.invariants)
            _extend_unique(merged.health_checks, other.health_checks)

            for key, value in other.limits.items():
                merged.limits[key] = (
                    _merge_limit(merged.limits[key], value) if key in merged.limits else value
                )

            for key, value in other.approval.items():
                merged.approval[key] = bool(merged.approval.get(key, False)) or bool(value)

            other_allowed = set(_as_str_list(other.coupling_gates.get("allowed")))
            other_blocked = set(_as_str_list(other.coupling_gates.get("blocked")))
            merged_allowed = set(_as_str_list(merged.coupling_gates.get("allowed")))
            merged_blocked = set(_as_str_list(merged.coupling_gates.get("blocked")))

            if other_allowed:
                merged_allowed &= other_allowed
            merged_blocked |= other_blocked

            merged.coupling_gates["allowed"] = sorted(merged_allowed)
            merged.coupling_gates["blocked"] = sorted(merged_blocked)

        return merged

    def _builtin_contract(self, action_plan: ActionPlan) -> ActionContract:
        """Emit the minimal fail-closed contract for an unmatched action.

        Only checks ``ContractValidator`` implements are listed (defect #6), and
        limits come from the plan's own sandbox rather than hard-coded numbers.
        """
        max_duration = action_plan.sandbox.max_duration_seconds
        limits = {"max_duration_seconds": max_duration} if max_duration and max_duration > 0 else {}

        return ActionContract(
            name=f"builtin_{action_plan.action_type}",
            pattern={},
            pre=list(BUILTIN_BASE_CHECKS),
            post=[],
            invariants=[VOICE_INVARIANT_NAME],
            limits=limits,
            approval={
                "requires_human": bool(action_plan.sandbox.require_approval),
                "for_critical_effects": (
                    action_plan.reversibility.level == ReversibilityLevel.IRREVERSIBLE
                ),
            },
            description=f"Builtin fail-closed contract for {action_plan.action_type}",
            source="builtin",
        )


# ============================================================================
# GLOBALS
# ============================================================================

_contract_registry: ActionContractRegistry | None = None
_contract_builder: ActionContractBuilder | None = None


def get_action_contract_registry(
    contracts_dir: str | Path | None = None,
) -> ActionContractRegistry:
    """Return the process-wide registry, creating it on first use."""
    global _contract_registry
    if _contract_registry is None:
        _contract_registry = ActionContractRegistry(contracts_dir)
    return _contract_registry


def get_action_contract_builder(
    registry: ActionContractRegistry | None = None,
) -> ActionContractBuilder:
    """Return the process-wide builder, creating it on first use."""
    global _contract_builder
    if _contract_builder is None:
        _contract_builder = ActionContractBuilder(
            registry if registry is not None else get_action_contract_registry()
        )
    return _contract_builder


def reset_action_contract_registry() -> None:
    """Drop the cached registry and builder (test helper)."""
    global _contract_registry, _contract_builder
    _contract_registry = None
    _contract_builder = None


def build_action_contract(action_plan: ActionPlan) -> ActionContract:
    """Convenience: build the effective contract for ``action_plan``."""
    return get_action_contract_builder().build(action_plan)
