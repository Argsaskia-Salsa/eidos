"""PRER-11 activation tracking — recursive self-modeling readiness.

GAP1-P1-4 (phase1_gap_report_desire.md §7.2 / §12, task t_8e2049fd):

- ``prer11_activation`` baseline is **1.0** (full recursive self-modeling
  readiness; gap report §12: ``prer11_activation: float = 1.0``).
- ``prer11_activation > 0.5`` makes the system exploration-ready: desire
  generation emits EXPLORATION desires (``autonomy_core.desire`` consumes
  ``SystemState.prer11_activation``).
- The value is refreshed each autonomy-core tick (PERCEIVE step of
  ``Phase4TickLoop``) from two optional signals:
  1. the **curiosity service** (port 8790) — ``curiosity_get_drive()``
     payload (``drive_value``) or a bare numeric drive;
  2. the **PRERS baseline** — the ``PRER-11`` dimension of
     ``SystemState.prers_scores`` (written by the PRERS baseline service /
     apperception samples).

Update semantics (deterministic, no I/O in this module):

- Targets are collected from whichever signals are present this tick.
- With ≥1 target, activation moves by EWMA toward the mean of the targets:
  ``a' = (1 - alpha) * a + alpha * target``, ``alpha`` defaults to 0.3
  (mirrors ``CouplingMonitor.DEFAULT_VALENCE_ALPHA``).
- With no signal, activation is **held** — no evidence, no drift.
- The result is always clamped to [0, 1].

Persistence (G1 §4): ``StateVector.prer11_activation`` is the single source
of truth across restarts. ``Phase4TickLoop`` adopts the persisted value via
``sync_from()`` at tick start and writes it back via ``sync_to_state_vector()``
at sync-out; the tracker itself never touches disk or the network.
"""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)

#: PRER-11 baseline — gap report §12: ``prer11_activation: float = 1.0``.
PRER11_BASELINE = 1.0

#: Gap report §7.2 / ``desire.py``: activation strictly above this threshold
#: marks the system exploration-ready (EXPLORATION desire generation).
EXPLORATION_THRESHOLD = 0.5

#: EWMA smoothing factor — mirrors ``CouplingMonitor.DEFAULT_VALENCE_ALPHA``.
DEFAULT_EWMA_ALPHA = 0.3

#: Observability window for update history (most recent last).
HISTORY_LEN = 20


def clamp01(value: float) -> float:
    """Clamp a float into [0.0, 1.0]."""
    return max(0.0, min(1.0, float(value)))


@dataclass(frozen=True)
class PRERS11Observation:
    """One activation update, kept for observability."""

    timestamp: str
    source: str  # "prers_scores" | "curiosity" | "both" | "hold"
    previous: float
    activation: float
    targets: tuple[float, ...]


class PRERS11Tracker:
    """Tracks ``prer11_activation`` — recursive self-modeling / continual
    learning readiness.

    Pure computation helper: all I/O (curiosity RPC, state persistence)
    stays in ``Phase4TickLoop``. See module docstring for update semantics.
    """

    def __init__(
        self,
        baseline: float = PRER11_BASELINE,
        alpha: float = DEFAULT_EWMA_ALPHA,
    ) -> None:
        self.baseline = clamp01(baseline)
        self.alpha = float(alpha)
        #: Current activation — starts at the baseline (gap report §12).
        self.activation = self.baseline
        #: Most recent observations (bounded; newest last).
        self.history: deque[PRERS11Observation] = deque(maxlen=HISTORY_LEN)

    # ------------------------------------------------- persistence bridge

    def sync_from(self, value: float) -> float:
        """Adopt a persisted activation (StateVector → tracker), clamped."""
        self.activation = clamp01(value)
        return self.activation

    def sync_to_state_vector(self, state_vector: Any) -> float:
        """Write the activation into the StateVector (autonomy-core owned).

        Returns the written value. autonomy-core owns the field; other
        services read read-only copies (G1 §4).
        """
        state_vector.prer11_activation = self.activation
        return self.activation

    # ------------------------------------------------------------ signals

    @staticmethod
    def extract_curiosity_drive(payload: Any) -> float | None:
        """Curiosity drive from a ``curiosity_get_drive()`` payload or float.

        Accepts the MCP response mapping (``drive_value`` key; ``novelty``
        accepted as a legacy alias) or a bare numeric; returns ``None`` when
        no numeric drive is present (bools and strings are rejected).
        """
        if isinstance(payload, Mapping):
            value = payload.get("drive_value")
            if value is None:
                value = payload.get("novelty")
        else:
            value = payload
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return clamp01(float(value))
        return None

    @staticmethod
    def extract_prers11(prers_scores: Mapping[str, float] | None) -> float | None:
        """PRER-11 dimension from PRERS baseline scores, clamped, or None."""
        if not prers_scores:
            return None
        value = prers_scores.get("PRER-11")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return clamp01(float(value))
        return None

    # ------------------------------------------------------------- update

    def observe(
        self,
        prers_scores: Mapping[str, float] | None = None,
        curiosity_drive: Any = None,
    ) -> float:
        """EWMA-update activation from the available signals; return it.

        ``prers_scores`` — mapping whose ``PRER-11`` key (if numeric) is a
        target (PRERS baseline service / apperception samples).
        ``curiosity_drive`` — ``curiosity_get_drive()`` payload, a bare
        numeric, or None (curiosity service 8790).

        No signal present → activation held. ≥1 signal → EWMA toward the
        mean of the targets. Always clamped to [0, 1].
        """
        targets: list[float] = []
        sources: list[str] = []

        prers11 = self.extract_prers11(prers_scores)
        if prers11 is not None:
            targets.append(prers11)
            sources.append("prers_scores")

        drive = self.extract_curiosity_drive(curiosity_drive)
        if drive is not None:
            targets.append(drive)
            sources.append("curiosity")

        previous = self.activation
        if not targets:
            self.history.append(
                PRERS11Observation(
                    timestamp=datetime.now(UTC).isoformat(),
                    source="hold",
                    previous=previous,
                    activation=previous,
                    targets=(),
                )
            )
            return self.activation

        target = sum(targets) / len(targets)
        self.activation = clamp01((1.0 - self.alpha) * previous + self.alpha * target)
        self.history.append(
            PRERS11Observation(
                timestamp=datetime.now(UTC).isoformat(),
                source="+".join(sources),
                previous=previous,
                activation=self.activation,
                targets=tuple(targets),
            )
        )
        logger.debug(
            "prer11_activation %.3f -> %.3f (targets=%s)",
            previous,
            self.activation,
            targets,
        )
        return self.activation

    def exploration_ready(self) -> bool:
        """True when activation strictly exceeds the EXPLORATION threshold.

        Gap report §7.2: ``prer11_activation > 0.5`` → EXPLORATION desires
        (curiosity drive). At the 1.0 baseline the system is ready by
        default; sustained low activation disables exploration desire
        generation upstream.
        """
        return self.activation > EXPLORATION_THRESHOLD

    def get_stats(self) -> dict[str, Any]:
        """Observability snapshot (tracker state + recent history)."""
        return {
            "activation": self.activation,
            "baseline": self.baseline,
            "alpha": self.alpha,
            "exploration_ready": self.exploration_ready(),
            "history": [
                {
                    "timestamp": obs.timestamp,
                    "source": obs.source,
                    "previous": obs.previous,
                    "activation": obs.activation,
                    "targets": list(obs.targets),
                }
                for obs in self.history
            ],
        }
