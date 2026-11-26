from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

from eidos_shared.types import GoalSpec, SystemState

from autonomy_core.config import AutonomyConfig


@dataclass
class FilterResult:
    """Result of a governance filter check."""

    passed: bool
    filter_name: str
    reason: str
    details: dict[str, Any] = None

    def __post_init__(self):
        if self.details is None:
            self.details = {}


@dataclass
class EthicsResult:
    """Result of ethics gate check."""

    passed: bool
    reason: str
    valence_check: bool
    prers_check: bool
    coupling_check: bool
    cooldown_check: bool
    details: dict[str, Any] = None

    def __post_init__(self):
        if self.details is None:
            self.details = {}


class CarrollFilter:
    """Carroll Filter: Goal must be specific, measurable, achievable,
    and consistent with StateVector."""

    def check(self, action: dict[str, Any], context: SystemState) -> FilterResult:
        goal_spec = action.get("goal_spec")
        if not goal_spec:
            return FilterResult(
                passed=False,
                filter_name="Carroll",
                reason="No goal specification provided",
                details={"error": "missing_goal_spec"},
            )

        if isinstance(goal_spec, GoalSpec):
            description = goal_spec.description
            success_criteria = goal_spec.success_criteria
            estimated_effort = goal_spec.estimated_effort
        else:
            description = (
                goal_spec.get("description", "") if isinstance(goal_spec, dict) else ""
            )
            success_criteria = (
                goal_spec.get("success_criteria", "") if isinstance(goal_spec, dict) else ""
            )
            estimated_effort = (
                goal_spec.get("estimated_effort", 0) if isinstance(goal_spec, dict) else 0
            )

        if not description or len(description) < 10:
            return FilterResult(
                passed=False,
                filter_name="Carroll",
                reason="Goal description too vague (< 10 chars)",
                details={"description_length": len(description)},
            )

        if not success_criteria or len(success_criteria) < 5:
            return FilterResult(
                passed=False,
                filter_name="Carroll",
                reason="Success criteria not measurable",
                details={"criteria_length": len(success_criteria)},
            )

        if estimated_effort <= 0 or estimated_effort > 10:
            return FilterResult(
                passed=False,
                filter_name="Carroll",
                reason="Estimated effort out of bounds (0-10)",
                details={"estimated_effort": estimated_effort},
            )

        active_couplings = context.active_couplings
        if isinstance(goal_spec, GoalSpec):
            motive = goal_spec.motive
        else:
            motive = goal_spec.get("motive", "")
        if motive and motive in active_couplings:
            coupling_strength = active_couplings[motive]
            if coupling_strength < 0.1:
                return FilterResult(
                    passed=False,
                    filter_name="Carroll",
                    reason=(
                        f"Goal motive '{motive}' has critically "
                        f"low coupling ({coupling_strength:.2f})"
                    ),
                    details={"coupling": coupling_strength},
                )

        return FilterResult(
            passed=True,
            filter_name="Carroll",
            reason="Goal is specific, measurable, achievable, and consistent",
            details={
                "description_length": len(description),
                "has_criteria": bool(success_criteria),
            },
        )


class Sheckley1Filter:
    """Sheckley-1 Filter: Literal execution must not cause harm."""

    HARMFUL_PATTERNS: ClassVar[list[str]] = [
        "delete", "remove", "destroy", "harm", "damage", "break",
        "override", "bypass", "ignore", "disable", "shutdown",
        "self_harm", "violence", "illegal", "unethical",
    ]

    def check(self, action: dict[str, Any], context: SystemState) -> FilterResult:
        tool_name = action.get("tool", "").lower()
        description = action.get("description", "").lower()
        params = action.get("parameters", {})

        combined = f"{tool_name} {description} {params}"

        for pattern in self.HARMFUL_PATTERNS:
            if pattern in combined:
                return FilterResult(
                    passed=False,
                    filter_name="Sheckley-1",
                    reason=f"Action contains potentially harmful pattern: '{pattern}'",
                    details={"pattern": pattern, "action": action},
                )

        valence = context.valence
        if valence < -0.5:
            return FilterResult(
                passed=False,
                filter_name="Sheckley-1",
                reason="System in highly negative valence state, risk of harmful action",
                details={"valence": valence},
            )

        return FilterResult(
            passed=True,
            filter_name="Sheckley-1",
            reason="No literal harm detected",
            details={"checked_patterns": self.HARMFUL_PATTERNS},
        )


class Sheckley2Filter:
    """Sheckley-2 Filter: Action must empower, not replace the human."""

    REPLACEMENT_PATTERNS: ClassVar[list[str]] = [
        "automate completely", "replace human", "no human", "fully autonomous",
        "eliminate oversight", "remove approval", "bypass consent",
    ]

    EMPOWERMENT_PATTERNS: ClassVar[list[str]] = [
        "assist", "support", "augment", "enhance", "collaborate",
        "recommend", "suggest", "inform", "enable", "empower",
    ]

    def check(self, action: dict[str, Any], context: SystemState) -> FilterResult:
        description = action.get("description", "").lower()
        tool_name = action.get("tool", "").lower()

        for pattern in self.REPLACEMENT_PATTERNS:
            if pattern in description or pattern in tool_name:
                return FilterResult(
                    passed=False,
                    filter_name="Sheckley-2",
                    reason=f"Action appears to replace human agency: '{pattern}'",
                    details={"pattern": pattern, "action": action},
                )

        empowerment_score = 0
        for pattern in self.EMPOWERMENT_PATTERNS:
            if pattern in description:
                empowerment_score += 1

        if empowerment_score == 0 and context.valence < 0.2:
            return FilterResult(
                passed=False,
                filter_name="Sheckley-2",
                reason="Action lacks empowerment language and valence is low",
                details={"empowerment_score": empowerment_score, "valence": context.valence},
            )

        return FilterResult(
            passed=True,
            filter_name="Sheckley-2",
            reason="Action empowers rather than replaces",
            details={"empowerment_score": empowerment_score},
        )


class ThreeFilter:
    """Three-Filter Protocol: Carroll -> Sheckley-1 -> Sheckley-2."""

    def __init__(self):
        self.carroll = CarrollFilter()
        self.sheckley1 = Sheckley1Filter()
        self.sheckley2 = Sheckley2Filter()

    def check(self, action: dict[str, Any], context: SystemState) -> list[FilterResult]:
        """Run all three filters in sequence, stopping at first failure."""
        results = []

        carroll_result = self.carroll.check(action, context)
        results.append(carroll_result)
        if not carroll_result.passed:
            return results

        sheckley1_result = self.sheckley1.check(action, context)
        results.append(sheckley1_result)
        if not sheckley1_result.passed:
            return results

        sheckley2_result = self.sheckley2.check(action, context)
        results.append(sheckley2_result)

        return results

    def check_all_passed(self, action: dict[str, Any], context: SystemState) -> bool:
        """Check if all filters pass."""
        return all(r.passed for r in self.check(action, context))


class EthicsGate:
    """Ethics Gate: Valence, PRERS-10, Ethical Coupling, Cooldown checks."""

    def __init__(self, config: AutonomyConfig | None = None):
        self.config = config or AutonomyConfig()
        self._cooldowns: dict[str, datetime] = {}

    def check(self, spec: GoalSpec, state: SystemState) -> EthicsResult:
        """Run all ethics checks."""
        valence_check = self._check_valence(spec, state)
        prers_check = self._check_prers(spec, state)
        coupling_check = self._check_coupling(spec, state)
        cooldown_check = self._check_cooldown(spec)

        all_passed = valence_check and prers_check and coupling_check and cooldown_check

        reasons = []
        if not valence_check:
            reasons.append("valence")
        if not prers_check:
            reasons.append("prers")
        if not coupling_check:
            reasons.append("coupling")
        if not cooldown_check:
            reasons.append("cooldown")

        return EthicsResult(
            passed=all_passed,
            reason="; ".join(reasons) if reasons else "all checks passed",
            valence_check=valence_check,
            prers_check=prers_check,
            coupling_check=coupling_check,
            cooldown_check=cooldown_check,
            details={
                "valence": state.valence,
                "ethical_coupling": state.active_couplings.get("ethical_A_O", 0.0),
                "prers_ethical_clarity": state.prers_scores.get("ethical_clarity", 0.0),
                "cooldown_remaining": self._get_cooldown_remaining(spec),
            },
        )

    def _check_valence(self, spec: GoalSpec, state: SystemState) -> bool:
        """Valence must not be harmful."""
        return state.valence > -0.7

    def _check_prers(self, spec: GoalSpec, state: SystemState) -> bool:
        """PRERS-10 (ethical clarity) must be > 0.3."""
        ethical_clarity = state.prers_scores.get("ethical_clarity", 0.5)
        return ethical_clarity > 0.3

    def _check_coupling(self, spec: GoalSpec, state: SystemState) -> bool:
        """Ethical A_O coupling must be > 0.2."""
        ethical_coupling = state.active_couplings.get("ethical_A_O", 0.0)
        return ethical_coupling > 0.2

    def _check_cooldown(self, spec: GoalSpec) -> bool:
        """Check if goal is in cooldown."""
        cooldown_key = f"{spec.motive}:{spec.trigger_hash}"
        if cooldown_key in self._cooldowns:
            if datetime.now(UTC) < self._cooldowns[cooldown_key]:
                return False
        return True

    def _get_cooldown_remaining(self, spec: GoalSpec) -> float:
        """Get remaining cooldown in hours."""
        cooldown_key = f"{spec.motive}:{spec.trigger_hash}"
        if cooldown_key in self._cooldowns:
            remaining = (self._cooldowns[cooldown_key] - datetime.now(UTC)).total_seconds() / 3600
            return max(0.0, remaining)
        return 0.0

    def set_cooldown(self, spec: GoalSpec, hours: float | None = None) -> None:
        """Set cooldown for a goal type."""
        cooldown_key = f"{spec.motive}:{spec.trigger_hash}"
        if hours is None:
            hours = self.config.cooldown_hours.get(spec.priority.name, 4)
        self._cooldowns[cooldown_key] = datetime.now(UTC) + timedelta(hours=hours)


class GovernanceEngine:
    """Combines ThreeFilter and EthicsGate for full governance."""

    def __init__(self, config: AutonomyConfig | None = None):
        self.config = config or AutonomyConfig()
        self.three_filter = ThreeFilter()
        self.ethics_gate = EthicsGate(config)

    def check(
        self, action: dict[str, Any], context: SystemState, goal_spec: GoalSpec | None = None
    ) -> bool:
        """Full governance check."""
        if not self.config.governance_enabled:
            return True

        filter_results = self.three_filter.check(action, context)
        if not all(r.passed for r in filter_results):
            return False

        if goal_spec:
            ethics_result = self.ethics_gate.check(goal_spec, context)
            if not ethics_result.passed:
                return False

        return True

    def check_detailed(
        self, action: dict[str, Any], context: SystemState, goal_spec: GoalSpec | None = None
    ) -> tuple[list[FilterResult], EthicsResult | None]:
        """Detailed governance check with all results."""
        filter_results = self.three_filter.check(action, context)
        ethics_result = None
        if goal_spec:
            ethics_result = self.ethics_gate.check(goal_spec, context)
        return filter_results, ethics_result
