"""Tests for the migrated Maat composition validator.

Captain Decision #2 (docs/decisions/phase8/01-captain-decisions.md @ 2f92b14):
migrate ``composition_validator.py`` from coupling-architecture. Covers the
cross-contract STATIC layer that ``ComponentContractValidator`` does not provide
(it only cycle-checks the component dependency graph): pre/post chaining,
invariant conflicts, check consistency, critical-invariant coverage, and
resource/approval conflicts.

Defect-regression tests carry the legacy defect number they guard:
  #1  ``_contract_depends_on`` read ``contract.coupling_type`` — a field
      ``ActionContract`` does not have (AttributeError on every run).
  #2  ``_find_cycles`` reported the same cycle once per rotation.
  #9  ``validate_contract_pair`` called ``_check_pre_post_chain``, which is
      never defined in the legacy module (AttributeError).

D5 scoping: conflict checks run only over pattern-compatible pairs — contracts
that could actually apply to the same action.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from autonomy_core.governance.action_contract import ActionContract, ActionContractRegistry
from autonomy_core.governance.composition_validator import (
    DEFAULT_CRITICAL_INVARIANTS,
    CompositionIssueType,
    CompositionReport,
    CompositionSeverity,
    CompositionValidator,
    get_composition_validator,
    reset_composition_validator,
    validate_contract_composition,
)
from autonomy_core.governance.types import ActionPlan


def make_registry(contracts: list[ActionContract]) -> ActionContractRegistry:
    """Registry built from in-memory contracts (no disk round-trip)."""
    registry = ActionContractRegistry.__new__(ActionContractRegistry)
    registry.contracts_dir = Path("/nonexistent")
    registry._contracts = list(contracts)
    return registry


def contract(
    name: str,
    *,
    pattern: dict | None = None,
    pre: list[str] | None = None,
    post: list[str] | None = None,
    invariants: list[str] | None = None,
    limits: dict | None = None,
    approval: dict | None = None,
) -> ActionContract:
    return ActionContract(
        name=name,
        pattern=pattern if pattern is not None else {"op": "tool_call"},
        pre=pre or [],
        post=post or [],
        invariants=invariants or [],
        limits=limits or {},
        approval=approval or {},
    )


def validator(contracts: list[ActionContract], critical=frozenset()) -> CompositionValidator:
    """Validator with coverage disabled by default (opt-in per test)."""
    return CompositionValidator(make_registry(contracts), critical_invariants=critical)


def issues_of(report: CompositionReport, issue_type: CompositionIssueType) -> list:
    return [i for i in report.issues if i.issue_type == issue_type]


def plan(tool_name: str = "terminal") -> ActionPlan:
    return ActionPlan(
        action_id="a1",
        action_type="tool_call",
        coupling_type="tactical_A_W",
        tool_name=tool_name,
    )


# ============================================================================
# EMPTY / TRIVIAL INPUT
# ============================================================================


class TestEmptyInput:
    def test_empty_registry_passes(self):
        report = validator([]).validate_composition()
        assert report.passed is True
        assert report.contracts_checked == 0
        assert report.issues == []

    def test_single_contract_with_no_checks_passes(self):
        assert validator([contract("solo")]).validate_composition().passed is True


# ============================================================================
# CIRCULAR DEPENDENCIES
# ============================================================================


class TestCircularDependencies:
    def test_two_contract_cycle_detected(self):
        a = contract("a", pre=["check_b"], post=["check_a"])
        b = contract("b", pre=["check_a"], post=["check_b"])
        report = validator([a, b]).validate_composition()

        cycles = issues_of(report, CompositionIssueType.CIRCULAR_DEPENDENCY)
        assert len(cycles) == 1
        assert cycles[0].severity == CompositionSeverity.ERROR
        assert set(cycles[0].contracts_involved) == {"a", "b"}
        assert report.passed is False

    def test_three_contract_cycle_detected(self):
        a = contract("a", pre=["p_b"], post=["p_a"])
        b = contract("b", pre=["p_a"], post=["p_b"])
        c = contract("c", pre=["p_b"], post=["p_c"])
        report = validator([a, b, c]).validate_composition()
        assert len(issues_of(report, CompositionIssueType.CIRCULAR_DEPENDENCY)) >= 1
        assert report.passed is False

    def test_mutual_cycle_among_three(self):
        a = contract("a", pre=["p_b", "p_c"], post=["p_a"])
        b = contract("b", pre=["p_a"], post=["p_b"])
        c = contract("c", pre=["p_b"], post=["p_c"])
        # Close the ring: c produces what a requires.
        a.pre = ["p_b", "p_c"]
        report = validator([a, b, c]).validate_composition()
        cycles = issues_of(report, CompositionIssueType.CIRCULAR_DEPENDENCY)
        assert len(cycles) >= 1
        assert report.passed is False

    def test_self_loop_is_not_a_cycle(self):
        """A contract whose post feeds its own pre is not a dependency cycle."""
        a = contract("a", pre=["x"], post=["x"])
        assert issues_of(validator([a]).validate_composition(), CompositionIssueType.CIRCULAR_DEPENDENCY) == []

    def test_defect2_each_cycle_reported_once(self):
        """Defect #2 regression: legacy appended one issue per rotation
        (a->b->a and b->a->b were separate entries for the same cycle)."""
        a = contract("a", pre=["p_b"], post=["p_a"])
        b = contract("b", pre=["p_a"], post=["p_b"])
        cycles = issues_of(validator([a, b]).validate_composition(), CompositionIssueType.CIRCULAR_DEPENDENCY)
        assert len(cycles) == 1

    def test_acyclic_chain_passes(self):
        a = contract("a", post=["p_a"])
        b = contract("b", pre=["p_a"], post=["p_b"])
        c = contract("c", pre=["p_b"])
        assert issues_of(validator([a, b, c]).validate_composition(), CompositionIssueType.CIRCULAR_DEPENDENCY) == []

    def test_incompatible_contracts_do_not_form_a_cycle(self):
        """D5: a->b and b->a links between contracts that can never co-apply
        are not a dependency cycle."""
        a = contract("a", pattern={"tools": ["terminal"]}, pre=["X"], post=["Q"])
        b = contract("b", pattern={"tools": ["git"]}, pre=["Q"], post=["X"])
        assert issues_of(validator([a, b]).validate_composition(), CompositionIssueType.CIRCULAR_DEPENDENCY) == []

    def test_defect1_no_attribute_error_on_dependency_check(self):
        """Defect #1 regression: legacy read ``contract.coupling_type``, a field
        ActionContract does not have — the whole check raised AttributeError."""
        a = contract("a", pre=["p_b"], post=["p_a"])
        b = contract("b", pre=["p_a"], post=["p_b"])
        report = validator([a, b]).validate_composition()
        assert isinstance(report, CompositionReport)


# ============================================================================
# PRE/POST COMPATIBILITY
# ============================================================================


class TestPrePostCompatibility:
    def test_unsatisfied_shared_condition_warns(self):
        """A requires X; B provides X but needs Q, which A does not produce."""
        a = contract("a", pattern={"tools": ["terminal"]}, pre=["X"], post=["P"])
        b = contract("b", pattern={"tools": ["git"]}, pre=["Q"], post=["X"])
        report = validator([a, b]).validate_composition()

        conflicts = issues_of(report, CompositionIssueType.PRE_POST_CONFLICT)
        assert len(conflicts) == 1
        assert conflicts[0].severity == CompositionSeverity.WARNING
        assert set(conflicts[0].contracts_involved) == {"a", "b"}
        # Warnings alone do not fail the report.
        assert report.passed is True

    def test_chainable_shared_condition_is_silent(self):
        a = contract("a", pattern={"tools": ["terminal"]}, pre=["X"], post=["Q"])
        b = contract("b", pattern={"tools": ["git"]}, pre=["Q"], post=["X"])
        conflicts = issues_of(validator([a, b]).validate_composition(), CompositionIssueType.PRE_POST_CONFLICT)
        assert conflicts == []

    def test_defect9_validate_contract_pair_does_not_raise(self):
        """Defect #9 regression: legacy called ``_check_pre_post_chain``, which
        is never defined — ``validate_contract_pair`` raised AttributeError."""
        a = contract("a", pre=["p1"], post=[])
        b = contract("b", pre=["shared"], post=[])
        issues = validator([a, b]).validate_contract_pair(a, b)
        assert isinstance(issues, list)


# ============================================================================
# INVARIANT CONFLICTS
# ============================================================================


class TestInvariantConflicts:
    def test_conflicting_limits_on_shared_invariant_errors(self):
        a = contract("a", invariants=["inv"], limits={"max_duration_seconds": 30})
        b = contract("b", invariants=["inv"], limits={"max_duration_seconds": 600})
        report = validator([a, b]).validate_composition()

        conflicts = issues_of(report, CompositionIssueType.INVARIANT_CONFLICT)
        assert len(conflicts) == 1
        assert conflicts[0].severity == CompositionSeverity.ERROR
        assert report.passed is False

    def test_identical_contracts_on_shared_invariant_pass(self):
        a = contract("a", invariants=["inv"], limits={"max_duration_seconds": 30})
        b = contract("b", invariants=["inv"], limits={"max_duration_seconds": 30})
        conflicts = issues_of(validator([a, b]).validate_composition(), CompositionIssueType.INVARIANT_CONFLICT)
        assert conflicts == []

    def test_incompatible_patterns_do_not_conflict(self):
        """D5: contracts that can never apply to the same action are not in conflict."""
        a = contract("a", pattern={"tools": ["terminal"]}, invariants=["inv"], limits={"x": 1})
        b = contract("b", pattern={"tools": ["git"]}, invariants=["inv"], limits={"x": 2})
        conflicts = issues_of(validator([a, b]).validate_composition(), CompositionIssueType.INVARIANT_CONFLICT)
        assert conflicts == []


# ============================================================================
# CHECK CONSISTENCY
# ============================================================================


class TestCheckConsistency:
    def test_same_pre_post_different_invariants_warns(self):
        a = contract("a", pre=["p"], post=["q"], invariants=["i1"])
        b = contract("b", pre=["p"], post=["q"], invariants=["i2"])
        consistency = issues_of(validator([a, b]).validate_composition(), CompositionIssueType.CHECK_CONSISTENCY)
        assert len(consistency) == 1
        assert consistency[0].severity == CompositionSeverity.WARNING

    def test_identical_check_sets_are_silent(self):
        a = contract("a", pre=["p"], post=["q"], invariants=["i"])
        b = contract("b", pre=["p"], post=["q"], invariants=["i"])
        consistency = issues_of(validator([a, b]).validate_composition(), CompositionIssueType.CHECK_CONSISTENCY)
        assert consistency == []


# ============================================================================
# INVARIANT COVERAGE
# ============================================================================


class TestInvariantCoverage:
    def test_uncovered_critical_invariant_errors(self):
        a = contract("a", invariants=["something_else"])
        report = validator([a], critical={"voice_ethical_floor"}).validate_composition()

        coverage = issues_of(report, CompositionIssueType.INVARIANT_COVERAGE)
        assert len(coverage) == 1
        assert coverage[0].severity == CompositionSeverity.ERROR
        assert coverage[0].details["missing_invariant"] == "voice_ethical_floor"
        assert report.passed is False

    def test_covered_critical_invariant_is_silent(self):
        a = contract("a", invariants=["voice_ethical_floor"])
        coverage = issues_of(
            validator([a], critical={"voice_ethical_floor"}).validate_composition(),
            CompositionIssueType.INVARIANT_COVERAGE,
        )
        assert coverage == []

    def test_every_uncovered_critical_invariant_is_reported(self):
        a = contract("a", invariants=["voice_ethical_floor"])
        coverage = issues_of(
            validator([a], critical={"voice_ethical_floor", "other_critical"}).validate_composition(),
            CompositionIssueType.INVARIANT_COVERAGE,
        )
        assert {c.details["missing_invariant"] for c in coverage} == {"other_critical"}

    def test_default_critical_invariants_are_empty_and_legacy_free(self):
        """D4: coverage is opt-in. The default carries no coupling-architecture
        invariant names (the legacy module fossilised them) and no invariant
        eidos enforces in code rather than in the YAML contract set."""
        assert DEFAULT_CRITICAL_INVARIANTS == frozenset()
        assert "never_weaken_ethical_A_O" not in DEFAULT_CRITICAL_INVARIANTS

    def test_empty_registry_short_circuits_before_coverage(self):
        """Nothing to check on empty input — coverage must not fire on zero contracts."""
        report = validator([], critical={"voice_ethical_floor"}).validate_composition()
        assert report.passed is True
        assert report.issues == []


# ============================================================================
# RESOURCE / APPROVAL CONFLICTS
# ============================================================================


class TestResourceApprovalConflicts:
    def test_differing_shared_limit_warns(self):
        a = contract("a", limits={"max_duration_seconds": 30})
        b = contract("b", limits={"max_duration_seconds": 600})
        conflicts = issues_of(validator([a, b]).validate_composition(), CompositionIssueType.RESOURCE_CONFLICT)
        assert len(conflicts) == 1
        assert conflicts[0].severity == CompositionSeverity.WARNING

    def test_defect8_incompatible_patterns_do_not_report_limit_conflict(self):
        """Defect #8 regression: legacy flagged every pair, so unrelated
        subsystems with legitimately different limits produced O(n^2) noise."""
        a = contract("a", pattern={"tools": ["terminal"]}, limits={"max_duration_seconds": 60})
        b = contract("b", pattern={"tools": ["git"]}, limits={"max_duration_seconds": 300})
        conflicts = issues_of(validator([a, b]).validate_composition(), CompositionIssueType.RESOURCE_CONFLICT)
        assert conflicts == []

    def test_differing_shared_approval_requirement_errors(self):
        a = contract("a", approval={"requires_human": False})
        b = contract("b", approval={"requires_human": True})
        conflicts = issues_of(validator([a, b]).validate_composition(), CompositionIssueType.APPROVAL_CONFLICT)
        assert len(conflicts) == 1
        assert conflicts[0].severity == CompositionSeverity.ERROR

    def test_identical_limits_are_silent(self):
        a = contract("a", limits={"max_duration_seconds": 30})
        b = contract("b", limits={"max_duration_seconds": 30})
        conflicts = issues_of(validator([a, b]).validate_composition(), CompositionIssueType.RESOURCE_CONFLICT)
        assert conflicts == []

    def test_disjoint_limit_keys_are_silent(self):
        a = contract("a", limits={"max_duration_seconds": 30})
        b = contract("b", limits={"max_concurrent": 2})
        conflicts = issues_of(validator([a, b]).validate_composition(), CompositionIssueType.RESOURCE_CONFLICT)
        assert conflicts == []


# ============================================================================
# PAIR VALIDATION + REPORTING
# ============================================================================


class TestPairValidationAndReporting:
    def test_validate_contract_pair_reports_unmet_precondition(self):
        a = contract("a", pre=["shared"], post=[], limits={"x": 1})
        b = contract("b", pre=["other"], post=["shared"], limits={"x": 2})
        issues = validator([a, b]).validate_contract_pair(a, b)
        types = {i.issue_type for i in issues}
        assert CompositionIssueType.PRE_POST_CONFLICT in types
        assert CompositionIssueType.RESOURCE_CONFLICT in types

    def test_validate_contract_pair_silent_when_chainable(self):
        a = contract("a", post=["shared"])
        b = contract("b", pre=["shared"])
        issues = validator([a, b]).validate_contract_pair(a, b)
        assert issues == []

    def test_report_counts_and_pass_flag(self):
        a = contract("a", invariants=["inv"], limits={"x": 1}, approval={"requires_human": False})
        b = contract("b", invariants=["inv"], limits={"x": 2}, approval={"requires_human": True})
        report = validator([a, b]).validate_composition()
        assert report.error_count >= 1
        assert report.warning_count >= 1
        assert report.passed is False
        assert report.contracts_checked == 2

    def test_report_to_dict_is_json_serialisable(self):
        import json

        a = contract("a", invariants=["inv"], limits={"x": 1})
        b = contract("b", invariants=["inv"], limits={"x": 2})
        payload = validator([a, b]).validate_composition().to_dict()
        assert payload["contracts_checked"] == 2
        assert payload["overall_passed"] is False
        assert payload["issues"][0]["type"]
        json.dumps(payload)  # must not raise

    def test_issues_summary_covers_every_issue_type(self):
        a = contract("a", invariants=["inv"], limits={"x": 1})
        b = contract("b", invariants=["inv"], limits={"x": 2})
        v = validator([a, b])
        v.validate_composition()
        summary = v.get_issues_summary()
        assert summary["total"] == len(v._issues)
        assert summary["errors"] >= 1
        assert set(summary["by_type"]) == {t.value for t in CompositionIssueType}

    def test_repeated_validation_does_not_accumulate_issues(self):
        a = contract("a", invariants=["inv"], limits={"x": 1})
        b = contract("b", invariants=["inv"], limits={"x": 2})
        v = validator([a, b])
        first = v.validate_composition()
        second = v.validate_composition()
        assert len(first.issues) == len(second.issues)


# ============================================================================
# GLOBALS
# ============================================================================


class TestGlobals:
    def setup_method(self):
        reset_composition_validator()

    def teardown_method(self):
        reset_composition_validator()

    def test_global_validator_is_singleton(self):
        assert get_composition_validator() is get_composition_validator()

    def test_convenience_function_returns_report(self):
        report = validate_contract_composition(make_registry([]))
        assert isinstance(report, CompositionReport)
        assert report.passed is True


# ============================================================================
# REAL EIDOS CONFIG — integration smoke
# ============================================================================


class TestGovernanceEngineHook:
    def test_engine_exposes_validate_composition(self):
        """D6: the composition gate is reachable from the engine but NOT
        auto-wired into validate_startup()."""
        from autonomy_core.governance.engine import GovernanceEngine

        engine = GovernanceEngine()
        assert hasattr(engine, "validate_composition")
        report = engine.validate_composition()
        assert report.contracts_checked >= 5

    def test_validate_startup_does_not_run_composition(self):
        """Startup behaviour is unchanged by Decision #2."""
        import inspect

        from autonomy_core.governance.engine import GovernanceEngine

        source = inspect.getsource(GovernanceEngine.validate_startup)
        assert "validate_composition" not in source


class TestRealEidosContracts:
    def test_real_contracts_validate_without_crash(self):
        """The migrated validator must run over the actual config/contracts family."""
        registry = ActionContractRegistry()
        report = CompositionValidator(registry).validate_composition()
        assert report.contracts_checked >= 5
        assert isinstance(report.to_dict(), dict)

    def test_real_contracts_have_no_circular_dependencies(self):
        registry = ActionContractRegistry()
        report = CompositionValidator(registry).validate_composition()
        assert issues_of(report, CompositionIssueType.CIRCULAR_DEPENDENCY) == []

    def test_real_subsystem_conflicts_are_only_genuinely_shared_tools(self):
        """D5 in production: unrelated subsystems are never cross-flagged.

        The former ``git_push`` dual declaration in git.yaml and network.yaml
        is resolved (git.yaml sole owner), so no resource conflicts remain
        among real subsystem pairs. terminal/llm/file_ops share no tool with
        anything and must stay silent.
        """
        registry = ActionContractRegistry()
        report = CompositionValidator(registry).validate_composition()
        conflicts = issues_of(report, CompositionIssueType.RESOURCE_CONFLICT)
        pairs = {tuple(sorted(i.contracts_involved)) for i in conflicts}
        assert pairs <= {("subsystem_git", "subsystem_network")}

    def test_real_unrelated_subsystems_are_not_cross_flagged(self):
        """terminal vs llm share no tool — D5 must suppress the legacy
        all-pairs noise for them."""
        registry = ActionContractRegistry()
        report = CompositionValidator(registry).validate_composition()
        for issue in issues_of(report, CompositionIssueType.RESOURCE_CONFLICT):
            involved = set(issue.contracts_involved)
            assert not ("subsystem_terminal" in involved and "subsystem_llm" in involved)

    def test_yaml_round_trip_loading(self, tmp_path: Path):
        d = tmp_path / "contracts"
        d.mkdir()
        (d / "actions.yaml").write_text(
            yaml.safe_dump(
                [
                    {
                        "name": "yaml_a",
                        "pattern": {"op": "tool_call"},
                        "pre": ["p"],
                        "post": [],
                        "invariants": ["voice_ethical_floor"],
                    }
                ]
            )
        )
        report = validator(ActionContractRegistry(d).list_contracts()).validate_composition()
        assert report.contracts_checked == 1
        assert report.passed is True
