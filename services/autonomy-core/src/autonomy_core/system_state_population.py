"""GAP1-P0-2 SystemState population helpers (tick-facing).

Small, side-effect-scoped functions that populate the new coupling-architecture
fields on a :class:`eidos_shared.types.SystemState` during the autonomy-core
tick. Kept separate from :mod:`autonomy_core.idle_tracking` so both tick paths
(legacy ``AutonomyCore.autonomous_tick`` and ``Phase4TickLoop``) can share the
exact same population semantics.

All helpers are fail-soft: they never raise on missing/odd data, so a partially
populated state degrades to field defaults instead of breaking the tick.
"""

from __future__ import annotations

from typing import Any, Optional


def _clip01(value: float) -> float:
    return max(0.0, min(1.0, value))


def record_acceptor_actuals(system_state: Any) -> None:
    """Copy measured affect onto the Acceptor comparator fields (Anokhin).

    ``actual_valence`` / ``actual_arousal`` / ``actual_clarity`` carry the
    *measured* post-perception affect; the *expected* side of the comparator
    lives in ``PreventivePlan.acceptor_score``. Call after apperception has
    updated ``valence`` / ``arousal`` / ``clarity`` on the state.
    """
    system_state.actual_valence = getattr(system_state, "valence", 0.0)
    system_state.actual_arousal = getattr(system_state, "arousal", 0.0)
    system_state.actual_clarity = getattr(system_state, "clarity", 0.0)


def refresh_prer11_activation(system_state: Any) -> Optional[float]:
    """Refresh ``prer11_activation`` from a PRER-11 signal, when present.

    PRER-11 (Recursive Self-Modeling / continual learning) score in
    ``prers_scores`` is the only live signal available in-tick; when it is
    absent or non-numeric the existing value (baseline 1.0) is kept — the
    update mechanism is fail-soft by design.

    Returns:
        The new ``prer11_activation`` when refreshed, else ``None``.
    """
    prers = getattr(system_state, "prers_scores", None) or {}
    score = prers.get("PRER-11")
    if score is None:
        return None
    try:
        value = float(score)
    except (TypeError, ValueError):
        return None
    system_state.prer11_activation = _clip01(value)
    return system_state.prer11_activation


def apply_idle_hours(system_state: Any, idle_hours: dict[str, float]) -> None:
    """Write tracker output onto both idle-hour fields of ``system_state``.

    Unknown motives in ``idle_hours`` are ignored; fields missing from the
    mapping keep their current value.
    """
    if "ethical_A_O" in idle_hours:
        system_state.ethical_A_O_idle_hours = float(idle_hours["ethical_A_O"])
    if "strategic_A_W" in idle_hours:
        system_state.strategic_A_W_idle_hours = float(idle_hours["strategic_A_W"])