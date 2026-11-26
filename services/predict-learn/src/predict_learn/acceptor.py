"""
Acceptor — Evaluation of predicted states for viability.

Implements Anokhin's "acceptor of results" comparison:
- Evaluates predicted valence, arousal, clarity against target ranges
- Computes viability score as minimum of three dimension scores
"""

from dataclasses import dataclass
from typing import Any

from .config import PredictLearnConfig


@dataclass
class AcceptorScore:
    """Score from Acceptor evaluation."""

    viability: float  # Overall viability (min of three dimensions)
    valence: float  # Valence score [0, 1]
    arousal: float  # Arousal score [0, 1]
    clarity: float  # Clarity score [0, 1]


class Acceptor:
    """
    Acceptor evaluates predicted states for viability.

    The Acceptor implements the comparison between predicted outcomes
    and desired outcomes (acceptor of results in Anokhin's terminology).
    """

    def __init__(self, config: PredictLearnConfig | None = None):
        self.config = config or PredictLearnConfig()
        self.viability_threshold = self.config.viability_threshold

        # Target ranges for each dimension
        self.target_valence = 0.0  # Neutral target
        self.target_arousal = 0.4  # Moderate arousal optimal
        self.target_clarity = 0.8  # High clarity desired

    def evaluate(self, predicted_state: dict[str, Any]) -> AcceptorScore:
        """
        Evaluate a predicted state.

        Args:
            predicted_state: Dict with keys 'valence', 'arousal', 'clarity', optionally 'confidence'

        Returns:
            AcceptorScore with viability and per-dimension scores
        """
        predicted_valence = predicted_state.get("valence", 0.0)
        predicted_arousal = predicted_state.get("arousal", 0.0)
        predicted_clarity = predicted_state.get("clarity", 0.0)

        # Valence score: 1 - abs(predicted_valence - target_valence) / 2
        # Range: valence in [-1, 1], target 0 -> max diff 2 -> score in [0, 1]
        valence_score = 1.0 - abs(predicted_valence - self.target_valence) / 2.0
        valence_score = max(0.0, min(1.0, valence_score))

        # Arousal score: 1 - abs(predicted_arousal - target_arousal)
        # Range: arousal in [0, 1], target 0.4 -> max diff 0.6 -> score in [0, 1]
        # Actually: 1 - abs(0.0 - 0.4) = 0.6, 1 - abs(1.0 - 0.4) = 0.6
        arousal_score = 1.0 - abs(predicted_arousal - self.target_arousal)
        arousal_score = max(0.0, min(1.0, arousal_score))

        # Clarity score: 1 - abs(predicted_clarity - target_clarity)
        # Range: clarity in [0, 1], target 0.8 -> max diff 0.8 -> score in [0, 1]
        clarity_score = 1.0 - abs(predicted_clarity - self.target_clarity)
        clarity_score = max(0.0, min(1.0, clarity_score))

        # Viability is the minimum of the three scores (weakest link)
        viability = min(valence_score, arousal_score, clarity_score)

        return AcceptorScore(
            viability=viability,
            valence=valence_score,
            arousal=arousal_score,
            clarity=clarity_score,
        )

    def is_viable(self, predicted_state: dict[str, Any]) -> bool:
        """Check if predicted state meets viability threshold."""
        score = self.evaluate(predicted_state)
        return score.viability >= self.viability_threshold
