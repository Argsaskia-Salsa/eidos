#!/usr/bin/env python3
"""
Composition Validator — Maat cross-contract composition validation.

Migrated from ``coupling_architecture/governance/composition_validator.py``
under Captain Decision #2 (docs/decisions/phase8/01-captain-decisions.md @
2f92b14).

What this adds over what eidos already has:
  * ``ComponentContractValidator`` cycle-checks the *component dependency
    graph* only.
  * ``ContractValidator`` enforces contracts *per action plan* at runtime.
  * This module is the missing STATIC layer: it validates the contract set as
    a whole — pre/post chaining, invariant conflicts, check consistency,
    critical-invariant coverage, and resource/approval conflicts.

Scoping rule (D5): conflict checks run only over **pattern-compatible** pairs —
contracts that could actually apply to the same action. Legacy flagged every
pair, so unrelated subsystems with legitimately different limits produced
quadratic false-positive noise.

Legacy defects fixed during the port (not copied):
  #1  ``_contract_depends_on`` read ``contract.coupling_type`` — a field
      ``ActionContract`` does not have. The circular-dependency check raised
      AttributeError on every run and was dead on arrival.
  #2  ``_find_cycles`` appended one issue per rotation of the same cycle.
      Replaced with Tarjan strongly-connected components: one issue per cycle.
  #3  ``_check_check_consistency`` re-listed the registry inside a nested loop.
  #9  ``validate_contract_pair`` called four methods that are never defined in
      the legacy module (``_check_pre_post_chain``, ``_check_invariant_conflict``,
      ``_check_resource_conflict``, ``_check_approval_conflict``) — it raised
      AttributeError unconditionally. All four are implemented here.
  #11 ``_contract_depends_on`` tested *both* directions inside one predicate,
      so every producer/consumer pair became a false two-node cycle. Dependency
      is directional here: c2's postconditions feed c1's preconditions.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from autonomy_core.governance.action_contract import (
    ActionContract,
    ActionContractRegistry,
)

logger = logging.getLogger(__name__)

#: Critical invariants every contract set must cover at least once.
#:
#: Empty by default: coverage is an operator assertion, not a universal truth.
#: The eidos ethical floor is enforced in code by ``VoiceContractSet`` /
#: ``ContractValidator.validate_voice_contracts()``, not by the YAML contract
#: set, so defaulting to a non-empty set would make the gate fail on every run
#: and train operators to ignore it. Declare what must be covered explicitly
#: (``CompositionValidator(..., critical_invariants=...)`` or the CLI's
#: ``--critical-invariant``).
#:
#: Never hard-code coupling-architecture invariant names here (the legacy
#: module fossilised ``never_weaken_ethical_A_O`` and friends).
DEFAULT_CRITICAL_INVARIANTS: frozenset[str] = frozenset()


class CompositionIssueType(StrEnum):
    """Kinds of composition problem."""

    CIRCULAR_DEPENDENCY = "circular_dependency"
    PRE_POST_CONFLICT = "pre_post_conflict"
    INVARIANT_CONFLICT = "invariant_conflict"
    MISSING_PRECONDITION = "missing_precondition"
    MISSING_POSTCONDITION = "missing_postcondition"
    CHECK_CONSISTENCY = "check_consistency"
    INVARIANT_COVERAGE = "invariant_coverage"
    RESOURCE_CONFLICT = "resource_conflict"
    APPROVAL_CONFLICT = "approval_conflict"


class CompositionSeverity(StrEnum):
    """Severity of a composition problem."""

    ERROR = "error"  # must fix — blocks the gate
    WARNING = "warning"  # should fix — may cause issues
    INFO = "info"  # informational


@dataclass
class CompositionIssue:
    """A single composition problem."""

    issue_type: CompositionIssueType
    severity: CompositionSeverity
    contracts_involved: list[str]
    message: str
    details: dict = field(default_factory=dict)
    suggested_fix: str | None = None

    def to_dict(self) -> dict:
        """JSON-serialisable form."""
        return {
            "type": self.issue_type.value,
            "severity": self.severity.value,
            "contracts": list(self.contracts_involved),
            "message": self.message,
            "details": self.details,
            "suggested_fix": self.suggested_fix,
        }


@dataclass
class CompositionReport:
    """Outcome of a composition validation run."""

    contracts_checked: int
    issues: list[CompositionIssue] = field(default_factory=list)
    checked_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    overall_passed: bool = True

    @property
    def error_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == CompositionSeverity.ERROR)

    @property
    def warning_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == CompositionSeverity.WARNING)

    @property
    def passed(self) -> bool:
        """A report passes when it holds no ERROR-severity issues."""
        return self.error_count == 0

    def to_dict(self) -> dict:
        """JSON-serialisable form."""
        return {
            "contracts_checked": self.contracts_checked,
            "overall_passed": self.passed,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "issues": [i.to_dict() for i in self.issues],
            "checked_at": self.checked_at.isoformat(),
        }


class CompositionValidator:
    """Validate a contract set for composition problems.

    Args:
        registry: contract source; defaults to the process-wide registry.
        critical_invariants: invariants at least one contract must cover.
            Defaults to :data:`DEFAULT_CRITICAL_INVARIANTS`.
    """

    def __init__(
        self,
        registry: ActionContractRegistry | None = None,
        critical_invariants: Any | None = None,
    ):
        self.registry = registry if registry is not None else ActionContractRegistry()
        self.critical_invariants: frozenset[str] = (
            DEFAULT_CRITICAL_INVARIANTS
            if critical_invariants is None
            else frozenset(critical_invariants)
        )
        self._issues: list[CompositionIssue] = []

    # -- public API --------------------------------------------------------

    def validate_composition(self) -> CompositionReport:
        """Run every composition check over the registered contracts."""
        self._issues = []
        contracts = self.registry.list_contracts()
        report = CompositionReport(contracts_checked=len(contracts))

        if not contracts:
            # Nothing to compose — coverage must not fire on an empty set.
            report.overall_passed = True
            return report

        by_name = {c.name: c for c in contracts}

        self._check_circular_dependencies(contracts)
        self._check_pre_post_compatibility(contracts, by_name)
        self._check_invariant_conflicts(contracts, by_name)
        self._check_check_consistency(contracts)
        self._check_invariant_coverage(contracts)
        self._check_resource_approval_conflicts(contracts)

        report.issues = self._issues
        report.overall_passed = report.error_count == 0
        report.checked_at = datetime.now(UTC)

        if report.overall_passed:
            logger.info(
                "Composition validation PASSED: %d contracts", report.contracts_checked
            )
        else:
            logger.error(
                "Composition validation FAILED: %d errors, %d warnings in %d contracts",
                report.error_count,
                report.warning_count,
                report.contracts_checked,
            )
        return report

    def validate_contract_pair(
        self, contract1: ActionContract, contract2: ActionContract
    ) -> list[CompositionIssue]:
        """Validate the composition of two specific contracts (defect #9)."""
        issues: list[CompositionIssue] = []
        self._check_pre_post_chain(contract1, contract2, issues)

        shared = set(contract1.invariants) & set(contract2.invariants)
        if shared and self._invariants_conflict(contract1, contract2):
            issues.append(
                CompositionIssue(
                    issue_type=CompositionIssueType.INVARIANT_CONFLICT,
                    severity=CompositionSeverity.ERROR,
                    contracts_involved=[contract1.name, contract2.name],
                    message=(
                        f"Shared invariant(s) {sorted(shared)} have conflicting "
                        f"limits/approval in {contract1.name} and {contract2.name}"
                    ),
                    details={"invariants": sorted(shared)},
                    suggested_fix="Align limits/approval or separate the concerns",
                )
            )

        issues.extend(self._pair_resource_approval_conflicts(contract1, contract2))
        return issues

    def get_issues_summary(self) -> dict:
        """Counts of the issues found by the last :meth:`validate_composition`."""
        return {
            "total": len(self._issues),
            "errors": sum(1 for i in self._issues if i.severity == CompositionSeverity.ERROR),
            "warnings": sum(
                1 for i in self._issues if i.severity == CompositionSeverity.WARNING
            ),
            "by_type": {
                t.value: sum(1 for i in self._issues if i.issue_type == t)
                for t in CompositionIssueType
            },
        }

    # -- 1. circular dependencies ------------------------------------------

    def _check_circular_dependencies(self, contracts: list[ActionContract]) -> None:
        """Report every dependency cycle in the contract set."""
        graph: dict[str, set[str]] = {}
        for contract in contracts:
            deps: set[str] = set()
            for other in contracts:
                if other.name == contract.name:
                    continue
                if self._depends_on(contract, other):
                    deps.add(other.name)
            graph[contract.name] = deps

        for cycle in self._find_cycles(graph):
            self._issues.append(
                CompositionIssue(
                    issue_type=CompositionIssueType.CIRCULAR_DEPENDENCY,
                    severity=CompositionSeverity.ERROR,
                    contracts_involved=list(cycle),
                    message=f"Circular dependency detected: {' -> '.join([*cycle, cycle[0]])}",
                    details={"cycle": list(cycle)},
                    suggested_fix=(
                        "Break the cycle by removing one dependency or restructuring "
                        "the contracts"
                    ),
                )
            )

    def _depends_on(self, contract1: ActionContract, contract2: ActionContract) -> bool:
        """Return whether ``contract1`` depends on ``contract2``.

        Dependency is directional: ``contract2``'s postconditions feed
        ``contract1``'s preconditions. Both contracts must be able to co-apply
        (D5) for the link to count.

        Defect #1: the legacy version read ``contract.coupling_type``, a field
        ``ActionContract`` does not have, so the check raised AttributeError.
        Defect #11: the legacy version also tested the reverse direction inside
        the same predicate, which turned every producer/consumer pair into a
        false two-node cycle.
        """
        if not contract1.pattern_compatible(contract2):
            return False
        return any(post in contract1.pre for post in contract2.post)

    def _find_cycles(self, graph: dict[str, set[str]]) -> list[list[str]]:
        """Return every strongly-connected component larger than one node.

        Tarjan's algorithm; each component is reported exactly once (defect #2:
        the legacy DFS appended one issue per rotation of the same cycle).
        """
        index_counter = 0
        stack: list[str] = []
        on_stack: set[str] = set()
        index: dict[str, int] = {}
        lowlink: dict[str, int] = {}
        components: list[list[str]] = []

        def strongconnect(node: str) -> None:
            nonlocal index_counter
            index[node] = index_counter
            lowlink[node] = index_counter
            index_counter += 1
            stack.append(node)
            on_stack.add(node)

            for successor in sorted(graph.get(node, ())):
                if successor not in index:
                    strongconnect(successor)
                    lowlink[node] = min(lowlink[node], lowlink[successor])
                elif successor in on_stack:
                    lowlink[node] = min(lowlink[node], index[successor])

            if lowlink[node] == index[node]:
                component: list[str] = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                if len(component) > 1:
                    components.append(sorted(component))

        for node in sorted(graph):
            if node not in index:
                strongconnect(node)

        return components

    # -- 2. pre/post compatibility -----------------------------------------

    def _check_pre_post_compatibility(
        self, contracts: list[ActionContract], by_name: dict[str, ActionContract]
    ) -> None:
        """Warn when a shared condition cannot actually be handed over.

        A condition that one contract requires and another provides is only a
        healthy chain when the provider's own preconditions are met by the
        requirer. Defect #3 family: the legacy version resolved contracts by
        linear ``next()`` scan per pair.
        """
        producers: dict[str, list[str]] = {}
        consumers: dict[str, list[str]] = {}
        for contract in contracts:
            for post in contract.post:
                producers.setdefault(post, []).append(contract.name)
            for pre in contract.pre:
                consumers.setdefault(pre, []).append(contract.name)

        for condition, consumer_names in consumers.items():
            producer_names = producers.get(condition)
            if not producer_names:
                continue
            for consumer_name in consumer_names:
                for producer_name in producer_names:
                    if consumer_name == producer_name:
                        continue
                    consumer = by_name[consumer_name]
                    producer = by_name[producer_name]
                    if self._can_chain(consumer, producer):
                        continue
                    self._issues.append(
                        CompositionIssue(
                            issue_type=CompositionIssueType.PRE_POST_CONFLICT,
                            severity=CompositionSeverity.WARNING,
                            contracts_involved=[consumer_name, producer_name],
                            message=(
                                f"Pre/post mismatch: {consumer_name} requires '{condition}' "
                                f"but {producer_name} cannot supply it — {producer_name}'s own "
                                f"preconditions are unmet"
                            ),
                            details={
                                "condition": condition,
                                "consumer": consumer_name,
                                "producer": producer_name,
                            },
                            suggested_fix=(
                                "Ensure the chain is satisfiable or add explicit "
                                "precondition hand-off"
                            ),
                        )
                    )

    def _can_chain(self, requirer: ActionContract, provider: ActionContract) -> bool:
        """Return whether ``provider`` can satisfy ``requirer``.

        True when every precondition of the provider is produced by the
        requirer — i.e. the provider is actually able to run and hand over.
        """
        return all(pre in requirer.post for pre in provider.pre)

    def _check_pre_post_chain(
        self,
        contract1: ActionContract,
        contract2: ActionContract,
        issues: list[CompositionIssue],
    ) -> None:
        """Pair-level pre/post chain check (defect #9: was never defined)."""
        if not contract1.pattern_compatible(contract2):
            return

        for condition in contract1.pre:
            if condition in contract2.post and not self._can_chain(contract1, contract2):
                issues.append(
                    CompositionIssue(
                        issue_type=CompositionIssueType.PRE_POST_CONFLICT,
                        severity=CompositionSeverity.WARNING,
                        contracts_involved=[contract1.name, contract2.name],
                        message=(
                            f"{contract1.name} requires '{condition}' from "
                            f"{contract2.name}, but {contract2.name}'s preconditions "
                            f"are unmet"
                        ),
                        details={
                            "condition": condition,
                            "consumer": contract1.name,
                            "producer": contract2.name,
                        },
                        suggested_fix="Satisfy the provider's preconditions first",
                    )
                )
                return

        for condition in contract2.pre:
            if condition in contract1.post and not self._can_chain(contract2, contract1):
                issues.append(
                    CompositionIssue(
                        issue_type=CompositionIssueType.PRE_POST_CONFLICT,
                        severity=CompositionSeverity.WARNING,
                        contracts_involved=[contract2.name, contract1.name],
                        message=(
                            f"{contract2.name} requires '{condition}' from "
                            f"{contract1.name}, but {contract1.name}'s preconditions "
                            f"are unmet"
                        ),
                        details={
                            "condition": condition,
                            "consumer": contract2.name,
                            "producer": contract1.name,
                        },
                        suggested_fix="Satisfy the provider's preconditions first",
                    )
                )
                return

    # -- 3. invariant conflicts --------------------------------------------

    def _check_invariant_conflicts(
        self, contracts: list[ActionContract], by_name: dict[str, ActionContract]
    ) -> None:
        """Error when contracts sharing an invariant disagree on limits/approval."""
        owners: dict[str, list[str]] = {}
        for contract in contracts:
            for invariant in contract.invariants:
                owners.setdefault(invariant, []).append(contract.name)

        for invariant, names in owners.items():
            if len(names) < 2:
                continue
            for i, name1 in enumerate(names):
                for name2 in names[i + 1 :]:
                    contract1 = by_name[name1]
                    contract2 = by_name[name2]
                    if not contract1.pattern_compatible(contract2):
                        continue  # D5 — can never co-apply
                    if not self._invariants_conflict(contract1, contract2):
                        continue
                    self._issues.append(
                        CompositionIssue(
                            issue_type=CompositionIssueType.INVARIANT_CONFLICT,
                            severity=CompositionSeverity.ERROR,
                            contracts_involved=[name1, name2],
                            message=(
                                f"Invariant '{invariant}' has conflicting requirements "
                                f"in {name1} and {name2}"
                            ),
                            details={"invariant": invariant},
                            suggested_fix="Align invariant requirements or separate concerns",
                        )
                    )

    def _invariants_conflict(
        self, contract1: ActionContract, contract2: ActionContract
    ) -> bool:
        """Return whether two contracts disagree on limits or approval."""
        return contract1.limits != contract2.limits or contract1.approval != contract2.approval

    # -- 4. check consistency ----------------------------------------------

    def _check_check_consistency(self, contracts: list[ActionContract]) -> None:
        """Warn when contracts with the same pre/post carry different checks."""
        groups: dict[frozenset, list[str]] = {}
        full_checks: dict[str, frozenset] = {}
        for contract in contracts:
            signature = frozenset(contract.pre + contract.post)
            if not signature:
                # No condition signature to compare — subsystem-schema contracts
                # declare invariants but no pre/post, so grouping them would be
                # pure noise.
                continue
            groups.setdefault(signature, []).append(contract.name)
            full_checks[contract.name] = frozenset(
                contract.pre + contract.post + contract.invariants
            )

        for names in groups.values():
            if len(names) < 2:
                continue
            if len({full_checks[name] for name in names}) < 2:
                continue
            self._issues.append(
                CompositionIssue(
                    issue_type=CompositionIssueType.CHECK_CONSISTENCY,
                    severity=CompositionSeverity.WARNING,
                    contracts_involved=list(names),
                    message=(
                        f"Contracts with the same pre/post conditions carry different "
                        f"checks: {names}"
                    ),
                    details={
                        "check_sets": {name: sorted(full_checks[name]) for name in names}
                    },
                    suggested_fix="Align check lists for contracts with the same conditions",
                )
            )

    # -- 5. invariant coverage ---------------------------------------------

    def _check_invariant_coverage(self, contracts: list[ActionContract]) -> None:
        """Error when a critical invariant is covered by no contract."""
        covered = {invariant for contract in contracts for invariant in contract.invariants}
        for invariant in sorted(self.critical_invariants - covered):
            self._issues.append(
                CompositionIssue(
                    issue_type=CompositionIssueType.INVARIANT_COVERAGE,
                    severity=CompositionSeverity.ERROR,
                    contracts_involved=["all"],
                    message=f"Critical invariant '{invariant}' is not covered by any contract",
                    details={"missing_invariant": invariant},
                    suggested_fix=f"Add '{invariant}' to at least one contract",
                )
            )

    # -- 6. resource / approval conflicts -----------------------------------

    def _check_resource_approval_conflicts(
        self, contracts: list[ActionContract]
    ) -> None:
        """Report limit/approval disagreements between co-applicable contracts.

        Defect #8: the legacy version compared every pair, so unrelated
        subsystems with legitimately different limits produced quadratic noise.
        """
        for i, contract1 in enumerate(contracts):
            for contract2 in contracts[i + 1 :]:
                if not contract1.pattern_compatible(contract2):
                    continue  # D5
                for issue in self._pair_resource_approval_conflicts(contract1, contract2):
                    self._issues.append(issue)

    def _pair_resource_approval_conflicts(
        self, contract1: ActionContract, contract2: ActionContract
    ) -> list[CompositionIssue]:
        """Limit/approval conflicts for one contract pair."""
        issues: list[CompositionIssue] = []

        for key, value1 in contract1.limits.items():
            if key not in contract2.limits or value1 == contract2.limits[key]:
                continue
            issues.append(
                CompositionIssue(
                    issue_type=CompositionIssueType.RESOURCE_CONFLICT,
                    severity=CompositionSeverity.WARNING,
                    contracts_involved=[contract1.name, contract2.name],
                    message=(
                        f"Resource limit conflict for '{key}': "
                        f"{contract1.name}={value1}, {contract2.name}={contract2.limits[key]}"
                    ),
                    details={
                        "limit_key": key,
                        contract1.name: value1,
                        contract2.name: contract2.limits[key],
                    },
                    suggested_fix="Align resource limits or use more specific patterns",
                )
            )

        for key, value1 in contract1.approval.items():
            if key not in contract2.approval or value1 == contract2.approval[key]:
                continue
            issues.append(
                CompositionIssue(
                    issue_type=CompositionIssueType.APPROVAL_CONFLICT,
                    severity=CompositionSeverity.ERROR,
                    contracts_involved=[contract1.name, contract2.name],
                    message=(
                        f"Approval requirement conflict for '{key}': "
                        f"{contract1.name}={value1}, {contract2.name}={contract2.approval[key]}"
                    ),
                    details={
                        "approval_key": key,
                        contract1.name: value1,
                        contract2.name: contract2.approval[key],
                    },
                    suggested_fix="Align approval requirements or use more specific patterns",
                )
            )

        return issues


# ============================================================================
# GLOBALS
# ============================================================================

_composition_validator: CompositionValidator | None = None


def get_composition_validator(
    registry: ActionContractRegistry | None = None,
    critical_invariants: Any | None = None,
) -> CompositionValidator:
    """Return the process-wide composition validator, creating it on first use."""
    global _composition_validator
    if _composition_validator is None:
        _composition_validator = CompositionValidator(
            registry=registry, critical_invariants=critical_invariants
        )
    return _composition_validator


def reset_composition_validator() -> None:
    """Drop the cached validator (test helper)."""
    global _composition_validator
    _composition_validator = None


def validate_contract_composition(
    registry: ActionContractRegistry | None = None,
) -> CompositionReport:
    """Convenience: validate composition over ``registry`` (default: global)."""
    if registry is None:
        return get_composition_validator().validate_composition()
    return CompositionValidator(registry).validate_composition()
