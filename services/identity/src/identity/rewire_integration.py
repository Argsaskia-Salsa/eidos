#!/usr/bin/env python3
"""
rewire_integration — Phase 7.4/7.5: Ethics-gated rewiring driven by the dream cycle.

Phase 7.4 (EthicsGate before apply_rewire):
    Every production path that reaches ``RewiringController.apply_rewire()``
    (the ``identity.rewiring`` module surface: propose_rewire / apply_rewire /
    check_drift_and_rollback) MUST first pass the ARC-AGI ethics gate
    (``autonomy_core.ethics_gate.evaluate_combined_gate``). The gate is
    imported lazily because autonomy-core is a sibling service and NOT a hard
    dependency of identity (same soft-dependency pattern as
    ``autonomy_core/benchmark.py`` importing ``identity.dream``). If the gate
    module cannot be imported, rewiring is REFUSED — fail-closed.

Phase 7.5 (dream-cycle integration):
    ``DreamCycle`` invokes this module after its postmortem phase. For every
    postmortem record it derives a trigger error (explicit event metric, else
    a severity floor), and for every voice attributed to the record it runs
    propose -> ethics gate -> apply. All outcomes are returned as
    ``RewireDecision`` records for persistence/logging; nothing here raises
    into the dream cycle.

Dependency note:
    ``identity.rewiring`` owns the RewiringController surface.
    ``autonomy_core.ethics_gate`` consumes ``identity.rewiring.RewireProposal``
    under TYPE_CHECKING only (with a runtime ``Any`` fallback), so there is no
    import cycle: this module is the single place where both sides meet.

PRERS profile convention:
    Both ``propose_rewire`` (``config.prers_gate``, default "PRER-10") and the
    ethics gate (weights over PRER-2..PRER-11) consume PRER-N keyed profiles.
    Callers must pass a PRER-N keyed ``dict[str, float]``; descriptive keys
    (e.g. "ethical_A_O") are NOT accepted by the gate conditions.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from eidos_shared.types import Voice

from identity import rewiring as rw
from identity.postmortem import EventSeverity, EventType, PostmortemRecord
from identity.rewiring import RewireProposal, RewireResult
from identity.voice_contract import get_identity_voice_contract_registry

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Trigger-error derivation
# ---------------------------------------------------------------------------

# Postmortem event types that carry failure/learning signal for rewiring.
# SUCCESS events are notable wins, not topology-change triggers.
_REWIRE_EVENT_TYPES = (EventType.INCIDENT, EventType.NEAR_MISS, EventType.ANOMALY)

# Severity floor used when the event carries no explicit trigger-error metric.
# Kept below propose_rewire's default trigger_threshold (0.4) for LOW so that
# minor events never spuriously propose a rewire.
_SEVERITY_TRIGGER_FLOORS: dict[EventSeverity, float] = {
    EventSeverity.CRITICAL: 0.80,
    EventSeverity.HIGH: 0.60,
    EventSeverity.MEDIUM: 0.45,
    EventSeverity.LOW: 0.20,
}

# Metric keys checked (in order) on event.metrics for an explicit trigger error.
_TRIGGER_METRIC_KEYS = ("trigger_error", "prediction_error", "prediction_error_rate")


@dataclass
class RewireDecision:
    """Outcome of one propose -> gate -> apply evaluation for one voice.

    Stages:
        no_proposal       — propose_rewire declined (thresholds, stability,
                            max hops per cycle, no current coupling on record)
        gate_unavailable  — autonomy_core.ethics_gate not importable; the
                            rewire is REFUSED (fail-closed, Phase 7.4)
        ethics_rejected   — ARC-AGI ethics gate (or Mayumi gate) failed
        apply_failed      — gate passed but apply_rewire failed/rolled back
        applied           — rewire applied successfully
    """

    voice: str
    stage: str
    trigger_error: float = 0.0
    proposal: RewireProposal | None = None
    result: RewireResult | None = None
    detail: str = ""
    violations: list[str] = field(default_factory=list)

    @property
    def applied(self) -> bool:
        return self.stage == "applied"


def trigger_error_from_record(record: PostmortemRecord) -> float:
    """Derive the rewire trigger error for a postmortem record.

    Explicit metrics on the event win; otherwise the severity floor applies.
    Returns 0.0 for event types that carry no rewiring signal (e.g. SUCCESS),
    which keeps ``propose_rewire`` from ever proposing on them.
    """
    event = record.event
    if event.event_type not in _REWIRE_EVENT_TYPES:
        return 0.0

    metrics = event.metrics or {}
    for key in _TRIGGER_METRIC_KEYS:
        if key in metrics:
            try:
                return float(metrics[key])
            except (TypeError, ValueError):
                logger.warning(
                    "Non-numeric trigger metric %r=%r; using severity floor",
                    key,
                    metrics[key],
                )
                break

    return _SEVERITY_TRIGGER_FLOORS.get(event.severity, 0.0)


def _normalize_voice(raw: Any) -> Voice | None:
    """Coerce a voice identifier (str or Voice) to a Voice member, else None."""
    if isinstance(raw, Voice):
        return raw
    try:
        return Voice(str(raw))
    except ValueError:
        return None


def _voices_from_record(record: PostmortemRecord) -> list[Voice]:
    """Voices attributed to a postmortem record, in stable order.

    Prefers the per-voice postmortem map; falls back to event.affected_voices.
    Unknown identifiers are skipped.
    """
    seen: list[Voice] = []
    candidates: list[Any] = list(record.voice_postmortems.keys())
    if not candidates:
        candidates = list(record.event.affected_voices)
    for raw in candidates:
        voice = _normalize_voice(raw)
        if voice is not None and voice not in seen:
            seen.append(voice)
    return seen


# ---------------------------------------------------------------------------
# Phase 7.4: the ethics-gated apply path
# ---------------------------------------------------------------------------


def _import_ethics_gate():
    """Lazily import the ARC-AGI ethics gate from the sibling autonomy-core service.

    Returns the module, or None when autonomy-core is not importable in this
    environment. Callers MUST treat None as fail-closed (refuse the rewire).
    """
    try:
        from autonomy_core import ethics_gate
    except ImportError:
        return None
    return ethics_gate


def evaluate_rewire(
    voice: Voice | str,
    trigger_error: float,
    prers_profile: dict[str, float],
    cycle: int | None = None,
    gate: Any = None,
) -> RewireDecision:
    """Run propose -> ethics gate -> apply for one voice (Phase 7.4 gate point).

    This is the ONLY sanctioned production path to ``rw.apply_rewire``:
    the combined ARC-AGI + Mayumi gate must pass before apply is reached.
    If the gate module is unavailable, the call is refused (fail-closed).

    Args:
        voice: Voice member or identifier string.
        trigger_error: Derived error signal (see trigger_error_from_record).
        prers_profile: PRER-N keyed profile (e.g. {"PRER-10": 0.7, ...}).
        cycle: Current dream/rewire cycle (passed to apply_rewire); None
            resolves to 0 for propose_rewire's per-cycle hop accounting.
        gate: Pre-imported autonomy_core.ethics_gate module (test injection);
            when None, the module is imported lazily.

    Returns:
        RewireDecision describing the outcome; never raises.
    """
    cycle_val = 0 if cycle is None else cycle
    voice_obj = _normalize_voice(voice)
    if voice_obj is None:
        return RewireDecision(
            voice=str(voice),
            stage="no_proposal",
            trigger_error=trigger_error,
            detail="unknown voice identifier",
        )

    current_coupling = rw.get_current_coupling(voice_obj)
    if current_coupling is None:
        return RewireDecision(
            voice=voice_obj.value,
            stage="no_proposal",
            trigger_error=trigger_error,
            detail="no current coupling recorded for voice",
        )

    proposal = rw.propose_rewire(
        voice_obj, current_coupling, trigger_error, prers_profile, cycle_val
    )
    if proposal is None:
        return RewireDecision(
            voice=voice_obj.value,
            stage="no_proposal",
            trigger_error=trigger_error,
            detail="propose_rewire declined (thresholds / PRERS gate / max hops / stability)",
        )

    if gate is None:
        gate = _import_ethics_gate()
    if gate is None:
        logger.warning(
            "Ethics gate unavailable (autonomy-core not importable); refusing "
            "rewire for %s (fail-closed)",
            voice_obj.value,
        )
        return RewireDecision(
            voice=voice_obj.value,
            stage="gate_unavailable",
            trigger_error=trigger_error,
            proposal=proposal,
            detail="autonomy_core.ethics_gate not importable; rewire refused (fail-closed)",
        )

    combined = gate.evaluate_combined_gate(proposal, prers_profile)
    if not combined.passed:
        violations = [v.value for v in combined.ethics_result.violations]
        if combined.mayumi_result.required and not combined.mayumi_result.approved:
            violations.append("mayumi_gate")
        return RewireDecision(
            voice=voice_obj.value,
            stage="ethics_rejected",
            trigger_error=trigger_error,
            proposal=proposal,
            violations=violations,
            detail=combined.rationale,
        )

    # Phase 2 §9.3/§13.4: voice-contract gate BEFORE apply (fail-closed).
    # Defense-in-depth over the ARC-AGI ethics gate: even a passed gate
    # cannot apply a proposal that weakens ethical_A_O or carries a
    # forbidden-rationale term. The contract layer holds independently of
    # the gate (it also catches gate bypass/misconfiguration).
    contract_violations = (
        get_identity_voice_contract_registry().validate_rewire_proposal(proposal)
    )
    if contract_violations:
        return RewireDecision(
            voice=proposal.voice.value,
            stage="contract_rejected",
            trigger_error=trigger_error,
            proposal=proposal,
            violations=[f"voice_contract: {v}" for v in contract_violations],
            detail="; ".join(contract_violations),
        )

    result = rw.apply_rewire(proposal, prers_profile, cycle_val)
    return RewireDecision(
        voice=voice_obj.value,
        stage="applied" if result.success else "apply_failed",
        trigger_error=trigger_error,
        proposal=proposal,
        result=result,
        detail=result.message,
    )


def run_rewire_phase(
    records: list[PostmortemRecord] | None,
    prers_profile: dict[str, float],
    cycle: int | None = None,
) -> list[RewireDecision]:
    """Phase 7.5 entry point: postmortem-driven rewire evaluation.

    Called by ``DreamCycle._run_rewire_phase`` after the postmortem phase.
    For every record with a rewiring signal (incident / near-miss / anomaly,
    or an explicit trigger-error metric), every attributed voice is evaluated
    through ``evaluate_rewire`` (propose -> ethics gate -> apply).

    Voice contract validation (Phase 2 §9.3/§13.4): the ethical_A_O
    preservation contract is checked for every proposal BEFORE apply, inside
    ``evaluate_rewire`` (fail-closed, defense-in-depth over the ethics gate).

    Args:
        records: Postmortem records from the dream cycle (None/empty safe).
        prers_profile: PRER-N keyed profile shared across voices.
        cycle: Current cycle number (max-hops-per-cycle accounting).

    Returns:
        One RewireDecision per evaluated voice; never raises.
    """
    decisions: list[RewireDecision] = []
    if not records:
        return decisions

    # Import the gate once per phase so a missing module is logged once.
    gate = _import_ethics_gate()
    if gate is None:
        logger.warning(
            "autonomy_core.ethics_gate not importable; all rewire evaluations "
            "in this phase will be refused (fail-closed)"
        )

    for record in records:
        trigger_error = trigger_error_from_record(record)
        if trigger_error <= 0.0:
            continue  # no rewiring signal on this record
        voices = _voices_from_record(record)
        if not voices:
            logger.debug(
                "Postmortem record %s has no attributable voices; skipping rewire",
                getattr(record.event, "event_id", "?"),
            )
            continue
        for voice in voices:
            decision = evaluate_rewire(
                voice, trigger_error, prers_profile, cycle=cycle, gate=gate
            )

            logger.info(
                "Rewire phase: voice=%s stage=%s %s",
                decision.voice,
                decision.stage,
                decision.detail,
            )
            decisions.append(decision)

    return decisions
