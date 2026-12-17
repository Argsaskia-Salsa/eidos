"""
Metacognitive Monitoring — Confidence calibration, error detection, uncertainty quantification.

Implements:
- Confidence calibration (feeling of knowing vs actual accuracy)
- Error detection before execution (pre-mortem)
- Uncertainty quantification for decisions
- Monitoring of cognitive processes
"""

import math
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any


class MonitoringTarget(Enum):
    """What aspect of cognition is being monitored."""
    DECISION = "decision"           # Decision quality
    MEMORY = "memory"               # Memory retrieval
    PERCEPTION = "perception"       # Perceptual accuracy
    ACTION = "action"               # Action outcome prediction
    LEARNING = "learning"           # Learning progress
    REASONING = "reasoning"         # Reasoning validity


class ConfidenceLevel(Enum):
    """Calibrated confidence levels."""
    VERY_LOW = "very_low"       # 0.0 - 0.2
    LOW = "low"                 # 0.2 - 0.4
    MODERATE = "moderate"       # 0.4 - 0.6
    HIGH = "high"               # 0.6 - 0.8
    VERY_HIGH = "very_high"     # 0.8 - 1.0


@dataclass
class MetacognitiveJudgment:
    """A single metacognitive judgment about a cognitive process."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    target: MonitoringTarget = MonitoringTarget.DECISION
    target_id: str = ""                    # ID of the monitored process
    predicted_accuracy: float = 0.5        # Predicted probability of success (0-1)
    confidence: float = 0.5                # Subjective confidence (0-1)
    confidence_level: ConfidenceLevel = ConfidenceLevel.MODERATE
    actual_accuracy: float | None = None   # Actual outcome (filled later)
    calibration_error: float | None = None # |predicted - actual|
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    context: dict[str, Any] = field(default_factory=dict)


@dataclass
class UncertaintyEstimate:
    """Uncertainty quantification for a decision or prediction."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    decision_id: str = ""
    aleatoric_uncertainty: float = 0.0     # Irreducible (noise in environment)
    epistemic_uncertainty: float = 0.0     # Reducible (lack of knowledge)
    total_uncertainty: float = 0.0         # Combined
    confidence_interval: tuple[float, float] = (0.0, 1.0)  # e.g., (0.3, 0.7)
    entropy: float = 0.0                   # Shannon entropy of outcome distribution
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class PreMortemResult:
    """Result of a pre-mortem analysis (error detection before execution)."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    action_id: str = ""
    failure_modes: list[dict[str, Any]] = field(default_factory=list)  # [{"mode": str, "probability": float, "severity": float, "mitigation": str}]
    overall_failure_probability: float = 0.0
    risk_level: str = "low"                # low, medium, high, critical
    recommended: bool = True               # Whether to proceed
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


class MetacognitiveMonitor:
    """
    Metacognitive Monitoring system for confidence calibration and error detection.

    Functions:
    1. Make confidence judgments before cognitive acts
    2. Track calibration (predicted vs actual accuracy)
    3. Quantify uncertainty (aleatoric + epistemic)
    4. Run pre-mortem analyses for high-stakes decisions
    5. Detect systematic biases (overconfidence, underconfidence)
    """

    def __init__(self, self_agent_id: str = "autonomy_core"):
        self.self_agent_id = self_agent_id
        self.judgments: list[MetacognitiveJudgment] = []
        self.uncertainty_estimates: list[UncertaintyEstimate] = []
        self.premortems: list[PreMortemResult] = []

        # Calibration tracking
        self.calibration_history: list[tuple[float, float]] = []  # (predicted, actual)

        # Parameters
        self.calibration_window = 100  # Number of judgments for calibration
        self.overconfidence_threshold = 0.15  # Mean calibration error > threshold = overconfident
        self.underconfidence_threshold = -0.15

        # Bias tracking
        self.bias_history: list[float] = []  # Calibration errors over time

    def make_judgment(
        self,
        target: MonitoringTarget,
        target_id: str,
        predicted_accuracy: float,
        confidence: float,
        context: dict[str, Any] | None = None
    ) -> MetacognitiveJudgment:
        """
        Make a metacognitive judgment before a cognitive act.

        Args:
            target: What is being monitored
            target_id: Identifier for the specific process
            predicted_accuracy: Predicted probability of success (0-1)
            confidence: Subjective confidence (0-1)
            context: Additional context

        Returns:
            MetacognitiveJudgment
        """
        # Determine confidence level
        if confidence < 0.2:
            level = ConfidenceLevel.VERY_LOW
        elif confidence < 0.4:
            level = ConfidenceLevel.LOW
        elif confidence < 0.6:
            level = ConfidenceLevel.MODERATE
        elif confidence < 0.8:
            level = ConfidenceLevel.HIGH
        else:
            level = ConfidenceLevel.VERY_HIGH

        judgment = MetacognitiveJudgment(
            target=target,
            target_id=target_id,
            predicted_accuracy=predicted_accuracy,
            confidence=confidence,
            confidence_level=level,
            context=context or {}
        )

        self.judgments.append(judgment)
        return judgment

    def record_outcome(self, target_id: str, actual_accuracy: float) -> MetacognitiveJudgment | None:
        """
        Record the actual outcome for a previously made judgment.

        Args:
            target_id: The target ID of the judgment
            actual_accuracy: Actual outcome (0-1)

        Returns:
            The updated judgment, or None if not found
        """
        # Find the most recent unmatched judgment for this target
        for judgment in reversed(self.judgments):
            if judgment.target_id == target_id and judgment.actual_accuracy is None:
                judgment.actual_accuracy = actual_accuracy
                judgment.calibration_error = judgment.predicted_accuracy - actual_accuracy
                self.calibration_history.append((judgment.predicted_accuracy, actual_accuracy))
                self.bias_history.append(judgment.calibration_error)
                return judgment
        return None

    def quantify_uncertainty(
        self,
        decision_id: str,
        outcome_distribution: dict[str, float],  # outcome -> probability
        knowledge_gaps: list[str] | None = None
    ) -> UncertaintyEstimate:
        """
        Quantify uncertainty for a decision.

        Args:
            decision_id: Decision identifier
            outcome_distribution: Probability distribution over outcomes (string keys OK)
            knowledge_gaps: Known gaps in knowledge (increase epistemic uncertainty)

        Returns:
            UncertaintyEstimate
        """
        # For entropy calculation, we just need probabilities
        probs = list(outcome_distribution.values())

        # Aleatoric: entropy of the outcome distribution (environmental noise)
        aleatoric = -sum(p * math.log2(p) for p in probs if p > 0) if probs else 0.0
        max_entropy = math.log2(len(probs)) if len(probs) > 1 else 1.0
        aleatoric_normalized = aleatoric / max_entropy if max_entropy > 0 else 0.0

        # Epistemic: based on knowledge gaps and distribution flatness
        epistemic = 0.0
        if knowledge_gaps:
            epistemic += min(1.0, len(knowledge_gaps) * 0.2)
        # Flat distribution = high epistemic uncertainty
        if len(probs) > 1:
            max_prob = max(probs)
            epistemic += (1.0 - max_prob) * 0.5

        epistemic = min(1.0, epistemic)

        # Total uncertainty
        total = math.sqrt(aleatoric_normalized**2 + epistemic**2)

        # Confidence interval - use first two moments if we have numeric outcomes
        # For string outcomes, just return a default CI
        ci = (0.0, 1.0)
        entropy = aleatoric

        estimate = UncertaintyEstimate(
            decision_id=decision_id,
            aleatoric_uncertainty=aleatoric_normalized,
            epistemic_uncertainty=epistemic,
            total_uncertainty=total,
            confidence_interval=ci,
            entropy=entropy
        )

        self.uncertainty_estimates.append(estimate)
        return estimate

    def run_premortem(
        self,
        action_id: str,
        action_description: str,
        potential_failures: list[dict[str, Any]],  # [{"mode": str, "probability": float, "severity": float, "mitigation": str}]
        context: dict[str, Any] | None = None
    ) -> PreMortemResult:
        """
        Run a pre-mortem analysis to detect potential errors before execution.

        Args:
            action_id: Action identifier
            action_description: What the action does
            potential_failures: List of potential failure modes
            context: Additional context

        Returns:
            PreMortemResult
        """
        # Calculate overall failure probability
        total_prob = 0.0
        for failure in potential_failures:
            prob = failure.get("probability", 0.0)
            severity = failure.get("severity", 0.0)
            total_prob += prob * severity  # Weight by severity

        total_prob = min(1.0, total_prob)

        # Determine risk level
        if total_prob < 0.2:
            risk_level = "low"
        elif total_prob < 0.4:
            risk_level = "medium"
        elif total_prob < 0.7:
            risk_level = "high"
        else:
            risk_level = "critical"

        # Recommendation
        recommended = total_prob < 0.5

        result = PreMortemResult(
            action_id=action_id,
            failure_modes=potential_failures,
            overall_failure_probability=total_prob,
            risk_level=risk_level,
            recommended=recommended
        )

        self.premortems.append(result)
        return result

    def get_calibration_metrics(self, window: int | None = None) -> dict[str, float]:
        """
        Get calibration metrics over recent judgments.

        Returns:
            Dict with calibration statistics
        """
        w = window or self.calibration_window
        recent = self.calibration_history[-w:]

        if not recent:
            return {
                "mean_calibration_error": 0.0,
                "mean_absolute_error": 0.0,
                "overconfidence": 0.0,
                "underconfidence": 0.0,
                "brier_score": 0.0,
                "n_judgments": 0
            }

        errors = [p - a for p, a in recent]
        abs_errors = [abs(e) for e in errors]

        mean_error = sum(errors) / len(errors)
        mean_abs_error = sum(abs_errors) / len(abs_errors)

        # Overconfidence: mean positive error
        overconf = sum(e for e in errors if e > 0) / len(errors) if errors else 0.0
        # Underconfidence: mean negative error
        underconf = sum(e for e in errors if e < 0) / len(errors) if errors else 0.0

        # Brier score (mean squared error)
        brier = sum(e**2 for e in errors) / len(errors)

        return {
            "mean_calibration_error": mean_error,
            "mean_absolute_error": mean_abs_error,
            "overconfidence": overconf,
            "underconfidence": underconf,
            "brier_score": brier,
            "n_judgments": len(recent)
        }

    def detect_bias(self) -> dict[str, Any]:
        """Detect systematic metacognitive biases."""
        if len(self.bias_history) < 10:
            return {"bias_detected": False, "reason": "insufficient_data"}

        recent_bias = self.bias_history[-50:]
        mean_bias = sum(recent_bias) / len(recent_bias)

        bias_type = "none"
        if mean_bias > self.overconfidence_threshold:
            bias_type = "overconfidence"
        elif mean_bias < self.underconfidence_threshold:
            bias_type = "underconfidence"

        # Check for trend (improving/worsening calibration)
        if len(recent_bias) >= 20:
            first_half = recent_bias[:len(recent_bias)//2]
            second_half = recent_bias[len(recent_bias)//2:]
            trend = sum(second_half) / len(second_half) - sum(first_half) / len(first_half)
        else:
            trend = 0.0

        return {
            "bias_detected": bias_type != "none",
            "bias_type": bias_type,
            "mean_bias": mean_bias,
            "trend": trend,  # Positive = worsening, negative = improving
            "overconfidence_threshold": self.overconfidence_threshold,
            "underconfidence_threshold": self.underconfidence_threshold
        }

    def get_uncertainty_for_decision(self, decision_id: str) -> UncertaintyEstimate | None:
        """Get the most recent uncertainty estimate for a decision."""
        for est in reversed(self.uncertainty_estimates):
            if est.decision_id == decision_id:
                return est
        return None

    def should_proceed(self, decision_id: str, risk_threshold: float = 0.5) -> tuple[bool, str]:
        """
        Determine if should proceed with a decision based on uncertainty and premortem.

        Returns:
            (should_proceed, reason)
        """
        # Check premortem
        for pm in reversed(self.premortems):
            if pm.action_id == decision_id:
                if pm.risk_level in ("high", "critical"):
                    return False, f"Pre-mortem risk level: {pm.risk_level}"
                if not pm.recommended:
                    return False, "Pre-mortem recommends against"
                break

        # Check uncertainty
        uncertainty = self.get_uncertainty_for_decision(decision_id)
        if uncertainty and uncertainty.total_uncertainty > risk_threshold:
            return False, f"Total uncertainty {uncertainty.total_uncertainty:.2f} exceeds threshold {risk_threshold}"

        return True, "Checks passed"

    def export_state(self) -> dict:
        """Export metacognitive monitor state."""
        cal = self.get_calibration_metrics()
        bias = self.detect_bias()

        return {
            "self_agent_id": self.self_agent_id,
            "total_judgments": len(self.judgments),
            "matched_judgments": len([j for j in self.judgments if j.actual_accuracy is not None]),
            "uncertainty_estimates": len(self.uncertainty_estimates),
            "premortems": len(self.premortems),
            "calibration": cal,
            "bias": bias,
            "parameters": {
                "calibration_window": self.calibration_window,
                "overconfidence_threshold": self.overconfidence_threshold,
                "underconfidence_threshold": self.underconfidence_threshold
            }
        }


# MCP Tool Interface Functions

def monitor_cognition(process_id: str, target_type: str, predicted_accuracy: float, confidence: float) -> dict[str, Any]:
    """
    MCP Tool: Make a metacognitive judgment about a cognitive process.

    Args:
        process_id: Identifier for the process
        target_type: Type of target (decision, memory, perception, action, learning, reasoning)
        predicted_accuracy: Predicted success probability (0-1)
        confidence: Subjective confidence (0-1)

    Returns:
        MetacognitiveJudgment
    """
    return {
        "tool": "monitor_cognition",
        "process_id": process_id,
        "target_type": target_type,
        "predicted_accuracy": predicted_accuracy,
        "confidence": confidence,
        "status": "interface_only"
    }


def quantify_decision_uncertainty(decision_id: str, outcome_distribution: dict[str, float], knowledge_gaps: list[str]) -> dict[str, Any]:
    """
    MCP Tool: Quantify uncertainty for a decision.

    Args:
        decision_id: Decision identifier
        outcome_distribution: Outcome -> probability mapping
        knowledge_gaps: Known knowledge gaps

    Returns:
        UncertaintyEstimate
    """
    return {
        "tool": "quantify_decision_uncertainty",
        "decision_id": decision_id,
        "outcome_distribution": outcome_distribution,
        "knowledge_gaps": knowledge_gaps,
        "status": "interface_only"
    }


def run_premortem(action_id: str, action_description: str, potential_failures: list[dict[str, Any]]) -> dict[str, Any]:
    """
    MCP Tool: Run a pre-mortem analysis.

    Args:
        action_id: Action identifier
        action_description: What the action does
        potential_failures: List of {mode, probability, severity, mitigation}

    Returns:
        PreMortemResult
    """
    return {
        "tool": "run_premortem",
        "action_id": action_id,
        "action_description": action_description,
        "potential_failures": potential_failures,
        "status": "interface_only"
    }
