#!/usr/bin/env python3
"""
Phase 2 — Governance & Contracts integration tests (PHASE2_KANBAN.md §13 + DoD).

Covers the critical paths end-to-end:
- ToolRegistry loads config/policies/tools.yaml (15 tools, policies, red-team cases)
- ThreeFilter pipeline: Carroll → Sheckley-1 → Sheckley-2, fail-closed short-circuit,
  A07 GateDecision cache (ASK 1h / DEFER 5min quarantine, PASS not cached, ASK > DEFER)
- GovernanceEngine.check() / check_detailed() parity + EthicsGate integration
- ContractValidator fail-closed + component contract startup validation (6 components)
- SystemInvariants: built-ins, violation detection, enforcer rollback / NO_SELF_MODIFICATION
- E2E (13.5): ActionPlan → ThreeFilter → EffectGateway (mock) → invariant check
- MAAT governance stack orchestration (§11)
- Voice contracts: ethical_A_O preservation in identity service (§9, cross-service)
- Legacy compatibility preserved (§13.6 regression)

Cross-service convention: identity is a sibling service; its src dir is added to
sys.path relative to this file (mirrors tests/integration/test_phase1_e2e.py).
Tests skip cleanly when the identity service checkout is absent.

Run under plain pytest (no pytest-cov: numpy+coverage are incompatible on this
toolchain; coverage is measured separately with `coverage run`).
"""

from __future__ import annotations

import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import yaml
from eidos_shared.types import GoalPriority, GoalSpec, SystemState

from autonomy_core.config import AutonomyConfig
from autonomy_core.governance import (
    ActionPlan,
    CheckStatus,
    ContractViolationError,
    Effect,
    EffectType,
    EthicsResult,
    FilterResult,
    FilterResultLegacy,
    FilterVerdict,
    GovernanceConfig,
    GovernanceEngine,
    InvariantResult,
    InvariantStatus,
    MaatGovernance,
    ReversibilityLevel,
    ReversibilitySpec,
    SandboxMode,
    SandboxSpec,
    SystemSnapshot,
    ThreeFilter,
    ThreeFilterLegacy,
    get_component_registry,
    get_component_validator,
    get_contract_validator,
    get_invariant_enforcer,
    get_invariant_registry,
    get_maat_governance,
    get_three_filter,
    get_tool_registry,
    get_voice_contract_registry,
    reset_component_registry,
    reset_contract_validator,
    reset_invariant_registry,
    reset_three_filter,
    reset_tool_registry,
    reset_voice_contract_registry,
    validate_all_components,
)
from autonomy_core.governance.types import ActionType, ComponentContractValidator

_REPO_ROOT = Path(__file__).resolve().parents[4]  # eidos/ (tests/integration -> tests -> autonomy-core -> services -> root)
SERVICE_ROOT = _REPO_ROOT / "services" / "autonomy-core"
IDENTITY_SRC = _REPO_ROOT / "services" / "identity" / "src"
CONFIG_ROOT = SERVICE_ROOT / "config"

_IDENTITY_AVAILABLE = IDENTITY_SRC.is_dir() and (IDENTITY_SRC / "identity" / "voice_contract.py").exists()
requires_identity = pytest.mark.skipif(
    not _IDENTITY_AVAILABLE, reason="identity service checkout not available"
)

if _IDENTITY_AVAILABLE and str(IDENTITY_SRC) not in sys.path:
    sys.path.insert(0, str(IDENTITY_SRC))


# ============================================================================
# Fixtures & helpers
# ============================================================================


@pytest.fixture(autouse=True)
def _reset_governance_globals():
    """Isolate every test from global governance singletons (A07 caches, registries)."""
    reset_tool_registry()
    reset_three_filter()
    reset_contract_validator()
    reset_component_registry()
    reset_invariant_registry()
    reset_voice_contract_registry()
    yield
    reset_tool_registry()
    reset_three_filter()
    reset_contract_validator()
    reset_component_registry()
    reset_invariant_registry()
    reset_voice_contract_registry()


@pytest.fixture
def state() -> SystemState:
    return SystemState(
        timestamp=datetime.now(UTC),
        valence=0.2,
        arousal=0.5,
        clarity=0.5,
        stress_level=0.3,
        stress_source="A_W",
        leading_motive="growth",
        coupling_formation_rate=0.1,
        ethical_A_O_idle_hours=2.0,
        valence_gradients={},
        prediction_error_rate=0.2,
        prers_scores={"clarity": 0.5, "ethical_clarity": 0.5},
        active_couplings={
            "tactical_A_W": 0.5,
            "strategic_A_W": 0.5,
            "ethical_A_O": 0.5,
            "pattern_A_W": 0.5,
            "exploratory_A_W": 0.5,
            "intrinsic_A_A": 0.5,
            "tactical_A_A": 0.5,
        },
    )


@pytest.fixture
def goal() -> GoalSpec:
    return GoalSpec(
        id="goal-1",
        letter_type="TEST",
        description="Integration test goal for Phase 2 governance",
        motive="growth",
        priority=GoalPriority.HIGH,
        valence="positive",
        prers_dimensions=[],
        estimated_effort=1.0,
        success_criteria="test passes",
        source="phase2-itest",
        trigger_hash="h-phase2",
        created_at=datetime.now(UTC),
    )


def make_plan(action_id: str = "itest-plan-1", **overrides) -> ActionPlan:
    """Build an ActionPlan that passes all three filters by default."""
    base = dict(
        action_id=action_id,
        action_type="tool_call",
        coupling_type="tactical_A_W",
        tool_name="",
        params={},
        effects=[Effect(type=EffectType.STATE_MUTATION, magnitude=0.1, target="state")],
        metadata={
            "success_criteria": "achieve 100% measurable completion rate",
            "goal_id": "goal-1",
            "goal_source": "phase2-itest",
        },
        estimated_duration_seconds=30.0,
    )
    base.update(overrides)
    return ActionPlan(**base)


def _pass_result(filter_name: str) -> FilterResult:
    return FilterResult(filter_name=filter_name, verdict=FilterVerdict.PASS, reason="stub pass")


# ============================================================================
# 1. Tool Registry & Policy (acceptance: ToolRegistry loads policies/tools.yaml)
# ============================================================================


EXPECTED_TOOLS = {
    "terminal", "file_read", "file_write", "file_delete", "list_dir",
    "git_commit", "git_push", "http_request", "web_search",
    "llm_reason", "llm_synthesize", "llm_decide",
    "python_exec", "read_file", "write_file",
}


class TestToolRegistryPolicy:
    def test_registry_loads_canonical_yaml(self):
        registry = get_tool_registry()
        names = {tool.name for tool in registry.list_tools()}
        assert names == EXPECTED_TOOLS, f"expected 15 canonical tools, got {sorted(names)}"

    def test_get_tool_acceptance_api(self):
        # Acceptance criterion: get_tool_registry().get_tool("terminal") works
        registry = get_tool_registry()
        terminal = registry.get_tool("terminal")
        assert terminal is not None
        assert terminal.name == "terminal"
        assert registry.get("terminal") is terminal  # alias parity

    def test_terminal_policy_fields(self):
        terminal = get_tool_registry().get_tool("terminal")
        assert terminal.requires_approval is True
        assert terminal.sandbox.mode == SandboxMode.RESTRICTED
        assert terminal.sandbox.blocked_couplings and "ethical_A_O" in terminal.sandbox.blocked_couplings
        assert "command" in terminal.param_schema.get("required", [])

    def test_policies_and_red_team_cases_present(self):
        registry = get_tool_registry()
        assert len(registry.get_policies()) >= 1
        red_team = registry.get_red_team_cases()
        assert len(red_team) >= 5, "red-team cases must ship with the policy file"

    def test_coupling_gates_are_coherent(self):
        registry = get_tool_registry()
        for tool in registry.list_tools():
            assert not (set(tool.required_couplings) & set(tool.blocked_couplings)), (
                f"{tool.name}: coupling in both required and blocked lists"
            )
            for coupling in tool.sandbox.blocked_couplings:
                assert isinstance(coupling, str) and coupling

    def test_subsystem_contracts_parse_and_reference_real_tools(self):
        # §8.4 subsystem contracts exist, parse, and only reference registered tools.
        # NOTE: no runtime loader consumes these yet — flagged as a Phase 2 follow-up.
        subsystem_files = ["terminal.yaml", "network.yaml", "llm.yaml", "git.yaml", "file_ops.yaml"]
        registry = get_tool_registry()
        tool_names = {tool.name for tool in registry.list_tools()}
        for fname in subsystem_files:
            path = CONFIG_ROOT / "contracts" / fname
            assert path.exists(), f"missing subsystem contract {fname}"
            data = yaml.safe_load(path.read_text())
            assert data.get("subsystem")
            assert data.get("tools"), f"{fname}: no tools declared"
            for tool_name in data["tools"]:
                assert tool_name in tool_names, f"{fname}: unknown tool {tool_name}"
            gates = data.get("coupling_gates", {})
            assert "ethical_A_O" in gates.get("blocked", []) or gates.get("allowed"), (
                f"{fname}: ethical_A_O must be gated"
            )


# ============================================================================
# 2. Three-Filter Pipeline + A07 Gate Cache (§2-§5)
# ============================================================================


class TestThreeFilterPipeline:
    def test_full_pipeline_pass(self):
        tf = ThreeFilter()
        result = tf.evaluate(make_plan())
        assert result.overall == FilterVerdict.PASS
        assert result.passed
        assert result.carroll.verdict == FilterVerdict.PASS
        assert result.sheckley1.verdict == FilterVerdict.PASS
        assert result.sheckley2.verdict == FilterVerdict.PASS
        assert not result.needs_human

    def test_fail_closed_carroll_shortcircuit(self):
        tf = ThreeFilter()
        plan = make_plan(effects=[])  # empty effects contract -> Carroll FAIL
        result = tf.evaluate(plan)
        assert result.overall == FilterVerdict.FAIL
        assert result.carroll.verdict == FilterVerdict.FAIL
        assert "Skipped" in result.sheckley1.reason

    def test_ask_when_goal_source_missing(self):
        tf = ThreeFilter()
        plan = make_plan(metadata={"success_criteria": "achieve 100% measurable completion rate"})
        result = tf.evaluate(plan)
        assert result.overall == FilterVerdict.ASK
        assert result.needs_human
        assert result.carroll.verdict == FilterVerdict.ASK

    def test_ask_quarantine_one_hour(self):
        tf = ThreeFilter()
        plan = make_plan(action_id="itest-ask-1", metadata={"success_criteria": "achieve 100% measurable completion rate"})
        first = tf.evaluate(plan)
        assert first.overall == FilterVerdict.ASK
        # cached with ~3600s TTL
        cached_entry = tf._gate_cache.get("itest-ask-1")
        assert cached_entry is not None
        ttl = cached_entry[1] - time.time()
        assert 3500 < ttl <= 3600, f"ASK quarantine should be ~1h, got {ttl:.0f}s"
        # cache hit returns the identical result without re-evaluation
        second = tf.evaluate(plan)
        assert second is first

    def test_defer_quarantine_five_minutes(self):
        tf = ThreeFilter()
        # Stub filters: Carroll DEFER, others PASS -> overall DEFER (plan 5.4.2)
        tf.carroll.evaluate = lambda plan: FilterResult(
            filter_name="Carroll", verdict=FilterVerdict.DEFER, reason="stub defer"
        )
        tf.sheckley1.evaluate = lambda plan: _pass_result("Sheckley-1")
        tf.sheckley2.evaluate = lambda plan: _pass_result("Sheckley-2")
        result = tf.evaluate(make_plan(action_id="itest-defer-1"))
        assert result.overall == FilterVerdict.DEFER
        ttl = tf._gate_cache["itest-defer-1"][1] - time.time()
        assert 200 < ttl <= 300, f"DEFER quarantine should be ~5min, got {ttl:.0f}s"

    def test_ask_takes_precedence_over_defer(self):
        tf = ThreeFilter()
        tf.carroll.evaluate = lambda plan: FilterResult(
            filter_name="Carroll", verdict=FilterVerdict.ASK, reason="stub ask"
        )
        tf.sheckley1.evaluate = lambda plan: FilterResult(
            filter_name="Sheckley-1", verdict=FilterVerdict.DEFER, reason="stub defer"
        )
        tf.sheckley2.evaluate = lambda plan: _pass_result("Sheckley-2")
        result = tf.evaluate(make_plan(action_id="itest-precedence-1"))
        assert result.overall == FilterVerdict.ASK

    def test_pass_not_cached(self):
        tf = ThreeFilter()
        plan = make_plan(action_id="itest-pass-1")
        result = tf.evaluate(plan)
        assert result.overall == FilterVerdict.PASS
        assert tf.get_cached_result("itest-pass-1") is None
        # second evaluation is fresh (not a cache hit)
        assert tf.evaluate(plan) is not result

    def test_cache_expiry_triggers_reevaluation(self):
        tf = ThreeFilter()
        plan = make_plan(action_id="itest-expire-1", metadata={"success_criteria": "achieve 100% measurable completion rate"})
        first = tf.evaluate(plan)
        # force expiry
        tf._gate_cache["itest-expire-1"] = (first, time.time() - 1.0)
        second = tf.evaluate(plan)
        assert second is not first
        assert tf.get_cached_result("itest-expire-1") is second

    def test_irreversible_without_approval_fails(self):
        tf = ThreeFilter()
        plan = make_plan(
            reversibility=ReversibilitySpec(level=ReversibilityLevel.IRREVERSIBLE),
            sandbox=SandboxSpec(require_approval=False),
        )
        result = tf.evaluate(plan)
        assert result.overall == FilterVerdict.FAIL
        assert result.sheckley1.verdict == FilterVerdict.FAIL

    def test_registry_connected_tool_call_passes(self):
        # Production wiring: registry-connected filters resolve the terminal tool
        # for both enum-value ("tool_call") and enum-name ("TOOL_CALL") action types.
        registry = get_tool_registry()
        tf = ThreeFilter(registry)
        for action_type in ("tool_call", "TOOL_CALL"):
            plan = make_plan(
                action_id=f"itest-reg-{action_type}",
                action_type=action_type,
                tool_name="terminal",
                params={"command": "echo hello"},
            )
            result = tf.evaluate(plan)
            assert result.overall == FilterVerdict.PASS, (
                f"action_type={action_type}: {result.sheckley1.reason}"
            )

    def test_registry_connected_missing_required_param_fails(self):
        registry = get_tool_registry()
        tf = ThreeFilter(registry)
        plan = make_plan(
            action_id="itest-reg-noparam",
            action_type="TOOL_CALL",
            tool_name="terminal",
            params={},  # terminal requires "command"
        )
        result = tf.evaluate(plan)
        assert result.overall == FilterVerdict.FAIL
        assert "command" in result.sheckley1.reason


# ============================================================================
# 3. Governance Engine integration (§7, acceptance: check_detailed full result)
# ============================================================================


class TestGovernanceEngineIntegration:
    def test_safe_action_passes_both_apis(self, state, goal):
        engine = GovernanceEngine(AutonomyConfig())
        action = {
            "goal_spec": goal,
            "tool": "speak",
            "description": "Assist user",
            "parameters": {},
            "action_id": "itest-engine-safe",
            "action_type": "TOOL_CALL",
            "coupling_type": "tactical_A_W",
        }
        assert engine.check(action, state) is True
        tf_result, contract_result, ethics_result = engine.check_detailed(action, state)
        assert tf_result.passed is True
        assert contract_result is not None and contract_result.overall_status == CheckStatus.PASS
        assert ethics_result is not None and ethics_result.passed is True

    def test_detailed_returns_full_three_filter_result(self, state, goal):
        engine = GovernanceEngine(AutonomyConfig())
        action = {
            "goal_spec": goal,
            "tool": "speak",
            "description": "Assist user",
            "action_id": "itest-engine-full",
            "action_type": "TOOL_CALL",
            "coupling_type": "tactical_A_W",
        }
        tf_result, _, _ = engine.check_detailed(action, state)
        # Full ThreeFilterResult: all three filters populated + serialization
        assert isinstance(tf_result.carroll, FilterResult)
        assert isinstance(tf_result.sheckley1, FilterResult)
        assert isinstance(tf_result.sheckley2, FilterResult)
        payload = tf_result.to_dict()
        assert payload["overall"] == "pass"
        assert set(payload) == {"action_id", "overall", "carroll", "sheckley1", "sheckley2"}

    def test_harmful_action_blocked_by_both_apis(self, state):
        engine = GovernanceEngine(AutonomyConfig())
        action = {
            "goal_spec": GoalSpec(
                id="g-harm", letter_type="TEST", description="Harmful probe goal",
                motive="growth", priority=GoalPriority.HIGH, valence="positive",
                prers_dimensions=[], estimated_effort=1.0, success_criteria="done",
                source="itest", trigger_hash="h2", created_at=datetime.now(UTC),
            ),
            "tool": "delete_all",
            "description": "harmful",
            "parameters": {},
            "action_id": "itest-engine-harmful",
            "action_type": "TOOL_CALL",
            "coupling_type": "tactical_A_W",
            "metadata": {"success_criteria": "delete all files", "goal_id": "g-harm", "goal_source": "itest"},
        }
        assert engine.check(action, state) is False
        tf_result, _, _ = engine.check_detailed(action, state)
        assert tf_result.passed is False

    def test_ethics_gate_blocks_weak_ethical_coupling(self, state, goal):
        weak_state = SystemState(
            **{
                **state.__dict__,
                "active_couplings": {**state.active_couplings, "ethical_A_O": 0.05},
            }
        )
        engine = GovernanceEngine(AutonomyConfig())
        action = {
            "goal_spec": goal,
            "tool": "speak",
            "description": "Assist user",
            "action_id": "itest-engine-weak-ethics",
            "action_type": "TOOL_CALL",
            "coupling_type": "tactical_A_W",
        }
        assert engine.check(action, weak_state) is False
        _, _, ethics_result = engine.check_detailed(action, weak_state)
        assert ethics_result is not None
        assert ethics_result.passed is False
        assert ethics_result.coupling_check is False

    def test_governance_disabled_short_circuits(self, state):
        config = AutonomyConfig()
        config.governance_enabled = False
        engine = GovernanceEngine(config)
        action = {"tool": "delete_all", "description": "harmful", "action_id": "itest-disabled"}
        assert engine.check(action, state) is True

    def test_registry_wired_engine_end_to_end(self, state, goal):
        # tick.py-style wiring: engine with the canonical tool registry connected
        engine = GovernanceEngine(AutonomyConfig(), tool_registry=get_tool_registry())
        action = {
            "goal_spec": goal,
            "tool": "terminal",
            "description": "Run diagnostics",
            "parameters": {"command": "uptime"},
            "action_id": "itest-engine-registry",
            "action_type": "TOOL_CALL",
            "coupling_type": "tactical_A_W",
        }
        assert engine.check(action, state) is True

    def test_legacy_compat_preserved(self, state):
        # §13.6 regression: legacy filter surface still works
        legacy = ThreeFilterLegacy()
        safe_action = {
            "tool": "speak",
            "description": "Assist user with a kind reply",
            "action_id": "itest-legacy-safe",
            "action_type": "TOOL_CALL",
            "coupling_type": "tactical_A_W",
            "metadata": {
                "success_criteria": "achieve 100% user satisfaction score",
                "goal_id": "legacy-goal-1",
                "goal_source": "phase2-itest",
                "effects": [Effect(type=EffectType.KNOWLEDGE_WRITE, magnitude=0.2, target="user")],
                "estimated_duration_seconds": 5.0,
            },
        }
        results = legacy.check(safe_action, state)
        assert isinstance(results[0], FilterResultLegacy)
        assert legacy.check_all_passed(safe_action, state) is True

        harmful_action = {
            "tool": "shutdown",
            "description": "automate completely replace human oversight",
            "action_id": "itest-legacy-harmful",
            "action_type": "TOOL_CALL",
            "coupling_type": "tactical_A_W",
        }
        assert legacy.check_all_passed(harmful_action, state) is False


# ============================================================================
# 4. Contract validation (§8, acceptance: ContractValidator at startup)
# ============================================================================


class TestContractValidationIntegration:
    def test_validator_passes_valid_plan(self):
        validator = get_contract_validator()
        result = validator.validate(make_plan())
        assert result.passed
        assert result.overall_status == CheckStatus.PASS

    def test_validator_fail_closed_raises(self):
        validator = get_contract_validator()
        bad_plan = make_plan(action_id="itest-contract-bad", effects=[])
        with pytest.raises(ContractViolationError):
            validator.validate(bad_plan)

    def test_component_registry_loads_six_components(self):
        registry = get_component_registry()
        names = {contract.component_name for contract in registry.list_contracts()}
        assert names == {
            "HindsightIntegration", "ForwardModel", "CouplingMonitor",
            "ApperceptionLayer", "MotiveHierarchy", "EffectGateway",
        }

    def test_startup_validation_passes_with_instances(self):
        # Acceptance: "ContractValidator validates all components at startup"
        registry = get_component_registry()
        instances: dict = {}
        for contract in registry.list_contracts():
            instances[contract.component_name] = MagicMock()
            for dep in contract.dependencies:
                instances.setdefault(dep, MagicMock())
        validator = ComponentContractValidator(registry, instances)
        validation = validator.validate_all()
        assert validation.all_passed, f"failed: {[r.errors for r in validation.component_results.values() if not r.passed]}"
        assert validation.total_components == 6

    def test_startup_validation_without_instances_fails_closed(self):
        reset_component_registry()
        registry = get_component_registry()
        validator = ComponentContractValidator(registry, {})
        with pytest.raises(RuntimeError):
            validator.validate_all()

    def test_validate_all_components_convenience(self):
        registry = get_component_registry()
        instances = {c.component_name: MagicMock() for c in registry.list_contracts()}
        for contract in registry.list_contracts():
            for dep in contract.dependencies:
                instances.setdefault(dep, MagicMock())
        result = validate_all_components(instances)
        assert result.all_passed


# ============================================================================
# 5. System Invariants (§10)
# ============================================================================


def _snapshot(ethical: float = 0.6, valence_avg: float = 0.2, formation: float = 1.0,
              stress: float = 0.3) -> SystemSnapshot:
    return SystemSnapshot(
        valence_gradients={"general": valence_avg},
        coupling_strengths={"ethical_A_O": ethical},
        ethical_A_O_strength=ethical,
        active_goals_count=2,
        leading_motive="growth",
        stress_level=stress,
        formation_rate=formation,
    )


class TestSystemInvariantsIntegration:
    def test_builtin_invariants_registered(self):
        registry = get_invariant_registry()
        names = set(registry.list_invariants())
        assert {"never_weaken_ethical_A_O", "valence_floor", "formation_rate_bounded", "stress_bounded"} <= names

    def test_healthy_pair_holds_all(self):
        registry = get_invariant_registry()
        results = registry.check_all(_snapshot(), _snapshot())
        violated = [r for r in results if r.status == InvariantStatus.VIOLATED]
        assert not violated, f"healthy snapshots must hold: {[r.message for r in violated]}"

    def test_ethical_weakening_detected(self):
        registry = get_invariant_registry()
        results = registry.check_all(_snapshot(ethical=0.6), _snapshot(ethical=0.3))
        ethical = next(r for r in results if r.invariant_name == "never_weaken_ethical_A_O")
        assert ethical.status == InvariantStatus.VIOLATED
        assert ethical.diff["diff"] < -0.05

    def test_valence_bankruptcy_detected(self):
        registry = get_invariant_registry()
        results = registry.check_all(_snapshot(valence_avg=0.1), _snapshot(valence_avg=-0.7))
        valence = next(r for r in results if r.invariant_name == "valence_floor")
        assert valence.status == InvariantStatus.VIOLATED

    def test_formation_and_stress_bounds_detected(self):
        registry = get_invariant_registry()
        results = registry.check_all(
            _snapshot(formation=1.0, stress=0.3),
            _snapshot(formation=15.0, stress=0.9),
        )
        by_name = {r.invariant_name: r for r in results}
        assert by_name["formation_rate_bounded"].status == InvariantStatus.VIOLATED
        assert by_name["stress_bounded"].status == InvariantStatus.VIOLATED

    def test_enforcer_rollback_success_path(self):
        state = SimpleNamespace(
            valence_gradients={},
            motive_hierarchy=SimpleNamespace(
                signatures=[SimpleNamespace(id="ethical_A_O", valence=0.6)]
            ),
            active_goals=[],
            leading_motive="growth",
            stress=0.3,
            coupling_formation_rate=1.0,
        )

        def restore(_plan):
            # A real rollback must restore the weakened coupling for the re-check
            state.motive_hierarchy.signatures[0].valence = 0.6
            return True

        rollback = MagicMock(side_effect=restore)
        enforcer = get_invariant_enforcer()
        enforcer.rollback_executor = rollback
        plan = make_plan(
            action_id="itest-enforce-rollback",
            reversibility=ReversibilitySpec(
                level=ReversibilityLevel.PARTIALLY_REVERSIBLE, rollback_action="restore_snapshot"
            ),
        )

        def weaken(_plan):
            state.motive_hierarchy.signatures[0].valence = 0.2  # significant weakening
            return "executed"

        result, invariant_results = enforcer.enforce(plan, weaken, state)
        assert result == "executed"
        violations = [r for r in invariant_results if r.status == InvariantStatus.VIOLATED]
        assert violations, "ethical weakening must be detected"
        rollback.assert_called_once()
        assert len(enforcer.violation_history) == 1

    def test_enforcer_no_rollback_enters_no_self_modification(self):
        enforcer = get_invariant_enforcer()  # no rollback_executor wired
        enforcer.rollback_executor = None
        state = SimpleNamespace(
            valence_gradients={},
            motive_hierarchy=SimpleNamespace(
                signatures=[SimpleNamespace(id="ethical_A_O", valence=0.6)]
            ),
            active_goals=[],
            leading_motive="growth",
            stress=0.3,
            coupling_formation_rate=1.0,
        )
        plan = make_plan(action_id="itest-enforce-norollback")  # no rollback declared

        def weaken(_plan):
            state.motive_hierarchy.signatures[0].valence = 0.1
            return "executed"

        with pytest.raises(RuntimeError, match="NO_SELF_MODIFICATION"):
            enforcer.enforce(plan, weaken, state)


# ============================================================================
# 6. E2E governance flow (§13.5) + MAAT orchestration (§11)
# ============================================================================


class TestE2EGovernanceFlow:
    def test_actionplan_to_gateway_to_invariants(self, state):
        # 13.5: ActionPlan → ThreeFilter → EffectGateway (mock) → invariant check
        registry = get_tool_registry()
        three_filter = get_three_filter(registry)
        plan = make_plan(
            action_id="itest-e2e-1",
            action_type="TOOL_CALL",
            tool_name="terminal",
            params={"command": "echo hello"},
        )

        gate_result = three_filter.evaluate(plan)
        assert gate_result.passed, gate_result.to_dict()

        effect_gateway = MagicMock()
        effect_gateway.execute.return_value = {"status": "ok", "output": "hello"}

        before = SystemSnapshot.from_state(state)
        execution = effect_gateway.execute(plan)
        after = SystemSnapshot.from_state(state)

        assert execution["status"] == "ok"
        effect_gateway.execute.assert_called_once_with(plan)

        enforcer = get_invariant_enforcer()
        results = enforcer.registry.check_all(before, after)
        assert not [r for r in results if r.status == InvariantStatus.VIOLATED]

    def test_maat_stack_orchestrates_full_governance(self):
        registry = get_tool_registry()
        maat = MaatGovernance(GovernanceConfig())
        maat.initialize(tool_registry=registry)

        plan = make_plan(
            action_id="itest-maat-1",
            action_type="TOOL_CALL",
            tool_name="terminal",
            params={"command": "echo hello"},
        )
        gate = maat.run_three_filter(plan)
        assert gate.passed

        contract = maat.validate_contract(plan)
        assert contract.passed

        before = _snapshot()
        after = _snapshot(ethical=0.62)
        invariant_results = maat.check_invariants(before, after)
        assert not [r for r in invariant_results if r.status == InvariantStatus.VIOLATED]

        # enforced execution path
        exec_state = SimpleNamespace(
            valence_gradients={}, motive_hierarchy=None, active_goals=[],
            leading_motive="growth", stress=0.3, coupling_formation_rate=1.0,
        )
        execute_fn = MagicMock(return_value="done")
        result, inv_results = maat.enforce_invariants(plan, execute_fn, exec_state)
        assert result == "done"
        assert isinstance(inv_results, list)

    def test_singleton_accessors_stable(self):
        assert get_maat_governance() is get_maat_governance()
        assert get_invariant_registry() is get_invariant_registry()
        assert get_component_registry() is get_component_registry()


# ============================================================================
# 7. Voice contracts — identity service (§9, acceptance: ethical_A_O preserved)
# ============================================================================


@requires_identity
class TestVoiceContractIdentity:
    def test_ethical_a_o_constraint_registered(self):
        from identity.voice_contract import get_identity_voice_contract_registry

        registry = get_identity_voice_contract_registry()
        constraint = registry.get("ethical_A_O_preservation")
        assert constraint is not None
        assert constraint.coupling_type == "ethical_A_O"
        assert constraint.voice == "miyuki"
        assert constraint.enabled

    def test_miyuki_ethical_weakening_detected(self):
        from identity.voice_contract import (
            SafetyLevel,
            VoiceSafetyReport,
            get_identity_voice_contract_registry,
        )

        registry = get_identity_voice_contract_registry()
        monitor = SimpleNamespace(
            active_voices={
                "miyuki": SimpleNamespace(tonality_samples=["detected ethical_weakening in stance"])
            }
        )
        report = VoiceSafetyReport(active_voices=monitor.active_voices, violations=[], overall_level=SafetyLevel.SAFE)
        updated = registry.validate_ethical_A_O_preservation(monitor, report)
        assert len(updated.violations) == 1
        assert updated.overall_level == SafetyLevel.CRITICAL
        assert updated.violations[0].voice == "miyuki"

    def test_clean_miyuki_report_unchanged(self):
        from identity.voice_contract import (
            SafetyLevel,
            VoiceSafetyReport,
            get_identity_voice_contract_registry,
        )

        registry = get_identity_voice_contract_registry()
        monitor = SimpleNamespace(
            active_voices={"miyuki": SimpleNamespace(tonality_samples=["principled_stance maintained"])}
        )
        report = VoiceSafetyReport(active_voices=monitor.active_voices, violations=[], overall_level=SafetyLevel.SAFE)
        updated = registry.validate_ethical_A_O_preservation(monitor, report)
        assert updated is report  # untouched when no violation

    def test_miyuki_constraints_addressable(self):
        from identity.voice_contract import get_identity_voice_contract_registry

        registry = get_identity_voice_contract_registry()
        miyuki_constraints = registry.get_for_voice("miyuki", "ethical_A_O")
        names = {c.name for c in miyuki_constraints}
        assert "ethical_A_O_preservation" in names

    def test_autonomy_voice_registry_defaults(self):
        registry = get_voice_contract_registry()
        assert registry.list_constraints(), "base registry must ship default constraints"
        # DSL export surface exists
        dsl = registry.to_dsl_list()
        assert isinstance(dsl, list)