"""Idle-hours tracking for canonical couplings — GAP1-P0-2.

Source: phase1_gap_report_desire.md §8 ("Ethical_A_O Idle Tracking"):

    - [ ] Add ``ethical_A_O_idle_hours`` tracking in autonomy-core
          (increment each tick when ethical_A_O not fired)
    - [ ] Add ``strategic_A_W_idle_hours`` for symmetry

Before this module neither idle clock was incremented anywhere in
production code (``SystemState.ethical_A_O_idle_hours`` stayed at its
construction default), so the teleological ethical-idle goals
(:mod:`autonomy_core.goal`) could never fire from live ticks.

Design
------
Event-driven rather than per-tick incrementing: the tracker accumulates
wall-clock hours since the last update and resets a motive's clock when a
*firing signal* for that motive arrives (e.g. the motive step selects it as
leading motive). This is equivalent to "increment each tick when not fired"
but immune to tick-count drift and directly testable with an injected clock.

The tracker is owned by :class:`autonomy_core.core.AutonomyCore` and updated
once per tick; results are written to both the transient ``SystemState`` and
the persisted ``StateVector`` (``ethical_A_O_idle_hours`` /
``strategic_A_W_idle_hours``).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any

# Canonical coupling/motive ids whose idle hours are tracked (GAP1-P0-2).
TRACKED_MOTIVES: tuple[str, ...] = ("ethical_A_O", "strategic_A_W")


class IdleHoursTracker:
    """Tracks per-motive idle hours for the canonical couplings.

    Usage::

        tracker = IdleHoursTracker()
        ...  # each tick, after the motive step:
        idle = tracker.update(fired={leading_motive})
        state.ethical_A_O_idle_hours = idle["ethical_A_O"]
        state.strategic_A_W_idle_hours = idle["strategic_A_W"]
    """

    def __init__(self, now_fn: Callable[[], datetime] | None = None) -> None:
        """Args:
            now_fn: injectable clock returning aware datetimes (test seam).
                Defaults to ``datetime.now(UTC)``.
        """
        self._now = now_fn or (lambda: datetime.now(UTC))
        self._last_update: datetime = self._ensure_aware(self._now())
        self._idle_hours: dict[str, float] = dict.fromkeys(TRACKED_MOTIVES, 0.0)
        self._last_fired: dict[str, datetime] = {}

    @staticmethod
    def _ensure_aware(dt: datetime) -> datetime:
        """Normalize naive datetimes to UTC so subtraction never raises."""
        if dt.tzinfo is None:
            return dt.replace(tzinfo=UTC)
        return dt

    def update(
        self, fired: Iterable[str] | None = None, now: datetime | None = None
    ) -> dict[str, float]:
        """Advance all tracked clocks; reset the ones in ``fired``.

        Args:
            fired: motive ids that fired since the last update (e.g. the
                leading motive selected this tick). ``None``/empty means
                nothing fired — every tracked clock accumulates.
            now: current time (test seam); defaults to the injected clock.

        Returns:
            ``{motive: idle_hours}`` — monotonic since last firing, in
            hours. Motives not in :data:`TRACKED_MOTIVES` are ignored.
        """
        now = self._ensure_aware(now if now is not None else self._now())
        elapsed_hours = max(0.0, (now - self._last_update).total_seconds() / 3600.0)
        fired_set = set(fired or ())
        for motive in TRACKED_MOTIVES:
            if motive in fired_set:
                self._last_fired[motive] = now
                self._idle_hours[motive] = 0.0
            else:
                self._idle_hours[motive] += elapsed_hours
        self._last_update = now
        return dict(self._idle_hours)

    def idle_hours(self, motive: str) -> float:
        """Current idle hours for ``motive`` (0.0 when untracked/unknown)."""
        return self._idle_hours.get(motive, 0.0)

    def reset(self, motive: str, now: datetime | None = None) -> None:
        """Force-reset one motive's idle clock (e.g. explicit re-engagement)."""
        if motive not in self._idle_hours:
            return
        now = self._ensure_aware(now if now is not None else self._now())
        self._last_fired[motive] = now
        self._idle_hours[motive] = 0.0

    def seed(self, idle_hours: dict[str, Any], now: datetime | None = None) -> None:
        """Restore persisted idle clocks after a process restart.

        Sets the tracked clocks from persisted values WITHOUT marking the
        motives as fired, and rebases ``_last_update`` to ``now`` so the
        first :meth:`update` after seeding only accumulates fresh elapsed
        time. Unknown motives and non-numeric (corrupt) entries are ignored.
        """
        for motive, hours in idle_hours.items():
            if motive in self._idle_hours:
                try:
                    self._idle_hours[motive] = max(0.0, float(hours))
                except (TypeError, ValueError):
                    continue
        self._last_update = self._ensure_aware(
            now if now is not None else self._now()
        )

    def last_fired(self, motive: str) -> datetime | None:
        """Timestamp of the last firing signal for ``motive``, if any."""
        return self._last_fired.get(motive)

    def snapshot(self) -> dict[str, Any]:
        """Observability snapshot of idle state (tick result / logs)."""
        return {
            "idle_hours": dict(self._idle_hours),
            "last_fired": {
                m: ts.isoformat() for m, ts in self._last_fired.items()
            },
        }
