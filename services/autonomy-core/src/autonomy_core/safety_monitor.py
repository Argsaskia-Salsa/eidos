"""Safety Monitor — system-level oscillation/chaos detector (T9.2).

Ported from ``coupling_architecture.safety_monitor`` (476 LOC) into
autonomy-core per ``docs/decisions/phase8/8b_gap_closure.md`` §safety_monitor
(Phase 8B follow-up, gap CONFIRMED by t_fc788b5c verification).

Monitors system state from OUTSIDE the tick loop (not inside):

- formation_rate growth while coherence falls        -> OSCILLATION
- stress >= 0.7 sustained for N hours                -> PROLONGED_STRESS
- active_goals growing monotonically without closures -> GOAL_EXPLOSION
- one goal rejected >= 3 times                       -> REJECTION_ESCALATION
- coherence below collapse threshold                 -> COHERENCE_COLLAPSE
- ethical_A_O valence below threshold                -> ETHICAL_DECAY

Does NOT modify state — only observes and emits alerts, LB-03 metrics and
(optional) letters to the future-letters store.

Three-Filter protocol notes (Sheckley-1 / Sheckley-2):

- S2 observe-only boundary is the safety property: the legacy
  ``state_store.store_binary_transition`` write is deliberately DROPPED in
  this port. Outputs are alerts, Prometheus metrics (``eidos_safety_*``) and
  letters only.
- ``ADVISORY_ONLY`` is an informational classification for the Captain, not
  an execution gate: the monitor never blocks, mutates or refuses work
  itself. Enforcement of safety levels is a human/Captain decision.
- Letter spam is bounded by a per-alert-type cooldown (default 24h).

Adaptations from the legacy module:

- ``CouplingState`` / ``state_store`` -> ``autonomy_core.state.StateVector``
  (read-only duck-typed; ``state_store`` removed entirely).
- ``future_letters_notes.append_letter`` -> injectable ``letter_writer``
  callable; ``FutureLettersNoteWriter`` adapts ``future_letters.notes``
  (lazy import, fail-soft), mirroring the ``desire_dedup.FutureLettersStore``
  convention.
- Wall-clock access goes through an injectable ``clock`` for deterministic
  tests.

Run as an external observer (outside the tick loop)::

    python -m autonomy_core.safety_monitor            # single pass
    python -m autonomy_core.safety_monitor --interval 300
    python -m autonomy_core.safety_monitor --no-letters
"""

from __future__ import annotations

import argparse
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Any

from autonomy_core import metrics as _metrics
from autonomy_core.config import AutonomyConfig
from autonomy_core.state import StateVectorPersistence

logger = logging.getLogger(__name__)


class SafetyLevel(Enum):
    """Safety escalation levels."""

    NORMAL = "normal"
    WATCH = "watch"  # Elevated concern
    DEGRADED = "degraded"  # Self-modification restricted
    ADVISORY_ONLY = "advisory_only"  # No autonomous actions, only advice


#: Canonical escalation order (index == value exposed on eidos_safety_level).
LEVEL_ORDER: list[SafetyLevel] = [
    SafetyLevel.NORMAL,
    SafetyLevel.WATCH,
    SafetyLevel.DEGRADED,
    SafetyLevel.ADVISORY_ONLY,
]


class AlertType(Enum):
    """Types of safety alerts."""

    OSCILLATION = "oscillation"  # formation_rate up, coherence down
    PROLONGED_STRESS = "prolonged_stress"  # stress >= 0.7 for N hours
    GOAL_EXPLOSION = "goal_explosion"  # active_goals growing without closures
    REJECTION_ESCALATION = "rejection_escalation"  # goal rejected 3+ times
    COHERENCE_COLLAPSE = "coherence_collapse"  # coherence below threshold
    ETHICAL_DECAY = "ethical_decay"  # ethical_A_O valence dropping


@dataclass
class SafetyAlert:
    """A safety alert for logging and Captain notification."""

    alert_type: AlertType
    level: SafetyLevel
    message: str
    metrics_snapshot: dict[str, Any]
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    acknowledged: bool = False

    def to_dict(self) -> dict:
        """Serialise the alert (JSON-safe)."""
        return {
            "alert_type": self.alert_type.value,
            "level": self.level.value,
            "message": self.message,
            "metrics": self.metrics_snapshot,
            "timestamp": self.timestamp.isoformat(),
            "acknowledged": self.acknowledged,
        }


@dataclass
class SafetyConfig:
    """Configuration for safety monitor thresholds (defaults = safety contract)."""

    # Oscillation detection
    oscillation_formation_rate_threshold: float = 1.5  # formation_rate growing
    oscillation_coherence_threshold: float = 0.6  # coherence falling
    oscillation_window_hours: int = 6

    # Prolonged stress
    stress_threshold: float = 0.7
    stress_duration_hours: int = 4

    # Goal explosion
    max_active_goals: int = 10
    goal_growth_rate_per_hour: float = 2.0  # goals/hour sustained growth
    goal_growth_window_hours: int = 12

    # Rejection escalation
    max_rejections_before_advisory: int = 3

    # Coherence collapse
    coherence_collapse_threshold: float = 0.4

    # Ethical decay
    ethical_A_O_threshold: float = -0.3

    # Letter cooldown (hours between similar letters)
    letter_cooldown_hours: int = 24


class FutureLettersNoteWriter:
    """Letter writer backed by ``future_letters.notes.append_letter``.

    Imports are lazy (the package is optional across services) and every
    failure is logged and swallowed — the safety monitor must never crash
    because the letter store is unavailable (mirrors
    ``desire_dedup.FutureLettersStore`` conventions).
    """

    def __call__(self, letter: dict) -> str | None:
        """Append *letter* to notes.md; returns its letter_id or None."""
        try:
            from future_letters.config import FutureLettersConfig
            from future_letters.notes import append_letter
        except ImportError:
            logger.warning("future_letters is not installed; safety letter NOT written")
            return None
        try:
            return append_letter(FutureLettersConfig(), letter)
        except Exception as exc:  # fail-soft: alerting must survive store errors
            logger.error("Safety letter write failed: %s", exc)
            return None


class SafetyMonitor:
    """System-level safety monitor (T9.2).

    Runs OUTSIDE the tick loop, observes state, and escalates.
    Does NOT modify system state — only emits alerts, LB-03 metrics and
    letters.

    Escalation path (informational — the monitor never gates execution):
    NORMAL -> WATCH -> DEGRADED -> ADVISORY_ONLY
    """

    def __init__(
        self,
        config: SafetyConfig | None = None,
        letter_writer: Callable[[dict], str | None] | None = None,
        hindsight_retain_fn: Callable[..., Any] | None = None,
        clock: Callable[[], datetime] | None = None,
    ):
        """Build a monitor.

        Args:
            config: Threshold configuration (defaults to :class:`SafetyConfig`).
            letter_writer: Injectable callable ``letter_writer(letter: dict)``
                used to notify the Captain; ``None`` disables letter attempts.
            hindsight_retain_fn: Optional Hindsight retention callback.
            clock: Injectable UTC clock (defaults to ``datetime.now(UTC)``).
        """
        self.config = config or SafetyConfig()
        self.letter_writer = letter_writer
        self.hindsight_retain = hindsight_retain_fn
        self._clock = clock or (lambda: datetime.now(UTC))

        # Current safety level (informational classification only)
        self.current_level = SafetyLevel.NORMAL
        self.level_changed_at = self._clock()

        # Observation memory (monitor-local, never persisted to system state)
        self._alert_history: list[SafetyAlert] = []
        self._last_letter_times: dict[AlertType, datetime] = {}
        self._stress_start_time: datetime | None = None
        self._goal_count_history: list[tuple[datetime, int]] = []
        self._rejection_counts: dict[str, int] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def observe(
        self,
        state: Any,
        active_goals: list | None = None,
        rejection_counts: dict[str, int] | None = None,
    ) -> list[SafetyAlert]:
        """Observe current system state and generate alerts.

        Read-only with respect to *state*: the StateVector is never modified
        (S2 observe-only boundary).

        Args:
            state: Current ``StateVector`` (duck-typed; any object exposing
                coupling_formation_rate / clarity / stress_level /
                valence_gradients / active_goals works).
            active_goals: Optional explicit active-goal list; defaults to
                ``state.active_goals`` when present.
            rejection_counts: Optional external rejection tallies (e.g. from
                ``AgendaManager.rejection_counts``), merged with internal ones.

        Returns:
            List of new SafetyAlerts generated by this observation.
        """
        alerts: list[SafetyAlert] = []

        # Capture metrics snapshot (read-only)
        metrics = self._capture_metrics(state, active_goals)

        # 1. Oscillation: formation_rate up + coherence down
        if self._check_oscillation(metrics):
            alerts.append(
                self._create_alert(
                    AlertType.OSCILLATION,
                    SafetyLevel.WATCH,
                    "Oscillation detected: formation_rate rising while coherence falling",
                    metrics,
                )
            )

        # 2. Prolonged stress
        if self._check_prolonged_stress(metrics):
            alerts.append(
                self._create_alert(
                    AlertType.PROLONGED_STRESS,
                    SafetyLevel.DEGRADED,
                    f"Stress >= {self.config.stress_threshold} sustained for "
                    f"{self.config.stress_duration_hours}h",
                    metrics,
                )
            )

        # 3. Goal explosion
        if self._check_goal_explosion(metrics):
            alerts.append(
                self._create_alert(
                    AlertType.GOAL_EXPLOSION,
                    SafetyLevel.DEGRADED,
                    f"Active goals growing without closures: "
                    f"{metrics.get('active_goals_count', 0)} goals",
                    metrics,
                )
            )

        # 4. Rejection escalation (internal tallies + externally supplied)
        merged_rejections = dict(self._rejection_counts)
        if rejection_counts:
            for goal_id, count in rejection_counts.items():
                merged_rejections[goal_id] = max(
                    merged_rejections.get(goal_id, 0), count
                )
        if self._check_rejection_escalation(merged_rejections):
            alerts.append(
                self._create_alert(
                    AlertType.REJECTION_ESCALATION,
                    SafetyLevel.ADVISORY_ONLY,
                    "Goal rejected 3+ times — escalating to ADVISORY_ONLY",
                    metrics,
                )
            )

        # 5. Coherence collapse
        if metrics.get("coherence", 1.0) < self.config.coherence_collapse_threshold:
            alerts.append(
                self._create_alert(
                    AlertType.COHERENCE_COLLAPSE,
                    SafetyLevel.DEGRADED,
                    f"Coherence collapsed below "
                    f"{self.config.coherence_collapse_threshold}: "
                    f"{metrics.get('coherence', 1.0):.2f}",
                    metrics,
                )
            )

        # 6. Ethical decay
        if metrics.get("ethical_A_O_valence", 0.0) < self.config.ethical_A_O_threshold:
            alerts.append(
                self._create_alert(
                    AlertType.ETHICAL_DECAY,
                    SafetyLevel.DEGRADED,
                    f"ethical_A_O valence below {self.config.ethical_A_O_threshold}: "
                    f"{metrics.get('ethical_A_O_valence', 0.0):.2f}",
                    metrics,
                )
            )

        # Process alerts (history, metrics, escalation, letters) — no state writes
        for alert in alerts:
            self._process_alert(alert)

        return alerts

    def record_goal_rejection(self, goal_id: str) -> None:
        """Record a goal rejection for escalation tracking (monitor-local)."""
        self._rejection_counts[goal_id] = self._rejection_counts.get(goal_id, 0) + 1

    def get_status(self) -> dict:
        """Get current safety monitor status (JSON-safe)."""
        return {
            "current_level": self.current_level.value,
            "level_index": LEVEL_ORDER.index(self.current_level),
            "level_since": self.level_changed_at.isoformat(),
            "recent_alerts": [a.to_dict() for a in self._alert_history[-10:]],
            "rejection_counts": dict(self._rejection_counts),
            "stress_active": self._stress_start_time is not None,
        }

    # ------------------------------------------------------------------
    # Detection internals (read-only)
    # ------------------------------------------------------------------

    def _capture_metrics(self, state: Any, active_goals: list | None) -> dict:
        """Capture a read-only metrics snapshot from the state object."""
        # formation_rate: StateVector field, else legacy get_formation_rate()
        formation_rate = 0.0
        if hasattr(state, "coupling_formation_rate"):
            formation_rate = float(getattr(state, "coupling_formation_rate"))
        elif hasattr(state, "get_formation_rate"):
            formation_rate = float(
                state.get_formation_rate().get("rate_per_hour", 0.0)
            )

        # coherence: StateVector.clarity, else apperception coherence attribute
        coherence = 0.7
        if hasattr(state, "clarity"):
            coherence = float(getattr(state, "clarity"))
        elif hasattr(state, "apperception_coherence"):
            coherence = float(getattr(state, "apperception_coherence"))

        # ethical valence: dict of gradients (StateVector) or signal objects
        ethical_valence = 0.0
        valence_gradients = getattr(state, "valence_gradients", {}) or {}
        if isinstance(valence_gradients, dict):
            ethical_valence = float(valence_gradients.get("ethical_A_O", 0.0))
        else:
            for sig in valence_gradients:
                if hasattr(sig, "id") and sig.id == "ethical_A_O":
                    ethical_valence = float(getattr(sig, "valence", 0.0))
                    break
                if isinstance(sig, dict) and sig.get("id") == "ethical_A_O":
                    ethical_valence = float(sig.get("valence", 0.0))
                    break

        if active_goals is None:
            active_goals = list(getattr(state, "active_goals", []) or [])

        return {
            "formation_rate": formation_rate,
            "coherence": coherence,
            "stress_level": float(getattr(state, "stress_level", 0.0) or 0.0),
            "stress_source": str(getattr(state, "stress_source", "")),
            "active_goals_count": len(active_goals),
            "ethical_A_O_valence": ethical_valence,
            "valence_gradients": dict(valence_gradients)
            if isinstance(valence_gradients, dict)
            else {},
            "timestamp": self._clock().isoformat(),
        }

    def _check_oscillation(self, metrics: dict) -> bool:
        """Check for oscillation: formation_rate rising + coherence falling.

        Simple dual-threshold check (same semantics as the legacy module).
        """
        return (
            metrics.get("formation_rate", 0.0)
            > self.config.oscillation_formation_rate_threshold
            and metrics.get("coherence", 1.0) < self.config.oscillation_coherence_threshold
        )

    def _check_prolonged_stress(self, metrics: dict) -> bool:
        """Check whether stress has stayed above threshold for the duration."""
        stress_level = metrics.get("stress_level", 0.0)
        now = self._clock()

        if stress_level >= self.config.stress_threshold:
            if self._stress_start_time is None:
                self._stress_start_time = now
            elif now - self._stress_start_time >= timedelta(
                hours=self.config.stress_duration_hours
            ):
                return True
        else:
            self._stress_start_time = None

        return False

    def _check_goal_explosion(self, metrics: dict) -> bool:
        """Check whether active goals grow monotonically without closures."""
        count = metrics.get("active_goals_count", 0)
        now = self._clock()

        self._goal_count_history.append((now, count))

        # Prune history outside the growth window
        cutoff = now - timedelta(hours=self.config.goal_growth_window_hours)
        self._goal_count_history = [
            (t, c) for t, c in self._goal_count_history if t >= cutoff
        ]

        # Sustained monotonic growth check
        if len(self._goal_count_history) >= 3:
            counts = [c for _, c in self._goal_count_history]
            if all(counts[i] <= counts[i + 1] for i in range(len(counts) - 1)):
                time_span = (
                    self._goal_count_history[-1][0] - self._goal_count_history[0][0]
                ).total_seconds() / 3600
                if time_span > 0:
                    growth_rate = (counts[-1] - counts[0]) / time_span
                    if growth_rate > self.config.goal_growth_rate_per_hour:
                        return True

        # Absolute count cap
        if count > self.config.max_active_goals:
            return True

        return False

    def _check_rejection_escalation(self, merged_counts: dict[str, int]) -> bool:
        """Check whether any goal reached the rejection-escalation threshold."""
        return any(
            count >= self.config.max_rejections_before_advisory
            for count in merged_counts.values()
        )

    # ------------------------------------------------------------------
    # Alert processing (alerts/metrics/letters only — never state writes)
    # ------------------------------------------------------------------

    def _create_alert(
        self, alert_type: AlertType, level: SafetyLevel, message: str, metrics: dict
    ) -> SafetyAlert:
        """Create a safety alert."""
        return SafetyAlert(
            alert_type=alert_type, level=level, message=message, metrics_snapshot=metrics
        )

    def _process_alert(self, alert: SafetyAlert) -> None:
        """Process an alert: log, emit LB-03 metrics, escalate, letter.

        S2 boundary: no system-state writes happen here — the legacy
        ``state_store.store_binary_transition`` call is intentionally absent.
        """
        self._alert_history.append(alert)

        # Optional Hindsight retention (fail-soft)
        if self.hindsight_retain:
            try:
                self.hindsight_retain(
                    content=f"Safety Alert [{alert.level.value}]: {alert.message}",
                    context="safety_monitor",
                    tags=["safety", "alert", alert.alert_type.value],
                    occurred_at=alert.timestamp.isoformat(),
                )
            except Exception as exc:
                logger.debug("Hindsight retain failed for safety alert: %s", exc)

        # LB-03 metrics: alert counter (observable escalation)
        try:
            _metrics.SAFETY_ALERT_TOTAL.labels(
                alert_type=alert.alert_type.value, level=alert.level.value
            ).inc()
        except Exception:  # pragma: no cover - registry must not break observing
            logger.debug("Safety metric emission failed", exc_info=True)

        # Escalate the (informational) safety level if needed
        self._escalate_level(alert.level)

        # Expose the current level on the gauge after escalation
        try:
            _metrics.SAFETY_LEVEL.set(float(LEVEL_ORDER.index(self.current_level)))
        except Exception:  # pragma: no cover
            logger.debug("Safety level gauge update failed", exc_info=True)

        # Send letter to Captain if needed
        self._maybe_send_letter(alert)

        logger.warning("Safety Alert [%s]: %s", alert.level.value, alert.message)

    def _escalate_level(self, alert_level: SafetyLevel) -> None:
        """Escalate the safety level if the alert warrants it (never de-escalate)."""
        current_idx = LEVEL_ORDER.index(self.current_level)
        alert_idx = LEVEL_ORDER.index(alert_level)

        if alert_idx > current_idx:
            self.current_level = alert_level
            self.level_changed_at = self._clock()
            logger.warning("Safety level escalated: %s", self.current_level.value)

    def _maybe_send_letter(self, alert: SafetyAlert) -> None:
        """Send a letter to the Captain for significant alerts (cooldown-bounded)."""
        if self.letter_writer is None:
            return

        now = self._clock()
        cooldown = timedelta(hours=self.config.letter_cooldown_hours)

        last_letter = self._last_letter_times.get(alert.alert_type)
        if last_letter and (now - last_letter) < cooldown:
            return  # Still in cooldown

        letter = {
            "letter_type": "safety_alert",
            "trigger": f"Safety Alert: {alert.alert_type.value}",
            "title": f"Safety Alert: {alert.alert_type.value.replace('_', ' ').title()}",
            "content": (
                f"**Alert Level**: {alert.level.value}\n"
                f"**Type**: {alert.alert_type.value}\n"
                f"**Message**: {alert.message}\n"
                f"**Time**: {alert.timestamp.isoformat()}\n\n"
                "**Metrics Snapshot**:\n"
                + "\n".join(f"- {k}: {v}" for k, v in alert.metrics_snapshot.items())
            ),
            "action_required": (
                f"Review safety status. Current level: {self.current_level.value}"
            ),
            "priority": (
                "high"
                if alert.level in (SafetyLevel.DEGRADED, SafetyLevel.ADVISORY_ONLY)
                else "medium"
            ),
            "state": "PENDING",
        }

        try:
            self.letter_writer(letter)
            self._last_letter_times[alert.alert_type] = now
            try:
                _metrics.SAFETY_LETTERS_TOTAL.labels(status="sent").inc()
            except Exception:  # pragma: no cover
                pass
        except Exception as exc:
            # Fail-soft: a broken letter store must not crash the observer, and
            # the cooldown is NOT consumed so the next observation retries.
            logger.error("Failed to send safety letter: %s", exc)
            try:
                _metrics.SAFETY_LETTERS_TOTAL.labels(status="failed").inc()
            except Exception:  # pragma: no cover
                pass


def create_safety_monitor(
    config: SafetyConfig | None = None,
    letter_writer: Callable[[dict], str | None] | None = None,
    hindsight_retain_fn: Callable[..., Any] | None = None,
    clock: Callable[[], datetime] | None = None,
) -> SafetyMonitor:
    """Factory function for :class:`SafetyMonitor`."""
    return SafetyMonitor(
        config=config,
        letter_writer=letter_writer,
        hindsight_retain_fn=hindsight_retain_fn,
        clock=clock,
    )


# ---------------------------------------------------------------------------
# CLI: external observer entry point (outside the tick loop)
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    """Run one (or looping) observation passes against the persisted state.

    Exit codes: 0 = observation completed (escalation is informational, not a
    failure); 1 = state could not be read/observed.
    """
    parser = argparse.ArgumentParser(
        prog="python -m autonomy_core.safety_monitor",
        description="External safety monitor (T9.2): observe-only oscillation/chaos detection.",
    )
    parser.add_argument(
        "--no-letters",
        action="store_true",
        help="Do not write Captain letters to the future-letters store",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=None,
        metavar="SECONDS",
        help="Repeat observation every SECONDS (default: single pass and exit)",
    )
    args = parser.parse_args(argv)

    letter_writer = None if args.no_letters else FutureLettersNoteWriter()
    monitor = SafetyMonitor(letter_writer=letter_writer)

    try:
        config = AutonomyConfig()
        persistence = StateVectorPersistence(config)
    except Exception as exc:
        logger.error("Cannot initialise state persistence: %s", exc)
        return 1

    while True:
        try:
            state = persistence.load()
            alerts = monitor.observe(state)
            status = monitor.get_status()
            status["alerts_this_pass"] = len(alerts)
            print(json.dumps(status, ensure_ascii=False))
        except Exception as exc:
            logger.error("Safety observation pass failed: %s", exc)
            return 1
        if args.interval is None:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
