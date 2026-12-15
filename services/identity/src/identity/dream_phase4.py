"""Phase 4 dream-cycle integration (4.16) — SOUL + Counterfactual + Mayumi + MICE.

Wires the Phase 4 cognitive extensions into the identity dream cycle
(NREM → REM → Postmortem → MentalModelAudit):

* **4.16.1** :meth:`Phase4DreamIntegration.apply_postmortem_prers_deltas` —
  postmortem records are consolidated into PRERS-11 deltas and applied via
  ``SOULManager.apply_prers_deltas()`` during the postmortem phase.
* **4.16.2** :meth:`Phase4DreamIntegration.measure_lucidity` —
  ``SOULManager.measure_signature_drift()`` produces lucidity markers plus a
  G1 §5 StressEvent (A_A channel) consumable by the VoiceSafetyMonitor.
* **4.16.3** :meth:`Phase4DreamIntegration.review_rewiring` — post-voice
  processing: every rewire proposal from the dream rewire phase is expanded
  into counterfactual alternatives (``CounterfactualPatch``, ranked by
  Expected Free Energy) and reviewed by ``MayumiReview`` before the outcome
  is recorded (G1 §6).
* **4.16.4** :meth:`Phase4DreamIntegration.explore_mice` —
  ``ApperceptionGenerative`` produces seeded-deterministic MICE exploration
  candidates during the NREM/REM phases.
* **4.16.5** :meth:`Phase4DreamIntegration.resolve_ghost_anchors` —
  ``SOULManager.get_identity_anchors()`` (the 7 narrative Ghost Anchors)
  grounds the dream cycle's Ghost Anchor context instead of a hardcoded map.
* **G1 §7** :meth:`Phase4DreamIntegration.persist_snapshot` — the dream
  cycle state (signature + evolution after delta application) is written to
  the atomic JSON snapshot at the end of every cycle.

Dependency note (ADR 003): identity stays independently deployable. The
cross-service collaborators (``autonomy_core.counterfactual.CounterfactualPatch``,
``apperception.layer.ApperceptionGenerative``) are imported lazily and every
method is fail-soft — a missing sibling service degrades that extension only,
never the dream cycle itself. ``MayumiReview`` is in-service (identity) and
imports directly.

PRERS delta semantics (4.16.1): postmortem consolidation is *positive*
learning — the cognitive substrate of a coupling stressed by an incident is
strengthened so the next activation is better prepared (weakening is the
rewire phase's job and is Mayumi-gated). Deltas are renormalized by
``SOULManager.apply_prers_deltas`` with the configured learning rate.
"""

from __future__ import annotations

import logging
import sys
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from identity.mayumi_review import MayumiReview, RewireProposal
from identity.postmortem import EventSeverity
from identity.soul_manager import DEFAULT_GHOST_ANCHORS

logger = logging.getLogger(__name__)

__all__ = [
    "COUPLING_TO_PRERS",
    "DEFAULT_COUNTERFACTUAL_N",
    "DEFAULT_GENERATIVE_DIM",
    "DEFAULT_PRERS_LEARNING_RATE",
    "DREAM_GENERATIVE_SEED",
    "ETHICAL_A_O_IMPACT_AWAY",
    "ETHICAL_A_O_IMPACT_TOWARD",
    "SEVERITY_LEARNING_WEIGHTS",
    "Phase4DreamIntegration",
    "Phase4DreamOutcome",
]

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

#: Coupling pattern -> PRERS-11 dimensions it stresses (mirrors
#: ``SOULManager.update_signature`` so dream deltas and coupling activations
#: move the same substrate).
COUPLING_TO_PRERS: dict[str, tuple[str, ...]] = {
    "tactical_A_W": ("PRER-1", "PRER-3", "PRER-4", "PRER-7"),
    "strategic_A_W": ("PRER-1", "PRER-3", "PRER-4", "PRER-7"),
    "ethical_A_O": ("PRER-2", "PRER-6"),
    "pattern_A_W": ("PRER-8",),
    "exploratory_A_W": ("PRER-9", "PRER-10"),
}

#: Severity -> learning weight for postmortem consolidation (4.16.1).
SEVERITY_LEARNING_WEIGHTS: dict[str, float] = {
    "critical": 0.20,
    "high": 0.12,
    "medium": 0.06,
    "low": 0.03,
}

#: Seed for the ApperceptionGenerative RNG — dream cycles must be
#: reproducible (4.7: seeded RNG survives ``reset()``).
DREAM_GENERATIVE_SEED = 416

#: Embedding dimension of the dream-generative apperception layer.
DEFAULT_GENERATIVE_DIM = 256

#: Counterfactual alternatives generated per rewire proposal (4.16.3).
DEFAULT_COUNTERFACTUAL_N = 3

#: Learning rate handed to ``SOULManager.apply_prers_deltas``.
DEFAULT_PRERS_LEARNING_RATE = 0.1

#: Ethical A↔O impact assigned when a rewire moves AWAY from ethical_A_O
#: (hard-reject territory per the Mayumi floor < -0.5) and TOWARD it.
ETHICAL_A_O_IMPACT_AWAY = -0.75
ETHICAL_A_O_IMPACT_TOWARD = 0.75


def _clip01(value: float) -> float:
    return float(max(0.0, min(1.0, value)))


def _bootstrap_service_paths() -> None:
    """Add sibling-service ``src`` dirs to ``sys.path`` when present.

    autonomy-core and apperception are NOT hard dependencies of identity
    (ADR 003); when they are checked out next to identity (monorepo layout)
    their sources are made importable. Missing services simply stay absent
    and the dependent extension degrades to a no-op.
    """
    services_dir = Path(__file__).resolve().parents[3]
    for name in ("autonomy-core", "apperception"):
        src = services_dir / name / "src"
        if src.is_dir() and str(src) not in sys.path:
            sys.path.append(str(src))


# ---------------------------------------------------------------------------
# Outcome container
# ---------------------------------------------------------------------------


@dataclass
class Phase4DreamOutcome:
    """Aggregated Phase 4 artifacts of one dream cycle (G6 acceptance surface).

    All fields are JSON-safe; :meth:`to_dict` feeds persistence/retention.
    """

    ghost_anchors: dict[int, str] = field(default_factory=dict)
    prers_deltas_applied: dict[str, float] = field(default_factory=dict)
    lucidity_markers: dict[str, float] = field(default_factory=dict)
    lucidity_stress_event: dict[str, Any] | None = None
    counterfactual_evaluations: list[dict[str, Any]] = field(default_factory=list)
    mayumi_reviews: list[dict[str, Any]] = field(default_factory=list)
    mice_candidates: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    snapshot_saved: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ghost_anchors": {str(k): v for k, v in self.ghost_anchors.items()},
            "prers_deltas_applied": dict(self.prers_deltas_applied),
            "lucidity_markers": dict(self.lucidity_markers),
            "lucidity_stress_event": self.lucidity_stress_event,
            "counterfactual_evaluations": list(self.counterfactual_evaluations),
            "mayumi_reviews": list(self.mayumi_reviews),
            "mice_candidates": {
                phase: list(cands) for phase, cands in self.mice_candidates.items()
            },
            "snapshot_saved": self.snapshot_saved,
        }


# ---------------------------------------------------------------------------
# Integration
# ---------------------------------------------------------------------------


class Phase4DreamIntegration:
    """Phase 4 extensions for :class:`identity.dream.DreamCycle`.

    Args:
        config: Identity config (passed through to lazily built deps).
        soul_manager: Soul facade (``identity.soul.SoulManager``) or the rich
            ``SOULManager``; ``DreamCycle`` attaches its own manager at cycle
            start so test swaps are picked up.
        generative: Injectable ``ApperceptionGenerative``-shaped object
            (``explore(memory, soul_modulation, current)``); built lazily
            from ``apperception.layer`` when absent.
        counterfactual_patch: Injectable ``CounterfactualPatch``; built
            lazily from ``autonomy_core.counterfactual`` when absent.
        mayumi_review: Injectable reviewer (default: fresh
            :class:`MayumiReview`).
        voice_safety_monitor: Optional monitor receiving lucidity markers via
            the duck-typed ``observe_lucidity(voice_id, markers, stress_event)``
            hook (the concrete VoiceSafetyMonitor lands with Phase 5).
        stress_detector: Optional duck-typed stress source for Mayumi
            (``compute_channel_levels()`` or a ``levels`` mapping).
    """

    def __init__(
        self,
        config: Any | None = None,
        *,
        soul_manager: Any | None = None,
        generative: Any | None = None,
        counterfactual_patch: Any | None = None,
        mayumi_review: MayumiReview | None = None,
        voice_safety_monitor: Any | None = None,
        stress_detector: Any | None = None,
        generative_seed: int = DREAM_GENERATIVE_SEED,
        generative_dim: int = DEFAULT_GENERATIVE_DIM,
        counterfactual_n: int = DEFAULT_COUNTERFACTUAL_N,
        prers_learning_rate: float = DEFAULT_PRERS_LEARNING_RATE,
        snapshot_path: Any | None = None,
    ) -> None:
        self.config = config
        self._soul_manager = soul_manager
        self._generative = generative
        self._generative_unavailable: str | None = None
        self._counterfactual = counterfactual_patch
        self._counterfactual_unavailable: str | None = None
        self.mayumi_review = mayumi_review if mayumi_review is not None else MayumiReview()
        self.voice_safety_monitor = voice_safety_monitor
        self.stress_detector = stress_detector
        self.generative_seed = generative_seed
        self.generative_dim = generative_dim
        self.counterfactual_n = max(1, int(counterfactual_n))
        self.prers_learning_rate = float(prers_learning_rate)
        #: Optional G1 §7 snapshot override (tests); None -> manager default.
        self.snapshot_path = snapshot_path

    # -- soul binding ---------------------------------------------------------

    @property
    def soul_manager(self) -> Any | None:
        return self._soul_manager

    @soul_manager.setter
    def soul_manager(self, value: Any | None) -> None:
        self._soul_manager = value

    def attach_soul_manager(self, soul_manager: Any | None) -> None:
        """Bind the dream cycle's soul manager (called at cycle start)."""
        self._soul_manager = soul_manager

    # -- 4.16.5 Ghost Anchor grounding ----------------------------------------

    def resolve_ghost_anchors(self, fallback: dict[int, str] | None = None) -> dict[int, str]:
        """Resolve the 7 Ghost Anchors from SOULManager (4.16.5).

        Tries the rich manager's ``get_identity_anchors()`` (via the facade's
        ``manager`` property when present), then the facade's
        ``get_ghost_anchors()``. The first call returning a non-empty
        ``{int: str}`` mapping wins; anything else falls back to
        ``fallback`` (default: :data:`DEFAULT_GHOST_ANCHORS`).
        """
        default = dict(fallback) if fallback else dict(DEFAULT_GHOST_ANCHORS)
        soul = self._soul_manager
        if soul is None:
            return default

        candidates: list[Any] = []
        rich = getattr(soul, "manager", None)
        if rich is not None and hasattr(rich, "get_identity_anchors"):
            candidates.append(rich.get_identity_anchors)
        if hasattr(soul, "get_ghost_anchors"):
            candidates.append(soul.get_ghost_anchors)
        if hasattr(soul, "get_identity_anchors"):
            candidates.append(soul.get_identity_anchors)

        for getter in candidates:
            try:
                anchors = getter()
            except Exception as exc:  # fail-soft: next candidate / fallback
                logger.debug("Ghost anchor getter failed (%s); trying next", exc)
                continue
            coerced = _coerce_anchor_mapping(anchors)
            if coerced:
                return coerced
        logger.warning("Ghost Anchor grounding unavailable; using default anchors")
        return default

    # -- 4.16.1 postmortem PRERS deltas ---------------------------------------

    def apply_postmortem_prers_deltas(
        self,
        records: list[Any] | None,
        learning_rate: float | None = None,
    ) -> dict[str, float]:
        """Consolidate postmortem records into PRERS deltas and apply them.

        Two derivation rules (documented in the module docstring):

        * coupling types on the event map to the PRERS dimensions they
          stress, scaled by severity weight x synthesis confidence;
        * explicit numeric procedural updates (``value``/``delta``/... keyed
          by a ``PRER-N`` name or coupling pattern) pass through.

        Returns the normalized ``{PRER-N: delta}`` map actually submitted to
        ``SOULManager.apply_prers_deltas`` (empty when nothing applied).
        Never raises into the dream cycle.
        """
        rate = self.prers_learning_rate if learning_rate is None else float(learning_rate)
        try:
            deltas = self._compute_postmortem_deltas(records or [])
            if not deltas:
                return {}
            soul = self._soul_manager
            if soul is None:
                logger.debug("No soul manager bound; postmortem PRERS deltas dropped")
                return {}
            soul.apply_prers_deltas(deltas, learning_rate=rate)
            logger.info(
                "Dream 4.16.1: applied %d PRERS delta(s) from postmortem (rate=%.3f)",
                len(deltas),
                rate,
            )
            return {dim: float(value) for dim, value in deltas.items()}
        except Exception:
            logger.exception("Dream 4.16.1: postmortem PRERS delta application failed")
            return {}

    def _compute_postmortem_deltas(self, records: list[Any]) -> dict[str, float]:
        deltas: dict[str, float] = {}
        for record in records:
            try:
                self._absorb_record(record, deltas)
            except Exception as exc:
                logger.debug("Skipping malformed postmortem record (%s)", exc)
        return deltas

    def _absorb_record(self, record: Any, deltas: dict[str, float]) -> None:
        event = getattr(record, "event", None)
        if event is None:
            return
        synthesis = getattr(record, "cross_voice_synthesis", None)

        weight = _severity_learning_weight(getattr(event, "severity", None))
        confidence = 1.0
        if synthesis is not None:
            try:
                confidence = _clip01(float(getattr(synthesis, "confidence", 1.0)))
            except (TypeError, ValueError):
                confidence = 1.0

        # Rule 1: coupling types -> PRERS dimensions (severity-scaled learning).
        if weight > 0.0:
            for coupling_type in getattr(event, "coupling_types", None) or []:
                dims = COUPLING_TO_PRERS.get(_enum_value(coupling_type))
                if not dims:
                    continue
                per_dim = weight * confidence / len(dims)
                for dim in dims:
                    deltas[dim] = deltas.get(dim, 0.0) + per_dim

        # Rule 2: explicit numeric procedural updates.
        updates = getattr(synthesis, "procedural_updates", None) or []
        if isinstance(updates, dict):
            updates = [
                {"pattern": key, "value": value} for key, value in updates.items()
            ]
        for update in updates if isinstance(updates, list) else []:
            self._absorb_procedural_update(update, deltas)

    @staticmethod
    def _absorb_procedural_update(update: Any, deltas: dict[str, float]) -> None:
        if not isinstance(update, dict):
            return
        value = None
        for key in ("value", "delta", "update", "magnitude"):
            if key in update:
                try:
                    value = float(update[key])
                except (TypeError, ValueError):
                    value = None
                if value is not None:
                    break
        if value is None:
            return
        dim_key = None
        for key in ("prer", "dimension", "pattern", "coupling"):
            if key in update and isinstance(update[key], str):
                dim_key = update[key].strip()
                break
        if not dim_key:
            return
        dims = COUPLING_TO_PRERS.get(dim_key)
        if dims:
            for dim in dims:
                deltas[dim] = deltas.get(dim, 0.0) + value / len(dims)
        elif dim_key.upper().startswith("PRER-"):
            deltas[dim_key.upper()] = deltas.get(dim_key.upper(), 0.0) + value

    # -- 4.16.2 lucidity markers ------------------------------------------------

    def measure_lucidity(self, voice_id: str | None = None) -> dict[str, Any]:
        """Measure signature drift and build VoiceSafetyMonitor lucidity markers.

        Returns ``{"markers": {...}, "stress_event": {...} | None,
        "monitor_fed": bool}`` where markers carry the drift decomposition
        plus ``lucidity_score = 1 - cosine_distance`` (1.0 = perfectly
        aligned with the baseline identity signature). The stress event
        follows the G1 §5 schema (A_A channel) and is fed to the injected
        monitor through ``observe_lucidity`` when that hook exists.
        Never raises into the dream cycle.
        """
        result: dict[str, Any] = {
            "markers": {},
            "stress_event": None,
            "monitor_fed": False,
        }
        soul = self._soul_manager
        if soul is None:
            return result

        markers: dict[str, float] = {}
        try:
            drift = soul.measure_signature_drift()
            if isinstance(drift, dict) and "cosine_distance" in drift:
                markers = {
                    "cosine_distance": float(drift["cosine_distance"]),
                    "magnitude_change": float(drift.get("magnitude_change", 0.0)),
                    "current_magnitude": float(drift.get("current_magnitude", 0.0)),
                    "baseline_magnitude": float(drift.get("baseline_magnitude", 0.0)),
                }
                markers["lucidity_score"] = _clip01(1.0 - markers["cosine_distance"])
        except Exception:
            logger.exception("Dream 4.16.2: signature drift measurement failed")

        result["markers"] = markers
        result["stress_event"] = self._build_lucidity_stress_event(soul, markers, voice_id)
        if result["stress_event"] is not None:
            result["monitor_fed"] = self._feed_voice_safety_monitor(
                voice_id, markers, result["stress_event"]
            )
        return result

    @staticmethod
    def _build_lucidity_stress_event(
        soul: Any,
        markers: dict[str, float],
        voice_id: str | None,
    ) -> dict[str, Any] | None:
        """G1 §5 StressEvent for the A_A channel (rich manager first)."""
        rich = getattr(soul, "manager", soul)
        emitter = getattr(rich, "drift_stress_event", None)
        if callable(emitter):
            try:
                event = emitter(voice_id)
                if isinstance(event, dict) and event.get("channel") == "A_A":
                    return event
            except Exception as exc:
                logger.debug("drift_stress_event() failed (%s); building manually", exc)
        if not markers:
            return None
        return {
            "voice_id": voice_id or _enum_value(getattr(soul, "voice_id", None)) or "unknown",
            "channel": "A_A",
            "level": markers["cosine_distance"],
            "timestamp": time.time(),
            "context": {
                "magnitude_change": markers["magnitude_change"],
                "current_magnitude": markers["current_magnitude"],
                "lucidity_score": markers.get("lucidity_score", 0.0),
            },
            "source_module": "dream_cycle",
        }

    def _feed_voice_safety_monitor(
        self,
        voice_id: str | None,
        markers: dict[str, float],
        stress_event: dict[str, Any],
    ) -> bool:
        monitor = self.voice_safety_monitor
        if monitor is None:
            return False
        hook = getattr(monitor, "observe_lucidity", None)
        if not callable(hook):
            return False
        try:
            hook(voice_id or "unknown", markers, stress_event)
            return True
        except Exception:
            logger.exception("VoiceSafetyMonitor.observe_lucidity failed (non-fatal)")
            return False

    # -- 4.16.3 counterfactual + Mayumi post-voice review ----------------------

    def review_rewiring(
        self,
        decisions: list[Any] | None,
        state_vector: Any | None = None,
        cycle: int | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        """Post-voice processing: counterfactual rank + Mayumi review of rewires.

        For every :class:`identity.rewire_integration.RewireDecision` that
        carries a legacy proposal:

        1. convert it to the Phase 4.11 ``RewireProposal`` contract
           (ethical impact: away from ethical_A_O → hard-reject territory,
           toward ethical_A_O → strengthening);
        2. generate ``counterfactual_n`` alternatives and rank them by
           Expected Free Energy (``CounterfactualPatch``, G1 §4 state when
           available);
        3. run ``MayumiReview.review_rewire_proposal`` (G1 §6) with the bound
           soul manager (PRER-7/PRER-9 modulation) and stress detector.

        Returns ``{"counterfactual_evaluations": [...], "mayumi_reviews":
        [...]}``. Never raises into the dream cycle.
        """
        result: dict[str, list[dict[str, Any]]] = {
            "counterfactual_evaluations": [],
            "mayumi_reviews": [],
        }
        if not decisions:
            return result
        cycle_val = 0 if cycle is None else int(cycle)

        for idx, decision in enumerate(decisions):
            legacy = getattr(decision, "proposal", None)
            if legacy is None:
                continue
            try:
                proposal = self._to_mayumi_proposal(decision, idx, cycle_val, state_vector)
            except Exception:
                logger.exception(
                    "Dream 4.16.3: legacy rewire proposal conversion failed (idx=%d)", idx
                )
                continue
            result["counterfactual_evaluations"].extend(
                self._counterfactual_evaluations(proposal, decision, state_vector)
            )
            result["mayumi_reviews"].append(
                self._mayumi_review_record(proposal, decision)
            )
        return result

    def _to_mayumi_proposal(
        self,
        decision: Any,
        idx: int,
        cycle: int,
        state_vector: Any | None,
    ) -> RewireProposal:
        """Convert a legacy dream rewire decision to the 4.11 contract."""
        legacy = decision.proposal
        voice = _enum_value(getattr(legacy, "voice", None)) or "unknown"
        current = _enum_value(getattr(legacy, "current_coupling", None))
        proposed = _enum_value(getattr(legacy, "proposed_coupling", None))
        if not current or not proposed:
            raise ValueError("legacy proposal missing coupling types")

        current_strength = 0.5
        couplings = getattr(state_vector, "active_couplings", None)
        if isinstance(couplings, dict) and current in couplings:
            try:
                current_strength = _clip01(float(couplings[current]))
            except (TypeError, ValueError):
                current_strength = 0.5

        # Topology change: strength is held (rebalance); the ethical direction
        # is carried by the A↔O impact estimate.
        if current == "ethical_A_O" and proposed != "ethical_A_O":
            impact = ETHICAL_A_O_IMPACT_AWAY
        elif proposed == "ethical_A_O" and current != "ethical_A_O":
            impact = ETHICAL_A_O_IMPACT_TOWARD
        else:
            impact = 0.0

        try:
            trigger_error = float(getattr(decision, "trigger_error", 0.0) or 0.0)
        except (TypeError, ValueError):
            trigger_error = 0.0

        return RewireProposal(
            proposal_id=f"rw-dream-{cycle}-{idx:02d}-{voice}-{current}-{proposed}",
            coupling_id=current,
            change_type="rebalance",
            current_strength=current_strength,
            proposed_strength=current_strength,
            rationale=str(getattr(legacy, "rationale", "") or ""),
            ethical_A_O_impact=impact,
            voice_id=voice,
            metadata={
                "source": "dream_rewire_phase",
                "stage": str(getattr(decision, "stage", "") or ""),
                "applied": bool(getattr(decision, "applied", False)),
                "trigger_error": trigger_error,
                "prers_gate_score": float(
                    getattr(legacy, "prers_gate_score", 0.0) or 0.0
                ),
                "proposed_coupling": proposed,
                "violations": list(getattr(decision, "violations", None) or []),
            },
            timestamp=float(getattr(legacy, "timestamp", 0.0) or 0.0),
        )

    def _counterfactual_evaluations(
        self,
        proposal: RewireProposal,
        decision: Any,
        state_vector: Any | None,
    ) -> list[dict[str, Any]]:
        patch = self._get_counterfactual()
        if patch is None:
            return []
        try:
            trigger_error = float(proposal.metadata.get("trigger_error", 0.0) or 0.0)
            plan = {
                "plan_id": proposal.proposal_id,
                "op": "rewire",
                "type": "coupling_topology_change",
                "coupling": proposal.coupling_id,
                "proposed_coupling": proposal.metadata.get("proposed_coupling", ""),
                "voice": proposal.voice_id,
                "trigger_error": trigger_error,
                # CounterfactualPatch contract: effects map name -> numeric
                # magnitude (soften/intensify/reverse scale the values).
                "effects": {"coupling_rewire": max(0.0, trigger_error)},
            }
            plans = patch.generate_counterfactuals(
                plan, state=state_vector, n=self.counterfactual_n
            )
            ranked = patch.rank_counterfactuals(plans, state=state_vector)
            return [self._serialize_evaluation(eval_result) for eval_result in ranked]
        except Exception:
            logger.exception(
                "Dream 4.16.3: counterfactual generation/ranking failed for %s",
                proposal.proposal_id,
            )
            return []

    @staticmethod
    def _serialize_evaluation(eval_result: Any) -> dict[str, Any]:
        def _num(name: str) -> float:
            try:
                return float(getattr(eval_result, name, 0.0) or 0.0)
            except (TypeError, ValueError):
                return 0.0

        return {
            "plan_id": str(getattr(eval_result, "plan_id", "")),
            "variant": str(getattr(eval_result, "variant", "")),
            "rank": int(getattr(eval_result, "rank", 0) or 0),
            "expected_free_energy": _num("expected_free_energy"),
            "valence": _num("valence"),
            "risk": _num("risk"),
            "ethical": _num("ethical"),
            "confidence": _num("confidence"),
        }

    def _mayumi_review_record(
        self, proposal: RewireProposal, decision: Any
    ) -> dict[str, Any]:
        try:
            review = self.mayumi_review.review_rewire_proposal(
                proposal,
                soul_manager=self._soul_manager,
                stress_detector=self.stress_detector,
            )
            return {
                "proposal_id": proposal.proposal_id,
                "voice": proposal.voice_id,
                "coupling_id": proposal.coupling_id,
                "stage": str(getattr(decision, "stage", "") or ""),
                "applied": bool(getattr(decision, "applied", False)),
                "decision": review.decision.value,
                "confidence": float(review.confidence),
                "reasoning": review.reasoning,
                "score": float(review.score),
                "modified": review.modified_proposal is not None,
                "ethical_A_O_impact": float(proposal.ethical_A_O_impact),
            }
        except Exception:
            logger.exception("Dream 4.16.3: Mayumi review failed for %s", proposal.proposal_id)
            return {
                "proposal_id": proposal.proposal_id,
                "voice": proposal.voice_id,
                "coupling_id": proposal.coupling_id,
                "stage": str(getattr(decision, "stage", "") or ""),
                "applied": bool(getattr(decision, "applied", False)),
                "decision": "error",
                "confidence": 0.0,
                "reasoning": "Mayumi review failed (fail-soft)",
                "score": 0.0,
                "modified": False,
                "ethical_A_O_impact": float(proposal.ethical_A_O_impact),
            }

    def _get_counterfactual(self) -> Any | None:
        """Lazy ``CounterfactualPatch`` (autonomy-core), None when unavailable."""
        if self._counterfactual is not None:
            return self._counterfactual
        if self._counterfactual_unavailable is not None:
            return None
        try:
            _bootstrap_service_paths()
            from autonomy_core.counterfactual import CounterfactualPatch

            self._counterfactual = CounterfactualPatch()
        except Exception as exc:
            self._counterfactual_unavailable = f"{type(exc).__name__}: {exc}"
            logger.warning(
                "CounterfactualPatch unavailable (%s); 4.16.3 counterfactual "
                "ranking skipped",
                self._counterfactual_unavailable,
            )
        return self._counterfactual

    # -- 4.16.4 generative MICE exploration ------------------------------------

    def explore_mice(self, phase: str, memory: dict | None = None) -> list[dict[str, Any]]:
        """Produce MICE exploration candidates via ``ApperceptionGenerative``.

        Called from the NREM (candidate generation) and REM (generation +
        ranking) phases. Seeded-deterministic: the same ``generative_seed``
        yields reproducible dream cycles. Returns serialized candidates
        (JSON-safe); empty list when the apperception service is unavailable
        or exploration fails (fail-soft).
        """
        generative = self._get_generative()
        if generative is None:
            return []
        try:
            candidates = generative.explore(
                memory=memory if memory is not None else self._dream_memory(),
                soul_modulation=self._soul_modulation(),
                current=None,
            )
            return [self._serialize_candidate(candidate, phase) for candidate in candidates]
        except Exception:
            logger.exception("Dream 4.16.4: MICE exploration failed in %s phase", phase)
            return []

    @staticmethod
    def rank_mice_candidates(candidates: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
        """Rank serialized MICE candidates by novelty (descending)."""
        try:
            return sorted(
                candidates or [],
                key=lambda candidate: float(candidate.get("novelty", 0.0)),
                reverse=True,
            )
        except Exception:
            return list(candidates or [])

    def _get_generative(self) -> Any | None:
        """Lazy ``ApperceptionGenerative`` (apperception service), None if absent."""
        if self._generative is not None:
            return self._generative
        if self._generative_unavailable is not None:
            return None
        try:
            _bootstrap_service_paths()
            import numpy as np
            from apperception.layer import ApperceptionLayer

            # Deterministic ground from the dream seed: ApperceptionLayer's
            # default ground uses the UNSEEDED global RNG, which would break
            # reproducible dream cycles (mass_consistent novelty depends on it).
            ground_rng = np.random.default_rng(self.generative_seed)
            ground = ground_rng.normal(0.0, 0.1, self.generative_dim)
            layer = ApperceptionLayer(
                dim=self.generative_dim,
                ground=ground,
                generative_seed=self.generative_seed,
            )
            self._generative = layer.generative
        except Exception as exc:
            self._generative_unavailable = f"{type(exc).__name__}: {exc}"
            logger.warning(
                "ApperceptionGenerative unavailable (%s); 4.16.4 MICE "
                "exploration skipped",
                self._generative_unavailable,
            )
        return self._generative

    def _dream_memory(self) -> dict[str, Any]:
        """Dream memory context for generative exploration (fail-soft)."""
        memory: dict[str, Any] = {"source": "soul_manager"}
        soul = self._soul_manager
        if soul is None:
            return memory
        try:
            core = soul.get_irreducible_core()
            if isinstance(core, list):
                memory["crystallized_concepts"] = len(core)
        except Exception:
            logger.debug("Irreducible core read failed; memory context minimal")
        return memory

    def _soul_modulation(self) -> dict[str, Any]:
        """SOUL evolution modulation for generative exploration (fail-soft)."""
        soul = self._soul_manager
        if soul is None:
            return {}
        try:
            modulation = soul.get_evolution_modulation()
            if isinstance(modulation, dict):
                return modulation
        except Exception:
            logger.debug("Evolution modulation read failed; using neutral modulation")
        return {}

    @staticmethod
    def _serialize_candidate(candidate: Any, phase: str) -> dict[str, Any]:
        thought = getattr(candidate, "thought", None)

        def _thought_num(name: str) -> float:
            try:
                return float(getattr(thought, name, 0.0) or 0.0)
            except (TypeError, ValueError):
                return 0.0

        return {
            "phase": phase,
            "mice_drive": str(getattr(candidate, "mice_drive", "") or ""),
            "hypothesis": str(getattr(candidate, "hypothesis", "") or ""),
            "novelty": _clip01(float(getattr(candidate, "novelty", 0.0) or 0.0)),
            "ground_alignment": _thought_num("ground_alignment"),
            "magnitude": _thought_num("magnitude"),
            "persistence": _thought_num("persistence"),
        }

    # -- G1 §7 atomic snapshot ---------------------------------------------------

    def persist_snapshot(self) -> bool:
        """Write the atomic JSON snapshot of the post-dream soul state (G1 §7).

        Returns True when ``save_state()`` completed. Never raises: snapshot
        persistence is best-effort inside the dream cycle.
        """
        soul = self._soul_manager
        if soul is None:
            return False
        try:
            if self.snapshot_path is not None:
                soul.save_state(self.snapshot_path)
            else:
                soul.save_state()
            logger.info("Dream G1 §7: soul state snapshot persisted")
            return True
        except Exception:
            logger.exception("Dream G1 §7: snapshot persistence failed (non-fatal)")
            return False


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _enum_value(value: Any) -> str:
    """Normalize an enum/StrEnum/str identifier to a plain string."""
    if value is None:
        return ""
    if isinstance(value, Enum):
        return str(value.value)
    return str(value)


def _severity_learning_weight(severity: Any) -> float:
    """Map an EventSeverity (enum, int value or name string) to its weight."""
    if severity is None:
        return 0.0
    if isinstance(severity, EventSeverity):
        return SEVERITY_LEARNING_WEIGHTS.get(severity.name.lower(), 0.0)
    if isinstance(severity, bool):
        return 0.0
    if isinstance(severity, int):
        try:
            return SEVERITY_LEARNING_WEIGHTS.get(EventSeverity(severity).name.lower(), 0.0)
        except ValueError:
            return 0.0
    if isinstance(severity, str):
        return SEVERITY_LEARNING_WEIGHTS.get(severity.strip().lower(), 0.0)
    return 0.0


def _coerce_anchor_mapping(raw: Any) -> dict[int, str]:
    """Coerce a ghost-anchor mapping to ``{int: str}``; empty when invalid."""
    if not isinstance(raw, dict) or not raw:
        return {}
    anchors: dict[int, str] = {}
    for key, value in raw.items():
        try:
            anchors[int(key)] = str(value)
        except (TypeError, ValueError):
            continue
    return anchors
