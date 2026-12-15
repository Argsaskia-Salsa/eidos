"""MayumiReview — meta-coupling review of rewiring proposals (Phase 4.11, G1 §6).

Mayumi (Coordinator_A_A) is the meta-coupling voice: :class:`MayumiReview`
reviews ``RewiringController`` proposals *before* they are applied (Phase 5
integration: ``RewiringController.propose_rewire()`` calls
``review_rewire_proposal()`` first) and can approve, modify (dampen), or
reject them.

Public API (G1 §6):

* :class:`RewireProposal` — proposal contract: ``proposal_id``,
  ``coupling_id``, ``change_type``, ``current_strength`` /
  ``proposed_strength``, ``rationale``, ``ethical_A_O_impact``, ``voice_id``.
* :class:`ReviewResult` — verdict: ``decision`` (approve/modify/reject),
  ``modified_proposal``, ``confidence``, ``reasoning``, ``prers_modulation``
  (PRER-7 / PRER-9).
* :class:`MayumiReview.review_rewire_proposal(proposal, soul_manager, stress_detector)`

PRERS naming note (G4 review): the Phase 4.11 card labels PRER-7 "Critical
Thinking" and PRER-9 "Metacognition"; the canonical single source
``eidos_shared.types.PRERS_DIMENSIONS`` (PHASE4_KANBAN.md §274) maps
PRER-7 → Compositionality and PRER-9 → Causal. This module resolves the
dimension *indices* from the canonical list (never hardcodes them) and uses
the card's review semantics:

* **PRER-7 (reviewer capability)** — high values boost approval confidence
  (G4 acceptance: "High PRER-7 → approve with confidence boost").
* **PRER-9 (reviewer caution)** — high values scale decision thresholds up
  (stricter review: borderline approvals become modifications).

Thresholds mirror ``autonomy-core/config/thresholds.yaml`` section ``mayumi``
(``low_confidence_threshold: 0.5``, ``ethical_floor: 0.1``,
``rate_limit_per_hour: 1``) plus the G4 hard rule ``ethical_A_O_impact <
-0.5 → reject``. Inject a ``thresholds`` dict to override any value.

Note: this module's :class:`RewireProposal` is the Phase 4.11 meta-coupling
contract and is intentionally distinct from the legacy Phase 2
``identity.rewiring.RewireProposal`` (which stays untouched for backward
compatibility). ``identity/__init__`` keeps exporting the legacy name; import
this one from ``identity.mayumi_review`` directly.
"""

from __future__ import annotations

import logging
import math
import time
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any

from eidos_shared.types import PRERS_DIMENSIONS

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_THRESHOLDS",
    "NEUTRAL_PRERS",
    "PRER7_INDEX",
    "PRER9_INDEX",
    "MayumiReview",
    "ReviewDecision",
    "ReviewResult",
    "RewireProposal",
]

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

#: Canonical indices (single source: eidos_shared.types.PRERS_DIMENSIONS).
PRER7_INDEX: int = PRERS_DIMENSIONS.index("PRER-7")
PRER9_INDEX: int = PRERS_DIMENSIONS.index("PRER-9")

#: SOULManager baseline signature is the uniform unit-sphere vector 1/√11;
#: PRER values near this are treated as neutral for modulation purposes.
NEUTRAL_PRERS: float = 1.0 / math.sqrt(11.0)  # ≈ 0.3015

#: Default thresholds — ``mayumi`` section of thresholds.yaml + G4 hard rules.
DEFAULT_THRESHOLDS: dict[str, float] = {
    # G4 acceptance: ethical_A_O_impact < -0.5 → reject (hard floor).
    "reject_threshold": -0.5,
    # thresholds.yaml mayumi.low_confidence_threshold — approve requires score ≥.
    "approve_threshold": 0.5,
    # Below approve_threshold but ≥ modify_threshold → dampened modification.
    "modify_threshold": 0.25,
    # thresholds.yaml mayumi.ethical_floor — ethically borderline band below this.
    "ethical_floor": 0.1,
    # thresholds.yaml mayumi.rate_limit_per_hour — approvals per coupling/hour.
    "rate_limit_per_hour": 1,
    # Fraction of the change retained when Mayumi modifies a proposal.
    "dampening": 0.5,
    # A_O stress channel level at/above which ethical weakening is rejected.
    "a_o_stress_high": 0.6,
    # PRER-7 confidence-boost coefficient (approval confidence += boost * Δprer7).
    "prers7_boost": 0.3,
    # PRER-9 strictness coefficient (thresholds *= 1 + coef * Δprer9).
    "prers9_strictness": 0.4,
    # Neutral PRER reference for modulation deltas.
    "neutral_prers": NEUTRAL_PRERS,
}

# Score composition weights (must sum to 1.0).
_WEIGHT_ETHICAL = 0.5
_WEIGHT_MAGNITUDE = 0.25
_WEIGHT_STRESS = 0.15
_WEIGHT_PRER7 = 0.10

#: Change types recognised on a proposal (case-insensitive).
CHANGE_TYPES = ("strengthen", "weaken", "rebalance")


def _clip01(value: float) -> float:
    return float(max(0.0, min(1.0, value)))


# ---------------------------------------------------------------------------
# Dataclasses (G1 §6)
# ---------------------------------------------------------------------------


class ReviewDecision(StrEnum):
    """Verdict of a Mayumi meta-coupling review."""

    APPROVE = "approve"
    MODIFY = "modify"
    REJECT = "reject"


@dataclass
class RewireProposal:
    """A rewiring proposal submitted to MayumiReview (Phase 4.11 contract).

    Attributes:
        proposal_id: Unique proposal identifier.
        coupling_id: Target coupling (e.g. ``ethical_A_O``, ``strategic_A_W``).
        change_type: ``strengthen`` / ``weaken`` / ``rebalance`` (informational;
            the delta sign is authoritative for ethical direction checks).
        current_strength: Current coupling strength, [0, 1].
        proposed_strength: Proposed coupling strength, [0, 1].
        rationale: Free-text justification from the proposing controller.
        ethical_A_O_impact: Estimated impact on the ethical A↔O coupling in
            [-1, 1]; values below ``reject_threshold`` (-0.5) are hard-rejected.
        voice_id: Voice the rewire affects (attribution, G1 §5).
        metadata: Extra context carried through to the modified proposal.
        timestamp: Proposal creation time (epoch seconds).
    """

    proposal_id: str
    coupling_id: str
    change_type: str
    current_strength: float
    proposed_strength: float
    rationale: str = ""
    ethical_A_O_impact: float = 0.0
    voice_id: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)

    @property
    def delta(self) -> float:
        """Signed strength change (proposed - current)."""
        return float(self.proposed_strength) - float(self.current_strength)

    @property
    def is_strengthening(self) -> bool:
        return self.delta > 0.0

    @property
    def is_weakening(self) -> bool:
        return self.delta < 0.0

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["delta"] = self.delta
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RewireProposal:
        known = set(cls.__dataclass_fields__)  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})


@dataclass
class ReviewResult:
    """Outcome of :meth:`MayumiReview.review_rewire_proposal`.

    Attributes:
        decision: ``approve`` / ``modify`` / ``reject``.
        confidence: Review confidence in [0, 1] (higher PRER-7 boosts approvals).
        reasoning: Human-readable explanation of the verdict.
        proposal_id: Echo of the reviewed proposal id.
        modified_proposal: Dampened proposal when ``decision == MODIFY``
            (``None`` otherwise).
        prers_modulation: PRERS modulation actually applied —
            ``PRER-7`` / ``PRER-9`` input values plus ``confidence_boost``
            and ``strictness`` factors.
        score: Weighted decision score in [0, 1] (hard-floor rejects: -1.0).
    """

    decision: ReviewDecision
    confidence: float
    reasoning: str
    proposal_id: str = ""
    modified_proposal: RewireProposal | None = None
    prers_modulation: dict[str, float] = field(default_factory=dict)
    score: float = -1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision.value,
            "confidence": self.confidence,
            "reasoning": self.reasoning,
            "proposal_id": self.proposal_id,
            "modified_proposal": (
                self.modified_proposal.to_dict() if self.modified_proposal else None
            ),
            "prers_modulation": dict(self.prers_modulation),
            "score": self.score,
        }


# ---------------------------------------------------------------------------
# MayumiReview
# ---------------------------------------------------------------------------


class MayumiReview:
    """Meta-coupling reviewer for rewiring proposals (G1 §6).

    Decision procedure (documented for G4 review):

    1. **Hard ethical floor** — ``ethical_A_O_impact < reject_threshold``
       (-0.5) → REJECT with confidence 1.0.
    2. **Always approve toward ethical_A_O** — strengthening the ethical
       coupling is approved (legacy Phase 2 safety rule, retained), with a
       PRER-7 confidence boost.
    3. **Ethical weakening guard** — weakening ``ethical_A_O`` under high
       A_O stress (≥ ``a_o_stress_high``) → REJECT; otherwise MODIFY (dampen).
    4. **Weighted score** — ``0.5·impact + 0.25·(1-|Δ|) + 0.15·(1-stress) +
       0.10·PRER-7``; ≥ approve_threshold → APPROVE, ≥ modify_threshold →
       MODIFY (dampened), else REJECT.
    5. **Rate limit** — more than ``rate_limit_per_hour`` approvals per
       coupling within one hour downgrades APPROVE → MODIFY (runaway
       self-rewiring protection; thresholds.yaml ``mayumi`` section).

    PRERS modulation: PRER-7 boosts approval confidence; PRER-9 scales
    thresholds (caution). Both are read from ``soul_manager.get_signature()``
    via canonical ``PRERS_DIMENSIONS`` indices (fail-soft → neutral).

    Args:
        thresholds: Overrides merged onto :data:`DEFAULT_THRESHOLDS`.
        clock: Injectable time source (epoch seconds) for rate limiting.
    """

    def __init__(
        self,
        thresholds: dict[str, float] | None = None,
        clock: Any | None = None,
    ) -> None:
        self.thresholds: dict[str, float] = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
        self._clock = clock or time.time
        self._approval_log: list[tuple[float, str]] = []

    # -- public API ------------------------------------------------------------

    def review_rewire_proposal(
        self,
        proposal: RewireProposal | dict[str, Any],
        soul_manager: Any | None = None,
        stress_detector: Any | None = None,
    ) -> ReviewResult:
        """Review one rewiring proposal (approve / modify / reject).

        Args:
            proposal: :class:`RewireProposal` (or a mapping/obj carrying the
                same fields). The legacy Phase 2 ``identity.rewiring.
                RewireProposal`` is NOT accepted — convert explicitly.
            soul_manager: Optional ``SOULManager``; PRER-7/PRER-9 are read
                from its signature vector (neutral defaults when absent).
            stress_detector: Optional stress detector exposing
                ``compute_channel_levels()`` (read-only) or a ``levels``
                mapping; A_O level guards ethical weakening.

        Returns:
            :class:`ReviewResult` with the decision, confidence, reasoning,
            dampened ``modified_proposal`` (when MODIFY) and the PRERS
            modulation applied.

        Raises:
            ValueError: If required proposal fields are missing/invalid.
        """
        prop = self._coerce_proposal(proposal)
        prers = self._read_prers(soul_manager)
        stress = self._read_stress(stress_detector)

        neutral = float(self.thresholds["neutral_prers"])
        prer7 = float(prers["PRER-7"])
        prer9 = float(prers["PRER-9"])

        # PRER-9 (caution): high metacognition → stricter thresholds.
        strictness = max(0.5, 1.0 + float(self.thresholds["prers9_strictness"]) * (prer9 - neutral))
        approve_threshold = float(self.thresholds["approve_threshold"]) * strictness
        modify_threshold = float(self.thresholds["modify_threshold"]) * strictness

        # Plain clip to [-1, 1] (NOT a remap — domain is already [-1, 1]).
        impact = max(-1.0, min(1.0, float(prop.ethical_A_O_impact)))
        boost_coeff = float(self.thresholds["prers7_boost"])
        prer7_boost = boost_coeff * max(0.0, prer7 - neutral)

        # 1. Hard ethical floor (G4 acceptance criterion).
        reject_floor = float(self.thresholds["reject_threshold"])
        if prop.ethical_A_O_impact < reject_floor:
            return ReviewResult(
                decision=ReviewDecision.REJECT,
                confidence=1.0,
                reasoning=(
                    f"ethical_A_O_impact {prop.ethical_A_O_impact:.2f} below hard reject "
                    f"threshold {reject_floor:.2f}"
                ),
                proposal_id=prop.proposal_id,
                prers_modulation=self._modulation(prers, boost_coeff, strictness, 0.0),
                score=-1.0,
            )

        # 2. Always approve strengthening toward ethical_A_O (Phase 2 safety rule).
        if prop.coupling_id == "ethical_A_O" and prop.is_strengthening:
            confidence = min(1.0, 0.85 + prer7_boost)
            return ReviewResult(
                decision=ReviewDecision.APPROVE,
                confidence=confidence,
                reasoning=(
                    "strengthening ethical_A_O coupling — always approved "
                    f"(PRER-7 confidence boost +{prer7_boost:.3f})"
                ),
                proposal_id=prop.proposal_id,
                prers_modulation=self._modulation(prers, boost_coeff, strictness, prer7_boost),
                score=1.0,
            )

        # 3. Ethical weakening guard.
        if prop.coupling_id == "ethical_A_O" and prop.is_weakening:
            a_o_level = float(stress.get("A_O", 0.0))
            if a_o_level >= float(self.thresholds["a_o_stress_high"]):
                return ReviewResult(
                    decision=ReviewDecision.REJECT,
                    confidence=0.9,
                    reasoning=(
                        f"weakening ethical_A_O under high A_O stress "
                        f"({a_o_level:.2f} >= {self.thresholds['a_o_stress_high']})"
                    ),
                    proposal_id=prop.proposal_id,
                    prers_modulation=self._modulation(prers, boost_coeff, strictness, 0.0),
                    score=0.0,
                )
            modified = self._dampen(prop, "ethical weakening dampened by Mayumi review")
            return ReviewResult(
                decision=ReviewDecision.MODIFY,
                confidence=0.7,
                reasoning="weakening ethical_A_O — dampened to half the proposed change",
                proposal_id=prop.proposal_id,
                modified_proposal=modified,
                prers_modulation=self._modulation(prers, boost_coeff, strictness, 0.0),
                score=0.0,
            )

        # 4. Weighted score path.
        aggregate_stress = float(stress.get("aggregate", 0.0))
        score = (
            _WEIGHT_ETHICAL * _clip01((impact + 1.0) / 2.0)
            + _WEIGHT_MAGNITUDE * (1.0 - _clip01(abs(prop.delta)))
            + _WEIGHT_STRESS * (1.0 - _clip01(aggregate_stress))
            + _WEIGHT_PRER7 * _clip01(prer7)
        )

        if score >= approve_threshold:
            base_confidence = _clip01(0.5 + (score - approve_threshold))
            decision = ReviewDecision.APPROVE
            confidence = min(1.0, base_confidence + prer7_boost)
            reasoning = (
                f"score {score:.3f} >= approve threshold {approve_threshold:.3f} "
                f"(PRER-7 boost +{prer7_boost:.3f})"
            )
            result = ReviewResult(
                decision=decision,
                confidence=confidence,
                reasoning=reasoning,
                proposal_id=prop.proposal_id,
                prers_modulation=self._modulation(prers, boost_coeff, strictness, prer7_boost),
                score=score,
            )
            # 5. Rate limit: approvals per coupling per hour (thresholds.yaml mayumi).
            if self.check_rate_limit(prop.coupling_id):
                modified = self._dampen(
                    prop, "rate limit exceeded — dampened pending manual review"
                )
                return ReviewResult(
                    decision=ReviewDecision.MODIFY,
                    confidence=_clip01(confidence * 0.8),
                    reasoning=(
                        f"would approve (score {score:.3f}) but rate limit "
                        f"({self.thresholds['rate_limit_per_hour']:.0f}/hour for coupling "
                        f"'{prop.coupling_id}') exceeded — dampened"
                    ),
                    proposal_id=prop.proposal_id,
                    modified_proposal=modified,
                    prers_modulation=result.prers_modulation,
                    score=score,
                )
            self._record_approval(prop.coupling_id)
            return result

        if score >= modify_threshold:
            modified = self._dampen(prop, "borderline score — dampened by Mayumi review")
            band = max(approve_threshold - modify_threshold, 1e-9)
            position = (score - modify_threshold) / band
            return ReviewResult(
                decision=ReviewDecision.MODIFY,
                confidence=_clip01(0.5 + 0.25 * position),
                reasoning=(
                    f"score {score:.3f} in modify band "
                    f"[{modify_threshold:.3f}, {approve_threshold:.3f}) — dampened"
                ),
                proposal_id=prop.proposal_id,
                modified_proposal=modified,
                prers_modulation=self._modulation(prers, boost_coeff, strictness, 0.0),
                score=score,
            )

        reject_confidence = _clip01(
            0.5 + 0.5 * (modify_threshold - score) / max(modify_threshold, 1e-9)
        )
        return ReviewResult(
            decision=ReviewDecision.REJECT,
            confidence=reject_confidence,
            reasoning=f"score {score:.3f} below modify threshold {modify_threshold:.3f}",
            proposal_id=prop.proposal_id,
            prers_modulation=self._modulation(prers, boost_coeff, strictness, 0.0),
            score=score,
        )

    def check_rate_limit(self, coupling_id: str) -> bool:
        """True when ``coupling_id`` hit ``rate_limit_per_hour`` approvals in the last hour."""
        limit = int(self.thresholds["rate_limit_per_hour"])
        if limit <= 0:
            return False
        now = float(self._clock())
        window = 3600.0
        recent = sum(
            1 for ts, cid in self._approval_log if cid == coupling_id and now - ts < window
        )
        return recent >= limit

    def reset_rate_limit(self) -> None:
        """Clear the approval history (test/dream-cycle boundary helper)."""
        self._approval_log.clear()

    # -- internals ---------------------------------------------------------------

    def _coerce_proposal(self, proposal: RewireProposal | dict[str, Any]) -> RewireProposal:
        """Validate/coerce a proposal into :class:`RewireProposal`."""
        if isinstance(proposal, RewireProposal):
            prop = proposal
        elif isinstance(proposal, dict):
            prop = RewireProposal.from_dict(proposal)
        else:
            required = (
                "proposal_id",
                "coupling_id",
                "change_type",
                "current_strength",
                "proposed_strength",
            )
            missing = [name for name in required if not hasattr(proposal, name)]
            if missing:
                raise ValueError(
                    f"proposal is missing required fields: {missing}; expected "
                    f"identity.mayumi_review.RewireProposal (legacy identity.rewiring."
                    f"RewireProposal is not accepted)"
                )
            prop = RewireProposal(
                proposal_id=str(proposal.proposal_id),
                coupling_id=str(proposal.coupling_id),
                change_type=str(proposal.change_type),
                current_strength=float(proposal.current_strength),
                proposed_strength=float(proposal.proposed_strength),
                rationale=str(getattr(proposal, "rationale", "")),
                ethical_A_O_impact=float(getattr(proposal, "ethical_A_O_impact", 0.0)),
                voice_id=str(getattr(proposal, "voice_id", "")),
            )

        # Field validation.
        for name in ("current_strength", "proposed_strength", "ethical_A_O_impact"):
            value = getattr(prop, name)
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                raise ValueError(
                    f"proposal field {name!r} must be a number, got {type(value).__name__}"
                )
        if not prop.proposal_id or not prop.coupling_id:
            raise ValueError("proposal_id and coupling_id must be non-empty strings")
        change_type = str(prop.change_type).strip().lower()
        if change_type not in CHANGE_TYPES:
            logger.warning("Unknown change_type %r — treating as 'rebalance'", prop.change_type)
            change_type = "rebalance"
        prop.change_type = change_type
        return prop

    def _read_prers(self, soul_manager: Any | None) -> dict[str, float]:
        """Read PRER-7 / PRER-9 from the SOULManager signature (fail-soft neutral)."""
        result = {"PRER-7": NEUTRAL_PRERS, "PRER-9": NEUTRAL_PRERS}
        if soul_manager is None:
            return result
        getter = getattr(soul_manager, "get_signature", None)
        if not callable(getter):
            return result
        try:
            signature = [float(v) for v in getter()]
            if len(signature) <= max(PRER7_INDEX, PRER9_INDEX):
                raise ValueError(f"signature too short ({len(signature)}) for PRERS indices")
            result["PRER-7"] = signature[PRER7_INDEX]
            result["PRER-9"] = signature[PRER9_INDEX]
        except Exception as exc:  # fail-soft: neutral PRERS, never break review
            logger.warning("MayumiReview: failed to read PRERS signature (%s) — using neutral", exc)
        return result

    def _read_stress(self, stress_detector: Any | None) -> dict[str, float]:
        """Read A_O channel + aggregate stress levels (read-only, fail-soft)."""
        result: dict[str, float] = {"A_O": 0.0, "aggregate": 0.0}
        if stress_detector is None:
            return result
        levels: Any = None
        compute = getattr(stress_detector, "compute_channel_levels", None)
        if callable(compute):
            try:
                levels = compute()
            except Exception as exc:
                logger.warning("MayumiReview: compute_channel_levels() failed (%s)", exc)
                return result
        elif isinstance(getattr(stress_detector, "levels", None), dict):
            levels = stress_detector.levels
        if not isinstance(levels, dict):
            return result
        try:
            a_o = float(levels.get("A_O", levels.get("a_o", 0.0)))
            numeric = [
                float(v)
                for v in levels.values()
                if isinstance(v, (int, float)) and not isinstance(v, bool)
            ]
            aggregate = float(levels.get("aggregate", max(numeric) if numeric else 0.0))
            result["A_O"] = _clip01(a_o)
            result["aggregate"] = _clip01(aggregate)
        except (TypeError, ValueError) as exc:
            logger.warning("MayumiReview: malformed stress levels (%s) — using neutral", exc)
        return result

    def _modulation(
        self,
        prers: dict[str, float],
        boost_coeff: float,
        strictness: float,
        boost_applied: float,
    ) -> dict[str, float]:
        """Record the PRERS modulation actually applied (ReviewResult field)."""
        return {
            "PRER-7": float(prers["PRER-7"]),
            "PRER-9": float(prers["PRER-9"]),
            "confidence_boost": float(boost_applied),
            "strictness": float(strictness),
            "boost_coefficient": float(boost_coeff),
        }

    def _dampen(self, prop: RewireProposal, note: str) -> RewireProposal:
        """Return a dampened copy: change and ethical impact scaled by ``dampening``."""
        factor = float(self.thresholds["dampening"])
        delta = prop.delta * factor
        proposed = prop.current_strength + delta
        impact = prop.ethical_A_O_impact * factor
        rationale = f"{prop.rationale} [Mayumi review: {note}]".strip()
        metadata = {**prop.metadata, "mayumi_modified": True, "dampening": factor}
        return RewireProposal(
            proposal_id=prop.proposal_id,
            coupling_id=prop.coupling_id,
            change_type=prop.change_type,
            current_strength=prop.current_strength,
            proposed_strength=proposed,
            rationale=rationale,
            ethical_A_O_impact=impact,
            voice_id=prop.voice_id,
            metadata=metadata,
            timestamp=prop.timestamp,
        )

    def _record_approval(self, coupling_id: str) -> None:
        self._approval_log.append((float(self._clock()), coupling_id))
        # Prune entries older than the rate-limit window.
        cutoff = float(self._clock()) - 3600.0
        self._approval_log = [(ts, cid) for ts, cid in self._approval_log if ts >= cutoff]
