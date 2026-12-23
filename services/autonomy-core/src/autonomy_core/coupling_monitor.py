#!/usr/bin/env python3
"""
Coupling Monitor — formation tracking, valence gradients, stress signals
(Phase 4.13).

PHASE4_KANBAN.md §4.13.1-4.13.4: tracks formation rate, valence gradients
and stress signals per coupling, and resolves which coupling should lead
the MOTIVE step (G1 §4 StateVector contract — wired by Phase 4.15.8 via
``get_leading_coupling()``).

Core formulas (PHASE4_KANBAN.md §4.13.4, acceptance G4):

    priority = formation_rate x |valence| x (1 - stress)

* ``formation_rate`` — formation events per hour over a rolling window
  (default 24 h, legacy ``FORMATION_WINDOW_HOURS``).
* ``valence`` — EWMA of recorded valences (clamped to [-1, 1]);
  ``valence_gradient`` = slope across the recent valence history window.
* ``stress`` — aggregated from per-channel levels (A_W / A_O / A_A) using
  the Phase 4.6 priority resolution A_A > A_W > A_O: the level of the
  highest-priority non-zero channel. Levels are clamped to [0, 1].

Formation health bands derive from ``thresholds.yaml``
``formation_thresholds`` (G1 §1 single source):

    rate < critical (0.1)              → "critical"  (collapse imminent)
    critical ≤ rate < warning (0.5)    → "warning"   (atrophy warning)
    warning ≤ rate < healthy (1.0)     → "stable"    (derived middle band)
    rate ≥ healthy (1.0)               → "healthy"

This module is creation-agnostic: couplings are usually created by
:class:`autonomy_core.coupling_factory.CouplingFactory` and registered via
``register_coupling()``, but any string id works (stress-only records are
allowed — stress can arrive before the first formation event).
"""

from __future__ import annotations

import logging
import math
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from autonomy_core.stress import (
    CHANNEL_PRIORITY,
    STRESS_CHANNELS,
)

logger = logging.getLogger(__name__)

# Rolling window for formation rate calculation (legacy coupling-architecture
# constant; overridable per constructor call).
FORMATION_WINDOW_HOURS = 24.0

# Valence smoothing / gradient defaults.
DEFAULT_VALENCE_ALPHA = 0.3  # EWMA smoothing factor for valence
DEFAULT_GRADIENT_WINDOW = 8  # samples used for the valence gradient
DEFAULT_MAX_EVENTS = 1000  # rolling formation-event buffer per coupling

# PRERS producer thresholds (card t_42ee6cb3): the granger analysis needs a
# minimum per-coupling history to be statistically meaningful, and the
# adaptation dip detection needs enough events to form sub-window rates.
_GRANGER_MIN_EVENTS = 8
_GRANGER_BUCKETS = 6
_ADAPTATION_MIN_EVENTS = 6
_ADAPTATION_SUBWINDOWS = 6

# Formation health bands derived from thresholds.yaml ``formation_thresholds``
# (keys: critical=0.1, warning=0.5, healthy=1.0). Fallback mirrors used when
# no config is available; the YAML section is the single source (G1 §1).
_DEFAULT_FORMATION_THRESHOLDS: dict[str, float] = {
    "critical": 0.1,
    "warning": 0.5,
    "healthy": 1.0,
}

HEALTH_CRITICAL = "critical"
HEALTH_WARNING = "warning"
HEALTH_STABLE = "stable"
HEALTH_HEALTHY = "healthy"


@dataclass(frozen=True)
class CouplingState:
    """Snapshot of one coupling's tracked state.

    Attributes:
        coupling_id: Identifier of the coupling.
        kind: Coupling kind (tool/social/identity/epistemic) when known
            via ``register_coupling()``, else ``None``.
        formation_rate: Formation events per hour within the rolling window.
        formation_count: Total formation events ever recorded for this
            coupling (bounded by the event buffer).
        valence: Current EWMA valence in [-1, 1].
        valence_gradient: Slope across the recent valence history window
            (0.0 when fewer than two samples).
        stress: Aggregated stress level in [0, 1] — the level of the
            highest-priority non-zero channel (A_A > A_W > A_O).
        stress_channels: Per-channel levels {A_W/A_O/A_A: level}.
        priority: ``formation_rate x |valence| x (1 - stress)``.
        health: Formation health band ("critical"/"warning"/"stable"/"healthy").
        last_formation: Unix timestamp of the most recent formation event,
            or ``None`` when the coupling never formed.
    """

    coupling_id: str
    kind: str | None
    formation_rate: float
    formation_count: int
    valence: float
    valence_gradient: float
    stress: float
    stress_channels: dict[str, float]
    priority: float
    health: str
    last_formation: float | None = None


@dataclass
class _CouplingRecord:
    """Internal mutable per-coupling tracking state."""

    kind: str | None = None
    events: deque[float] = field(default_factory=deque)
    valence_ewma: float | None = None
    valence_history: deque[float] = field(default_factory=deque)
    valence_gradient: float = 0.0
    stress_channels: dict[str, float] = field(default_factory=dict)
    formation_count: int = 0
    last_formation: float | None = None


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


class CouplingMonitor:
    """Tracks formation rate, valence gradients and stress per coupling.

    Feeds the MOTIVE step (G1 §4) via :meth:`get_leading_coupling`; the
    leading coupling is the one with the highest priority
    ``formation_rate x |valence| x (1 - stress)``.

    Args:
        config: ``AutonomyConfig`` (or any object with ``load_thresholds()``,
            or a raw dict of thresholds sections). ``None`` → try
            ``AutonomyConfig()`` lazily, then fall back to built-in mirror
            defaults for ``formation_thresholds``.
        window_hours: Rolling window for formation rate (default 24 h).
        clock: Callable returning the current unix timestamp (injectable for
            deterministic tests). Defaults to ``time.time``.
        valence_alpha: EWMA smoothing factor for valence, in (0, 1].
        gradient_window: Number of recent valence samples used for the
            gradient slope.
        max_events: Rolling buffer size for formation events per coupling.
    """

    def __init__(
        self,
        config: Any | None = None,
        *,
        window_hours: float = FORMATION_WINDOW_HOURS,
        clock: Callable[[], float] | None = None,
        valence_alpha: float = DEFAULT_VALENCE_ALPHA,
        gradient_window: int = DEFAULT_GRADIENT_WINDOW,
        max_events: int = DEFAULT_MAX_EVENTS,
    ) -> None:
        if window_hours <= 0:
            raise ValueError(f"window_hours must be positive, got {window_hours!r}")
        if not (0 < valence_alpha <= 1):
            raise ValueError(f"valence_alpha must be in (0, 1], got {valence_alpha!r}")
        if gradient_window < 2:
            raise ValueError(
                f"gradient_window must be >= 2, got {gradient_window!r}"
            )
        if max_events < 1:
            raise ValueError(f"max_events must be >= 1, got {max_events!r}")

        self.config = config
        self.window_hours = float(window_hours)
        self._clock = clock or time.time
        self.valence_alpha = float(valence_alpha)
        self.gradient_window = int(gradient_window)
        self._records: dict[str, _CouplingRecord] = {}
        self._max_events = int(max_events)

    # ------------------------------------------------------------------
    # Config resolution
    # ------------------------------------------------------------------

    def _thresholds_section(self) -> dict[str, Any]:
        """Return ``formation_thresholds`` from config (best effort)."""
        cfg = self.config
        if cfg is None:
            try:
                from autonomy_core.config import AutonomyConfig

                cfg = AutonomyConfig()
            except Exception as exc:  # pragma: no cover - standalone fallback
                logger.debug("CouplingMonitor: no config available (%s); "
                             "using built-in defaults", exc)
                cfg = None
        if cfg is None:
            return {}
        if isinstance(cfg, dict):
            section = cfg.get("formation_thresholds")
            return section if isinstance(section, dict) else {}
        loader = getattr(cfg, "load_thresholds", None)
        if callable(loader):
            try:
                section = (loader() or {}).get("formation_thresholds")
                return section if isinstance(section, dict) else {}
            except Exception as exc:  # pragma: no cover - fail-soft
                logger.debug("CouplingMonitor: load_thresholds failed (%s)", exc)
                return {}
        return {}

    def _formation_threshold(self, key: str) -> float:
        section = self._thresholds_section()
        value = section.get(key, _DEFAULT_FORMATION_THRESHOLDS[key])
        try:
            return float(value)
        except (TypeError, ValueError):
            return _DEFAULT_FORMATION_THRESHOLDS[key]

    # ------------------------------------------------------------------
    # Recording
    # ------------------------------------------------------------------

    def register_coupling(self, coupling_id: str, kind: str | None = None) -> None:
        """Pre-register a coupling (e.g. created by CouplingFactory).

        Idempotent; re-registering the same id never resets tracked state.
        ``kind`` is recorded when provided (used by ``CouplingState.kind``).
        """
        if not isinstance(coupling_id, str) or not coupling_id:
            raise ValueError(
                f"coupling_id must be a non-empty string, got {coupling_id!r}"
            )
        record = self._records.get(coupling_id)
        if record is None:
            record = _CouplingRecord()
            self._records[coupling_id] = record
        if kind is not None:
            record.kind = str(kind)

    def _get_or_create(self, coupling_id: str) -> _CouplingRecord:
        if not isinstance(coupling_id, str) or not coupling_id:
            raise ValueError(
                f"coupling_id must be a non-empty string, got {coupling_id!r}"
            )
        record = self._records.get(coupling_id)
        if record is None:
            record = _CouplingRecord()
            self._records[coupling_id] = record
        return record

    def record_formation(
        self,
        coupling_id: str,
        valence: float,
        timestamp: float | None = None,
    ) -> None:
        """Record a formation event for ``coupling_id`` with observed valence.

        Args:
            coupling_id: Target coupling (auto-created when unknown).
            valence: Observed valence, clamped to [-1, 1].
            timestamp: Unix timestamp of the event (default: ``clock()``).

        Raises:
            ValueError: On invalid coupling_id or non-finite valence.
        """
        record = self._get_or_create(coupling_id)
        try:
            valence_value = float(valence)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"valence must be numeric for coupling {coupling_id!r}, "
                f"got {valence!r}"
            ) from exc
        if not math.isfinite(valence_value):
            raise ValueError(
                f"valence must be finite for coupling {coupling_id!r}, "
                f"got {valence!r}"
            )
        clamped = _clamp(valence_value, -1.0, 1.0)
        if clamped != valence_value:
            logger.warning(
                "CouplingMonitor: valence %r clamped to %r for %r",
                valence_value,
                clamped,
                coupling_id,
            )

        ts = float(timestamp) if timestamp is not None else float(self._clock())

        # Rolling event buffer (bounded).
        record.events.append(ts)
        while len(record.events) > self._max_events:
            record.events.popleft()

        # Valence EWMA + gradient history.
        if record.valence_ewma is None:
            record.valence_ewma = clamped
        else:
            record.valence_ewma = (
                self.valence_alpha * clamped
                + (1.0 - self.valence_alpha) * record.valence_ewma
            )
        record.valence_history.append(clamped)
        while len(record.valence_history) > self.gradient_window:
            record.valence_history.popleft()
        record.valence_gradient = self._compute_gradient(record.valence_history)

        record.formation_count += 1
        record.last_formation = ts

    def record_stress(
        self, coupling_id: str, channel: str, level: float
    ) -> None:
        """Record a stress signal for ``coupling_id`` on channel ``channel``.

        Args:
            coupling_id: Target coupling (auto-created when unknown — stress
                can arrive before the first formation event).
            channel: One of the 3 stress channels (A_W / A_O / A_A, G1 §5).
            level: Stress level in [0, 1]; out-of-range values are clamped.

        Raises:
            ValueError: On invalid coupling_id, unknown channel, or
                non-numeric/non-finite level.
        """
        record = self._get_or_create(coupling_id)
        if channel not in STRESS_CHANNELS:
            raise ValueError(
                f"Unknown stress channel {channel!r} for coupling "
                f"{coupling_id!r}. Valid channels: {sorted(STRESS_CHANNELS)}"
            )
        try:
            level_value = float(level)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"stress level must be numeric for coupling {coupling_id!r}, "
                f"got {level!r}"
            ) from exc
        if not math.isfinite(level_value):
            raise ValueError(
                f"stress level must be finite for coupling {coupling_id!r}, "
                f"got {level!r}"
            )
        clamped = _clamp(level_value, 0.0, 1.0)
        if clamped != level_value:
            logger.warning(
                "CouplingMonitor: stress level %r clamped to %r for %r/%s",
                level_value,
                clamped,
                coupling_id,
                channel,
            )
        record.stress_channels[channel] = clamped

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    @staticmethod
    def _compute_gradient(history: deque[float]) -> float:
        """Slope across the recent valence history (mean consecutive delta)."""
        if len(history) < 2:
            return 0.0
        first = history[0]
        last = history[-1]
        return (last - first) / (len(history) - 1)

    def _events_in_window(
        self, record: _CouplingRecord, now: float, window: float | None = None
    ) -> list[float]:
        effective = self.window_hours if window is None else window
        cutoff = now - effective * 3600.0
        return [ts for ts in record.events if ts >= cutoff]

    @staticmethod
    def _resolve_window(window_hours: float | None) -> float | None:
        if window_hours is None:
            return None
        if window_hours <= 0:
            raise ValueError(f"window_hours must be positive, got {window_hours!r}")
        return float(window_hours)

    def get_coupling_formation_rate(
        self, coupling_id: str, window_hours: float | None = None
    ) -> float:
        """Per-coupling formation rate (events/hour) over the rolling window.

        0.0 for unknown couplings or when the window is empty.
        """
        window = self._resolve_window(window_hours) or self.window_hours
        now = float(self._clock())
        record = self._records.get(coupling_id)
        if record is None:
            return 0.0
        return len(self._events_in_window(record, now, window)) / window

    def get_formation_rate(self, window_hours: float | None = None) -> dict[str, Any]:
        """Aggregate formation statistics across all couplings.

        Legacy-compatible dict — consumed by
        ``teleological_persistence._get_system_state()``:

        - ``count``: formation events in the window (all couplings)
        - ``rate_per_hour``: count / window hours
        - ``idle_hours``: hours since the most recent in-window formation
          event; 0.0 when no events are in the window (empty-monitor
          contract pinned by test_teleological_persistence)
        - ``is_atrophying``: True when rate < critical threshold AND idle
          > 1 h (legacy topology-atrophy heuristic)
        """
        window = self._resolve_window(window_hours) or self.window_hours
        now = float(self._clock())
        total = 0
        latest: float | None = None
        for record in self._records.values():
            in_window = self._events_in_window(record, now, window)
            total += len(in_window)
            if in_window:
                most_recent = max(in_window)
                if latest is None or most_recent > latest:
                    latest = most_recent
        rate = total / window
        idle_hours = 0.0 if latest is None else (now - latest) / 3600.0
        critical = self._formation_threshold("critical")
        return {
            "count": total,
            "rate_per_hour": rate,
            "idle_hours": idle_hours,
            "is_atrophying": rate < critical and idle_hours > 1.0,
        }

    def get_stress(self, coupling_id: str) -> float:
        """Aggregated stress for a coupling (A_A > A_W > A_O priority).

        The level of the highest-priority non-zero channel; 0.0 when the
        coupling is unknown or all channels are zero.
        """
        record = self._records.get(coupling_id)
        if record is None:
            return 0.0
        return self._aggregate_stress(record.stress_channels)

    @staticmethod
    def _aggregate_stress(channels: dict[str, float]) -> float:
        for channel in CHANNEL_PRIORITY:  # A_A > A_W > A_O (Phase 4.6)
            level = channels.get(channel, 0.0)
            if level > 0.0:
                return level
        return 0.0

    def priority_score(self, coupling_id: str) -> float:
        """Priority resolution: ``formation_rate x |valence| x (1 - stress)``.

        Returns 0.0 for unknown couplings (no tracked state → never leads).
        """
        record = self._records.get(coupling_id)
        if record is None:
            return 0.0
        rate = self.get_coupling_formation_rate(coupling_id)
        valence = abs(record.valence_ewma) if record.valence_ewma is not None else 0.0
        stress = self._aggregate_stress(record.stress_channels)
        return rate * valence * (1.0 - stress)

    def get_state(self, coupling_id: str) -> CouplingState | None:
        """Snapshot state for one coupling, or ``None`` when unknown."""
        record = self._records.get(coupling_id)
        if record is None:
            return None
        return self._build_state(coupling_id, record)

    def _build_state(self, coupling_id: str, record: _CouplingRecord) -> CouplingState:
        now = float(self._clock())
        rate = len(self._events_in_window(record, now)) / self.window_hours
        valence = record.valence_ewma if record.valence_ewma is not None else 0.0
        stress = self._aggregate_stress(record.stress_channels)
        priority = rate * abs(valence) * (1.0 - stress)
        return CouplingState(
            coupling_id=coupling_id,
            kind=record.kind,
            formation_rate=rate,
            formation_count=record.formation_count,
            valence=valence,
            valence_gradient=record.valence_gradient,
            stress=stress,
            stress_channels=dict(record.stress_channels),
            priority=priority,
            health=self.classify_formation(rate),
            last_formation=record.last_formation,
        )

    def rank_couplings(self) -> list[tuple[str, float]]:
        """All couplings as (id, priority), highest priority first.

        Deterministic tie-break: higher formation rate, then higher valence,
        then coupling id ascending.
        """
        now = float(self._clock())
        scored: list[tuple[str, float, float, float, str]] = []
        for coupling_id, record in self._records.items():
            rate = len(self._events_in_window(record, now)) / self.window_hours
            valence = record.valence_ewma if record.valence_ewma is not None else 0.0
            stress = self._aggregate_stress(record.stress_channels)
            priority = rate * abs(valence) * (1.0 - stress)
            scored.append(
                (coupling_id, priority, rate, abs(valence), coupling_id)
            )
        scored.sort(key=lambda item: (-item[1], -item[2], -item[3], item[4]))
        return [(coupling_id, priority) for coupling_id, priority, *_ in scored]

    def get_leading_coupling(self) -> CouplingState | None:
        """The coupling that should lead the MOTIVE step (G1 §4).

        Highest priority = ``formation_rate x |valence| x (1 - stress)``
        (PHASE4_KANBAN.md §4.13.3-4.13.4). Deterministic tie-break via
        ``rank_couplings``. ``None`` when no couplings are tracked.
        """
        ranking = self.rank_couplings()
        if not ranking:
            return None
        top_id = ranking[0][0]
        record = self._records[top_id]
        return self._build_state(top_id, record)

    def classify_formation(self, rate: float) -> str:
        """Map a formation rate to a health band (thresholds.yaml, G1 §1).

        Bands: ``rate < critical`` → "critical"; ``critical ≤ rate <
        warning`` → "warning"; ``warning ≤ rate < healthy`` → "stable"
        (derived middle band); ``rate ≥ healthy`` → "healthy".
        """
        critical = self._formation_threshold("critical")
        warning = self._formation_threshold("warning")
        healthy = self._formation_threshold("healthy")
        try:
            rate_value = float(rate)
        except (TypeError, ValueError):
            return HEALTH_CRITICAL
        if rate_value >= healthy:
            return HEALTH_HEALTHY
        if rate_value >= warning:
            return HEALTH_STABLE
        if rate_value >= critical:
            return HEALTH_WARNING
        return HEALTH_CRITICAL

    # ------------------------------------------------------------------
    # Integration helpers
    # ------------------------------------------------------------------

    def sync_to_state_vector(self, state_vector: Any) -> None:
        """Write tracked coupling state into a StateVector (G1 §4).

        Sets ``coupling_formation_rate`` (aggregate rate across couplings)
        and ``active_couplings`` ({coupling_id: priority} for every coupling
        with priority > 0). Fields are assigned only when present, so test
        doubles and older StateVector shapes stay compatible.
        """
        aggregate = self.get_formation_rate()["rate_per_hour"]
        if hasattr(state_vector, "coupling_formation_rate"):
            state_vector.coupling_formation_rate = aggregate
        if hasattr(state_vector, "active_couplings"):
            state_vector.active_couplings = {
                coupling_id: priority
                for coupling_id, priority in self.rank_couplings()
                if priority > 0.0
            }

    def snapshot(self) -> dict[str, Any]:
        """Observability snapshot: per-coupling states + aggregate metrics."""
        states = {
            coupling_id: self._build_state(coupling_id, record)
            for coupling_id, record in self._records.items()
        }
        leading = self.get_leading_coupling()
        return {
            "couplings": states,
            "aggregate_formation_rate": self.get_formation_rate()["rate_per_hour"],
            "leading_coupling_id": leading.coupling_id if leading else None,
            "tracked_count": len(self._records),
            "window_hours": self.window_hours,
        }

    # ---------------------------------------------------------- PRERS metrics

    def prers_metrics(self) -> dict[str, dict[str, float] | None]:
        """PRERS item-bank metrics from the formation-event timeline.

        Card t_42ee6cb3 (P1): honest producers for the item-bank metrics
        whose data this component already tracks. Each entry is a dict of
        measured constraint stems, or ``None`` when the tracked history is
        too thin to measure the concept — absent is never fabricated as
        zero.

        Returns:
            Keys ``identity_tracking`` (PRER1_03), ``transition_cycles``
            (PRER4_02), ``granger_causality`` (PRER9_03) and
            ``adaptation_speed`` (PRER10_03).
        """
        now = float(self._clock())
        return {
            "identity_tracking": self._prers_identity_tracking(now),
            "transition_cycles": self._prers_transition_cycles(),
            "granger_causality": self._prers_granger_causality(),
            "adaptation_speed": self._prers_adaptation_speed(),
        }

    def _prers_identity_tracking(self, now: float) -> dict[str, float] | None:
        """Identity continuity across the rolling formation window (PRER1_03).

        Continuity = share of couplings observed inside the rolling window
        that also carry pre-window formation history — their identity
        persisted across the window boundary instead of appearing new.
        ``formation_count`` counts every formation ever recorded (the event
        deque is trimmed but the counter is not), so the pre-window count is
        exact. None when no coupling was observed inside the window.

        Returns stem ``continuity`` to match the item-bank constraint
        ``min_continuity`` (PRER1_03 scoring key).
        """
        window_start = now - self.window_hours * 3600.0
        observed = 0
        continued = 0
        for record in self._records.values():
            in_window = sum(1 for ts in record.events if ts >= window_start)
            if in_window == 0:
                continue
            observed += 1
            if record.formation_count > in_window:
                continued += 1
        if observed == 0:
            return None
        return {"continuity": continued / observed}

    def _prers_transition_cycles(self) -> dict[str, float] | None:
        """Revisit cycles in the merged formation timeline (PRER4_02).

        A cycle is a return to a coupling after at least one formation of a
        DIFFERENT coupling — a genuine state-transition cycle, NOT the tick
        rate (the bank's metric name deliberately is not the autonomy tick
        count). ``cycles_per_hour`` extrapolates the cycle count over the
        observed timeline span. A measured zero (timeline observed, no
        cycles) is reported as ``0.0``; an empty or degenerate timeline is
        absent (``None``).
        """
        timeline: list[tuple[float, str]] = []
        for cid, record in self._records.items():
            timeline.extend((ts, cid) for ts in record.events)
        if len(timeline) < 2:
            return None
        timeline.sort(key=lambda item: item[0])
        last_seen: dict[str, int] = {}
        cycles = 0
        for idx, (_ts, cid) in enumerate(timeline):
            prev = last_seen.get(cid)
            if prev is not None and any(
                timeline[k][1] != cid for k in range(prev + 1, idx)
            ):
                cycles += 1
            last_seen[cid] = idx
        if cycles == 0:
            return {"cycles_per_hour": 0.0}
        span_hours = (timeline[-1][0] - timeline[0][0]) / 3600.0
        if span_hours <= 0.0:
            return None
        return {"cycles_per_hour": cycles / span_hours}

    def _prers_granger_causality(self) -> dict[str, float] | None:
        """Granger-causality F statistic between coupling formation series.

        PRER9_03 ("does coupling A's formation predict coupling B's?"). The
        formation timeline of the two most active couplings (each with at
        least ``_GRANGER_MIN_EVENTS`` events) is binned into
        ``_GRANGER_BUCKETS`` equal-width buckets; a lag-1 restricted
        autoregression of the target series (y ~ y_lag) is compared against
        the full model (+ x_lag) via an F(1, n-3) statistic. None when
        fewer than two couplings carry enough history, the span is
        degenerate, the driver series is constant, or the full model fits
        perfectly (undefined F) — never a fabricated statistic.
        """
        candidates = [
            (cid, sorted(record.events))
            for cid, record in self._records.items()
            if len(record.events) >= _GRANGER_MIN_EVENTS
        ]
        if len(candidates) < 2:
            return None
        candidates.sort(key=lambda item: len(item[1]), reverse=True)
        _cid_a, events_a = candidates[0]
        _cid_b, events_b = candidates[1]
        lo = min(events_a[0], events_b[0])
        hi = max(events_a[-1], events_b[-1])
        if hi <= lo:
            return None
        buckets = _GRANGER_BUCKETS
        width = (hi - lo) / buckets
        x = [
            sum(1 for ts in events_a if lo + k * width <= ts < lo + (k + 1) * width)
            for k in range(buckets)
        ]
        y = [
            sum(1 for ts in events_b if lo + k * width <= ts < lo + (k + 1) * width)
            for k in range(buckets)
        ]
        n = buckets - 1
        y_dep = [float(v) for v in y[1:]]
        y_lag = [float(v) for v in y[:-1]]
        x_lag = [float(v) for v in x[:-1]]
        if all(v == 0 for v in x_lag):
            return None  # no driver variance — causality untestable
        rss_restricted = _ols_rss(y_dep, [y_lag])
        rss_full = _ols_rss(y_dep, [y_lag, x_lag])
        if rss_restricted is None or rss_full is None or rss_full <= 0.0:
            return None
        df_resid = n - 3
        if df_resid <= 0:
            return None
        f_stat = (rss_restricted - rss_full) / (rss_full / df_resid)
        if not math.isfinite(f_stat) or f_stat < 0.0:
            return None
        return {"f_statistic": f_stat}

    def _prers_adaptation_speed(self) -> dict[str, float] | None:
        """Recovery time to baseline formation rate after a dip (PRER10_03).

        The observed timeline span is split into ``_ADAPTATION_SUBWINDOWS``
        equal sub-windows; the median sub-window rate is the baseline. The
        deepest contiguous run of sub-windows below half the baseline is the
        distribution shift; recovery is the first sub-window after the dip
        whose rate returns to the baseline. ``recovery_hours`` runs from the
        dip start to the end of that recovery sub-window. None when the
        history is too short, the baseline is zero, no dip is observed, or
        recovery has not occurred within the observed span.
        """
        timeline: list[float] = []
        for record in self._records.values():
            timeline.extend(record.events)
        if len(timeline) < _ADAPTATION_MIN_EVENTS:
            return None
        timeline.sort()
        lo, hi = timeline[0], timeline[-1]
        span_hours = (hi - lo) / 3600.0
        if span_hours <= 0.0:
            return None
        k = _ADAPTATION_SUBWINDOWS
        width = span_hours / k
        rates = [0.0] * k
        for ts in timeline:
            idx = min(k - 1, int((ts - lo) / (width * 3600.0)))
            rates[idx] += 1.0
        rates = [rate / width for rate in rates]  # events per hour per sub-window
        ordered = sorted(rates)
        baseline = ordered[len(ordered) // 2]
        if baseline <= 0.0:
            return None
        dip_threshold = 0.5 * baseline
        # Deepest contiguous run of sub-windows below the dip threshold.
        best_start: int | None = None
        best_end: int | None = None
        best_len = 0
        run_start: int | None = None
        for idx, rate in enumerate(rates):
            if rate < dip_threshold:
                if run_start is None:
                    run_start = idx
            else:
                if run_start is not None:
                    run_len = idx - run_start
                    if run_len > best_len:
                        best_len, best_start, best_end = run_len, run_start, idx - 1
                    run_start = None
        if run_start is not None:
            run_len = k - run_start
            if run_len > best_len:
                best_len, best_start, best_end = run_len, run_start, k - 1
        if best_start is None or best_end is None:
            return None  # no dip observed
        for idx in range(best_end + 1, k):
            if rates[idx] >= baseline:
                return {"recovery_hours": (idx + 1) * width}
        return None  # recovery not observed within the span


def _ols_rss(y: list[float], columns: list[list[float]]) -> float | None:
    """Residual sum of squares of the OLS fit ``y ~ [1 | columns]``.

    Pure-python normal equations with Gaussian elimination (module-level
    helper for :meth:`CouplingMonitor._prers_granger_causality`); ``None``
    when the design matrix is singular or the sample is too small.
    """
    n = len(y)
    k = len(columns) + 1
    if n < k + 1:
        return None
    design = [[1.0] + [col[i] for col in columns] for i in range(n)]
    xtx = [[0.0] * k for _ in range(k)]
    xty = [0.0] * k
    for i in range(n):
        row = design[i]
        for a in range(k):
            xty[a] += row[a] * y[i]
            for b in range(k):
                xtx[a][b] += row[a] * row[b]
    beta = _solve_linear(xtx, xty)
    if beta is None:
        return None
    rss = 0.0
    for i in range(n):
        predicted = sum(design[i][a] * beta[a] for a in range(k))
        rss += (y[i] - predicted) ** 2
    return rss


def _solve_linear(
    matrix: list[list[float]], rhs: list[float]
) -> list[float] | None:
    """Gaussian elimination with partial pivoting; ``None`` when singular."""
    n = len(rhs)
    aug = [[*list(row), rhs[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot][col]) < 1e-12:
            return None
        aug[col], aug[pivot] = aug[pivot], aug[col]
        for row in range(col + 1, n):
            factor = aug[row][col] / aug[col][col]
            for c in range(col, n + 1):
                aug[row][c] -= factor * aug[col][c]
    solution = [0.0] * n
    for row in range(n - 1, -1, -1):
        total = aug[row][n] - sum(
            aug[row][c] * solution[c] for c in range(row + 1, n)
        )
        solution[row] = total / aug[row][row]
    return solution
