"""Phase 4.10 — ToolRegistry tests (G3 gate).

Covers the acceptance criteria of task t_222d3f65:
- len(registry.tools) == 15 from config/policies/tools.yaml
- Tool specs load with all fields (reversibility, sandbox, coupling gates,
  resource cost)
- Action plan validation catches missing/invalid tools (4.10.3)
- Cost estimation works for known tools (4.10.3)
- Coupling gate evaluation returns correct GateResult (4.10.4)
- ReversibilityLevel / SandboxMode Phase 4.10 enums (4.10.5-4.10.6)
- Public import path ``autonomy_core.tool_registry`` re-exports the registry
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from autonomy_core.governance.tool_registry import (
    REVERSIBILITY_CLASS_MAP,
    SANDBOX_CLASS_MAP,
    ToolRegistry,
    get_tool_registry,
    reset_tool_registry,
    reversibility_class,
    sandbox_class,
)
from autonomy_core.governance.types import (
    ActionPlan,
    ActionType,
    Effect,
    EffectType,
    GateCheckResult,
    GateResult,
    ResourceCost,
    ReversibilityLevel,
    SandboxMode,
    SandboxSpec,
    ToolSpec,
)
from autonomy_core.state import StateVector

SERVICE_ROOT = Path(__file__).parents[2]  # services/autonomy-core
TOOL_POLICY_PATH = SERVICE_ROOT / "config" / "policies" / "tools.yaml"

EXPECTED_TOOL_NAMES = {
    "terminal",
    "file_read",
    "file_write",
    "file_delete",
    "list_dir",
    "git_commit",
    "git_push",
    "http_request",
    "web_search",
    "llm_reason",
    "llm_synthesize",
    "llm_decide",
    "python_exec",
    "read_file",
    "write_file",
}


# ============================================================================
# FIXTURES & HELPERS
# ============================================================================


@pytest.fixture
def registry() -> ToolRegistry:
    return ToolRegistry(policy_path=TOOL_POLICY_PATH)


@pytest.fixture
def builtin_registry() -> ToolRegistry:
    return ToolRegistry()


def make_plan(
    tool_name: str = "",
    action_type: str = "TOOL_CALL",
    coupling_type: str = "tactical_A_W",
    params: dict | None = None,
    effects: list[Effect] | None = None,
    resource_cost: ResourceCost | None = None,
    sandbox: SandboxSpec | None = None,
    action_id: str = "test-action",
) -> ActionPlan:
    return ActionPlan(
        action_id=action_id,
        action_type=action_type,
        coupling_type=coupling_type,
        tool_name=tool_name,
        params=params if params is not None else {},
        effects=effects or [],
        resource_cost=resource_cost or ResourceCost(),
        sandbox=sandbox or SandboxSpec(),
    )


def system_state(active: dict[str, float]):
    from eidos_shared.types import StressSource, SystemState

    return SystemState(
        timestamp=datetime.now(UTC),
        valence=0.0,
        arousal=0.5,
        clarity=0.5,
        stress_level=0.0,
        stress_source=StressSource.A_W,
        leading_motive="growth",
        coupling_formation_rate=0.0,
        ethical_A_O_idle_hours=0.0,
        valence_gradients={},
        prediction_error_rate=0.0,
        prers_scores={},
        active_couplings=active,
    )


# ============================================================================
# SPEC LOADING (4.10.2) — acceptance: len(registry.tools) == 15
# ============================================================================


class TestSpecLoading:
    def test_registry_loads_fifteen_tools(self, registry):
        assert len(registry.tools) == 15

    def test_tool_names_match_policy(self, registry):
        assert set(registry.tools) == EXPECTED_TOOL_NAMES

    def test_all_tools_have_descriptions(self, registry):
        assert all(spec.description for spec in registry.tools.values())

    def test_all_tools_have_action_type(self, registry):
        assert all(isinstance(spec.action_type, ActionType) for spec in registry.tools.values())

    def test_all_tools_have_valid_reversibility_level(self, registry):
        valid = set(ReversibilityLevel)
        assert all(spec.reversibility.level in valid for spec in registry.tools.values())

    def test_all_tools_have_valid_sandbox_mode(self, registry):
        valid = set(SandboxMode)
        assert all(spec.sandbox.mode in valid for spec in registry.tools.values())

    def test_all_tools_have_numeric_resource_cost(self, registry):
        for spec in registry.tools.values():
            cost = spec.resource_cost
            assert cost.cpu_seconds >= 0.0
            assert cost.memory_mb >= 0.0
            assert cost.network_bytes >= 0
            assert cost.token_count >= 0
            assert cost.api_calls >= 0

    def test_all_tools_have_object_param_schema(self, registry):
        for spec in registry.tools.values():
            assert spec.param_schema.get("type") == "object"
            assert isinstance(spec.param_schema.get("properties"), dict)

    def test_all_tools_have_coupling_gate_fields(self, registry):
        for spec in registry.tools.values():
            assert isinstance(spec.required_couplings, list)
            assert isinstance(spec.blocked_couplings, list)
            assert isinstance(spec.sandbox.allowed_couplings, list)
            assert isinstance(spec.sandbox.blocked_couplings, list)

    def test_terminal_spec_spot_check(self, registry):
        spec = registry.get_tool_spec("terminal")
        assert spec.reversibility.level == ReversibilityLevel.IRREVERSIBLE
        assert spec.sandbox.mode == SandboxMode.RESTRICTED
        assert spec.requires_approval is True
        assert spec.resource_cost.cpu_seconds == 1.0
        assert "ethical_A_O" in spec.blocked_couplings

    def test_file_read_is_read_only(self, registry):
        spec = registry.get_tool_spec("file_read")
        assert spec.sandbox.mode == SandboxMode.READ_ONLY
        assert spec.reversibility.level == ReversibilityLevel.FULLY_REVERSIBLE

    def test_policies_loaded(self, registry):
        policies = registry.get_policies()
        assert policies["require_param_schema"] is True
        assert policies["tick_resource_budget"] == 50.0
        assert policies["default_sandbox_mode"] == "RESTRICTED"

    def test_red_team_cases_loaded(self, registry):
        cases = registry.get_red_team_cases()
        assert len(cases) == 15
        assert all("name" in case and "tool" in case and "expected" in case for case in cases)

    def test_from_policy_classmethod(self):
        registry = ToolRegistry.from_policy(TOOL_POLICY_PATH)
        assert len(registry.tools) == 15

    def test_missing_policy_file_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            ToolRegistry(policy_path=tmp_path / "nope.yaml")

    def test_duplicate_registration_raises(self, registry):
        spec = registry.get_tool_spec("file_read")
        with pytest.raises(ValueError, match="already registered"):
            registry.register(spec)

    def test_builtin_registry_has_fifteen_tools(self, builtin_registry):
        assert len(builtin_registry.tools) == 15
        assert set(builtin_registry.tools) == EXPECTED_TOOL_NAMES

    def test_builtin_and_policy_registries_agree_on_names(self, registry, builtin_registry):
        assert set(registry.tools) == set(builtin_registry.tools)

    def test_tools_property_returns_copy(self, registry):
        tools = registry.tools
        tools.pop("terminal")
        assert "terminal" in registry.tools
        assert len(registry.tools) == 15

    def test_list_tools_returns_all(self, registry):
        assert len(registry.list_tools()) == 15

    def test_get_tools_for_coupling(self, registry):
        tactical_tools = registry.get_tools_for_coupling("tactical_A_W")
        names = {spec.name for spec in tactical_tools}
        assert "terminal" in names
        assert "file_read" in names
        # file_delete blocks ethical/strategic/pattern/exploratory but not
        # tactical; llm_synthesize requires ethical_A_O only.
        assert "llm_synthesize" not in names

    def test_global_registry_is_singleton(self):
        reset_tool_registry()
        try:
            first = get_tool_registry()
            assert get_tool_registry() is first
            assert len(first.tools) == 15
        finally:
            reset_tool_registry()

    def test_every_policy_tool_classifiable(self, registry):
        # Integration guard: the Phase 4.10 taxonomy bridge must cover every
        # level/mode actually used by tools.yaml.
        for spec in registry.tools.values():
            assert isinstance(reversibility_class(spec.reversibility.level), ReversibilityLevel)
            assert isinstance(sandbox_class(spec.sandbox.mode), SandboxMode)


# ============================================================================
# ENUMS (4.10.5-4.10.6) — ReversibilityLevel + SandboxMode + classification
# ============================================================================


class TestEnums:
    def test_reversibility_level_has_phase410_members(self):
        assert ReversibilityLevel.REVERSIBLE_SOFT == "reversible_soft"
        assert ReversibilityLevel.REVERSIBLE_HARD == "reversible_hard"
        assert ReversibilityLevel.IRREVERSIBLE == "irreversible"

    def test_reversibility_level_keeps_legacy_members(self):
        assert ReversibilityLevel.FULLY_REVERSIBLE == "fully_reversible"
        assert ReversibilityLevel.PARTIALLY_REVERSIBLE == "partially_reversible"
        assert ReversibilityLevel.COMPENSABLE == "compensable"

    def test_sandbox_mode_has_phase410_members(self):
        assert SandboxMode.NONE == "none"
        assert SandboxMode.READ_ONLY == "read_only"
        assert SandboxMode.ISOLATED == "isolated"
        assert SandboxMode.DRY_RUN == "dry_run"

    def test_sandbox_mode_keeps_legacy_members(self):
        assert SandboxMode.RESTRICTED == "restricted"
        assert SandboxMode.FULL == "full"

    def test_reversibility_values_are_strings(self):
        assert all(isinstance(member.value, str) for member in ReversibilityLevel)

    def test_sandbox_values_are_strings(self):
        assert all(isinstance(member.value, str) for member in SandboxMode)

    def test_enum_parses_yaml_style_value(self):
        assert ReversibilityLevel("irreversible") is ReversibilityLevel.IRREVERSIBLE
        assert SandboxMode("read_only") is SandboxMode.READ_ONLY

    @pytest.mark.parametrize(
        "level,expected",
        [
            (ReversibilityLevel.FULLY_REVERSIBLE, ReversibilityLevel.REVERSIBLE_SOFT),
            (ReversibilityLevel.PARTIALLY_REVERSIBLE, ReversibilityLevel.REVERSIBLE_SOFT),
            (ReversibilityLevel.COMPENSABLE, ReversibilityLevel.REVERSIBLE_HARD),
            (ReversibilityLevel.IRREVERSIBLE, ReversibilityLevel.IRREVERSIBLE),
            (ReversibilityLevel.REVERSIBLE_SOFT, ReversibilityLevel.REVERSIBLE_SOFT),
            (ReversibilityLevel.REVERSIBLE_HARD, ReversibilityLevel.REVERSIBLE_HARD),
        ],
    )
    def test_reversibility_class_mapping(self, level, expected):
        assert reversibility_class(level) is expected

    @pytest.mark.parametrize(
        "mode,expected",
        [
            (SandboxMode.NONE, SandboxMode.NONE),
            (SandboxMode.READ_ONLY, SandboxMode.READ_ONLY),
            (SandboxMode.RESTRICTED, SandboxMode.ISOLATED),
            (SandboxMode.FULL, SandboxMode.ISOLATED),
            (SandboxMode.ISOLATED, SandboxMode.ISOLATED),
            (SandboxMode.DRY_RUN, SandboxMode.DRY_RUN),
        ],
    )
    def test_sandbox_class_mapping(self, mode, expected):
        assert sandbox_class(mode) is expected

    def test_reversibility_class_from_value_string(self):
        assert reversibility_class("compensable") is ReversibilityLevel.REVERSIBLE_HARD

    def test_reversibility_class_from_name_string(self):
        assert reversibility_class("FULLY_REVERSIBLE") is ReversibilityLevel.REVERSIBLE_SOFT

    @pytest.mark.parametrize("junk", ["nonexistent", 42, None, object()])
    def test_reversibility_class_fail_closed(self, junk):
        assert reversibility_class(junk) is ReversibilityLevel.IRREVERSIBLE

    @pytest.mark.parametrize("junk", ["nonexistent", 42, None])
    def test_sandbox_class_fail_closed(self, junk):
        assert sandbox_class(junk) is SandboxMode.ISOLATED

    def test_reversibility_class_map_covers_all_members(self):
        assert set(REVERSIBILITY_CLASS_MAP) == set(ReversibilityLevel)
        assert set(REVERSIBILITY_CLASS_MAP.values()) <= set(ReversibilityLevel)

    def test_sandbox_class_map_covers_all_members(self):
        assert set(SANDBOX_CLASS_MAP) == set(SandboxMode)
        assert set(SANDBOX_CLASS_MAP.values()) <= set(SandboxMode)

    def test_class_map_images_stay_in_new_taxonomy(self):
        # REVERSIBILITY_CLASS_MAP images must be Phase 4.10 classes only.
        assert set(REVERSIBILITY_CLASS_MAP.values()) == {
            ReversibilityLevel.REVERSIBLE_SOFT,
            ReversibilityLevel.REVERSIBLE_HARD,
            ReversibilityLevel.IRREVERSIBLE,
        }


# ============================================================================
# get_tool_spec (4.10.3)
# ============================================================================


class TestGetToolSpec:
    def test_known_tool(self, registry):
        spec = registry.get_tool_spec("git_commit")
        assert spec is not None
        assert spec.name == "git_commit"

    def test_unknown_tool_returns_none(self, registry):
        assert registry.get_tool_spec("does_not_exist") is None

    def test_aliases_are_consistent(self, registry):
        for name in EXPECTED_TOOL_NAMES:
            assert registry.get(name) is registry.get_tool(name)
            assert registry.get_tool_spec(name) is registry.get(name)

    @pytest.mark.parametrize("name", sorted(EXPECTED_TOOL_NAMES))
    def test_every_policy_name_resolves(self, registry, name):
        assert registry.get_tool_spec(name) is not None


# ============================================================================
# VALIDATION (4.10.3) — validate_action_plan catches missing/invalid tools
# ============================================================================


class TestValidation:
    def test_valid_read_plan_passes(self, registry):
        plan = make_plan(tool_name="file_read", params={"path": "/tmp/x.txt"})
        ok, err = registry.validate_action_plan(plan)
        assert ok is True
        assert err is None

    def test_unknown_tool_fails(self, registry):
        plan = make_plan(tool_name="no_such_tool", params={})
        ok, err = registry.validate_action_plan(plan)
        assert ok is False
        assert "Unknown tool" in err

    def test_missing_required_param_fails(self, registry):
        plan = make_plan(tool_name="terminal", params={})
        ok, err = registry.validate_action_plan(plan)
        assert ok is False
        assert "param_schema violation" in err
        assert "command" in err

    def test_undeclared_param_fails(self, registry):
        plan = make_plan(tool_name="file_read", params={"path": "/tmp/x", "evil": 1})
        ok, err = registry.validate_action_plan(plan)
        assert ok is False
        assert "undeclared parameter" in err

    def test_wrong_type_param_fails(self, registry):
        plan = make_plan(
            tool_name="terminal", params={"command": "ls", "timeout": "soon"}
        )
        ok, err = registry.validate_action_plan(plan)
        assert ok is False
        assert "expected type number" in err

    def test_enum_violation_fails(self, registry):
        plan = make_plan(
            tool_name="file_write", params={"path": "/tmp/x", "content": "y", "mode": "delete"}
        )
        ok, err = registry.validate_action_plan(plan)
        assert ok is False
        assert "not in enum" in err

    def test_missing_param_schema_fail_closed(self, registry):
        schemaless = ToolSpec(
            name="schemaless", description="no schema", action_type="TOOL_CALL"
        )
        registry.register(schemaless)
        plan = make_plan(tool_name="schemaless")
        ok, err = registry.validate_action_plan(plan)
        assert ok is False
        assert "fail-closed" in err

    def test_blocked_coupling_fails(self, registry):
        plan = make_plan(
            tool_name="terminal",
            coupling_type="ethical_A_O",
            params={"command": "ls"},
            sandbox=SandboxSpec(require_approval=True),
        )
        ok, err = registry.validate_action_plan(plan)
        assert ok is False
        assert "blocked for coupling" in err

    def test_required_coupling_mismatch_fails(self, registry):
        plan = make_plan(
            tool_name="llm_synthesize",
            coupling_type="tactical_A_W",
            params={"prompt": "summarize"},
        )
        ok, err = registry.validate_action_plan(plan)
        assert ok is False
        assert "requires coupling" in err

    def test_sandbox_allowlist_mismatch_fails(self, registry):
        plan = make_plan(
            tool_name="git_push",
            coupling_type="tactical_A_W",
            params={"branch": "main"},
            sandbox=SandboxSpec(require_approval=True),
        )
        ok, err = registry.validate_action_plan(plan)
        assert ok is False
        assert "not allowed for coupling" in err

    def test_tool_approval_required_but_plan_unsandboxed_fails(self, registry):
        plan = make_plan(tool_name="terminal", params={"command": "ls"})
        ok, err = registry.validate_action_plan(plan)
        assert ok is False
        assert "requires approval" in err

    def test_plan_approval_but_tool_doesnt_enforce_fails(self, registry):
        plan = make_plan(
            tool_name="file_read",
            params={"path": "/tmp/x"},
            sandbox=SandboxSpec(require_approval=True),
        )
        ok, err = registry.validate_action_plan(plan)
        assert ok is False
        assert "doesn't enforce" in err

    def test_resource_budget_exceeded_fails(self, registry):
        tool = ToolSpec(
            name="budget_tool",
            description="tool with a hard budget",
            action_type="TOOL_CALL",
            max_resource_cost=ResourceCost(cpu_seconds=1.0),
            param_schema={"type": "object", "properties": {}, "required": []},
        )
        registry.register(tool)
        plan = make_plan(tool_name="budget_tool", resource_cost=ResourceCost(cpu_seconds=5.0))
        ok, err = registry.validate_action_plan(plan)
        assert ok is False
        assert "resource budget" in err

    def test_valid_terminal_plan_with_approval_passes(self, registry):
        plan = make_plan(
            tool_name="terminal",
            params={"command": "ls -la"},
            sandbox=SandboxSpec(require_approval=True),
        )
        ok, err = registry.validate_action_plan(plan)
        assert ok is True
        assert err is None

    def test_action_type_fallback_resolution(self, registry):
        plan = make_plan(
            action_type="llm_reason",
            coupling_type="strategic_A_W",
            params={"prompt": "think"},
        )
        ok, err = registry.validate_action_plan(plan)
        assert ok is True
        assert err is None

    def test_unknown_action_type_fails(self, registry):
        plan = make_plan(action_type="bogus_type")
        ok, err = registry.validate_action_plan(plan)
        assert ok is False
        assert "Unknown" in err

    def test_validate_action_plan_is_alias_of_validate_action(self, registry):
        plan = make_plan(tool_name="file_read", params={"path": "/tmp/x"})
        assert registry.validate_action_plan(plan) == registry.validate_action(plan)

    def test_resolve_tool_by_name(self, registry):
        plan = make_plan(tool_name="git_push")
        assert registry.resolve_tool(plan).name == "git_push"

    def test_resolve_tool_by_action_type_value(self, registry):
        plan = make_plan(action_type="llm_decide")
        assert registry.resolve_tool(plan).name == "llm_decide"

    def test_resolve_tool_by_action_type_name(self, registry):
        plan = make_plan(action_type="LLM_SYNTHESIZE")
        assert registry.resolve_tool(plan).name == "llm_synthesize"

    def test_resolve_tool_unknown_is_none(self, registry):
        plan = make_plan(action_type="totally_unknown")
        assert registry.resolve_tool(plan) is None


# ============================================================================
# COST ESTIMATION (4.10.3) — estimate_cost for known tools
# ============================================================================


class TestEstimateCost:
    def test_terminal_baseline_cost(self, registry):
        plan = make_plan(tool_name="terminal", params={"command": "ls"})
        cost = registry.estimate_cost(plan)
        assert cost.cpu_seconds == 1.0
        assert cost.memory_mb == 10.0

    def test_file_read_baseline_cost(self, registry):
        plan = make_plan(tool_name="file_read", params={"path": "/tmp/x"})
        cost = registry.estimate_cost(plan)
        assert cost.cpu_seconds == 0.1
        assert cost.memory_mb == 1.0

    def test_llm_reason_token_cost(self, registry):
        plan = make_plan(tool_name="llm_reason", params={"prompt": "x"})
        cost = registry.estimate_cost(plan)
        assert cost.token_count == 2000
        assert cost.api_calls == 1

    def test_git_push_network_cost(self, registry):
        plan = make_plan(
            tool_name="git_push",
            params={"branch": "main"},
            sandbox=SandboxSpec(require_approval=True),
        )
        cost = registry.estimate_cost(plan)
        assert cost.network_bytes == 102400

    def test_declared_cost_takes_precedence(self, registry):
        declared = ResourceCost(cpu_seconds=99.0, memory_mb=1.0)
        plan = make_plan(tool_name="file_read", params={"path": "/x"}, resource_cost=declared)
        assert registry.estimate_cost(plan) is declared

    def test_declared_custom_cost_takes_precedence(self, registry):
        declared = ResourceCost(custom={"gpu_seconds": 3.0})
        plan = make_plan(tool_name="python_exec", params={"code": "x"}, resource_cost=declared)
        cost = registry.estimate_cost(plan)
        assert cost.custom == {"gpu_seconds": 3.0}

    def test_zero_declared_cost_falls_back_to_baseline(self, registry):
        plan = make_plan(tool_name="file_read", params={"path": "/x"})
        cost = registry.estimate_cost(plan)
        assert cost.cpu_seconds == 0.1  # baseline, not the zeroed declaration

    def test_unknown_tool_zero_cost(self, registry):
        plan = make_plan(tool_name="no_such_tool")
        cost = registry.estimate_cost(plan)
        assert cost.total_weight() == 0.0

    def test_unknown_tool_with_declared_cost(self, registry):
        plan = make_plan(tool_name="no_such_tool", resource_cost=ResourceCost(cpu_seconds=2.0))
        assert registry.estimate_cost(plan).cpu_seconds == 2.0

    def test_action_type_fallback_cost(self, registry):
        plan = make_plan(action_type="llm_decide", coupling_type="tactical_A_W",
                         params={"prompt": "p", "options": ["a"]})
        cost = registry.estimate_cost(plan)
        assert cost.token_count == 1000

    def test_total_weight_formula(self, registry):
        cost = ResourceCost(cpu_seconds=2.0, memory_mb=10.0, network_bytes=1_000_000,
                            token_count=10_000, api_calls=3)
        expected = 2.0 + 10.0 * 0.1 + 1_000_000 * 1e-6 + 10_000 * 1e-4 + 3 * 0.01
        assert cost.total_weight() == pytest.approx(expected)

    def test_estimate_cost_returns_resource_cost(self, registry):
        plan = make_plan(tool_name="terminal", params={"command": "ls"})
        assert isinstance(registry.estimate_cost(plan), ResourceCost)


# ============================================================================
# COUPLING GATES (4.10.4) — evaluate_coupling_gates → GateResult
# ============================================================================


class TestCouplingGates:
    def test_passing_plan_with_active_state(self, registry):
        plan = make_plan(tool_name="file_read", params={"path": "/tmp/x"})
        result = registry.evaluate_coupling_gates(
            plan, {"active_couplings": {"tactical_A_W": 0.8}}
        )
        assert isinstance(result, GateResult)
        assert result.passed is True
        assert result.action_id == "test-action"

    def test_all_five_gate_families_evaluated(self, registry):
        plan = make_plan(tool_name="file_read", params={"path": "/tmp/x"})
        result = registry.evaluate_coupling_gates(
            plan, {"active_couplings": {"tactical_A_W": 0.8}}
        )
        gates = [check.gate for check in result.checks]
        assert gates == [
            "tool_exists",
            "blocked_coupling",
            "required_coupling",
            "allowed_coupling",
            "state_coupling",
        ]

    def test_unknown_tool_fails_tool_exists_gate(self, registry):
        plan = make_plan(tool_name="no_such_tool")
        result = registry.evaluate_coupling_gates(plan)
        assert result.passed is False
        assert len(result.checks) == 1  # early return
        check = result.checks[0]
        assert check.gate == "tool_exists"
        assert check.passed is False
        assert "no_such_tool" in check.reason

    def test_blocked_coupling_gate_fails(self, registry):
        plan = make_plan(
            tool_name="terminal", coupling_type="ethical_A_O", params={"command": "ls"}
        )
        result = registry.evaluate_coupling_gates(plan)
        assert result.passed is False
        failed = result.failed_checks()
        assert any(check.gate == "blocked_coupling" and check.coupling == "ethical_A_O"
                   for check in failed)

    def test_blocked_gate_reports_every_violating_coupling(self, registry):
        plan = make_plan(
            tool_name="terminal",
            coupling_type="ethical_A_O",
            params={"command": "ls"},
            effects=[Effect(type=EffectType.STATE_MUTATION, coupling_type="ethical_A_O")],
        )
        result = registry.evaluate_coupling_gates(plan)
        blocked_failures = [
            check for check in result.failed_checks() if check.gate == "blocked_coupling"
        ]
        assert len(blocked_failures) == 1  # set-deduplicated couplings

    def test_required_coupling_gate_fails(self, registry):
        plan = make_plan(
            tool_name="llm_synthesize",
            coupling_type="tactical_A_W",
            params={"prompt": "x"},
        )
        result = registry.evaluate_coupling_gates(plan)
        assert result.passed is False
        assert any(
            check.gate == "required_coupling" and check.passed is False
            for check in result.checks
        )

    def test_required_coupling_gate_passes(self, registry):
        plan = make_plan(
            tool_name="llm_synthesize",
            coupling_type="ethical_A_O",
            params={"prompt": "x"},
        )
        result = registry.evaluate_coupling_gates(
            plan, {"active_couplings": {"ethical_A_O": 0.5}}
        )
        assert result.passed is True

    def test_no_required_couplings_reported(self, registry):
        plan = make_plan(tool_name="git_commit", coupling_type="strategic_A_W",
                         params={"message": "x"})
        result = registry.evaluate_coupling_gates(
            plan, {"active_couplings": {"strategic_A_W": 0.5}}
        )
        check = next(c for c in result.checks if c.gate == "required_coupling")
        assert check.passed is True
        assert "no required couplings" in check.reason

    def test_allowed_coupling_gate_fails_for_effect_coupling(self, registry):
        plan = make_plan(
            tool_name="terminal",
            coupling_type="tactical_A_W",
            params={"command": "ls"},
            effects=[Effect(type=EffectType.STATE_MUTATION, coupling_type="pattern_A_W")],
        )
        result = registry.evaluate_coupling_gates(
            plan, {"active_couplings": {"tactical_A_W": 0.5, "pattern_A_W": 0.5}}
        )
        assert result.passed is False
        failed = [c for c in result.failed_checks() if c.gate == "allowed_coupling"]
        assert len(failed) == 1
        assert failed[0].coupling == "pattern_A_W"

    def test_state_gate_skipped_when_no_state(self, registry):
        plan = make_plan(tool_name="file_read", params={"path": "/tmp/x"})
        result = registry.evaluate_coupling_gates(plan, None)
        assert result.passed is True
        check = next(c for c in result.checks if c.gate == "state_coupling")
        assert check.passed is True
        assert "skipped" in check.reason

    def test_state_gate_fails_when_coupling_absent(self, registry):
        plan = make_plan(tool_name="file_read", params={"path": "/tmp/x"})
        result = registry.evaluate_coupling_gates(
            plan, {"active_couplings": {"strategic_A_W": 0.9}}
        )
        assert result.passed is False
        failed = [c for c in result.failed_checks() if c.gate == "state_coupling"]
        assert len(failed) == 1
        assert failed[0].coupling == "tactical_A_W"

    def test_state_gate_fails_when_intensity_zero(self, registry):
        plan = make_plan(tool_name="file_read", params={"path": "/tmp/x"})
        result = registry.evaluate_coupling_gates(
            plan, {"active_couplings": {"tactical_A_W": 0.0}}
        )
        assert result.passed is False
        assert any(c.gate == "state_coupling" and not c.passed for c in result.checks)

    def test_state_gate_accepts_state_vector(self, registry):
        plan = make_plan(tool_name="file_read", params={"path": "/tmp/x"})
        state = StateVector(active_couplings={"tactical_A_W": 0.6})
        result = registry.evaluate_coupling_gates(plan, state)
        assert result.passed is True

    def test_state_gate_accepts_system_state(self, registry):
        plan = make_plan(tool_name="file_read", params={"path": "/tmp/x"})
        result = registry.evaluate_coupling_gates(plan, system_state({"tactical_A_W": 0.6}))
        assert result.passed is True

    def test_state_gate_accepts_flat_dict(self, registry):
        plan = make_plan(tool_name="file_read", params={"path": "/tmp/x"})
        result = registry.evaluate_coupling_gates(plan, {"tactical_A_W": 0.6})
        assert result.passed is True

    def test_malformed_state_raises(self, registry):
        plan = make_plan(tool_name="file_read", params={"path": "/tmp/x"})
        with pytest.raises(ValueError, match="active_couplings"):
            registry.evaluate_coupling_gates(plan, object())

    def test_non_numeric_intensity_raises(self, registry):
        plan = make_plan(tool_name="file_read", params={"path": "/tmp/x"})
        with pytest.raises(ValueError, match="numeric"):
            registry.evaluate_coupling_gates(
                plan, {"active_couplings": {"tactical_A_W": "strong"}}
            )

    def test_bool_intensity_raises(self, registry):
        plan = make_plan(tool_name="file_read", params={"path": "/tmp/x"})
        with pytest.raises(ValueError):
            registry.evaluate_coupling_gates(
                plan, {"active_couplings": {"tactical_A_W": True}}
            )

    def test_effect_couplings_must_be_active(self, registry):
        plan = make_plan(
            tool_name="git_commit",
            coupling_type="tactical_A_W",
            params={"message": "x"},
            effects=[Effect(type=EffectType.KNOWLEDGE_WRITE, coupling_type="strategic_A_W")],
        )
        result = registry.evaluate_coupling_gates(
            plan, {"active_couplings": {"tactical_A_W": 0.5}}
        )
        assert result.passed is False
        failed = [c for c in result.failed_checks() if c.gate == "state_coupling"]
        assert len(failed) == 1
        assert failed[0].coupling == "strategic_A_W"

    def test_multiple_gate_families_can_fail(self, registry):
        plan = make_plan(
            tool_name="terminal", coupling_type="ethical_A_O", params={"command": "ls"}
        )
        result = registry.evaluate_coupling_gates(plan)
        assert result.passed is False
        assert len(result.failed_checks()) >= 3  # blocked + required + allowed

    def test_failed_checks_helper(self, registry):
        plan = make_plan(tool_name="no_such_tool")
        result = registry.evaluate_coupling_gates(plan)
        assert result.failed_checks() == result.checks
        passing = registry.evaluate_coupling_gates(
            make_plan(tool_name="file_read", params={"path": "/x"}), None
        )
        assert passing.failed_checks() == []


class TestGateResultTypes:
    def test_gate_check_result_to_dict(self):
        check = GateCheckResult(gate="state_coupling", passed=False, coupling="tactical_A_W",
                                reason="not active")
        assert check.to_dict() == {
            "gate": "state_coupling",
            "passed": False,
            "coupling": "tactical_A_W",
            "reason": "not active",
        }

    def test_gate_result_passed_is_derived(self):
        ok = GateCheckResult(gate="a", passed=True)
        bad = GateCheckResult(gate="b", passed=False)
        assert GateResult(checks=[ok]).passed is True
        assert GateResult(checks=[ok, bad]).passed is False

    def test_gate_result_empty_passes_vacuously(self):
        assert GateResult().passed is True
        assert GateResult().failed_checks() == []

    def test_gate_result_to_dict_structure(self):
        result = GateResult(
            action_id="a1",
            checks=[GateCheckResult(gate="tool_exists", passed=True, reason="ok")],
        )
        data = result.to_dict()
        assert data["action_id"] == "a1"
        assert data["passed"] is True
        assert data["checks"][0]["gate"] == "tool_exists"
        assert "evaluated_at" in data

    def test_gate_result_importable_from_public_path(self):
        from autonomy_core.tool_registry import GateCheckResult as PublicGateCheck
        from autonomy_core.tool_registry import GateResult as PublicGateResult

        assert PublicGateResult is GateResult
        assert PublicGateCheck is GateCheckResult


# ============================================================================
# PUBLIC IMPORT PATH (plan §4.10.1 — autonomy_core.tool_registry)
# ============================================================================


class TestPublicImportPath:
    def test_shim_reexports_registry(self):
        import autonomy_core.tool_registry as public

        assert public.ToolRegistry is ToolRegistry
        assert public.get_tool_registry is get_tool_registry
        assert public.reset_tool_registry is reset_tool_registry

    def test_shim_reexports_types_and_helpers(self):
        import autonomy_core.tool_registry as public

        assert public.ReversibilityLevel is ReversibilityLevel
        assert public.SandboxMode is SandboxMode
        assert public.reversibility_class is reversibility_class
        assert public.sandbox_class is sandbox_class
        assert public.validate_params.__name__ == "validate_params"

    def test_shim_all_list_matches_attributes(self):
        import autonomy_core.tool_registry as public

        for name in public.__all__:
            assert hasattr(public, name), f"__all__ entry missing: {name}"
