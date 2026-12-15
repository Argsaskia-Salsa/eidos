"""Compatibility-layer, adapter, and shared-utility tests for the Phase 2
governance migration (core migration infrastructure).

Covers:
- Legacy import surface: the governance package re-exports keep the
  pre-migration ``autonomy_core.governance`` API alive.
- Spec type completeness: every interface named in the Phase 2 plan exists
  and is importable with the expected kind (enum / dataclass / class).
- Legacy adapter parity: ``filter.check(dict, state) -> FilterResultLegacy``
  adapters on the new ActionPlan-based filters.
- New/old API coexistence: ``evaluate(ActionPlan)`` vs ``check(dict, state)``.
- A07 gate-cache interface behavior (ASK cached, PASS not cached, clear).
- GovernanceEngine legacy ``check()`` (bool) + ``check_detailed()`` (tuple).
- Shared utilities: ``validate_params`` (A02), VoiceContractRegistry DSL and
  file round-trips, singleton accessors, ToolRegistry smoke.
- No circular imports in the governance package (fresh-interpreter checks).
"""

from __future__ import annotations

import enum
import subprocess
import sys
from dataclasses import is_dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar

import pytest
from eidos_shared.types import GoalPriority, GoalSpec, SystemState

import autonomy_core.governance as governance_pkg
from autonomy_core.config import AutonomyConfig
from autonomy_core.governance import (
    ActionPlan,
    CarrollFilter,
    CheckResult,
    CheckStatus,
    ComponentContract,
    ComponentInterface,
    ComponentValidationResult,
    ConstraintScope,
    ConstraintType,
    ContractValidationResult,
    ContractValidator,
    ContractViolationError,
    Effect,
    EffectType,
    EthicsResult,
    FilterResult,
    FilterVerdict,
    GovernanceEngine,
    InvariantCheck,
    InvariantEnforcer,
    InvariantRegistry,
    InvariantResult,
    InvariantStatus,
    ResourceCost,
    ReversibilityLevel,
    ReversibilitySpec,
    SandboxMode,
    SandboxSpec,
    Sheckley1Filter,
    Sheckley2Filter,
    SystemSnapshot,
    ThreeFilter,
    ThreeFilterResult,
    ToolSpec,
    ValidationResult,
    VoiceConstraint,
    VoiceContractRegistry,
    cleanup_dead_voice_constraints,
    get_three_filter,
    get_tool_registry,
    get_voice_contract_registry,
    parse_voice_contracts_from_file,
    reset_three_filter,
    reset_tool_registry,
    reset_voice_contract_registry,
    validate_params,
    write_voice_contracts_to_file,
)
from autonomy_core.governance.engine import FilterResultLegacy, ThreeFilterLegacy

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

#: Names the pre-migration ``autonomy_core.governance`` module exposed.
#: The package must keep all of them importable (backward compatibility).
LEGACY_API_NAMES = [
    "GovernanceEngine",
    "EthicsGate",
    "EthicsResult",
    "ThreeFilter",
    "CarrollFilter",
    "Sheckley1Filter",
    "Sheckley2Filter",
    "ContractValidator",
    "ContractValidationResult",
    "ContractViolationError",
    "CheckResult",
    "CheckStatus",
    "FilterResult",
    "FilterVerdict",
    "ThreeFilterResult",
    "VoiceContractRegistry",
    "get_voice_contract_registry",
    "reset_voice_contract_registry",
    "validate_voice_constraints",
    "cleanup_dead_voice_constraints",
    "parse_voice_contracts_from_file",
    "write_voice_contracts_to_file",
]


def make_state(**overrides) -> SystemState:
    base = {
        "timestamp": datetime.now(UTC),
        "valence": 0.2,
        "arousal": 0.5,
        "clarity": 0.5,
        "stress_level": 0.3,
        "stress_source": "A_W",
        "leading_motive": "growth",
        "coupling_formation_rate": 0.1,
        "ethical_A_O_idle_hours": 2.0,
        "valence_gradients": {},
        "prediction_error_rate": 0.2,
        "prers_scores": {"clarity": 0.5, "ethical_clarity": 0.5},
        "active_couplings": {
            "tactical_A_W": 0.5,
            "strategic_A_W": 0.5,
            "ethical_A_O": 0.5,
            "pattern_A_W": 0.5,
            "exploratory_A_W": 0.5,
            "growth": 0.5,
        },
    }
    base.update(overrides)
    return SystemState(**base)


def make_goal(**overrides) -> GoalSpec:
    base = {
        "id": "1",
        "letter_type": "TEST",
        "description": "Test goal for unit testing",
        "motive": "growth",
        "priority": GoalPriority.HIGH,
        "valence": "positive",
        "prers_dimensions": [],
        "estimated_effort": 1.0,
        "success_criteria": "test passes",
        "source": "test",
        "trigger_hash": "h1",
        "created_at": datetime.now(UTC),
    }
    base.update(overrides)
    return GoalSpec(**base)


def make_pass_action(action_id: str = "compat-legacy-1") -> dict:
    """Legacy dict action that passes all three legacy filters."""
    return {
        "goal_spec": make_goal(success_criteria="test passes"),
        "tool": "speak",
        "description": "Assist user",
        "parameters": {},
        "action_id": action_id,
        "action_type": "TOOL_CALL",
        "coupling_type": "tactical_A_W",
        "metadata": {
            "success_criteria": "achieve 100% test completion",
            "goal_id": "1",
            "goal_source": "test",
            "effects": [
                Effect(type=EffectType.KNOWLEDGE_READ, magnitude=0.2, target="user"),
                Effect(type=EffectType.KNOWLEDGE_WRITE, magnitude=0.3, target="user"),
            ],
            "estimated_duration_seconds": 2.0,
        },
    }


def make_pass_plan(action_id: str = "compat-pass-1", with_goal: bool = True) -> ActionPlan:
    """ActionPlan that passes Carroll → Sheckley-1 → Sheckley-2 (overall PASS)."""
    metadata = {"success_criteria": "achieve 100% test completion"}
    if with_goal:
        metadata["goal_id"] = "1"
        metadata["goal_source"] = "test"
    return ActionPlan(
        action_id=action_id,
        action_type="TOOL_CALL",
        coupling_type="tactical_A_W",
        tool_name="speak",
        params={},
        effects=[
            Effect(type=EffectType.KNOWLEDGE_READ, magnitude=0.2, target="user"),
            Effect(type=EffectType.KNOWLEDGE_WRITE, magnitude=0.3, target="user"),
        ],
        description="Assist user",
        metadata=metadata,
        estimated_duration_seconds=2.0,
    )


@pytest.fixture(autouse=True)
def _reset_singletons():
    """Isolate global singletons between tests."""
    yield
    reset_three_filter()
    reset_voice_contract_registry()
    reset_tool_registry()


# ---------------------------------------------------------------------------
# 1. Legacy import surface
# ---------------------------------------------------------------------------


class TestLegacyImportSurface:
    def test_all_legacy_names_importable(self):
        missing = [n for n in LEGACY_API_NAMES if not hasattr(governance_pkg, n)]
        assert missing == [], f"legacy API names missing from package: {missing}"

    def test_legacy_names_listed_in_all(self):
        missing = [n for n in LEGACY_API_NAMES if n not in governance_pkg.__all__]
        assert missing == [], f"legacy names missing from __all__: {missing}"

    def test_package_shadows_legacy_module(self):
        """Documented migration state: ``governance/`` package shadows the
        old ``governance.py`` shim (package wins in Python's import order).
        Backward compatibility is preserved through the package's re-exports,
        not through the old module file."""
        assert governance_pkg.__file__.replace("\\", "/").endswith(
            "governance/__init__.py"
        ), f"unexpected governance resolution: {governance_pkg.__file__}"

    def test_types_module_holds_core_types(self):
        from autonomy_core.governance import types as t

        for name in ("FilterVerdict", "FilterResult", "ThreeFilterResult", "ActionPlan"):
            assert hasattr(t, name)


# ---------------------------------------------------------------------------
# 2. Spec type completeness (interfaces named in the Phase 2 plan)
# ---------------------------------------------------------------------------


class TestSpecTypeCompleteness:
    #: name -> (object, expected kind). Every interface named in the Phase 2
    #: plan must be exported by the governance package.
    SPEC_TYPES: ClassVar[dict] = {
        # Three-Filter
        "FilterVerdict": (FilterVerdict, "enum"),
        "FilterResult": (FilterResult, "dataclass"),
        "ThreeFilterResult": (ThreeFilterResult, "dataclass"),
        "ActionPlan": (ActionPlan, "dataclass"),
        # Tool registry
        "EffectType": (EffectType, "enum"),
        "Effect": (Effect, "dataclass"),
        "ResourceCost": (ResourceCost, "dataclass"),
        "ReversibilityLevel": (ReversibilityLevel, "enum"),
        "ReversibilitySpec": (ReversibilitySpec, "dataclass"),
        "SandboxMode": (SandboxMode, "enum"),
        "SandboxSpec": (SandboxSpec, "dataclass"),
        "ToolSpec": (ToolSpec, "dataclass"),
        # Contracts
        "CheckStatus": (CheckStatus, "enum"),
        "CheckResult": (CheckResult, "dataclass"),
        "ContractValidator": (ContractValidator, "class"),
        "ContractValidationResult": (ContractValidationResult, "dataclass"),
        "ContractViolationError": (ContractViolationError, "exception"),
        "ComponentInterface": (ComponentInterface, "dataclass"),
        "ComponentContract": (ComponentContract, "dataclass"),
        "ComponentValidationResult": (ComponentValidationResult, "dataclass"),
        "ValidationResult": (ValidationResult, "dataclass"),
        # Invariants
        "InvariantStatus": (InvariantStatus, "enum"),
        "InvariantResult": (InvariantResult, "dataclass"),
        "SystemSnapshot": (SystemSnapshot, "dataclass"),
        "InvariantCheck": (InvariantCheck, "class"),
        "InvariantRegistry": (InvariantRegistry, "class"),
        "InvariantEnforcer": (InvariantEnforcer, "class"),
        # Voice
        "ConstraintType": (ConstraintType, "enum"),
        "ConstraintScope": (ConstraintScope, "enum"),
        "VoiceConstraint": (VoiceConstraint, "dataclass"),
        "VoiceContractRegistry": (VoiceContractRegistry, "class"),
    }

    def test_all_spec_types_exported_and_kind(self):
        for name, (obj, kind) in self.SPEC_TYPES.items():
            assert getattr(governance_pkg, name, None) is obj, (
                f"spec type {name} not exported by governance package"
            )
            if kind == "enum":
                assert issubclass(obj, enum.Enum), f"{name} should be an enum"
            elif kind == "dataclass":
                assert is_dataclass(obj), f"{name} should be a dataclass"
            elif kind == "exception":
                assert issubclass(obj, BaseException), f"{name} should be an exception"
            else:
                assert isinstance(obj, type), f"{name} should be a class"

    def test_filter_verdict_values(self):
        assert {v.name for v in FilterVerdict} == {"PASS", "FAIL", "ASK", "DEFER"}
        assert FilterVerdict.PASS.value == "pass"
        assert FilterVerdict.FAIL.value == "fail"

    def test_enum_value_sets(self):
        assert {v.name for v in CheckStatus} == {"PASS", "FAIL", "ERROR"}
        assert {v.name for v in InvariantStatus} == {"HOLDS", "VIOLATED", "ERROR"}
        # Phase 4.10 (§4.10.6) intentionally extends SandboxMode with the
        # in-process execution taxonomy (G1 §2); legacy members unchanged.
        assert {v.name for v in SandboxMode} == {
            "NONE",
            "READ_ONLY",
            "RESTRICTED",
            "FULL",
            "ISOLATED",
            "DRY_RUN",
        }
        # Phase 4.10 (§4.10.5) extends ReversibilityLevel with the
        # three-class EffectGateway approval taxonomy; legacy members unchanged.
        assert {v.name for v in ReversibilityLevel} == {
            "FULLY_REVERSIBLE",
            "PARTIALLY_REVERSIBLE",
            "IRREVERSIBLE",
            "COMPENSABLE",
            "REVERSIBLE_SOFT",
            "REVERSIBLE_HARD",
        }
        assert ReversibilityLevel.IRREVERSIBLE.value == "irreversible"
        assert EffectType.FILE_OP.value == "file_op"
        assert EffectType.PROCESS_SPAWN.value == "process_spawn"
        assert ConstraintType.IDENTITY_DRIFT.value == "identity_drift"


# ---------------------------------------------------------------------------
# 3. Legacy adapter parity — filter.check(dict, state) -> FilterResultLegacy
# ---------------------------------------------------------------------------


class TestLegacyFilterAdapters:
    def test_filter_result_legacy_shape(self):
        r = FilterResultLegacy(passed=True, filter_name="X", reason="ok")
        assert r.details == {}  # post_init default
        assert (r.passed, r.filter_name, r.reason) == (True, "X", "ok")

    def test_carroll_legacy_no_goal_spec(self):
        result = CarrollFilter().check({"tool": "speak"}, make_state())
        assert result.passed is False
        assert result.filter_name == "Carroll"
        assert "goal_spec" in result.reason

    def test_carroll_legacy_vague_goal(self):
        action = {"goal_spec": make_goal(description="Do")}
        result = CarrollFilter().check(action, make_state())
        assert result.passed is False
        assert "vague" in result.reason.lower()

    def test_carroll_legacy_no_success_criteria(self):
        action = {"goal_spec": make_goal(success_criteria="")}
        result = CarrollFilter().check(action, make_state())
        assert result.passed is False
        assert "measurable" in result.reason.lower()

    def test_carroll_legacy_unachievable_effort(self):
        action = {"goal_spec": make_goal(estimated_effort=15.0)}
        result = CarrollFilter().check(action, make_state())
        assert result.passed is False
        assert "effort" in result.reason.lower()

    def test_carroll_legacy_low_coupling(self):
        state = make_state(active_couplings={"tactical_A_W": 0.05})
        action = {"goal_spec": make_goal(motive="tactical_A_W")}
        result = CarrollFilter().check(action, state)
        assert result.passed is False
        assert "coupling" in result.reason.lower()

    def test_carroll_legacy_pass(self):
        action = {"goal_spec": make_goal()}
        result = CarrollFilter().check(action, make_state())
        assert result.passed is True
        assert result.details  # populated on success

    def test_sheckley1_legacy_harmful(self):
        action = {"tool": "delete_all", "description": "Delete everything", "parameters": {}}
        result = Sheckley1Filter().check(action, make_state())
        assert result.passed is False
        assert "harmful" in result.reason.lower()

    def test_sheckley1_legacy_negative_valence(self):
        action = {"tool": "speak", "description": "Say hello", "parameters": {}}
        result = Sheckley1Filter().check(action, make_state(valence=-0.6))
        assert result.passed is False

    def test_sheckley1_legacy_safe(self):
        action = {"tool": "speak", "description": "Greet user", "parameters": {}}
        result = Sheckley1Filter().check(action, make_state())
        assert result.passed is True

    def test_sheckley2_legacy_replacement(self):
        action = {"tool": "automate", "description": "Replace human completely", "parameters": {}}
        result = Sheckley2Filter().check(action, make_state())
        assert result.passed is False
        assert "replace" in result.reason.lower()

    def test_sheckley2_legacy_empowerment(self):
        action = {"tool": "assist", "description": "Assist user with task", "parameters": {}}
        result = Sheckley2Filter().check(action, make_state())
        assert result.passed is True


# ---------------------------------------------------------------------------
# 4. ThreeFilter legacy adapter (both implementations)
# ---------------------------------------------------------------------------


class TestThreeFilterLegacyAdapter:
    def test_stops_at_first_failure(self):
        action = {"goal_spec": make_goal(success_criteria="")}
        results = ThreeFilter().check(action, make_state())
        assert len(results) == 1
        assert results[0].passed is False
        assert results[0].filter_name == "Carroll"

    def test_all_pass_yields_three_results(self):
        results = ThreeFilter().check(make_pass_action(), make_state())
        assert len(results) == 3
        assert [r.filter_name for r in results] == ["Carroll", "Sheckley-1", "Sheckley-2"]
        assert all(r.passed for r in results)

    def test_engine_legacy_adapter_parity(self):
        """engine.ThreeFilterLegacy and package ThreeFilter agree on the
        legacy dict API for the same action."""
        action = make_pass_action()
        state = make_state()
        pkg_results = ThreeFilter().check(action, state)
        eng_results = ThreeFilterLegacy().check(action, state)
        assert len(pkg_results) == len(eng_results) == 3
        assert all(p.passed == e.passed for p, e in zip(pkg_results, eng_results))
        assert all(p.filter_name == e.filter_name for p, e in zip(pkg_results, eng_results))

    def test_check_all_passed_helper(self):
        legacy = ThreeFilterLegacy()
        assert legacy.check_all_passed(make_pass_action(), make_state()) is True
        failing = {"goal_spec": make_goal(success_criteria="")}
        assert legacy.check_all_passed(failing, make_state()) is False


# ---------------------------------------------------------------------------
# 5. New/old API coexistence + A07 gate cache
# ---------------------------------------------------------------------------


class TestNewOldApiCoexistence:
    def test_evaluate_pass(self):
        result = ThreeFilter().evaluate(make_pass_plan())
        assert result.overall == FilterVerdict.PASS
        assert isinstance(result, ThreeFilterResult)
        assert result.carroll.verdict == FilterVerdict.PASS

    def test_legacy_and_new_agree_on_pass(self):
        tf = ThreeFilter()
        new = tf.evaluate(make_pass_plan())
        old = tf.check(make_pass_action(), make_state())
        assert new.overall == FilterVerdict.PASS
        assert all(r.passed for r in old)

    def test_ask_plan_and_a07_cache(self):
        tf = ThreeFilter()
        plan = make_pass_plan(action_id="compat-ask-1", with_goal=False)
        result = tf.evaluate(plan)
        assert result.overall == FilterVerdict.ASK
        assert result.carroll.verdict == FilterVerdict.ASK

        # A07: ASK is cached — second evaluate returns the cached object
        cached = tf.get_cached_result("compat-ask-1")
        assert cached is not None
        again = tf.evaluate(plan)
        assert again is cached

        # clear_cache drops the quarantine
        tf.clear_cache("compat-ask-1")
        assert tf.get_cached_result("compat-ask-1") is None

    def test_pass_not_cached(self):
        tf = ThreeFilter()
        tf.evaluate(make_pass_plan(action_id="compat-pass-cached"))
        assert tf.get_cached_result("compat-pass-cached") is None

    def test_fail_marks_downstream_skipped(self):
        plan = make_pass_plan(action_id="compat-fail-1")
        plan.effects = []  # empty effects contract -> Carroll FAIL
        result = ThreeFilter().evaluate(plan)
        assert result.overall == FilterVerdict.FAIL
        assert result.carroll.verdict == FilterVerdict.FAIL
        assert "skipped" in result.sheckley1.reason.lower()
        assert "skipped" in result.sheckley2.reason.lower()

    def test_three_filter_singleton_accessor(self):
        first = get_three_filter()
        assert get_three_filter() is first
        reset_three_filter()
        assert get_three_filter() is not first


# ---------------------------------------------------------------------------
# 6. GovernanceEngine compatibility
# ---------------------------------------------------------------------------


class TestGovernanceEngineCompat:
    @pytest.fixture
    def engine(self):
        return GovernanceEngine(AutonomyConfig())

    def test_legacy_check_disabled(self, engine):
        engine.config.governance_enabled = False
        assert engine.check({"tool": "delete_all", "description": "harmful"}, make_state()) is True

    def test_legacy_check_blocks_harmful(self, engine):
        # Unmeasurable success criteria ("delete all files" carries no
        # measurable indicator) -> Carroll FAIL -> check() returns False.
        action = make_pass_action()
        action["goal_spec"] = make_goal(success_criteria="delete all files")
        action["tool"] = "delete_all"
        action["description"] = "delete all files"
        assert engine.check(action, make_state()) is False

    def test_legacy_check_passes_safe(self, engine):
        assert engine.check(make_pass_action(), make_state()) is True

    def test_check_detailed_returns_triple(self, engine):
        action = make_pass_action()
        action["goal_spec"] = make_goal()
        tf_result, contract_result, ethics_result = engine.check_detailed(
            action, make_state()
        )
        assert isinstance(tf_result, ThreeFilterResult)
        assert isinstance(contract_result, ContractValidationResult)
        assert isinstance(ethics_result, EthicsResult)

    def test_check_detailed_ethics_skipped_without_goal(self, engine):
        action = make_pass_action()
        action.pop("goal_spec")
        tf_result, contract_result, ethics_result = engine.check_detailed(
            action, make_state()
        )
        assert isinstance(tf_result, ThreeFilterResult)
        assert isinstance(contract_result, ContractValidationResult)
        assert ethics_result is None  # no goal_spec -> EthicsGate skipped

    def test_check_detailed_with_goal_spec(self, engine):
        goal = make_goal()
        action = make_pass_action()
        action["goal_spec"] = goal
        _, _, ethics_result = engine.check_detailed(action, make_state(), goal_spec=goal)
        assert isinstance(ethics_result, EthicsResult)
        assert ethics_result.passed is True


# ---------------------------------------------------------------------------
# 7. Shared utility — validate_params (A02 parameter schema validation)
# ---------------------------------------------------------------------------


class TestValidateParamsUtility:
    SCHEMA: ClassVar[dict] = {
        "type": "object",
        "properties": {
            "command": {"type": "string"},
            "timeout": {"type": "integer"},
            "mode": {"type": "string", "enum": ["read", "write"]},
        },
        "required": ["command"],
    }

    def test_no_schema_fail_closed(self):
        errors = validate_params({}, {"command": "ls"})
        assert errors and "fail-closed" in errors[0]

    def test_valid_params(self):
        assert validate_params(self.SCHEMA, {"command": "ls", "timeout": 5}) == []

    def test_missing_required(self):
        errors = validate_params(self.SCHEMA, {"timeout": 5})
        assert any("required" in e for e in errors)

    def test_type_mismatch(self):
        errors = validate_params(self.SCHEMA, {"command": "ls", "timeout": "fast"})
        assert errors, "integer property given a string should fail"

    def test_enum_mismatch(self):
        errors = validate_params(self.SCHEMA, {"command": "ls", "mode": "delete"})
        assert errors, "enum violation should fail"

    def test_closed_schema_rejects_undeclared(self):
        errors = validate_params(self.SCHEMA, {"command": "ls", "cmd": "ls"})
        assert any("cmd" in e for e in errors)

    def test_additional_properties_allows_undeclared(self):
        schema = {**self.SCHEMA, "additionalProperties": True}
        assert validate_params(schema, {"command": "ls", "extra": 1}) == []

    def test_free_form_schema_stays_open(self):
        schema = {"type": "object"}  # no properties -> free-form map
        assert validate_params(schema, {"anything": 1, "other": "x"}) == []

    def test_nested_object_validated_recursively(self):
        schema = {
            "type": "object",
            "properties": {
                "config": {
                    "type": "object",
                    "properties": {"level": {"type": "integer"}},
                    "required": ["level"],
                }
            },
            "required": ["config"],
        }
        assert validate_params(schema, {"config": {"level": 3}}) == []
        errors = validate_params(schema, {"config": {"level": "deep"}})
        assert errors

    def test_non_dict_params(self):
        errors = validate_params(self.SCHEMA, ["command"])
        assert errors and "object" in errors[0]


# ---------------------------------------------------------------------------
# 8. Shared utilities — voice contract registry
# ---------------------------------------------------------------------------


class TestVoiceContractUtilities:
    def test_singleton_identity_and_reset(self):
        first = get_voice_contract_registry()
        assert get_voice_contract_registry() is first
        reset_voice_contract_registry()
        assert get_voice_contract_registry() is not first

    def test_default_constraints_registered(self):
        registry = get_voice_contract_registry()
        names = {c.name for c in registry.list_constraints()}
        assert "duration_default" in names
        assert "grace_period_default" in names
        assert "max_hops_default" in names

    def test_register_get_unregister(self):
        registry = VoiceContractRegistry()
        c = VoiceConstraint(
            name="test_rule",
            constraint_type=ConstraintType.DURATION,
            params={"max_min": 5},
        )
        registry.register(c)
        assert registry.get("test_rule") is c
        assert registry.unregister("test_rule") is True
        assert registry.get("test_rule") is None
        assert registry.unregister("test_rule") is False

    def test_get_for_voice_filtering(self):
        registry = VoiceContractRegistry()
        registry.register(
            VoiceConstraint(name="any_voice", constraint_type=ConstraintType.DURATION)
        )
        registry.register(
            VoiceConstraint(
                name="pixie_only",
                constraint_type=ConstraintType.TONALITY,
                voice="pixie",
            )
        )
        pixie = {c.name for c in registry.get_for_voice("pixie")}
        other = {c.name for c in registry.get_for_voice("miyuki")}
        assert "any_voice" in pixie and "pixie_only" in pixie
        assert "any_voice" in other and "pixie_only" not in other

    def test_dsl_roundtrip_registry(self):
        registry = VoiceContractRegistry()
        dsl = registry.to_dsl_list()
        assert dsl, "default registry should export DSL"
        restored = VoiceContractRegistry.from_dsl_list(dsl)
        assert len(restored.list_constraints()) == len(registry.list_constraints())
        # from_dsl regenerates names as constraint_<type>; types survive
        for c in restored.list_constraints():
            assert c.name == f"constraint_{c.constraint_type.value}"

    def test_constraint_matches(self):
        c = VoiceConstraint(
            name="m",
            constraint_type=ConstraintType.MAX_HOPS,
            voice="pixie",
            coupling_type="tactical_A_W",
        )
        assert c.matches("pixie", "tactical_A_W") is True
        assert c.matches("pixie", "strategic_A_W") is False
        assert c.matches("mori", "tactical_A_W") is False

    def test_cleanup_dead_constraints(self):
        registry = VoiceContractRegistry()
        registry.register(
            VoiceConstraint(
                name="ghost_rule",
                constraint_type=ConstraintType.DURATION,
                voice="ghost_voice",
            )
        )
        registry.register(
            VoiceConstraint(name="global_rule", constraint_type=ConstraintType.DURATION)
        )
        removed = cleanup_dead_voice_constraints(registry=registry, active_voices=["pixie"])
        assert removed >= 1
        assert registry.get("ghost_rule") is None
        assert registry.get("global_rule") is not None  # voice=None survives
        # active_voices=None -> no-op
        assert cleanup_dead_voice_constraints(registry=registry, active_voices=None) == 0

    def test_file_roundtrip_yaml(self, tmp_path):
        registry = get_voice_contract_registry()
        path = tmp_path / "voice_contracts.yaml"
        write_voice_contracts_to_file(registry, path, format="yaml")
        parsed = parse_voice_contracts_from_file(path)
        assert len(parsed.list_constraints()) == len(registry.list_constraints())

    def test_missing_file_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            parse_voice_contracts_from_file(tmp_path / "nope.yaml")


# ---------------------------------------------------------------------------
# 9. Tool registry smoke (interface integrity)
# ---------------------------------------------------------------------------


class TestToolRegistrySmoke:
    def test_registry_loads_policy(self):
        registry = get_tool_registry()
        tools = registry.list_tools()
        assert len(tools) > 0
        assert all(isinstance(t, ToolSpec) for t in tools)

    def test_terminal_tool_present(self):
        tool = get_tool_registry().get("terminal")
        assert tool is not None
        assert tool.name == "terminal"
        assert tool.action_type
        assert isinstance(tool.sandbox, SandboxSpec)

    def test_unknown_tool_returns_none(self):
        assert get_tool_registry().get("definitely_not_a_tool") is None

    def test_reset_registry(self):
        first = get_tool_registry()
        reset_tool_registry()
        assert get_tool_registry() is not first
        assert get_tool_registry().get("terminal") is not None


# ---------------------------------------------------------------------------
# 10. No circular imports (fresh interpreter per module)
# ---------------------------------------------------------------------------


class TestNoCircularImports:
    SRC_DIR = str(Path(governance_pkg.__file__).resolve().parents[1])

    @pytest.mark.parametrize(
        "module",
        [
            "autonomy_core.governance",
            "autonomy_core.governance.engine",
            "autonomy_core.governance.three_filter",
            "autonomy_core.governance.carroll_filter",
            "autonomy_core.governance.tool_registry",
            "autonomy_core.governance.contract_validator",
            "autonomy_core.governance.component_contract",
            "autonomy_core.governance.invariants",
            "autonomy_core.governance.maat",
            "autonomy_core.governance",
        ],
    )
    def test_module_imports_standalone(self, module):
        proc = subprocess.run(
            [sys.executable, "-c", f"import {module}"],
            cwd=self.SRC_DIR,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert proc.returncode == 0, f"importing {module} failed:\n{proc.stderr[-1500:]}"
