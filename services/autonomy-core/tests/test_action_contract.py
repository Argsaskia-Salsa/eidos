"""Tests for the migrated action-contract registry and builder.

Captain Decision #2 (docs/decisions/phase8/01-captain-decisions.md @ 2f92b14):
migrate ``contract_loader.py`` from coupling-architecture. These tests cover the
genuine gap only — pattern-matched action contracts keyed by (op, goal_source,
coupling_type, tool) with specificity-based merging. Component-level YAML loading
stays with ``ComponentContractRegistry``; per-plan fail-closed enforcement stays
with ``ContractValidator``.

Defect-regression tests are marked with the legacy defect number they guard.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from autonomy_core.governance.action_contract import (
    BUILTIN_BASE_CHECKS,
    ActionContract,
    ActionContractBuilder,
    ActionContractRegistry,
    build_action_contract,
    get_action_contract_builder,
    get_action_contract_registry,
    reset_action_contract_registry,
)
from autonomy_core.governance.types import (
    ActionPlan,
    ReversibilityLevel,
    ReversibilitySpec,
    SandboxSpec,
)

LEGACY_ACTION_CONTRACT = {
    "name": "terminal_write",
    "pattern": {"op": "tool_call", "tool": "terminal"},
    "pre": ["no_shell_injection", "command_timeout_enforced"],
    "post": ["output_sanitized"],
    "invariants": ["no_self_modification"],
    "limits": {"max_duration_seconds": 60, "max_tokens": 4000},
    "approval": {"requires_human": False},
    "description": "Terminal write operations",
    "version": "1.2",
}

GENERIC_CONTRACT = {
    "name": "generic_tool_call",
    "pattern": {"op": "tool_call"},
    "pre": ["effects_contract"],
    "post": ["goal_alignment"],
    "invariants": ["voice_ethical_floor"],
    "limits": {"max_duration_seconds": 120},
    "approval": {"requires_human": False},
}

SUBSYSTEM_CONTRACT = {
    "subsystem": "terminal",
    "description": "Terminal command execution subsystem",
    "tools": ["terminal", "python_exec"],
    "invariants": ["no_shell_injection", "command_timeout_enforced"],
    "health_checks": ["shell_available", "timeout_functional"],
    "resource_limits": {"max_concurrent": 2, "max_duration_seconds": 60},
    "coupling_gates": {"allowed": ["tactical_A_W"], "blocked": ["ethical_A_O"]},
    "approval_required": True,
}


@pytest.fixture
def contracts_dir(tmp_path: Path) -> Path:
    """Temporary contracts directory with one legacy-schema action contract."""
    d = tmp_path / "contracts"
    d.mkdir()
    (d / "actions.yaml").write_text(yaml.safe_dump([LEGACY_ACTION_CONTRACT, GENERIC_CONTRACT]))
    return d


@pytest.fixture
def registry(contracts_dir: Path) -> ActionContractRegistry:
    return ActionContractRegistry(contracts_dir)


def make_plan(
    action_type: str = "tool_call",
    coupling_type: str = "tactical_A_W",
    tool_name: str = "terminal",
    metadata: dict | None = None,
    require_approval: bool = False,
    reversibility: ReversibilityLevel = ReversibilityLevel.COMPENSABLE,
    max_duration: float = 30.0,
) -> ActionPlan:
    """Build a canonical eidos ActionPlan (str-typed fields — defect #5 guard)."""
    return ActionPlan(
        action_id="a1",
        action_type=action_type,
        coupling_type=coupling_type,
        tool_name=tool_name,
        metadata=metadata or {},
        sandbox=SandboxSpec(max_duration_seconds=max_duration, require_approval=require_approval),
        reversibility=ReversibilitySpec(level=reversibility),
    )


# ============================================================================
# REGISTRY — LOADING
# ============================================================================


class TestRegistryLoading:
    def test_loads_legacy_schema_contracts(self, registry):
        names = {c.name for c in registry.list_contracts()}
        assert names == {"terminal_write", "generic_tool_call"}

    def test_parses_all_contract_fields(self, registry):
        c = registry.get_contract("terminal_write")
        assert c is not None
        assert c.pattern == {"op": "tool_call", "tool": "terminal"}
        assert c.pre == ["no_shell_injection", "command_timeout_enforced"]
        assert c.post == ["output_sanitized"]
        assert c.invariants == ["no_self_modification"]
        assert c.limits == {"max_duration_seconds": 60, "max_tokens": 4000}
        assert c.approval == {"requires_human": False}
        assert c.version == "1.2"
        assert c.source == "contracts"

    def test_get_contract_unknown_returns_none(self, registry):
        assert registry.get_contract("nope") is None

    def test_loads_eidos_subsystem_schema(self, tmp_path: Path):
        """D3: existing eidos subsystem YAMLs are ingested, not duplicated."""
        d = tmp_path / "contracts"
        d.mkdir()
        (d / "terminal.yaml").write_text(yaml.safe_dump(SUBSYSTEM_CONTRACT))

        registry = ActionContractRegistry(d)
        contracts = registry.list_contracts()
        assert len(contracts) == 1

        c = contracts[0]
        assert c.name == "subsystem_terminal"
        assert c.source == "subsystem"
        assert c.invariants == ["no_shell_injection", "command_timeout_enforced"]
        assert c.health_checks == ["shell_available", "timeout_functional"]
        assert c.limits == {"max_concurrent": 2, "max_duration_seconds": 60}
        assert c.coupling_gates == {
            "allowed": ["tactical_A_W"],
            "blocked": ["ethical_A_O"],
        }
        assert c.approval == {"requires_human": True}
        # Subsystem identity lives in name/description, NOT in the match pattern.
        assert c.pattern == {"tools": ["terminal", "python_exec"]}

    def test_skips_components_yaml_single_source(self, tmp_path: Path):
        """D3: components.yaml stays owned by ComponentContractRegistry."""
        d = tmp_path / "contracts"
        d.mkdir()
        (d / "components.yaml").write_text(
            yaml.safe_dump({"components": [{"component_name": "X", "interface": {}}]})
        )
        (d / "terminal.yaml").write_text(yaml.safe_dump(SUBSYSTEM_CONTRACT))

        registry = ActionContractRegistry(d)
        assert "X" not in {c.name for c in registry.list_contracts()}
        assert len(registry.list_contracts()) == 1

    def test_loads_actions_subdirectory(self, tmp_path: Path):
        d = tmp_path / "contracts"
        (d / "actions").mkdir(parents=True)
        (d / "actions" / "extra.yaml").write_text(yaml.safe_dump([LEGACY_ACTION_CONTRACT]))

        registry = ActionContractRegistry(d)
        assert registry.get_contract("terminal_write") is not None

    def test_missing_directory_is_not_fatal(self, tmp_path: Path):
        registry = ActionContractRegistry(tmp_path / "does_not_exist")
        assert registry.list_contracts() == []

    def test_malformed_yaml_does_not_abort_other_contracts(self, tmp_path: Path):
        d = tmp_path / "contracts"
        d.mkdir()
        (d / "broken.yaml").write_text("::: not yaml :::")
        (d / "good.yaml").write_text(yaml.safe_dump([LEGACY_ACTION_CONTRACT]))

        registry = ActionContractRegistry(d)
        assert registry.get_contract("terminal_write") is not None

    def test_unknown_schema_is_skipped_with_warning(self, tmp_path: Path):
        d = tmp_path / "contracts"
        d.mkdir()
        (d / "mystery.yaml").write_text(yaml.safe_dump({"hello": "world"}))

        registry = ActionContractRegistry(d)
        assert registry.list_contracts() == []

    def test_empty_yaml_file_is_skipped(self, tmp_path: Path):
        d = tmp_path / "contracts"
        d.mkdir()
        (d / "empty.yaml").write_text("")
        assert ActionContractRegistry(d).list_contracts() == []

    def test_contract_without_name_gets_fallback(self, tmp_path: Path):
        d = tmp_path / "contracts"
        d.mkdir()
        payload = dict(LEGACY_ACTION_CONTRACT)
        payload.pop("name")
        (d / "noname.yaml").write_text(yaml.safe_dump([payload]))

        registry = ActionContractRegistry(d)
        assert len(registry.list_contracts()) == 1
        assert registry.list_contracts()[0].name == "unnamed"


# ============================================================================
# MATCHING
# ============================================================================


class TestMatching:
    def test_empty_pattern_matches_any_plan(self):
        c = ActionContract(name="catch_all", pattern={})
        assert c.matches(make_plan()) is True

    def test_op_pattern(self):
        c = ActionContract(name="c", pattern={"op": "tool_call"})
        assert c.matches(make_plan(action_type="tool_call")) is True
        assert c.matches(make_plan(action_type="file_op")) is False

    def test_coupling_pattern(self):
        c = ActionContract(name="c", pattern={"coupling_type": "ethical_A_O"})
        assert c.matches(make_plan(coupling_type="ethical_A_O")) is True
        assert c.matches(make_plan(coupling_type="tactical_A_W")) is False

    def test_tool_pattern(self):
        c = ActionContract(name="c", pattern={"tool": "terminal"})
        assert c.matches(make_plan(tool_name="terminal")) is True
        assert c.matches(make_plan(tool_name="git")) is False

    def test_goal_source_pattern(self):
        c = ActionContract(name="c", pattern={"goal_source": "prers"})
        assert c.matches(make_plan(metadata={"goal_source": "prers"})) is True
        assert c.matches(make_plan(metadata={})) is False

    def test_tools_list_pattern(self):
        c = ActionContract(name="c", pattern={"tools": ["terminal", "python_exec"]})
        assert c.matches(make_plan(tool_name="python_exec")) is True
        assert c.matches(make_plan(tool_name="git")) is False

    def test_all_pattern_keys_must_match(self):
        c = ActionContract(name="c", pattern={"op": "tool_call", "tool": "terminal"})
        assert c.matches(make_plan(action_type="tool_call", tool_name="terminal")) is True
        assert c.matches(make_plan(action_type="tool_call", tool_name="git")) is False

    def test_str_enum_valued_fields_do_not_raise(self):
        """Defect #5 regression: eidos ActionPlan fields are plain str, not enums."""
        c = ActionContract(name="c", pattern={"op": "tool_call", "coupling_type": "tactical_A_W"})
        # Legacy code called ``.value`` here and raised AttributeError on eidos plans.
        assert c.matches(make_plan()) is True

    def test_registry_filters_by_plan(self, registry):
        matches = registry.get_contracts_for_action(make_plan(tool_name="terminal"))
        assert {c.name for c in matches} == {"terminal_write", "generic_tool_call"}

        matches = registry.get_contracts_for_action(make_plan(tool_name="git"))
        assert {c.name for c in matches} == {"generic_tool_call"}


# ============================================================================
# PATTERN COMPATIBILITY (D5 — conflict scoping)
# ============================================================================


class TestPatternCompatibility:
    def test_disjoint_tools_are_incompatible(self):
        a = ActionContract(name="a", pattern={"tools": ["terminal"]})
        b = ActionContract(name="b", pattern={"tools": ["git"]})
        assert a.pattern_compatible(b) is False

    def test_overlapping_tools_are_compatible(self):
        a = ActionContract(name="a", pattern={"tools": ["terminal", "git"]})
        b = ActionContract(name="b", pattern={"tools": ["git"]})
        assert a.pattern_compatible(b) is True

    def test_conflicting_scalar_key_is_incompatible(self):
        a = ActionContract(name="a", pattern={"op": "tool_call"})
        b = ActionContract(name="b", pattern={"op": "file_op"})
        assert a.pattern_compatible(b) is False

    def test_shared_equal_key_is_compatible(self):
        a = ActionContract(name="a", pattern={"op": "tool_call"})
        b = ActionContract(name="b", pattern={"op": "tool_call", "tool": "terminal"})
        assert a.pattern_compatible(b) is True

    def test_disjoint_keys_are_compatible(self):
        a = ActionContract(name="a", pattern={"op": "tool_call"})
        b = ActionContract(name="b", pattern={"coupling_type": "ethical_A_O"})
        assert a.pattern_compatible(b) is True

    def test_empty_pattern_compatible_with_anything(self):
        generic = ActionContract(name="generic", pattern={})
        specific = ActionContract(name="specific", pattern={"op": "tool_call"})
        assert generic.pattern_compatible(specific) is True

    def test_scalar_in_list_is_compatible(self):
        a = ActionContract(name="a", pattern={"tools": ["terminal"]})
        b = ActionContract(name="b", pattern={"tool": "terminal"})
        assert a.pattern_compatible(b) is True


# ============================================================================
# BUILDER
# ============================================================================


class TestBuilder:
    def test_most_specific_contract_wins_base(self, registry):
        builder = ActionContractBuilder(registry)
        merged = builder.build(make_plan(tool_name="terminal"))
        assert merged.name.startswith("merged_terminal_write")
        assert merged.source == "merged"

    def test_merges_checks_from_less_specific_matches(self, registry):
        builder = ActionContractBuilder(registry)
        merged = builder.build(make_plan(tool_name="terminal"))
        # base (terminal_write) first, then the generic contract's checks
        assert merged.pre[:2] == ["no_shell_injection", "command_timeout_enforced"]
        assert "effects_contract" in merged.pre
        assert "goal_alignment" in merged.post

    def test_limits_take_most_restrictive_numeric(self, registry):
        builder = ActionContractBuilder(registry)
        merged = builder.build(make_plan(tool_name="terminal"))
        # 60 (specific) vs 120 (generic) -> 60
        assert merged.limits["max_duration_seconds"] == 60

    def test_approval_or_merge(self):
        registry = ActionContractRegistry.__new__(ActionContractRegistry)
        registry.contracts_dir = Path("/nonexistent")
        registry._contracts = [
            ActionContract(name="a", pattern={"op": "tool_call"}, approval={"requires_human": False}),
            ActionContract(name="b", pattern={"op": "tool_call"}, approval={"requires_human": True}),
        ]
        merged = ActionContractBuilder(registry).build(make_plan())
        assert merged.approval["requires_human"] is True

    def test_coupling_gates_merge_is_conservative(self):
        registry = ActionContractRegistry.__new__(ActionContractRegistry)
        registry.contracts_dir = Path("/nonexistent")
        registry._contracts = [
            ActionContract(
                name="a",
                pattern={"op": "tool_call"},
                coupling_gates={"allowed": ["tactical_A_W", "strategic_A_W"], "blocked": []},
            ),
            ActionContract(
                name="b",
                pattern={"op": "tool_call"},
                coupling_gates={"allowed": ["tactical_A_W"], "blocked": ["ethical_A_O"]},
            ),
        ]
        merged = ActionContractBuilder(registry).build(make_plan())
        # allowed = intersection, blocked = union (both most-restrictive)
        assert merged.coupling_gates["allowed"] == ["tactical_A_W"]
        assert merged.coupling_gates["blocked"] == ["ethical_A_O"]

    def test_non_numeric_limits_merge_does_not_raise(self):
        """Defect #7 regression: legacy bare ``min()`` raised TypeError here."""
        registry = ActionContractRegistry.__new__(ActionContractRegistry)
        registry.contracts_dir = Path("/nonexistent")
        registry._contracts = [
            ActionContract(name="a", pattern={"op": "tool_call"}, limits={"mode": "strict"}),
            ActionContract(name="b", pattern={"op": "tool_call"}, limits={"mode": "relaxed"}),
        ]
        merged = ActionContractBuilder(registry).build(make_plan())
        assert merged.limits["mode"] == "strict"  # most-specific base wins

    def test_checks_are_deduplicated(self):
        registry = ActionContractRegistry.__new__(ActionContractRegistry)
        registry.contracts_dir = Path("/nonexistent")
        registry._contracts = [
            ActionContract(name="a", pattern={"op": "tool_call"}, pre=["x", "shared"]),
            ActionContract(name="b", pattern={"op": "tool_call"}, pre=["shared", "y"]),
        ]
        merged = ActionContractBuilder(registry).build(make_plan())
        assert merged.pre == ["x", "shared", "y"]

    def test_no_match_falls_back_to_builtin(self, registry):
        builder = ActionContractBuilder(registry)
        contract = builder.build(make_plan(action_type="llm_decide", tool_name="unknown_tool"))
        assert contract.source == "builtin"
        assert contract.name == "builtin_llm_decide"

    def test_builtin_contract_carries_only_real_eidos_checks(self, registry):
        """Defect #6 regression: legacy invented check names with no implementation."""
        builder = ActionContractBuilder(registry)
        contract = builder.build(make_plan(action_type="llm_decide", tool_name="unknown_tool"))
        assert set(contract.pre) == set(BUILTIN_BASE_CHECKS)

    def test_builtin_base_checks_are_all_implemented(self):
        """Single-source guard: every declared base check has a real
        ``check_<name>`` implementation in contract_validator."""
        from autonomy_core.governance import contract_validator as cv

        for name in BUILTIN_BASE_CHECKS:
            assert hasattr(cv, f"check_{name}"), f"missing implementation for {name!r}"

    def test_builtin_limits_come_from_the_plan_not_magic_numbers(self, registry):
        """Defect #6 regression: legacy hardcoded max_tokens=4000/max_cpu=300."""
        builder = ActionContractBuilder(registry)
        contract = builder.build(
            make_plan(action_type="llm_decide", tool_name="unknown_tool", max_duration=77.5),
        )
        assert contract.limits == {"max_duration_seconds": 77.5}

    def test_builtin_contract_invariant_is_eidos_owned(self, registry):
        from autonomy_core.governance.voice_contract import VOICE_INVARIANT_NAME

        builder = ActionContractBuilder(registry)
        contract = builder.build(make_plan(action_type="llm_decide", tool_name="unknown_tool"))
        assert contract.invariants == [VOICE_INVARIANT_NAME]

    def test_builtin_approval_reflects_plan(self, registry):
        builder = ActionContractBuilder(registry)

        required = builder.build(
            make_plan(
                action_type="llm_decide", tool_name="unknown_tool", require_approval=True
            )
        )
        assert required.approval["requires_human"] is True

        irreversible = builder.build(
            make_plan(
                action_type="llm_decide",
                tool_name="unknown_tool",
                reversibility=ReversibilityLevel.IRREVERSIBLE,
            )
        )
        assert irreversible.approval["for_critical_effects"] is True

    def test_convenience_function_uses_global_registry(self, registry, monkeypatch):
        monkeypatch.setattr(
            "autonomy_core.governance.action_contract._contract_registry", registry
        )
        monkeypatch.setattr("autonomy_core.governance.action_contract._contract_builder", None)
        contract = build_action_contract(make_plan(tool_name="terminal"))
        assert contract.source == "merged"


# ============================================================================
# GLOBALS
# ============================================================================


class TestGlobals:
    def setup_method(self):
        reset_action_contract_registry()

    def teardown_method(self):
        reset_action_contract_registry()

    def test_global_registry_is_singleton(self, contracts_dir):
        a = get_action_contract_registry(contracts_dir)
        b = get_action_contract_registry()
        assert a is b

    def test_global_builder_is_singleton(self, contracts_dir):
        get_action_contract_registry(contracts_dir)
        a = get_action_contract_builder()
        b = get_action_contract_builder()
        assert a is b

    def test_reset_clears_both(self, contracts_dir):
        get_action_contract_registry(contracts_dir)
        reset_action_contract_registry()
        # A fresh registry without an explicit dir must not be the previous one.
        fresh = get_action_contract_registry()
        assert fresh.contracts_dir.name == "contracts"


# ============================================================================
# REAL EIDOS CONFIG — integration smoke
# ============================================================================


class TestRealEidosContracts:
    def test_default_dir_loads_existing_subsystem_contracts(self):
        """The migration must consume the orphaned config/contracts family (D2)."""
        registry = ActionContractRegistry()
        contracts = registry.list_contracts()
        subsystems = {c.name for c in contracts if c.source == "subsystem"}
        assert subsystems == {
            "subsystem_file_ops",
            "subsystem_git",
            "subsystem_llm",
            "subsystem_network",
            "subsystem_terminal",
        }

    def test_subsystem_contracts_match_their_tools(self):
        registry = ActionContractRegistry()
        terminal = registry.get_contract("subsystem_terminal")
        assert terminal is not None
        assert terminal.matches(make_plan(tool_name="terminal")) is True
        assert terminal.matches(make_plan(tool_name="git_push")) is False

    def test_default_dir_is_service_config_contracts(self):
        registry = ActionContractRegistry()
        assert registry.contracts_dir.name == "contracts"
        assert (registry.contracts_dir / "components.yaml").exists()
