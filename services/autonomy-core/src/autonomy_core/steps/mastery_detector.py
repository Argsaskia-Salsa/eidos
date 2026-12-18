"""MasteryDetector — Bandura mastery experiences from goal outcomes.

Support module for :class:`LearnStep` (Epic 7.2.9 acceptance: "Acceptor
Comparator, MasteryDetector, SOUL update"). Faithful port of
``autonomous_v2/steps/mastery_detector.py``.

Mastery experiences are the strongest Bandura self-efficacy source. This
detector attributes mastery signals to PRERS axes from three sources:
1. AcceptorComparator results (predicted vs actual)
2. Git commit + test-pass signals
3. Hindsight pattern matching

Note (source parity): ``clip`` in the source defaults to [0, 1] even where
comments mention [-1, 1] — behavior is preserved 1:1 for port fidelity.
Epic 7.9 (MasteryAdapter) may rewire the application side onto the existing
``SelfEfficacyTracker``; this detector stays the attribution source.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any


def clip(value: float, min_val: float = 0.0, max_val: float = 1.0) -> float:
    """Clip a value into [min_val, max_val] (source ``types.clip`` parity)."""
    return max(min_val, min(max_val, float(value)))


@dataclass
class MasteryEvent:
    """Record of a detected mastery experience."""

    axis: str
    signal: float  # clipped [0, 1] per source clip() default
    source: str  # 'acceptor_comparison', 'git_commit', 'hindsight'
    timestamp: str
    goal_id: str | None = None
    total_error: float | None = None
    learning_rate_scale: float | None = None


class MasteryDetector:
    """Detects mastery experiences and updates SelfEfficacyState per axis."""

    # Axis keywords for attribution (source table, 1:1)
    AXIS_KEYWORDS: dict[str, list[str]] = {
        "structure": ["architecture", "module", "class", "refactor", "design", "interface"],
        "strategy": ["plan", "roadmap", "priority", "decision", "tradeoff", "strategic"],
        "risk": ["test", "validate", "verify", "audit", "security", "risk"],
        "optimization": ["optimize", "performance", "speed", "memory", "efficiency", "cache"],
        "long_term": ["roadmap", "vision", "longterm", "future", "sustainable", "maintenance"],
        "ethics": ["ethic", "value", "moral", "safety", "alignment", "responsible"],
        "values": ["value", "principle", "belief", "mission", "purpose", "meaning"],
        "human": ["user", "human", "ux", "experience", "accessibility", "empathy"],
        "protect": ["protect", "guard", "secure", "defend", "preserve", "safe"],
        "team": ["team", "collaborat", "communicat", "coordinat", "meeting", "sync"],
        "cost": ["cost", "budget", "resource", "expense", "roi", "investment"],
    }

    def __init__(self, learning_weight: float = 0.1) -> None:
        self.learning_weight = learning_weight
        self.mastery_history: list[MasteryEvent] = []

    def detect_from_acceptor_comparison(
        self,
        system_state: Any,
        acceptor_errors: dict[str, Any],
        active_goals: list[Any],
    ) -> list[MasteryEvent]:
        """Detect mastery from AcceptorComparator errors.

        Mastery = low prediction error + positive outcome, scaled by the
        learning rate (motivation). Attribution from goal name/description/motive.
        """
        events: list[MasteryEvent] = []

        for goal_id, error_data in acceptor_errors.items():
            goal = next((g for g in active_goals if getattr(g, "id", None) == goal_id), None)
            if goal is None:
                continue

            total_error = error_data.get("total_error", 1.0)
            learning_rate_scale = error_data.get("learning_rate_scale", 1.0)

            # Inverse of error = accuracy (0 to 1)
            accuracy = 1.0 - min(total_error, 1.0)
            mastery_signal = clip((accuracy * learning_rate_scale - 0.5) * 2)

            goal_text = (
                f"{getattr(goal, 'name', '')} "
                f"{getattr(goal, 'description', '')} "
                f"{getattr(goal, 'motive', '')}"
            ).lower()
            axes = self._attribute_axes(goal_text)

            for axis in axes:
                events.append(
                    MasteryEvent(
                        axis=axis,
                        signal=mastery_signal,
                        source="acceptor_comparison",
                        timestamp=datetime.now(UTC).isoformat(),
                        goal_id=goal_id,
                        total_error=total_error,
                        learning_rate_scale=learning_rate_scale,
                    )
                )

        return events

    def detect_from_git_commit(
        self, system_state: Any, commit_message: str, tests_passed: bool
    ) -> list[MasteryEvent]:
        """Detect mastery from a git commit + test results."""
        events: list[MasteryEvent] = []
        if not tests_passed:
            return events

        base_signal = 0.3
        axes = self._attribute_axes(commit_message.lower())
        for axis in axes:
            events.append(
                MasteryEvent(
                    axis=axis,
                    signal=base_signal,
                    source="git_commit_test_pass",
                    timestamp=datetime.now(UTC).isoformat(),
                )
            )
        return events

    def detect_from_hindsight_pattern(
        self, system_state: Any, pattern_match: dict[str, Any]
    ) -> list[MasteryEvent]:
        """Detect mastery from Hindsight pattern recognition (confidence >= 0.6)."""
        events: list[MasteryEvent] = []
        confidence = float(pattern_match.get("confidence", 0.0) or 0.0)
        if confidence < 0.6:
            return events

        context = str(pattern_match.get("context", "") or "")
        axes = self._attribute_axes(context)
        for axis in axes:
            events.append(
                MasteryEvent(
                    axis=axis,
                    signal=clip(confidence * 0.5),
                    source="hindsight_pattern",
                    timestamp=datetime.now(UTC).isoformat(),
                )
            )
        return events

    def _attribute_axes(self, text: str) -> list[str]:
        """Attribute text to relevant axes by keyword; default 'structure'."""
        axes = [
            axis
            for axis, keywords in self.AXIS_KEYWORDS.items()
            if any(kw in text for kw in keywords)
        ]
        return axes if axes else ["structure"]

    def apply_mastery_events(self, system_state: Any, events: list[MasteryEvent]) -> None:
        """Apply mastery events to ``system_state.self_efficacy``.

        eidos guard: ``self_efficacy`` is Optional on SystemState — events
        are recorded in history regardless, and applied only when the state
        carries a SelfEfficacyState with an ``update`` method.
        """
        efficacy = getattr(system_state, "self_efficacy", None)
        update = getattr(efficacy, "update", None)
        for event in events:
            if callable(update):
                try:
                    update(event.axis, event.signal, self.learning_weight)
                except Exception:
                    pass  # axis-update failures never break the learn step
            self.mastery_history.append(event)

    def get_mastery_summary(self, system_state: Any) -> dict[str, Any]:
        """Summary of the current self-efficacy state + history counts."""
        efficacy = getattr(system_state, "self_efficacy", None)
        to_dict = getattr(efficacy, "to_dict", None)
        return {
            "current_efficacy": to_dict() if callable(to_dict) else {},
            "recent_events": len(self.mastery_history),
            "total_events": len(self.mastery_history),
        }


def create_mastery_detector(learning_weight: float = 0.1) -> MasteryDetector:
    """Factory function (source API parity)."""
    return MasteryDetector(learning_weight=learning_weight)


__all__ = ["MasteryDetector", "MasteryEvent", "create_mastery_detector", "clip"]