"""
Error Monitoring — Error-related negativity (ERN), post-error slowing, conflict monitoring.

Implements:
- Error detection and classification
- Error-related negativity (ERN) simulation
- Post-error slowing adaptation
- Conflict monitoring (ACC-like function)
- Error correction and learning
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any
import uuid
import math


class ErrorType(Enum):
    """Types of errors."""
    COMMISSION = "commission"       # Wrong action taken
    OMISSION = "omission"           # Required action not taken
    TIMING = "timing"               # Action too early/late
    PRECISION = "precision"         # Action imprecise
    PREDICTION = "prediction"       # Prediction wrong
    GOVERNANCE = "governance"       # Governance filter failed
    SOCIAL = "social"               # Social norm violation
    METACOGNITIVE = "metacognitive" # Metacognitive error


class ErrorSeverity(Enum):
    """Error severity levels."""
    MINOR = "minor"           # Small, easily corrected
    MODERATE = "moderate"     # Noticeable, requires correction
    MAJOR = "major"           # Significant, impacts goals
    CRITICAL = "critical"     # Catastrophic, system-level


@dataclass
class ErrorSignal:
    """An error signal (like ERN)."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    error_type: ErrorType = ErrorType.COMMISSION
    severity: ErrorSeverity = ErrorSeverity.MODERATE
    amplitude: float = 0.0              # ERN-like amplitude (0-1)
    latency_ms: float = 0.0             # Time from error to signal
    source: str = ""                    # What generated the error
    context: dict[str, Any] = field(default_factory=dict)
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class ErrorEvent:
    """A detected error event."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    error_type: ErrorType = ErrorType.COMMISSION
    severity: ErrorSeverity = ErrorSeverity.MODERATE
    description: str = ""
    detected_by: str = ""               # What detected it (monitor, governance, reflex)
    expected: dict[str, Any] = field(default_factory=dict)
    actual: dict[str, Any] = field(default_factory=dict)
    correction: str | None = None       # How it was corrected
    correction_time_ms: float | None = None
    signal: ErrorSignal | None = None
    context: dict[str, Any] = field(default_factory=dict)
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class ConflictSignal:
    """Conflict monitoring signal (ACC-like)."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    conflict_level: float = 0.0         # 0-1: Level of response conflict
    competing_actions: list[str] = field(default_factory=list)  # Competing action IDs
    resolution: str | None = None       # How conflict was resolved
    resolution_time_ms: float = 0.0
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


class ErrorMonitor:
    """
    Error Monitoring system implementing ERN, post-error slowing, and conflict monitoring.

    Functions:
    1. Detect errors and generate error signals (ERN)
    2. Implement post-error slowing (adaptive)
    3. Monitor response conflict (ACC-like)
    4. Track error patterns and learning
    4. Trigger corrective mechanisms
    """

    def __init__(self, self_agent_id: str = "autonomy_core"):
        self.self_agent_id = self_agent_id
        self.error_events: list[ErrorEvent] = []
        self.error_signals: list[ErrorSignal] = []
        self.conflict_signals: list[ConflictSignal] = []

        # ERN parameters
        self.ern_base_amplitude = 0.5
        self.ern_sensitivity = 1.0
        self.ern_decay = 0.9  # Per-tick decay

        # Post-error slowing
        self.post_error_slowing = 1.0  # Multiplier for action timing (1.0 = normal)
        self.max_slowing = 2.0         # Max slowing factor
        self.slowing_decay = 0.95      # Per-tick decay toward 1.0
        self.error_count_for_slowing = 0

        # Conflict monitoring
        self.conflict_threshold = 0.6
        self.conflict_history: list[float] = []

        # Error tracking
        self.error_counts: dict[ErrorType, int] = {e: 0 for e in ErrorType}
        self.recent_errors: list[ErrorEvent] = []

        # Learning
        self.error_patterns: dict[str, int] = {}  # Pattern -> count
        self.correction_success_rate = 0.5

    def detect_error(
        self,
        error_type: ErrorType,
        severity: ErrorSeverity,
        description: str,
        expected: dict[str, Any],
        actual: dict[str, Any],
        detected_by: str = "monitor",
        context: dict[str, Any] | None = None
    ) -> ErrorEvent:
        """
        Detect an error and generate error signal (ERN).

        Args:
            error_type: Type of error
            severity: Severity level
            description: Error description
            expected: What was expected
            actual: What actually happened
            detected_by: What detected the error
            context: Additional context

        Returns:
            ErrorEvent with ERN signal
        """
        # Generate ERN-like signal
        severity_weights = {
            ErrorSeverity.MINOR: 0.3,
            ErrorSeverity.MODERATE: 0.6,
            ErrorSeverity.MAJOR: 0.8,
            ErrorSeverity.CRITICAL: 1.0
        }

        amplitude = severity_weights[severity] * self.ern_sensitivity
        amplitude = min(1.0, amplitude)

        # ERN latency: faster for more severe errors
        latency = 50.0 / max(0.1, severity_weights[severity])  # ms

        signal = ErrorSignal(
            error_type=error_type,
            severity=severity,
            amplitude=amplitude,
            latency_ms=latency,
            source=detected_by,
            context=context or {}
        )

        self.error_signals.append(signal)

        # Create error event
        error = ErrorEvent(
            error_type=error_type,
            severity=severity,
            description=description,
            detected_by=detected_by,
            expected=expected,
            actual=actual,
            signal=signal,
            context=context or {}
        )

        self.error_events.append(error)
        self.recent_errors.append(error)
        if len(self.recent_errors) > 100:
            self.recent_errors = self.recent_errors[-100:]

        self.error_counts[error_type] += 1

        # Trigger post-error slowing
        self._apply_post_error_slowing(severity)

        # Track error pattern
        pattern_key = f"{error_type.value}:{description[:30]}"
        self.error_patterns[pattern_key] = self.error_patterns.get(pattern_key, 0) + 1

        return error

    def _apply_post_error_slowing(self, severity: ErrorSeverity) -> None:
        """Apply post-error slowing adaptation."""
        severity_boost = {
            ErrorSeverity.MINOR: 1.05,
            ErrorSeverity.MODERATE: 1.15,
            ErrorSeverity.MAJOR: 1.3,
            ErrorSeverity.CRITICAL: 1.5
        }

        boost = severity_boost[severity]
        self.post_error_slowing = min(self.max_slowing, self.post_error_slowing * boost)
        self.error_count_for_slowing += 1

    def decay_post_error_slowing(self) -> None:
        """Decay post-error slowing toward baseline (call each tick)."""
        self.post_error_slowing = max(1.0, self.post_error_slowing * self.slowing_decay)

    def get_action_timing_multiplier(self) -> float:
        """Get current action timing multiplier (for post-error slowing)."""
        return self.post_error_slowing

    def detect_conflict(
        self,
        competing_actions: list[str],
        conflict_level: float | None = None,
        resolution: str | None = None,
        resolution_time_ms: float = 0.0
    ) -> ConflictSignal:
        """
        Detect response conflict (ACC-like monitoring).

        Args:
            competing_actions: List of competing action IDs
            conflict_level: Explicit conflict level (0-1), or auto-computed
            resolution: How conflict was resolved
            resolution_time_ms: Time to resolve

        Returns:
            ConflictSignal
        """
        if conflict_level is None:
            # Auto-compute based on number and similarity of competing actions
            conflict_level = min(1.0, len(competing_actions) * 0.3)

        signal = ConflictSignal(
            conflict_level=conflict_level,
            competing_actions=competing_actions,
            resolution=resolution,
            resolution_time_ms=resolution_time_ms
        )

        self.conflict_signals.append(signal)
        self.conflict_history.append(conflict_level)

        return signal

    def get_conflict_level(self) -> float:
        """Get current conflict level."""
        if not self.conflict_history:
            return 0.0
        return sum(self.conflict_history[-10:]) / min(10, len(self.conflict_history))

    def is_high_conflict(self) -> bool:
        """Check if current conflict level is high."""
        return self.get_conflict_level() > self.conflict_threshold

    def record_correction(
        self,
        error_id: str,
        correction: str,
        correction_time_ms: float,
        success: bool
    ) -> bool:
        """
        Record an error correction attempt.

        Returns:
            True if correction was successful
        """
        for error in self.error_events:
            if error.id == error_id:
                error.correction = correction
                error.correction_time_ms = correction_time_ms
                # Update correction success rate
                total = len([e for e in self.error_events if e.correction is not None])
                successful = len([e for e in self.error_events if e.correction is not None and e.correction_time_ms is not None])
                self.correction_success_rate = successful / max(1, total)
                return success
        return False

    def get_error_rate(self, window: int | None = None) -> dict[ErrorType, float]:
        """Get error rates by type."""
        w = window or 50
        recent = self.error_events[-w:]

        if not recent:
            return {e: 0.0 for e in ErrorType}

        total = len(recent)
        rates = {}
        for et in ErrorType:
            count = sum(1 for e in recent if e.error_type == et)
            rates[et] = count / total

        return rates

    def get_severity_distribution(self, window: int | None = None) -> dict[ErrorSeverity, float]:
        """Get severity distribution."""
        w = window or 50
        recent = self.error_events[-w:]

        if not recent:
            return {s: 0.0 for s in ErrorSeverity}

        total = len(recent)
        dist = {}
        for sev in ErrorSeverity:
            count = sum(1 for e in recent if e.severity == sev)
            dist[sev] = count / total

        return dist

    def get_post_error_slowing_factor(self) -> float:
        """Get current post-error slowing factor."""
        return self.post_error_slowing

    def get_ern_amplitude(self, window: int | None = None) -> float:
        """Get average ERN amplitude."""
        w = window or 20
        recent = self.error_signals[-w:]
        if not recent:
            return 0.0
        return sum(s.amplitude for s in recent) / len(recent)

    def get_most_common_errors(self, n: int = 5) -> list[tuple[str, int]]:
        """Get most common error patterns."""
        sorted_patterns = sorted(self.error_patterns.items(), key=lambda x: x[1], reverse=True)
        return sorted_patterns[:n]

    def should_engage_correction(self) -> tuple[bool, str]:
        """
        Determine if should engage active error correction mode.

        Returns:
            (should_correct, reason)
        """
        # High error rate
        recent_errors = self.error_events[-10:]
        if len(recent_errors) > 5:
            return True, "High error rate"

        # Critical errors
        critical_recent = [e for e in recent_errors if e.severity == ErrorSeverity.CRITICAL]
        if critical_recent:
            return True, "Critical error detected"

        # High conflict
        if self.is_high_conflict():
            return True, "High response conflict"

        # Repeated pattern
        common = self.get_most_common_errors(3)
        if common and common[0][1] > 3:
            return True, f"Repeated error pattern: {common[0][0]}"

        return False, "No correction needed"

    def export_state(self) -> dict:
        """Export error monitor state."""
        return {
            "self_agent_id": self.self_agent_id,
            "total_errors": len(self.error_events),
            "total_signals": len(self.error_signals),
            "total_conflicts": len(self.conflict_signals),
            "error_rates": {k.value: v for k, v in self.get_error_rate().items()},
            "severity_dist": {k.value: v for k, v in self.get_severity_distribution().items()},
            "post_error_slowing": self.post_error_slowing,
            "conflict_level": self.get_conflict_level(),
            "ern_amplitude": self.get_ern_amplitude(),
            "correction_success_rate": self.correction_success_rate,
            "common_patterns": self.get_most_common_errors(5),
            "should_correct": self.should_engage_correction()[0],
            "parameters": {
                "ern_base_amplitude": self.ern_base_amplitude,
                "ern_sensitivity": self.ern_sensitivity,
                "max_slowing": self.max_slowing,
                "conflict_threshold": self.conflict_threshold
            }
        }


# MCP Tool Interface Functions

def detect_error(error_type: str, severity: str, description: str, expected: dict[str, Any], actual: dict[str, Any]) -> dict[str, Any]:
    """
    MCP Tool: Detect an error and generate ERN signal.

    Args:
        error_type: Type of error (commission, omission, timing, precision, prediction, governance, social, metacognitive)
        severity: Severity (minor, moderate, major, critical)
        description: Error description
        expected: Expected outcome
        actual: Actual outcome

    Returns:
        ErrorEvent with ERN signal
    """
    return {
        "tool": "detect_error",
        "error_type": error_type,
        "severity": severity,
        "description": description,
        "expected": expected,
        "actual": actual,
        "status": "interface_only"
    }


def monitor_conflict(competing_actions: list[str], conflict_level: float | None = None) -> dict[str, Any]:
    """
    MCP Tool: Monitor response conflict (ACC-like).

    Args:
        competing_actions: List of competing action IDs
        conflict_level: Optional explicit conflict level (0-1)

    Returns:
        ConflictSignal
    """
    return {
        "tool": "monitor_conflict",
        "competing_actions": competing_actions,
        "conflict_level": conflict_level,
        "status": "interface_only"
    }


def get_post_error_slowing() -> dict[str, Any]:
    """
    MCP Tool: Get current post-error slowing factor.

    Returns:
        Current slowing factor and whether it's active
    """
    return {
        "tool": "get_post_error_slowing",
        "status": "interface_only"
    }