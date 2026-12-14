#!/usr/bin/env python3
"""Unit tests for governance types."""

import pytest
from datetime import UTC, datetime

from autonomy_core.governance.types import (
    # ThreeFilter types
    FilterVerdict,
    FilterResult,
    ThreeFilterResult,
    # Tool Registry types
    EffectType,
    Effect,
    ResourceCost,
    ReversibilityLevel,
    ReversibilitySpec,
    SandboxMode,
    SandboxSpec,
    ActionPlan,
    ToolSpec,
    # Contract Validator types
    CheckStatus,
    CheckResult,
    ContractValidationResult,
    ContractViolationError,
    # Component Contract types
    ComponentInterface,
    ComponentContract,
    ComponentValidationResult,
    ValidationResult,
    # Invariant types
    InvariantStatus,
    InvariantResult,
    SystemSnapshot,
    # Voice Contract types
    ConstraintType,
    ConstraintScope,
    VoiceConstraint,
)


class TestFilterVerdict:
    def test_verdict_values(self):
        assert FilterVerdict.PASS.value == "pass"
        assert FilterVerdict.FAIL.value == "fail"
        assert FilterVerdict.ASK.value == "ask"
        assert FilterVerdict.DEFER.value == "defer"


class TestFilterResult:
    def test_filter_result_creation(self):
        result = FilterResult(
            filter_name="Carroll",
            verdict=FilterVerdict.PASS,
            reason="Test passed",
            details={"key": "value"},
        )
        assert result.filter_name == "Carroll"
        assert result.verdict == FilterVerdict.PASS
        assert result.reason == "Test passed"
        assert result.details == {"key": "value"}

    def test_filter_result_default_details(self):
        result = FilterResult(
            filter_name="Test",
            verdict=FilterVerdict.FAIL,
            reason="Failed",
        )
        assert result.details == {}


class TestThreeFilterResult:
    def test_three_filter_result_passed(self):
        carroll = FilterResult("Carroll", FilterVerdict.PASS, "OK")
        sheckley1 = FilterResult("Sheckley-1", FilterVerdict.PASS, "OK")
        sheckley2 = FilterResult("Sheckley-2", FilterVerdict.PASS, "OK")

        result = ThreeFilterResult(
            carroll=carroll,
            sheckley1=sheckley1,
            sheckley2=sheckley2,
            overall=FilterVerdict.PASS,
            action_id="test-123",
        )
        assert result.passed is True
        assert result.needs_human is False

    def test_three_filter_result_ask(self):
        carroll = FilterResult("Carroll", FilterVerdict.ASK, "Need clarification")
        sheckley1 = FilterResult("Sheckley-1", FilterVerdict.PASS, "OK")
        sheckley2 = FilterResult("Sheckley-2", FilterVerdict.PASS, "OK")

        result = ThreeFilterResult(
            carroll=carroll,
            sheckley1=sheckley1,
            sheckley2=sheckley2,
            overall=FilterVerdict.ASK,
            action_id="test-123",
        )
        assert result.passed is False
        assert result.needs_human is True

    def test_to_dict(self):
        carroll = FilterResult("Carroll", FilterVerdict.PASS, "OK", {"detail": "value"})
        sheckley1 = FilterResult("Sheckley-1", FilterVerdict.PASS, "OK")
        sheckley2 = FilterResult("Sheckley-2", FilterVerdict.PASS, "OK")

        result = ThreeFilterResult(
            carroll=carroll,
            sheckley1=sheckley1,
            sheckley2=sheckley2,
            overall=FilterVerdict.PASS,
            action_id="test-123",
        )
        d = result.to_dict()
        assert d["action_id"] == "test-123"
        assert d["overall"] == "pass"
        assert d["carroll"]["details"]["detail"] == "value"


class TestEffectType:
    def test_effect_type_values(self):
        assert EffectType.FILE_OP.value == "file_op"
        assert EffectType.NETWORK_CALL.value == "network_call"
        assert EffectType.PROCESS_SPAWN.value == "process_spawn"
        assert EffectType.KNOWLEDGE_READ.value == "knowledge_read"
        assert EffectType.KNOWLEDGE_WRITE.value == "knowledge_write"


class TestEffect:
    def test_effect_creation(self):
        effect = Effect(
            type=EffectType.FILE_OP,
            magnitude=0.8,
            coupling_type="tactical_A_W",
            target="file.txt",
            reversible=False,
            rollback_action="file_write",
        )
        assert effect.type == EffectType.FILE_OP
        assert effect.magnitude == 0.8
        assert effect.coupling_type == "tactical_A_W"
        assert effect.reversible is False


class TestResourceCost:
    def test_total_weight(self):
        cost = ResourceCost(
            cpu_seconds=10.0,
            memory_mb=100.0,
            network_bytes=1_000_000,
            token_count=5000,
            api_calls=2,
        )
        weight = cost.total_weight()
        expected = 10.0 * 1.0 + 100.0 * 0.1 + 1_000_000 * 1e-6 + 5000 * 1e-4 + 2 * 0.01
        assert abs(weight - expected) < 0.001


class TestReversibilityLevel:
    def test_levels(self):
        assert ReversibilityLevel.FULLY_REVERSIBLE.value == "fully_reversible"
        assert ReversibilityLevel.PARTIALLY_REVERSIBLE.value == "partially_reversible"
        assert ReversibilityLevel.IRREVERSIBLE.value == "irreversible"
        assert ReversibilityLevel.COMPENSABLE.value == "compensable"


class TestSandboxMode:
    def test_modes(self):
        assert SandboxMode.NONE.value == "none"
        assert SandboxMode.READ_ONLY.value == "read_only"
        assert SandboxMode.RESTRICTED.value == "restricted"
        assert SandboxMode.FULL.value == "full"


class TestActionPlan:
    def test_action_plan_creation(self):
        plan = ActionPlan(
            action_id="test-1",
            action_type="TOOL_CALL",
            coupling_type="tactical_A_W",
            tool_name="terminal",
            params={"command": "ls"},
        )
        assert plan.action_id == "test-1"
        assert plan.action_type == "TOOL_CALL"
        assert plan.coupling_type == "tactical_A_W"

    def test_total_effect_magnitude(self):
        plan = ActionPlan(
            action_id="test-1",
            action_type="TOOL_CALL",
            coupling_type="tactical_A_W",
            effects=[
                Effect(type=EffectType.FILE_OP, magnitude=0.6),
                Effect(type=EffectType.KNOWLEDGE_WRITE, magnitude=0.4),
            ],
        )
        assert plan.total_effect_magnitude() == 1.0

    def test_has_irreversible_effects(self):
        plan = ActionPlan(
            action_id="test-1",
            action_type="TOOL_CALL",
            coupling_type="tactical_A_W",
            effects=[
                Effect(type=EffectType.FILE_OP, magnitude=0.6, reversible=False),
                Effect(type=EffectType.KNOWLEDGE_READ, magnitude=0.4, reversible=True),
            ],
        )
        assert plan.has_irreversible_effects() is True

    def test_requires_approval(self):
        plan = ActionPlan(
            action_id="test-1",
            action_type="TOOL_CALL",
            coupling_type="tactical_A_W",
            reversibility=ReversibilitySpec(level=ReversibilityLevel.IRREVERSIBLE),
        )
        assert plan.requires_approval() is True

    def test_requires_approval_resource_cost(self):
        plan = ActionPlan(
            action_id="test-1",
            action_type="TOOL_CALL",
            coupling_type="tactical_A_W",
            resource_cost=ResourceCost(cpu_seconds=20.0),  # weight = 20 > 10
        )
        assert plan.requires_approval() is True


class TestCheckStatus:
    def test_status_values(self):
        assert CheckStatus.PASS.value == "pass"
        assert CheckStatus.FAIL.value == "fail"
        assert CheckStatus.ERROR.value == "error"


class TestCheckResult:
    def test_check_result_creation(self):
        result = CheckResult(
            check_name="test_check",
            status=CheckStatus.PASS,
            message="All good",
            details={"count": 5},
        )
        assert result.check_name == "test_check"
        assert result.status == CheckStatus.PASS


class TestContractValidationResult:
    def test_passed_property(self):
        result = ContractValidationResult(
            action_id="test-1",
            overall_status=CheckStatus.PASS,
            checks=[CheckResult("check1", CheckStatus.PASS, "OK")],
        )
        assert result.passed is True
        assert result.has_errors is False

    def test_failed_property(self):
        result = ContractValidationResult(
            action_id="test-1",
            overall_status=CheckStatus.FAIL,
            checks=[CheckResult("check1", CheckStatus.FAIL, "Failed")],
        )
        assert result.passed is False
        assert result.has_errors is True


class TestContractViolationError:
    def test_error_creation(self):
        error = ContractViolationError(
            message="Validation failed",
            violation_type="contract_validation_failed",
            check_name="effects_contract",
        )
        assert error.violation_type == "contract_validation_failed"
        assert error.check_name == "effects_contract"
        assert str(error) == "Validation failed"


class TestComponentInterface:
    def test_interface_creation(self):
        interface = ComponentInterface(
            methods=["method1", "method2"],
            attributes=["attr1"],
        )
        assert interface.methods == ["method1", "method2"]
        assert interface.attributes == ["attr1"]


class TestComponentContract:
    def test_contract_creation(self):
        contract = ComponentContract(
            component_name="TestComponent",
            description="A test component",
            interface=ComponentInterface(methods=["run"]),
            dependencies=["Dep1"],
            invariants=["invariant1"],
            health_checks=["health1"],
        )
        assert contract.component_name == "TestComponent"
        assert contract.get_required_methods() == ["run"]


class TestComponentValidationResult:
    def test_has_issues(self):
        result = ComponentValidationResult(
            component_name="Test",
            passed=True,
        )
        assert result.has_issues is False

        result2 = ComponentValidationResult(
            component_name="Test",
            passed=False,
            errors=["error1"],
        )
        assert result2.has_issues is True


class TestValidationResult:
    def test_counts(self):
        result = ValidationResult(
            all_passed=True,
            component_results={
                "comp1": ComponentValidationResult("comp1", True),
                "comp2": ComponentValidationResult("comp2", False),
            },
        )
        assert result.total_components == 2
        assert result.passed_count == 1
        assert result.failed_count == 1


class TestInvariantStatus:
    def test_status_values(self):
        assert InvariantStatus.HOLDS.value == "holds"
        assert InvariantStatus.VIOLATED.value == "violated"
        assert InvariantStatus.ERROR.value == "error"


class TestInvariantResult:
    def test_to_dict(self):
        result = InvariantResult(
            invariant_name="test_invariant",
            status=InvariantStatus.HOLDS,
            message="Invariant holds",
            before_snapshot={"val": 1},
            after_snapshot={"val": 1},
            diff={},
        )
        d = result.to_dict()
        assert d["invariant_name"] == "test_invariant"
        assert d["status"] == "holds"
        assert d["before"]["val"] == 1


class TestSystemSnapshot:
    def test_to_dict(self):
        snap = SystemSnapshot(
            valence_gradients={"ethical_A_O": 0.8},
            coupling_strengths={"tactical_A_W": 0.6},
            ethical_A_O_strength=0.8,
            active_goals_count=3,
            leading_motive="adaptive_A_A",
            stress_level=0.2,
            formation_rate=1.5,
        )
        d = snap.to_dict()
        assert d["valence_gradients"]["ethical_A_O"] == 0.8
        assert d["ethical_A_O_strength"] == 0.8
        assert d["active_goals_count"] == 3


class TestConstraintType:
    def test_constraint_types(self):
        assert ConstraintType.DURATION.value == "duration"
        assert ConstraintType.TONALITY.value == "tonality"
        assert ConstraintType.STUCK_VOICE.value == "stuck_voice"
        assert ConstraintType.LUCIDITY.value == "lucidity"
        assert ConstraintType.IDENTITY_DRIFT.value == "identity_drift"


class TestConstraintScope:
    def test_scopes(self):
        assert ConstraintScope.PER_VOICE.value == "per_voice"
        assert ConstraintScope.GLOBAL.value == "global"
        assert ConstraintScope.PER_COUPLING.value == "per_coupling"


class TestVoiceConstraint:
    def test_constraint_creation(self):
        constraint = VoiceConstraint(
            name="test_duration",
            constraint_type=ConstraintType.DURATION,
            scope=ConstraintScope.PER_VOICE,
            params={"max_min": 15},
            voice="erika",
        )
        assert constraint.name == "test_duration"
        assert constraint.constraint_type == ConstraintType.DURATION
        assert constraint.voice == "erika"

    def test_to_dsl(self):
        constraint = VoiceConstraint(
            name="test_duration",
            constraint_type=ConstraintType.DURATION,
            scope=ConstraintScope.PER_VOICE,
            params={"max_min": 15, "warning_pct": 0.8},
            voice="erika",
            enabled=True,
        )
        dsl = constraint.to_dsl()
        assert "type=duration" in dsl
        assert "scope=per_voice" in dsl
        assert "voice=erika" in dsl
        assert "max_min=15" in dsl

    def test_from_dsl(self):
        dsl = "type=duration scope=per_voice enabled=true voice=erika max_min=15 warning_pct=0.8"
        constraint = VoiceConstraint.from_dsl(dsl)
        assert constraint.constraint_type == ConstraintType.DURATION
        assert constraint.scope == ConstraintScope.PER_VOICE
        assert constraint.voice == "erika"
        assert constraint.params["max_min"] == 15
        assert constraint.params["warning_pct"] == 0.8

    def test_matches(self):
        constraint = VoiceConstraint(
            name="test",
            constraint_type=ConstraintType.DURATION,
            voice="erika",
            coupling_type="tactical_A_W",
        )
        assert constraint.matches("erika", "tactical_A_W") is True
        assert constraint.matches("tatsuya", "tactical_A_W") is False
        assert constraint.matches("erika", "strategic_A_W") is False


if __name__ == "__main__":
    pytest.main([__file__, "-v"])