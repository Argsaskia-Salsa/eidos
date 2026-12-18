"""Stress-signal view adapters for the steps package.

Support module (not one of the 11 step classes).

``eidos_shared.types.StressSignal`` carries ``level``, ``source``
(:class:`StressSource`), ``coupling_type`` (:class:`CouplingType`),
``timestamp`` and ``voice_id``. The source architecture's StressSignal
additionally carried ``couplings_affected`` (list) and a free-form
``metadata`` dict (bankruptcy flags, prers_profile, voice_attribution).

The steps never mutate or extend the shared type (interface-churn guard —
see Honoka's Epic 7.2 design note); instead these read-side adapters let
step logic work against either shape:

* legacy/source-shaped signals (duck-typed ``couplings_affected`` /
  ``metadata``) keep their richer fields;
* native eidos ``StressSignal`` falls back to ``coupling_type`` and
  ``voice_id``.
"""

from __future__ import annotations

from typing import Any


def stress_couplings(stress: Any) -> list[str]:
    """Affected-coupling names for a stress signal.

    Prefers the legacy ``couplings_affected`` attribute; falls back to the
    single ``coupling_type`` enum (value string). Empty list when neither
    is present.
    """
    affected = getattr(stress, "couplings_affected", None)
    if affected:
        return [str(item) for item in affected]
    coupling_type = getattr(stress, "coupling_type", None)
    if coupling_type is not None:
        return [str(getattr(coupling_type, "value", coupling_type))]
    return []


def stress_source_name(stress: Any) -> str:
    """Source name of a stress signal (enum value or ``'unknown'``)."""
    source = getattr(stress, "source", None)
    if source is None:
        return "unknown"
    return str(getattr(source, "value", source))


def stress_metadata(stress: Any) -> dict[str, Any]:
    """Free-form metadata dict; ``{}`` for native eidos signals."""
    metadata = getattr(stress, "metadata", None)
    return metadata if isinstance(metadata, dict) else {}


def stress_voice_attribution(stress: Any) -> dict[str, Any] | None:
    """Voice attribution for governance (Phase 5.5.2 VoiceSafetyMonitor).

    Prefers ``metadata['voice_attribution']``; falls back to the native
    ``voice_id`` field wrapped as ``{"voice_id": ...}``. ``None`` when the
    signal carries no attribution.
    """
    attribution = stress_metadata(stress).get("voice_attribution")
    if isinstance(attribution, dict) and attribution:
        return attribution
    voice_id = getattr(stress, "voice_id", None)
    if voice_id:
        return {"voice_id": str(voice_id)}
    return None


__all__ = [
    "stress_couplings",
    "stress_source_name",
    "stress_metadata",
    "stress_voice_attribution",
]