"""
ExpectedFreeEnergy — epistemic + pragmatic value for goal evaluation (Phase 4.8).

G = pragmatic_value (risk) + epistemic_value (ambiguity)

- Risk / pragmatic value: expected surprise — how far the predicted outcome
  deviates from the desired (acceptor) state. Drives exploitation.
- Ambiguity / epistemic value: uncertainty about outcomes — high when
  confidence is low, formation rate is low, or novelty is high. Drives
  exploration.

Lower G = preferred outcome (minimizes expected free energy).
Ported from coupling-architecture autonomous_v2/steps/activate_step.py
ExpectedFreeEnergy, decoupled from the global config (weights are instance
attributes, channel weights default to uniform).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Default per-channel risk weights (valence/arousal/clarity).
DEFAULT_CHANNEL_WEIGHTS: dict[str, float] = {
    "valence": 1.0,
    "arousal": 1.0,
    "clarity": 1.0,
}

# Default mixture weights for the ambiguity terms.
DEFAULT_AMBIGUITY_WEIGHTS: dict[str, float] = {
    "confidence": 1.0,
    "formation": 1.0,
    "novelty": 1.0,
}


@dataclass
class FreeEnergyBreakdown:
    """Decomposition of expected free energy G.

    Attributes:
        G: total expected free energy (lower is better).
        risk: pragmatic value term (expected surprise, unweighted).
        ambiguity: epistemic value term (outcome uncertainty, unweighted).
        pragmatic_value: risk_weight * risk.
        epistemic_value: ambiguity_weight * ambiguity.
    """

    G: float
    risk: float
    ambiguity: float
    pragmatic_value: float
    epistemic_value: float

    def to_dict(self) -> dict[str, float]:
        return {
            "G": self.G,
            "risk": self.risk,
            "ambiguity": self.ambiguity,
            "pragmatic_value": self.pragmatic_value,
            "epistemic_value": self.epistemic_value,
        }


class ExpectedFreeEnergy:
    """Expected Free Energy (G) for active-inference action/goal evaluation.

    Args:
        risk_weight: weight on the pragmatic (risk) term.
        ambiguity_weight: weight on the epistemic (ambiguity) term.
        channel_weights: per-channel risk weights (valence/arousal/clarity);
            normalized to sum to 1 so risk stays in [0, ~max_error].
        ambiguity_weights: mixture weights for confidence/formation/novelty
            terms of ambiguity; normalized to sum to 1.
        min_ambiguity: floor preventing over-exploitation (ambiguity never 0).
    """

    def __init__(
        self,
        risk_weight: float = 1.0,
        ambiguity_weight: float = 1.0,
        channel_weights: dict[str, float] | None = None,
        ambiguity_weights: dict[str, float] | None = None,
        min_ambiguity: float = 0.1,
    ):
        self.risk_weight = float(risk_weight)
        self.ambiguity_weight = float(ambiguity_weight)
        self.min_ambiguity = float(min_ambiguity)

        cw = dict(DEFAULT_CHANNEL_WEIGHTS)
        if channel_weights:
            cw.update(channel_weights)
        total = sum(cw.values()) or 1.0
        self.channel_weights = {k: v / total for k, v in cw.items()}

        aw = dict(DEFAULT_AMBIGUITY_WEIGHTS)
        if ambiguity_weights:
            aw.update(ambiguity_weights)
        atotal = sum(aw.values()) or 1.0
        self.ambiguity_weights = {k: v / atotal for k, v in aw.items()}

    def compute_risk(
        self,
        predicted_outcome: dict[str, float],
        desired_state: dict[str, float],
    ) -> float:
        """Risk (pragmatic value): expected prediction error under the outcome.

        Weighted mean absolute deviation between predicted valence/arousal/
        clarity and the desired (acceptor) state.
        """
        risk = 0.0
        for channel, weight in self.channel_weights.items():
            error = abs(
                float(predicted_outcome.get(channel, 0.0))
                - float(desired_state.get(channel, 0.0))
            )
            risk += weight * error
        return float(risk)

    def compute_ambiguity(
        self,
        prediction_confidence: float,
        formation_rate: float = 1.0,
        novelty: float = 0.0,
    ) -> float:
        """Ambiguity (epistemic value): uncertainty about outcomes.

        High when confidence is low, formation rate is low, or novelty is
        high. Promotes exploration to reduce uncertainty. Clamped to
        [min_ambiguity, 1.0].
        """
        base_ambiguity = 1.0 - max(0.0, min(1.0, float(prediction_confidence)))
        formation_factor = max(0.0, 1.0 - float(formation_rate))
        novelty_factor = max(0.0, min(1.0, float(novelty)))

        w = self.ambiguity_weights
        ambiguity = (
            w["confidence"] * base_ambiguity
            + w["formation"] * formation_factor
            + w["novelty"] * novelty_factor
        )
        return float(max(self.min_ambiguity, min(1.0, ambiguity)))

    def compute_G(
        self,
        predicted_outcome: dict[str, float],
        desired_state: dict[str, float],
        prediction_confidence: float,
        formation_rate: float = 1.0,
        novelty: float = 0.0,
    ) -> FreeEnergyBreakdown:
        """Compute G = risk_weight * risk + ambiguity_weight * ambiguity.

        Returns:
            FreeEnergyBreakdown with the full decomposition.
        """
        risk = self.compute_risk(predicted_outcome, desired_state)
        ambiguity = self.compute_ambiguity(prediction_confidence, formation_rate, novelty)

        pragmatic = self.risk_weight * risk
        epistemic = self.ambiguity_weight * ambiguity
        return FreeEnergyBreakdown(
            G=pragmatic + epistemic,
            risk=risk,
            ambiguity=ambiguity,
            pragmatic_value=pragmatic,
            epistemic_value=epistemic,
        )

    def rank_candidates(self, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Rank action/goal candidates by expected free energy (lowest G first).

        Each candidate dict must carry:
            predicted_outcome: dict[str, float] (valence/arousal/clarity)
            prediction_confidence: float
        and optionally: desired_state, formation_rate, novelty.

        Returns:
            New list of dicts, each with an added 'free_energy' key
            (FreeEnergyBreakdown), sorted ascending by G.
        """
        desired_default = {"valence": 0.5, "arousal": 0.3, "clarity": 0.7}
        ranked: list[dict[str, Any]] = []
        for candidate in candidates:
            breakdown = self.compute_G(
                predicted_outcome=candidate.get("predicted_outcome", {}),
                desired_state=candidate.get("desired_state", desired_default),
                prediction_confidence=float(candidate.get("prediction_confidence", 0.5)),
                formation_rate=float(candidate.get("formation_rate", 1.0)),
                novelty=float(candidate.get("novelty", 0.0)),
            )
            enriched = dict(candidate)
            enriched["free_energy"] = breakdown
            ranked.append(enriched)
        ranked.sort(key=lambda c: c["free_energy"].G)
        return ranked
