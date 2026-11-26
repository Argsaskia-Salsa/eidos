"""
LearnStep — Acceptor Comparator for Prediction vs Actual.

Implements Anokhin's Acceptor Comparator:
- Compares predicted valence/arousal/clarity with actual measurements
- Computes prediction errors
- Scales learning rate by motivation_index (DA phasic proxy)
- Updates ForwardModel weights
- Retains AcceptorComparison in Hindsight for future learning
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import numpy as np

from .config import PredictLearnConfig
from .forward_model import ForwardModel
from .hindsight_client import HindsightClient


@dataclass
class AcceptorComparison:
    """Comparison of predicted vs actual (Anokhin's acceptor of results)."""

    goal_id: str
    predicted_valence: float
    actual_valence: float
    predicted_arousal: float
    actual_arousal: float
    predicted_clarity: float
    actual_clarity: float
    valence_error: float
    arousal_error: float
    clarity_error: float
    timestamp: str

    def to_dict(self) -> dict:
        return {
            "goal_id": self.goal_id,
            "predicted_valence": self.predicted_valence,
            "actual_valence": self.actual_valence,
            "predicted_arousal": self.predicted_arousal,
            "actual_arousal": self.actual_arousal,
            "predicted_clarity": self.predicted_clarity,
            "actual_clarity": self.actual_clarity,
            "valence_error": self.valence_error,
            "arousal_error": self.arousal_error,
            "clarity_error": self.clarity_error,
            "timestamp": self.timestamp,
        }


@dataclass
class LearningSignal:
    """Learning signal from prediction error comparison."""

    valence_error: float
    arousal_error: float
    clarity_error: float
    total_error: float
    scaled_valence_error: float
    scaled_arousal_error: float
    scaled_clarity_error: float
    scaled_total_error: float
    motivation_index: float
    learning_rate_scale: float
    forward_model_loss: float | None = None
    forward_model_updated: bool = False


class LearnStep:
    """
    LEARN step — Acceptor Comparator.

    Compares predicted state with actual measurements,
    scales learning rate by motivation_index, and updates ForwardModel.
    """

    def __init__(
        self,
        forward_model: ForwardModel,
        hindsight_client: HindsightClient | None = None,
        config: PredictLearnConfig | None = None,
    ):
        self.forward_model = forward_model
        self.hindsight_client = hindsight_client
        self.config = config or PredictLearnConfig()

    def compare(
        self,
        prediction: dict[str, Any],
        actual: dict[str, Any],
        motivation_index: float = 0.5,
        training_features: np.ndarray | None = None,
    ) -> LearningSignal:
        """
        Compare prediction vs actual, update forward model.

        Args:
            prediction: Dict with predicted_valence, predicted_arousal, predicted_clarity
            actual: Dict with actual_valence, actual_arousal, actual_clarity
            motivation_index: DA phasic proxy (0-1), scales learning rate
            training_features: Features used for the original prediction

        Returns:
            LearningSignal with errors and update status
        """
        # Extract predicted values
        pred_valence = prediction.get("predicted_valence", 0.0)
        pred_arousal = prediction.get("predicted_arousal", 0.0)
        pred_clarity = prediction.get("predicted_clarity", 0.0)

        # Extract actual values
        actual_valence = actual.get("actual_valence", 0.0)
        actual_arousal = actual.get("actual_arousal", 0.0)
        actual_clarity = actual.get("actual_clarity", 0.0)

        # Compute errors
        valence_error = abs(pred_valence - actual_valence)
        arousal_error = abs(pred_arousal - actual_arousal)
        clarity_error = abs(pred_clarity - actual_clarity)
        total_error = (valence_error + arousal_error + clarity_error) / 3.0

        # Scale errors by learning rate (motivation_index)
        # lr_scale = 0.5 + motivation_index (range 0.5 to 1.5)
        learning_rate_scale = 0.5 + motivation_index

        scaled_valence_error = valence_error * learning_rate_scale
        scaled_arousal_error = arousal_error * learning_rate_scale
        scaled_clarity_error = clarity_error * learning_rate_scale
        scaled_total_error = (
            scaled_valence_error + scaled_arousal_error + scaled_clarity_error
        ) / 3.0

        # Update forward model if training features available
        forward_model_loss = None
        forward_model_updated = False

        if training_features is not None:
            target = np.array(
                [actual_valence, actual_arousal, actual_clarity], dtype=np.float32
            )
            # Use scaled learning rate
            scaled_lr = self.config.learning_rate * learning_rate_scale
            forward_model_loss = self.forward_model.update(
                training_features, target, lr=scaled_lr
            )
            forward_model_updated = True

        # Create AcceptorComparison for Hindsight
        comparison = AcceptorComparison(
            goal_id=actual.get("goal_id", "unknown"),
            predicted_valence=pred_valence,
            actual_valence=actual_valence,
            predicted_arousal=pred_arousal,
            actual_arousal=actual_arousal,
            predicted_clarity=pred_clarity,
            actual_clarity=actual_clarity,
            valence_error=valence_error,
            arousal_error=arousal_error,
            clarity_error=clarity_error,
            timestamp=datetime.now(UTC).isoformat(),
        )

        # Retain in Hindsight
        if self.hindsight_client:
            try:
                result = self.hindsight_client.retain(
                    content=f"Acceptor Comparison: predicted valence={pred_valence:.2f} actual={actual_valence:.2f} (error={valence_error:.2f}), arousal={pred_arousal:.2f}->{actual_arousal:.2f} (error={arousal_error:.2f}), clarity={pred_clarity:.2f}->{actual_clarity:.2f} (error={clarity_error:.2f})",
                    context="acceptor_comparison",
                    tags=["acceptor_comparison", "prediction_error", comparison.goal_id],
                )
                # Handle both sync and async retain methods
                import asyncio
                import inspect
                if inspect.iscoroutine(result):
                    try:
                        asyncio.get_event_loop().run_until_complete(result)
                    except RuntimeError:
                        asyncio.run(result)
            except Exception:
                pass  # Non-blocking

        return LearningSignal(
            valence_error=valence_error,
            arousal_error=arousal_error,
            clarity_error=clarity_error,
            total_error=total_error,
            scaled_valence_error=scaled_valence_error,
            scaled_arousal_error=scaled_arousal_error,
            scaled_clarity_error=scaled_clarity_error,
            scaled_total_error=scaled_total_error,
            motivation_index=motivation_index,
            learning_rate_scale=learning_rate_scale,
            forward_model_loss=forward_model_loss,
            forward_model_updated=forward_model_updated,
        )
