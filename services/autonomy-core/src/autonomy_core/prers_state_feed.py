"""PRERS ``system_state`` feed from the live tick pipeline.

Card 1 finding #1 (t_metrics_dashboard): nothing ever passed
``system_state`` to ``assess_agent``, so the hourly baseline collector's
adapter returned an all-zero vector and fell back to the legacy computed
constant {0.5, 0.7} — the PRERS-189 flatline pattern the dashboard now
surfaces as UNVERIFIED.

This module is the producer side of the fix (variant B, approved by
Erika 2026-12-21): the tick loop pushes a small state snapshot that the
collector consumes at its next hourly run. Design rules:

* **Exactly-named metrics only.** Keys are the metric names the PRERS
  item bank declares (``prers_service.items``) or the stems their
  scoring constraints use — never invented aliases.
* **No fabricated or degraded values.** ``coherence`` is omitted while
  the pipeline's PERCEIVE step degrades (the async ApperceptionClient
  cannot be awaited from the synchronous step, so ``result.coherence``
  stays ``None`` — a missing measurement, not a measured zero). When a
  real coherence exists it is included automatically.
* **Fail-soft.** A snapshot write error must never break a tick; the
  collector falls back to the legacy mode when the snapshot is absent
  or stale (and says so via ``assessment_mode``).
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: Well-known handoff path (both services run as the same user).
SNAPSHOT_PATH = Path.home() / ".local" / "share" / "eidos" / "prers_system_state.json"

#: Minimum seconds between snapshot writes (tick interval is >= 30s;
#: the throttle only guards against a future sub-minute tick config).
MIN_WRITE_INTERVAL_S = 60.0

_last_write_monotonic: float = 0.0


def build_tick_system_state(
    core: Any, coherence: float | None = None
) -> dict[str, Any]:
    """Build the PRERS ``system_state`` dict from live core state.

    Args:
        core: the AutonomousCore instance (reads ``state``, ``_tick_count``,
            ``_started_at``).
        coherence: the current tick's apperception coherence, if it was
            actually measured. ``None`` (the pipeline path's degraded
            PERCEIVE) omits the key entirely — a missing measurement is
            never reported as 0.0.

    Returns:
        Flat metric dict. Only quantities that exist right now are
        included; everything else is left absent so the PRERS scorer
        legitimately scores the corresponding items 0.0 (fail-closed).
    """
    state = core.state
    metrics: dict[str, Any] = {}

    # ethical_idle — hours since the ethical_A_O coupling last fired
    # (StateVector mirrors it every tick). Feeds PRER6_01 (metric
    # "ethical_idle", max_idle_hours constraint).
    ethical_idle = getattr(state, "ethical_A_O_idle_hours", None)
    if ethical_idle is not None:
        metrics["ethical_idle"] = float(ethical_idle)

    # formation_rate — coupling formation rate, the canonical name for
    # StateVector.coupling_formation_rate. Feeds PRER5_01 (metric
    # "formation_rate", target_range constraint).
    formation_rate = getattr(state, "coupling_formation_rate", None)
    if formation_rate is not None:
        metrics["formation_rate"] = float(formation_rate)

    # coherence — included ONLY when actually measured (see docstring).
    if coherence is not None:
        metrics["coherence"] = float(coherence)

    return metrics


def write_snapshot(
    core: Any,
    path: Path = SNAPSHOT_PATH,
    coherence: float | None = None,
    min_interval_s: float = MIN_WRITE_INTERVAL_S,
) -> bool:
    """Throttled, atomic, fail-soft snapshot write for the collector.

    Returns True when a snapshot was written, False when throttled or
    when the write failed (never raises — observability feed).
    """
    global _last_write_monotonic
    now = time.monotonic()
    if _last_write_monotonic and (now - _last_write_monotonic) < min_interval_s:
        return False
    try:
        metrics = build_tick_system_state(core, coherence=coherence)
        payload = {
            "built_at": datetime.now(UTC).isoformat(),
            "source": "autonomy_core_tick",
            "tick_count": int(getattr(core, "_tick_count", 0)),
            "metrics": metrics,
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp, path)  # atomic: the collector never sees a partial file
        _last_write_monotonic = now
        return True
    except Exception as exc:  # fail-soft: a dead feed degrades to legacy mode
        logger.debug("prers_state_feed snapshot write failed (fail-soft): %s", exc)
        return False