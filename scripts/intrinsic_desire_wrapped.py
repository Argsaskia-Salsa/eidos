#!/usr/bin/env python3
"""GAP1-P2-2 — cron entry point for the intrinsic-desire cycle.

Builds the FULL coupling-architecture ``SystemState`` and runs one
intrinsic-desire cycle:

  * coupling formation rate   <- ``CouplingMonitor.get_formation_rate()``
  * leading motive            <- ``MotiveHierarchy.select_leading()``
                                 (shift-detected against ``previous_leading``)
  * valence_gradients         <- ``MotiveHierarchy.signatures`` valences
  * ethical/strategic idle    <- ``IdleHoursTracker`` (seeded from the
                                 persisted StateVector), ``apply_idle_hours()``
  * prediction_error_rate     <- predict-learn service (8781, ``model_status``)
  * prer11_activation         <- curiosity/PRERS service (8790,
                                 ``PRERS11Tracker.observe`` EWMA)
  * meaning_stats             <- ``MeaningGenerationEngine.get_meaning_stats()``

Then ``IntrinsicDesireEngine.generate_desires(state)`` runs; desires are
written to notes.md as INTRINSIC_DESIRE letters via the engine's internal
``_write_desire_to_notes()`` (future-letters pipeline, trigger-hash dedup
letter-side), and goal specs are enqueued on the agenda.

Packaging decisions (recorded on kanban t_0114604f):

  D1 — thin wrapper + tick as sanctioned equivalent. This script reuses the
       *same in-process components* the autonomy-core tick uses (single
       source of truth; no duplicated engine logic). The 30s systemd tick
       (``autonomy-core.timer``, currently inactive on this host) remains the
       always-on equivalent; letter-side trigger-hash dedup makes any
       double-fire idempotent.
  D2 — hybrid state building: in-repo components (CouplingMonitor,
       MotiveHierarchy, MeaningGenerationEngine) are modules, not daemons,
       so they are constructed in-process; remote services (predict-learn
       8781, curiosity 8790) are reached through the existing MCP clients
       (``mcp_client.py`` CircuitBreaker/httpx). Every remote source is
       fail-soft: a missing service degrades to the persisted/default value
       and is logged, never fatal.

Cron (6h cadence, as before)::

    0 */6 * * * /home/erika/projects/eidos/.venv/bin/python \
        /home/erika/projects/eidos/scripts/intrinsic_desire_wrapped.py \
        >> /home/erika/wiki/queries/intrinsic-desire.log 2>&1
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# --- import bootstrap (packages are installed in the repo venv; the path
# insert keeps the script runnable from a bare interpreter too) ------------
_REPO_ROOT = Path(__file__).resolve().parent.parent
for _rel in (
    "services/autonomy-core/src",
    "shared/src",
    "services/future-letters/src",
):
    _p = _REPO_ROOT / _rel
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


def _log(message: str) -> None:
    print(f"[intrinsic_desire_cron {datetime.now(UTC).isoformat()}] {message}", flush=True)


# --- fail-soft state sources ----------------------------------------------

async def _formation_rate_from_monitor(core: Any) -> float | None:
    """CouplingMonitor.get_formation_rate() via the Phase4 loop's monitor."""
    monitor = getattr(getattr(core, "phase4_loop", None), "coupling_monitor", None)
    if monitor is None:
        return None
    stats = monitor.get_formation_rate()
    rate = stats.get("rate_per_hour")
    return float(rate) if isinstance(rate, (int, float)) else None


async def _prediction_error_from_predict_learn(core: Any) -> float | None:
    """prediction_error_rate from the predict-learn service (8781).

    ``model_status`` exposes forward-model loss statistics; the first
    numeric prediction-error/loss signal found wins. Raises on any MCP
    failure — the caller treats that as fail-soft (persisted value kept).
    """
    client = getattr(core, "predict_learn_client", None)
    if client is None:
        return None
    status = await client.model_status()
    forward_model = status.get("forward_model") or {}
    for container in (status, forward_model):
        for key in ("prediction_error_rate", "prediction_error", "recent_loss", "loss_mean"):
            value = container.get(key)
            if isinstance(value, (int, float)):
                return float(value)
    return None


async def _prer11_activation_from_curiosity(core: Any) -> float | None:
    """prer11_activation via the curiosity service (8790) + PRERS11Tracker.

    Mirrors Phase4TickLoop PERCEIVE sub-step 8: curiosity drive payload is
    an EWMA observation target for the tracker; no signal -> activation is
    held (tracker contract).
    """
    tracker = getattr(getattr(core, "phase4_loop", None), "prers_tracker", None)
    if tracker is None:
        return None
    client = getattr(core, "curiosity_client", None)
    drive_payload: Any = None
    if client is not None and hasattr(client, "get_drive"):
        try:
            drive_payload = await client.get_drive()
        except Exception as exc:  # fail-soft: hold baseline
            _log(f"curiosity drive unavailable ({exc}); holding PRER-11 baseline")
    return tracker.observe(curiosity_drive=drive_payload)


def _valence_gradients(motive_hierarchy: Any) -> dict[str, float]:
    """valence_gradients from every coupling signature in the hierarchy."""
    signatures = getattr(motive_hierarchy, "signatures", None) or {}
    if isinstance(signatures, dict):
        return {sig_id: sig.valence for sig_id, sig in signatures.items()}
    return {sig.id: sig.valence for sig in signatures}


# --- main cycle ------------------------------------------------------------

async def run_desire_cycle() -> dict[str, Any]:
    """Build full SystemState -> generate desires -> letters + agenda goals.

    Returns a JSON-serializable summary of the run (per-source telemetry).
    """
    from autonomy_core.motive import Context
    from autonomy_core.system_state_population import (
        apply_idle_hours,
        record_acceptor_actuals,
        refresh_prer11_activation,
    )
    from autonomy_core.tick import create_core

    summary: dict[str, Any] = {
        "started_at": datetime.now(UTC).isoformat(),
        "sources": {},
        "degraded": [],
    }
    core = await create_core()

    # Base state from the persisted StateVector (single source of truth).
    system_state = core._build_system_state()
    # Dynamic attribute, same convention as AutonomousCore.autonomous_tick
    # (core.py): SystemState has no declared active_goals field; the
    # teleological layer (goal.py) reads it off the state object.
    system_state.active_goals = [g.to_legacy_goal() for g in core.agenda.get_active_goals()]

    # meaning_stats (MeaningGenerationEngine) — fail-soft.
    try:
        system_state.meaning_stats = core.meaning_engine.get_meaning_stats()
        summary["sources"]["meaning_stats"] = "meaning_engine"
    except Exception as exc:
        summary["degraded"].append(f"meaning_stats: {exc}")

    # Coupling formation rate — CouplingMonitor.get_formation_rate().
    try:
        rate = await _formation_rate_from_monitor(core)
        if rate is not None:
            system_state.coupling_formation_rate = rate
            core.state.coupling_formation_rate = rate
            summary["sources"]["coupling_formation_rate"] = rate
        else:
            summary["degraded"].append("coupling_monitor unavailable; kept persisted rate")
    except Exception as exc:
        summary["degraded"].append(f"coupling_formation_rate: {exc}")

    # prediction_error_rate — predict-learn service (8781), fail-soft.
    try:
        per = await _prediction_error_from_predict_learn(core)
        if per is not None:
            system_state.prediction_error_rate = per
            core.state.prediction_error_rate = per
            summary["sources"]["prediction_error_rate"] = per
        else:
            summary["degraded"].append("predict-learn model_status returned no error signal")
    except Exception as exc:
        summary["degraded"].append(f"prediction_error_rate (predict-learn 8781): {exc}")

    # prer11_activation — curiosity/PRERS service (8790), fail-soft.
    try:
        activation = await _prer11_activation_from_curiosity(core)
        if activation is not None:
            system_state.prer11_activation = activation
            core.state.prer11_activation = activation
            summary["sources"]["prer11_activation"] = activation
        refreshed = refresh_prer11_activation(system_state)
        if refreshed is not None:
            summary["sources"]["prer11_activation_refreshed"] = refreshed
    except Exception as exc:
        summary["degraded"].append(f"prer11_activation: {exc}")

    # Leading motive — MotiveHierarchy selection (shift-detected against
    # previous_leading, which select_leading auto-populates and updates).
    previous_leading = getattr(core.motive_hierarchy, "previous_leading", None)
    summary["sources"]["previous_leading_motive"] = (
        previous_leading.id if previous_leading is not None else None
    )
    context = Context(
        prediction_error_rate=system_state.prediction_error_rate,
        coupling_formation_rate=system_state.coupling_formation_rate,
        requires_immediate_action=system_state.stress_level > 0.7,
        requires_long_horizon=system_state.coupling_formation_rate < 0.5,
    )
    motive_result = core.motive_hierarchy.select_leading(context)
    system_state.leading_motive = motive_result.leading.id
    system_state.valence = motive_result.leading.valence
    system_state.valence_gradients = _valence_gradients(core.motive_hierarchy)
    # Persist-parity write-back (mirrors tick MOTIVE step).
    core.state.leading_motive = system_state.leading_motive
    core.state.valence_gradients = dict(system_state.valence_gradients)
    summary["sources"]["leading_motive"] = system_state.leading_motive
    summary["sources"]["motive_shift"] = (
        f"{motive_result.shift_event.from_motive} -> {motive_result.shift_event.to_motive}"
        if motive_result.shift_event
        else None
    )

    # Idle hours — IdleHoursTracker (seeded from persisted StateVector in
    # AutonomousCore.__init__); the firing motive resets its own clock.
    idle_hours = core.idle_tracker.update(fired={system_state.leading_motive})
    apply_idle_hours(system_state, idle_hours)
    core.state.ethical_A_O_idle_hours = system_state.ethical_A_O_idle_hours
    core.state.strategic_A_W_idle_hours = system_state.strategic_A_W_idle_hours
    summary["sources"]["ethical_A_O_idle_hours"] = system_state.ethical_A_O_idle_hours
    summary["sources"]["strategic_A_W_idle_hours"] = system_state.strategic_A_W_idle_hours

    record_acceptor_actuals(system_state)

    # Desire generation — writes INTRINSIC_DESIRE letters to notes.md via
    # IntrinsicDesireEngine._write_desire_to_notes() (future-letters).
    desires = core.desire_engine.generate_desires(system_state)
    goal_specs = core.desire_engine.create_goal_specs(desires)
    for goal in goal_specs:
        core.agenda.enqueue(goal)

    core.state.last_desire_cycle = datetime.now(UTC)
    core.state_persistence.save(core.state)

    summary["desires_generated"] = len(desires)
    summary["goals_enqueued"] = len(goal_specs)
    summary["desires"] = [
        {
            "id": d.id,
            "type": d.desire_type.value,
            "source": d.source,
            "intensity": round(d.intensity, 3),
            "trigger_hash": d.trigger_hash,
            "state": d.state,
            "goal_id": d.goal_id,
        }
        for d in desires
    ]
    summary["finished_at"] = datetime.now(UTC).isoformat()
    return summary


def main() -> int:
    try:
        summary = asyncio.run(run_desire_cycle())
    except Exception as exc:  # last-resort guard: cron must not die silently
        _log(f"FATAL desire cycle failed: {exc!r}")
        return 1
    print(json.dumps(summary, indent=2, default=str))
    _log(
        f"cycle complete: {summary.get('desires_generated', 0)} desires, "
        f"{summary.get('goals_enqueued', 0)} goals, "
        f"{len(summary.get('degraded', []))} degraded source(s)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
