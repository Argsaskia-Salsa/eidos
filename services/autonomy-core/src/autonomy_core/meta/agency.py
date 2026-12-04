"""
Agency & Ownership — Sense of agency, authorship attribution, intervention detection.

Implements:
- Sense of agency over actions (comparator model)
- Authorship attribution for generated thoughts
- Intervention detection (external vs internal causation)
- Agency calibration
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any
import uuid
import math


class AgencySource(Enum):
    """Sources of agency."""
    INTERNAL = "internal"         # Self-generated
    EXTERNAL = "external"         # Externally caused
    SHARED = "shared"             # Collaborative
    AMBIGUOUS = "ambiguous"       # Unclear


class IntentionalityLevel(Enum):
    """Levels of intentionality."""
    REFLEXIVE = "reflexive"       # Automatic, no intention
    PRE_INTENTIONAL = "pre_intentional"  # Vague urge
    INTENTIONAL = "intentional"   # Clear intention
    DELIBERATE = "deliberate"     # Conscious deliberation


@dataclass
class AgencyJudgment:
    """A single agency attribution judgment."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    action_id: str = ""
    action_description: str = ""
    predicted_source: AgencySource = AgencySource.INTERNAL
    confidence: float = 0.5              # Confidence in attribution
    intentionality: IntentionalityLevel = IntentionalityLevel.INTENTIONAL
    actual_source: AgencySource | None = None  # Filled after verification
    calibration_error: float | None = None
    comparator_signal: float = 0.0       # Comparator model signal (prediction error)
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    context: dict[str, Any] = field(default_factory=dict)


@dataclass
class ActionOutcome:
    """Outcome of an action for agency verification."""
    action_id: str = ""
    predicted_outcome: dict[str, Any] = field(default_factory=dict)
    actual_outcome: dict[str, Any] = field(default_factory=dict)
    prediction_error: float = 0.0
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class AuthorshipAttribution:
    """Attribution of authorship for a thought/idea."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    thought_id: str = ""
    thought_content: str = ""
    attributed_source: AgencySource = AgencySource.INTERNAL
    confidence: float = 0.5
    evidence: list[str] = field(default_factory=list)  # Evidence for attribution
    alternative_sources: list[AgencySource] = field(default_factory=list)
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


class AgencyModule:
    """
    Agency & Ownership module for sense of agency and authorship attribution.

    Implements comparator model: agency = 1 - (prediction_error / max_error)
    - Predict outcome of action
    - Compare with actual outcome
    - Low prediction error = high agency
    - High prediction error = external causation
    """

    def __init__(self, self_agent_id: str = "autonomy_core"):
        self.self_agent_id = self_agent_id
        self.agency_judgments: list[AgencyJudgment] = []
        self.action_outcomes: list[ActionOutcome] = []
        self.authorship_attributions: list[AuthorshipAttribution] = []

        # Comparator model parameters
        self.max_prediction_error = 1.0
        self.agency_threshold = 0.5  # Above this = internal agency
        self.calibration_window = 50

        # Intervention detection
        self.intervention_threshold = 0.7  # Prediction error above this = intervention

    def attribute_agency(
        self,
        action_id: str,
        action_description: str,
        predicted_outcome: dict[str, Any],
        confidence: float = 0.5,
        intentionality: IntentionalityLevel = IntentionalityLevel.INTENTIONAL,
        context: dict[str, Any] | None = None
    ) -> AgencyJudgment:
        """
        Attribute agency before action execution (prospective).

        Args:
            action_id: Action identifier
            action_description: What the action does
            predicted_outcome: Predicted outcome of the action
            confidence: Confidence in the prediction
            intentionality: Level of intentionality
            context: Additional context

        Returns:
            AgencyJudgment
        """
        # Prospective agency attribution based on prediction confidence
        predicted_source = AgencySource.INTERNAL if confidence > 0.5 else AgencySource.AMBIGUOUS

        judgment = AgencyJudgment(
            action_id=action_id,
            action_description=action_description,
            predicted_source=predicted_source,
            confidence=confidence,
            intentionality=intentionality,
            context={
                "predicted_outcome": predicted_outcome,
                **(context or {})
            }
        )

        self.agency_judgments.append(judgment)
        return judgment

    def verify_agency(
        self,
        action_id: str,
        predicted_outcome: dict[str, Any],
        actual_outcome: dict[str, Any]
    ) -> AgencyJudgment | None:
        """
        Verify agency after action execution (retrospective) using comparator model.

        Comparator model: agency = 1 - (prediction_error / max_error)

        Args:
            action_id: Action identifier
            predicted_outcome: What was predicted
            actual_outcome: What actually happened

        Returns:
            Updated AgencyJudgment
        """
        # Find the judgment for this action
        judgment = None
        for j in reversed(self.agency_judgments):
            if j.action_id == action_id:
                judgment = j
                break

        if not judgment:
            return None

        # Compute prediction error
        pred = predicted_outcome
        actual = actual_outcome

        # Simple error: proportion of mismatched keys
        all_keys = set(pred.keys()) | set(actual.keys())
        if all_keys:
            mismatches = sum(1 for k in all_keys if pred.get(k) != actual.get(k))
            prediction_error = mismatches / len(all_keys)
        else:
            prediction_error = 0.0

        # Comparator model: agency = 1 - normalized_error
        normalized_error = min(1.0, prediction_error / self.max_prediction_error)
        agency_strength = 1.0 - normalized_error

        # Determine actual source
        if agency_strength > self.agency_threshold:
            actual_source = AgencySource.INTERNAL
        elif agency_strength < (1.0 - self.agency_threshold):
            actual_source = AgencySource.EXTERNAL
        else:
            actual_source = AgencySource.SHARED

        # Check for intervention (large prediction error)
        intervention_detected = prediction_error > self.intervention_threshold

        # Update judgment
        judgment.actual_source = actual_source
        judgment.comparator_signal = agency_strength
        judgment.calibration_error = agency_strength - (1.0 if judgment.predicted_source == AgencySource.INTERNAL else 0.0)

        # Record outcome
        outcome = ActionOutcome(
            action_id=action_id,
            predicted_outcome=predicted_outcome,
            actual_outcome=actual_outcome,
            prediction_error=prediction_error
        )
        self.action_outcomes.append(outcome)

        return judgment

    def attribute_authorship(
        self,
        thought_id: str,
        thought_content: str,
        evidence: list[str] | None = None,
        alternative_sources: list[AgencySource] | None = None,
        confidence: float = 0.5
    ) -> AuthorshipAttribution:
        """
        Attribute authorship for a thought/idea.

        Args:
            thought_id: Thought identifier
            thought_content: The thought content
            evidence: Evidence supporting internal authorship
            alternative_sources: Possible external sources
            confidence: Confidence in internal authorship

        Returns:
            AuthorshipAttribution
        """
        attribution = AuthorshipAttribution(
            thought_id=thought_id,
            thought_content=thought_content,
            attributed_source=AgencySource.INTERNAL if confidence > 0.5 else AgencySource.AMBIGUOUS,
            confidence=confidence,
            evidence=evidence or [],
            alternative_sources=alternative_sources or []
        )

        self.authorship_attributions.append(attribution)
        return attribution

    def detect_intervention(
        self,
        action_id: str,
        predicted_outcome: dict[str, Any],
        actual_outcome: dict[str, Any]
    ) -> dict[str, Any]:
        """
        Detect if an external intervention occurred.

        Returns:
            Dict with intervention_detected, strength, evidence
        """
        all_keys = set(predicted_outcome.keys()) | set(actual_outcome.keys())
        if not all_keys:
            return {"intervention_detected": False, "strength": 0.0, "evidence": []}

        mismatches = sum(1 for k in all_keys if predicted_outcome.get(k) != actual_outcome.get(k))
        prediction_error = mismatches / len(all_keys)

        intervention_detected = prediction_error > self.intervention_threshold
        strength = min(1.0, prediction_error / self.intervention_threshold) if self.intervention_threshold > 0 else 0.0

        evidence = []
        for k in all_keys:
            if predicted_outcome.get(k) != actual_outcome.get(k):
                evidence.append(f"Key '{k}': predicted={predicted_outcome.get(k)}, actual={actual_outcome.get(k)}")

        return {
            "intervention_detected": intervention_detected,
            "strength": strength,
            "prediction_error": mismatches / len(set(predicted_outcome.keys()) | set(actual_outcome.keys())),
            "evidence": evidence,
            "threshold": self.intervention_threshold
        }

    def get_agency_calibration(self, window: int | None = None) -> dict[str, float]:
        """Get agency calibration metrics."""
        w = window or self.calibration_window
        recent = [j for j in self.agency_judgments[-w:] if j.calibration_error is not None]

        if not recent:
            return {
                "mean_calibration_error": 0.0,
                "mean_absolute_error": 0.0,
                "internal_accuracy": 0.0,
                "external_accuracy": 0.0,
                "n_judgments": 0
            }

        errors = [j.calibration_error for j in recent if j.calibration_error is not None]

        if not errors:
            return {
                "mean_calibration_error": 0.0,
                "mean_absolute_error": 0.0,
                "internal_accuracy": 0.0,
                "external_accuracy": 0.0,
                "n_judgments": 0
            }

        abs_errors = [abs(e) for e in errors]

        mean_error = sum(errors) / len(errors)
        mean_abs_error = sum(abs(e) for e in errors) / len(errors)

        # Accuracy for internal vs external attributions
        internal_correct = sum(1 for j in recent if j.predicted_source == AgencySource.INTERNAL and j.actual_source == AgencySource.INTERNAL)
        internal_total = sum(1 for j in recent if j.predicted_source == AgencySource.INTERNAL)
        external_correct = sum(1 for j in recent if j.predicted_source != AgencySource.INTERNAL and j.actual_source != AgencySource.INTERNAL)
        external_total = sum(1 for j in recent if j.predicted_source != AgencySource.INTERNAL)

        internal_acc = internal_correct / internal_total if internal_total > 0 else 0.0
        external_acc = external_correct / external_total if external_total > 0 else 0.0

        return {
            "mean_calibration_error": mean_error,
            "mean_absolute_error": mean_abs_error,
            "internal_accuracy": internal_acc,
            "external_accuracy": external_acc,
            "n_judgments": len(recent)
        }

    def get_intervention_rate(self, window: int | None = None) -> float:
        """Get rate of detected interventions."""
        w = window or self.calibration_window
        recent_outcomes = self.action_outcomes[-w:]

        if not recent_outcomes:
            return 0.0

        interventions = sum(1 for o in recent_outcomes if o.prediction_error > self.intervention_threshold)
        return interventions / len(recent_outcomes)

    def get_sense_of_agency(self, window: int | None = None) -> float:
        """Get overall sense of agency (average comparator signal)."""
        w = window or self.calibration_window
        recent = [j for j in self.agency_judgments[-w:] if j.comparator_signal > 0]

        if not recent:
            return 0.5

        return sum(j.comparator_signal for j in recent) / len(recent)

    def export_state(self) -> dict:
        """Export agency module state."""
        cal = self.get_agency_calibration()

        return {
            "self_agent_id": self.self_agent_id,
            "total_judgments": len(self.agency_judgments),
            "verified_judgments": len([j for j in self.agency_judgments if j.actual_source is not None]),
            "action_outcomes": len(self.action_outcomes),
            "authorship_attributions": len(self.authorship_attributions),
            "calibration": cal,
            "intervention_rate": self.get_intervention_rate(),
            "sense_of_agency": self.get_sense_of_agency(),
            "parameters": {
                "max_prediction_error": self.max_prediction_error,
                "agency_threshold": self.agency_threshold,
                "intervention_threshold": self.intervention_threshold
            }
        }


# MCP Tool Interface Functions

def attribute_ownership(action_id: str, action_description: str, predicted_outcome: dict[str, Any], confidence: float) -> dict[str, Any]:
    """
    MCP Tool: Attribute agency for an action.

    Args:
        action_id: Action identifier
        action_description: What the action does
        predicted_outcome: Predicted outcome
        confidence: Prediction confidence (0-1)

    Returns:
        AgencyJudgment
    """
    return {
        "tool": "attribute_ownership",
        "action_id": action_id,
        "action_description": action_description,
        "predicted_outcome": predicted_outcome,
        "confidence": confidence,
        "status": "interface_only"
    }


def detect_intervention(action_id: str, predicted: dict[str, Any], actual: dict[str, Any]) -> dict[str, Any]:
    """
    MCP Tool: Detect external intervention.

    Args:
        action_id: Action identifier
        predicted: Predicted outcome
        actual: Actual outcome

    Returns:
        Intervention detection result
    """
    return {
        "tool": "detect_intervention",
        "action_id": action_id,
        "predicted": predicted,
        "actual": actual,
        "status": "interface_only"
    }


def compare_intention(action_id: str, intended_outcome: dict[str, Any], actual_outcome: dict[str, Any]) -> dict[str, Any]:
    """
    MCP Tool: Compare intention with outcome (comparator model).

    Args:
        action_id: Action identifier
        intended_outcome: What was intended
        actual_outcome: What actually happened

    Returns:
        Comparator result with agency strength
    """
    return {
        "tool": "compare_intention",
        "action_id": action_id,
        "intended_outcome": intended_outcome,
        "actual_outcome": actual_outcome,
        "status": "interface_only"
    }