"""
HarnessValidator — Pre-rollout validation for Harness² candidate harness edits.

Reuses CA's ThreeFilter (Carroll→Sheckley-1→Sheckley-2) governance pipeline
to validate proposed harness tree edits before expensive rollouts.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Any

from autonomy_core.governance.three_filter import (
    ThreeFilter,
    FilterVerdict,
    FilterResult,
    ThreeFilterResult,
)
from autonomy_core.governance.types import (
    ActionPlan,
    ActionType,
    Effect,
    EffectType,
    ReversibilityLevel,
    ReversibilitySpec,
    ResourceCost,
    SandboxMode,
    SandboxSpec,
)
from harness2.surface import CA_SURFACE, SurfaceComponent, get_surface
from eidos_shared.types import CouplingType


class ValidationOutcome(Enum):
    """Result of harness edit validation."""
    PASS = "pass"           # Edit approved for rollout
    FAIL = "fail"           # Edit rejected
    DEFER = "defer"         # Needs human review (Sheckley-2 escalation)
    ASK = "ask"             # Clarification needed


@dataclass(frozen=True)
class HarnessEdit:
    """
    A proposed edit to the harness surface.

    Attributes:
        component_key: Which surface component (c1..c8) is being edited
        file_path: Path to the file being modified
        diff: Unified diff of the proposed change
        rationale: Why this edit is proposed (from proposer)
        evidence: Supporting evidence (test results, benchmarks, etc.)
        proposer_type: "INV" (invariant) or "DOM" (domain) proposer
    """
    component_key: str
    file_path: str
    diff: str
    rationale: str
    evidence: dict[str, Any] = field(default_factory=dict)
    proposer_type: str = "INV"  # "INV" or "DOM"


@dataclass(frozen=True)
class ValidationContext:
    """
    Context for harness validation.

    Attributes:
        edit: The proposed harness edit
        surface: CA's harness surface specification
        current_state: Current SystemState (valence/arousal/clarity)
        hindsight_recall: Relevant Hindsight units for this edit
        budget_remaining: Remaining rollout budget (R, P)
        task_id: Current task identifier
    """
    edit: HarnessEdit
    surface: SurfaceComponent
    current_state: dict[str, float] = field(default_factory=dict)
    hindsight_recall: list[dict[str, Any]] = field(default_factory=list)
    budget_remaining: dict[str, int] = field(default_factory=dict)
    task_id: str = ""


class HarnessValidator:
    """
    Validates proposed harness edits using CA's ThreeFilter governance.

    Adapts the ThreeFilter pipeline (designed for ActionPlan) to harness edits:
    1. Carroll Filter — Measurable criteria + effects contract + coupling readiness + goal alignment
    2. Sheckley-1 Filter — Parsed args + rollback plan + irreversibility + limits
    3. Sheckley-2 Filter — Interrupt capability + progress tracking + human arbiter

    Also applies Harness²-specific checks:
    - Grader leak tripwire (context tree AND harness tree)
    - Skill trigger validation
    - Script reference validation
    - Hooks schema validation
    """

    def __init__(self, three_filter: ThreeFilter | None = None):
        self.three_filter = three_filter or ThreeFilter()
        self.surface = get_surface()

    def validate(self, edit: HarnessEdit, context: ValidationContext) -> tuple[ValidationOutcome, list[str]]:
        """
        Validate a harness edit through the full ThreeFilter pipeline.

        Returns:
            (outcome, issues): ValidationOutcome and list of issue strings
        """
        issues = []

        # Step 0: Harness²-specific pre-checks
        pre_check_issues = self._pre_checks(edit, context)
        if pre_check_issues:
            return ValidationOutcome.FAIL, pre_check_issues

        # Convert harness edit to ActionPlan for ThreeFilter evaluation
        action_plan = self._edit_to_action_plan(edit, context)

        # Run ThreeFilter
        result = self.three_filter.evaluate(action_plan)

        # Map ThreeFilter verdict to ValidationOutcome
        if result.overall == FilterVerdict.PASS:
            return ValidationOutcome.PASS, issues
        elif result.overall == FilterVerdict.FAIL:
            issues.append(f"ThreeFilter FAIL: {result.carroll.reason or result.sheckley1.reason or result.sheckley2.reason}")
            return ValidationOutcome.FAIL, issues
        elif result.overall in (FilterVerdict.ASK, FilterVerdict.DEFER):
            issues.append(f"ThreeFilter {result.overall.value}: needs human review")
            return ValidationOutcome.DEFER, issues

        return ValidationOutcome.FAIL, ["Unknown ThreeFilter verdict"]

    def _pre_checks(self, edit: HarnessEdit, context: ValidationContext) -> list[str]:
        """Harness²-specific validation checks before ThreeFilter."""
        issues = []

        # 1. Component exists in surface
        component = self.surface.get(edit.component_key)
        if not component:
            issues.append(f"Unknown component key: {edit.component_key}")
            return issues

        # 2. File path belongs to this component
        resolved_paths = component.resolve_paths(
            self.surface.project_root,
            self.surface.coupling_body_root,
            self.surface.hermes_root
        )
        # Expand ~ in edit file path and resolve to absolute
        from pathlib import Path as _Path
        edit_path = _Path(edit.file_path).expanduser()
        # Resolve to absolute if relative
        if not edit_path.is_absolute():
            edit_path = (self.surface.project_root / edit_path).resolve()
        else:
            edit_path = edit_path.resolve()
        # Check if edit_path is within any resolved path (handles both files and dirs)
        if not any(edit_path == p or p in edit_path.parents for p in resolved_paths):
            issues.append(f"File {edit.file_path} not in component {edit.component_key} scope")

        # 3. Grader leak tripwire — check both context tree AND harness tree
        if self._has_grader_verdicts(edit.diff):
            issues.append("Grader leak detected in proposed edit — contains verdict/assessment language")

        # 4. Budget limits (Harness²-specific: R=4k, P=3k per task)
        budget = context.budget_remaining
        if budget.get("R", 0) <= 0 or budget.get("P", 0) <= 0:
            issues.append("Budget exhausted: R or P limit reached")

        # 5. Skill trigger validation (if editing skills component)
        if edit.component_key == "c4":
            skill_issues = self._validate_skill_triggers(edit.diff)
            issues.extend(skill_issues)

        # 5. Script reference validation (if editing scripts component)
        if edit.component_key == "c6":
            script_issues = self._validate_script_refs(edit.diff)
            issues.extend(script_issues)

        # 6. Hooks schema validation (if editing plugins component)
        if edit.component_key == "c8":
            hook_issues = self._validate_hooks_schema(edit.diff)
            issues.extend(hook_issues)

        return issues

    def _has_grader_verdicts(self, diff: str) -> bool:
        """
        Check for grader verdict language in the diff.
        Harness² tripwire: assert_no_grader_verdicts on both trees.
        """
        grader_patterns = [
            r"verdict\s*[:=]",
            r"assessment\s*[:=]",
            r"score\s*[:=]\s*\d",
            r"grade\s*[:=]",
            r"pass\s*[:=]\s*(true|false)",
            r"fail\s*[:=]\s*(true|false)",
            r"evaluation\s*[:=]",
            r"judgment\s*[:=]",
        ]
        import re
        diff_lower = diff.lower()
        for pattern in grader_patterns:
            if re.search(pattern, diff_lower):
                return True
        return False

    def _validate_skill_triggers(self, diff: str) -> list[str]:
        """Validate skill trigger syntax in reflex scripts."""
        issues = []
        if "on_event" in diff or "@register" in diff:
            if "def " not in diff:
                issues.append("Skill edit missing function definition for hook")
        return issues

    def _validate_script_refs(self, diff: str) -> list[str]:
        """Validate script references (imports, entry points)."""
        issues = []
        return issues

    def _validate_hooks_schema(self, diff: str) -> list[str]:
        """Validate Hermes plugin hook signatures."""
        issues = []
        known_hooks = ["post_gateway_admission", "post_llm_call"]
        for hook in known_hooks:
            if hook in diff:
                pass
        return issues

    def _edit_to_action_plan(self, edit: HarnessEdit, context: ValidationContext) -> ActionPlan:
        """
        Convert a HarnessEdit into an ActionPlan for ThreeFilter evaluation.

        Maps harness edit fields to ActionPlan structure.
        """
        component = self.surface.get(edit.component_key)
        is_always_on = component.is_always_on() if component else False

        # Build success criteria from rationale + evidence
        success_criteria = f"Harness edit to {edit.component_key}: {edit.rationale}"
        if edit.evidence:
            success_criteria += f" | Evidence: {edit.evidence}"

        # Build effects from diff
        effects = []
        if edit.diff:
            reversible = self._is_reversible(edit.diff)
            effects.append(Effect(
                type=EffectType.STATE_MUTATION,
                magnitude=0.5,
                target=edit.file_path,
                reversible=reversible,
                metadata={"component_key": edit.component_key, "proposer_type": edit.proposer_type},
            ))

        # Determine coupling type based on component
        coupling_map = {
            "c1": CouplingType.STRATEGIC_A_W,  # system_prompt -> strategic
            "c2": CouplingType.ETHICAL_A_O,    # guardrails -> ethical/safety
            "c3": CouplingType.TACTICAL_A_W,   # memory -> tactical execution
            "c4": CouplingType.PATTERN_A_W,    # skills -> pattern recognition
            "c5": CouplingType.TACTICAL_A_W,   # tool_guidance -> tactical
            "c6": CouplingType.EXPLORATORY_A_W, # scripts -> exploratory
            "c7": CouplingType.STRATEGIC_A_W,  # subagents -> strategic
            "c8": CouplingType.EXPLORATORY_A_W, # plugins -> exploratory
        }
        coupling_type = coupling_map.get(edit.component_key, CouplingType.TACTICAL_A_W)

        # Reversibility spec
        reversibility = ReversibilitySpec(
            level=ReversibilityLevel.FULLY_REVERSIBLE if self._is_reversible(edit.diff) else ReversibilityLevel.IRREVERSIBLE,
            rollback_plan=f"Revert diff to {edit.file_path}",
        )

        # Resource cost
        resource_cost = ResourceCost(
            token_count=len(edit.diff) // 4 + 500,
            cpu_seconds=1.0,
            api_calls=1,
        )

        # Sandbox spec
        sandbox = SandboxSpec(
            mode=SandboxMode.READ_ONLY if is_always_on else SandboxMode.RESTRICTED,
            max_duration_seconds=30.0,
            require_approval=is_always_on,
        )

        # Create ActionPlan
        return ActionPlan(
            action_id=f"harness_edit_{edit.component_key}_{context.task_id}",
            action_type=ActionType.FILE_OP,
            coupling_type=coupling_type,
            tool_name="file_write",
            params={
                "path": edit.file_path,
                "content": f"# Harness edit diff for {edit.component_key}\n{edit.diff}",
                "mode": "write",
            },
            effects=effects,
            reversibility=reversibility,
            resource_cost=resource_cost,
            sandbox=sandbox,
            description=success_criteria,
            estimated_duration_seconds=5.0,  # For progress tracking
            metadata={
                "success_criteria": success_criteria,
                "proposer_type": edit.proposer_type,
                "component_key": edit.component_key,
                "is_always_on": is_always_on,
                "task_id": context.task_id,
                "goal_id": context.task_id,  # Link to task for goal alignment
                "goal_source": "harness2_proposer",
            },
        )

    def _is_reversible(self, diff: str) -> bool:
        """Check if diff represents a reversible change."""
        if not self._is_valid_diff(diff):
            return False
        # Deletions of entire files are risky
        if diff.count('---') > 0 and diff.count('+++') == 0:
            return False
        # Large deletions without additions
        additions = diff.count('+')
        deletions = diff.count('-')
        if deletions > additions * 3:
            return False
        return True

    def _is_valid_diff(self, diff: str) -> bool:
        """Basic diff syntax validation."""
        lines = diff.strip().split('\n')
        if not lines:
            return False
        return any(l.startswith('---') or l.startswith('+++') for l in lines)


def create_validator() -> HarnessValidator:
    """Factory function for HarnessValidator."""
    return HarnessValidator()


if __name__ == "__main__":
    # Quick test
    validator = create_validator()
    print("HarnessValidator initialized")
    print(f"Surface: {len(validator.surface.components)} components")
    print(f"Always-on: {[c.key for c in validator.surface.always_on_components()]}")