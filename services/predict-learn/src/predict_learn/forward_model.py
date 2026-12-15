"""
ForwardModel — MLP + Online SGD with Replay Buffer and Hindsight Integration.

Architecture: Input (50) -> Linear(64) -> ReLU -> Linear(64) -> ReLU -> Linear(3)
Outputs: [valence, arousal, clarity]

Phase 4.8 additions:
- ``LinearForwardModel``: linear (53 -> 3) forward model with online SGD.
- ``PrecisionWeighting``: confidence-modulated prediction (ApperceptionLayer
  precision values act as inverse variance per channel).
- ``build_forward_model``: factory selecting 'mlp' or 'linear' from config,
  wired to the surfaces.yaml 53-dim input surface (G1 §1).
"""

from collections import deque
from pathlib import Path

import numpy as np

from .config import PredictLearnConfig
from .surfaces import SurfaceSpec


class ForwardModel:
    """
    MLP Forward Model with Online SGD and Replay Buffer.

    Features:
    - Online SGD with backpropagation
    - Replay buffer for experience replay
    - Periodic replay from Hindsight
    - Model persistence (save/load)
    """

    def __init__(self, config: PredictLearnConfig | None = None):
        self.config = config or PredictLearnConfig()

        self.input_dim = self.config.mlp_input_dim
        self.hidden_dims = self.config.mlp_hidden_dims
        self.output_dim = self.config.mlp_output_dim
        self.lr = self.config.learning_rate
        self.l2_reg = 1e-4
        self.grad_clip = 1.0

        # Replay buffer
        self.replay_buffer_size = 5000
        self.replay_batch_size = 8
        self.replay_interval = self.config.replay_interval
        self._replay_buffer: deque = deque(maxlen=self.replay_buffer_size)
        self._update_counter = 0

        # Xavier/He initialization for ReLU
        self.W1 = np.random.randn(self.hidden_dims[0], self.input_dim) * np.sqrt(
            2.0 / self.input_dim
        )
        self.b1 = np.zeros(self.hidden_dims[0], dtype=np.float32)

        self.W2 = np.random.randn(self.hidden_dims[1], self.hidden_dims[0]) * np.sqrt(
            2.0 / self.hidden_dims[0]
        )
        self.b2 = np.zeros(self.hidden_dims[1], dtype=np.float32)

        # Output layer - Xavier for linear output
        self.W3 = np.random.randn(self.output_dim, self.hidden_dims[1]) * np.sqrt(
            2.0 / self.hidden_dims[1]
        )
        self.b3 = np.zeros(self.output_dim, dtype=np.float32)

        # Training state
        self._sample_count = 0
        self._loss_history: list[float] = []

    def _forward(self, features: np.ndarray) -> tuple:
        """
        Forward pass returning intermediate activations for backprop.

        Returns:
            (z1, h1, z2, h2, z3) where z1, z2 are pre-activation, output is final
        """
        features = np.asarray(features, dtype=np.float32)
        if features.ndim == 1:
            features = features.reshape(1, -1)

        # Layer 1: Linear + ReLU
        z1 = features @ self.W1.T + self.b1
        h1 = np.maximum(z1, 0)  # ReLU

        # Layer 2: Linear + ReLU
        z2 = h1 @ self.W2.T + self.b2
        h2 = np.maximum(z2, 0)  # ReLU

        # Layer 3: Linear (no activation for output)
        z3 = h2 @ self.W3.T + self.b3

        return z1, h1, z2, h2, z3

    def _relu_grad(self, z: np.ndarray) -> np.ndarray:
        """ReLU gradient: 1 where z > 0, else 0."""
        return (z > 0).astype(np.float32)

    def predict(self, features: np.ndarray) -> np.ndarray:
        """Predict next state (valence, arousal, clarity)."""
        features = np.asarray(features, dtype=np.float32)
        if features.ndim == 1:
            features = features.reshape(1, -1)

        _, _, _, _, output = self._forward(features)
        result = output.squeeze() if output.shape[0] == 1 else output
        return np.asarray(result.astype(np.float32, copy=False))

    def update(self, features: np.ndarray, target: np.ndarray, lr: float | None = None) -> float:
        """Single SGD step with backpropagation. Returns loss."""
        loss = self._update_internal(features, target, lr)

        # Track stats
        features_arr = np.asarray(features, dtype=np.float32)
        if features_arr.ndim == 1:
            features_arr = features_arr.reshape(1, -1)
        self._sample_count += features_arr.shape[0]
        self._loss_history.append(float(loss))
        if len(self._loss_history) > 1000:
            self._loss_history = self._loss_history[-1000:]

        # Add to replay buffer
        self._add_to_replay_buffer(features, target)

        # Periodic replay
        self._update_counter += 1
        if (
            self._update_counter % self.replay_interval == 0
            and len(self._replay_buffer) >= self.replay_batch_size
        ):
            self._replay()

        return float(loss)

    def _add_to_replay_buffer(self, features: np.ndarray, target: np.ndarray) -> None:
        """Add transition to replay buffer."""
        if features.ndim == 1:
            features = features.reshape(1, -1)
        if target.ndim == 1:
            target = target.reshape(1, -1)

        for i in range(features.shape[0]):
            self._replay_buffer.append((features[i].copy(), target[i].copy()))

    def _replay(self) -> float:
        """Sample from replay buffer and update."""
        if len(self._replay_buffer) < self.replay_batch_size:
            return 0.0

        # Sample random batch
        indices = np.random.choice(
            len(self._replay_buffer), size=self.replay_batch_size, replace=False
        )
        batch_features = np.stack([self._replay_buffer[i][0] for i in indices])
        batch_targets = np.stack([self._replay_buffer[i][1] for i in indices])

        # Update on replay batch (with slightly lower LR for stability)
        replay_lr = self.lr * 0.5
        return self._update_internal(batch_features, batch_targets, lr=replay_lr)

    def _update_internal(
        self, features: np.ndarray, target: np.ndarray, lr: float | None = None
    ) -> float:
        """Internal update without adding to replay buffer or triggering replay."""
        lr = lr or self.lr

        features = np.asarray(features, dtype=np.float32)
        target = np.asarray(target, dtype=np.float32)

        if features.ndim == 1:
            features = features.reshape(1, -1)
        if target.ndim == 1:
            target = target.reshape(1, -1)

        batch_size = features.shape[0]

        # Forward pass with intermediate activations
        z1, h1, z2, h2, output = self._forward(features)

        # Loss: MSE
        diff = output - target
        loss = np.mean(diff**2)

        # Backpropagation
        grad_output = 2.0 / batch_size * diff

        grad_W3 = grad_output.T @ h2
        grad_b3 = np.sum(grad_output, axis=0)

        grad_h2 = grad_output @ self.W3
        grad_z2 = grad_h2 * self._relu_grad(z2)

        grad_W2 = grad_z2.T @ h1
        grad_b2 = np.sum(grad_z2, axis=0)

        grad_h1 = grad_z2 @ self.W2
        grad_z1 = grad_h1 * self._relu_grad(z1)

        grad_W1 = grad_z1.T @ features
        grad_b1 = np.sum(grad_z1, axis=0)

        # Gradient clipping
        for grad in [grad_W3, grad_b3, grad_W2, grad_b2, grad_W1, grad_b1]:
            np.clip(grad, -self.grad_clip, self.grad_clip, out=grad)

        # L2 regularization
        grad_W3 += self.l2_reg * self.W3
        grad_W2 += self.l2_reg * self.W2
        grad_W1 += self.l2_reg * self.W1

        # Parameter updates
        self.W3 -= lr * grad_W3
        self.b3 -= lr * grad_b3
        self.W2 -= lr * grad_W2
        self.b2 -= lr * grad_b2
        self.W1 -= lr * grad_W1
        self.b1 -= lr * grad_b1

        return float(loss)

    def add_to_replay_buffer(self, features: np.ndarray, target: np.ndarray) -> None:
        """Public method to add transition to replay buffer (e.g., from Hindsight recall)."""
        self._add_to_replay_buffer(features, target)

    def replay_from_hindsight(self, transitions: list[tuple[np.ndarray, np.ndarray]]) -> float:
        """Add transitions from Hindsight and trigger replay."""
        for features, target in transitions:
            self._add_to_replay_buffer(features, target)

        if len(self._replay_buffer) >= self.replay_batch_size:
            return self._replay()

        return 0.0

    def get_replay_buffer_size(self) -> int:
        """Get current replay buffer size."""
        return len(self._replay_buffer)

    def batch_update(
        self, features_batch: np.ndarray, targets_batch: np.ndarray, lr: float | None = None
    ) -> float:
        """Batch update - delegate to update which handles batches."""
        return self.update(features_batch, targets_batch, lr)

    @property
    def is_trained_enough(self) -> bool:
        """Whether model has enough training data."""
        return self._sample_count >= 50

    def get_input_dim(self) -> int:
        return self.input_dim

    def get_output_dim(self) -> int:
        return self.output_dim

    def get_stats(self) -> dict:
        return {
            "sample_count": self._sample_count,
            "replay_buffer_size": len(self._replay_buffer),
            "loss_mean": float(np.mean(self._loss_history)) if self._loss_history else 0.0,
            "loss_std": float(np.std(self._loss_history)) if self._loss_history else 0.0,
            "recent_loss": float(self._loss_history[-1]) if self._loss_history else 0.0,
        }

    def reset(self) -> None:
        """Reset model to initial state."""
        self.W1 = np.random.randn(self.hidden_dims[0], self.input_dim) * np.sqrt(
            2.0 / self.input_dim
        )
        self.b1 = np.zeros(self.hidden_dims[0], dtype=np.float32)
        self.W2 = np.random.randn(self.hidden_dims[1], self.hidden_dims[0]) * np.sqrt(
            2.0 / self.hidden_dims[0]
        )
        self.b2 = np.zeros(self.hidden_dims[1], dtype=np.float32)
        self.W3 = np.random.randn(self.output_dim, self.hidden_dims[1]) * np.sqrt(
            2.0 / self.hidden_dims[1]
        )
        self.b3 = np.zeros(self.output_dim, dtype=np.float32)
        self._sample_count = 0
        self._loss_history = []
        self._replay_buffer.clear()
        self._update_counter = 0

    def save(self, path: str | Path) -> None:
        """Save model to disk."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        # Save replay buffer separately
        replay_features = (
            np.array([t[0] for t in self._replay_buffer], dtype=np.float32)
            if self._replay_buffer
            else np.zeros((0, self.input_dim), dtype=np.float32)
        )
        replay_targets = (
            np.array([t[1] for t in self._replay_buffer], dtype=np.float32)
            if self._replay_buffer
            else np.zeros((0, self.output_dim), dtype=np.float32)
        )

        np.savez_compressed(
            path,
            W1=self.W1,
            b1=self.b1,
            W2=self.W2,
            b2=self.b2,
            W3=self.W3,
            b3=self.b3,
            sample_count=self._sample_count,
            lr=self.lr,
            l2_reg=self.l2_reg,
            replay_features=replay_features,
            replay_targets=replay_targets,
            update_counter=self._update_counter,
        )

    @classmethod
    def load(cls, path: str | Path, config: PredictLearnConfig | None = None) -> "ForwardModel":
        """Load model from disk."""
        path = Path(path)
        data = np.load(path)
        model = cls(config)
        model.W1 = data["W1"]
        model.b1 = data["b1"]
        model.W2 = data["W2"]
        model.b2 = data["b2"]
        model.W3 = data["W3"]
        model.b3 = data["b3"]
        model._sample_count = int(data["sample_count"])
        model.lr = float(data["lr"])
        model.l2_reg = float(data["l2_reg"])
        model._update_counter = int(data["update_counter"])

        # Restore replay buffer
        replay_features = data["replay_features"]
        replay_targets = data["replay_targets"]
        for i in range(len(replay_features)):
            model._replay_buffer.append((replay_features[i], replay_targets[i]))

        return model


def load_surface_spec(config: PredictLearnConfig | None = None) -> SurfaceSpec:
    """Resolve the forward-model input surface (G1 §1).

    Uses ``config.surfaces_config_path`` (surfaces.yaml) when set and present;
    otherwise falls back to the built-in canonical 53-dim layout that mirrors
    ``autonomy-core/config/surfaces.yaml``.
    """
    cfg = config or PredictLearnConfig()
    if cfg.surfaces_config_path is not None:
        path = Path(cfg.surfaces_config_path)
        if path.exists():
            return SurfaceSpec.from_yaml(path)
    return SurfaceSpec.default()


class LinearForwardModel:
    """
    Linear Forward Model (53 -> 3) with Online SGD — pure NumPy.

    y = x @ W.T + b, outputs [valence, arousal, clarity].
    Ported from coupling-architecture forward_model/linear.py, extended with
    gradient clipping, L2 regularization, replay-free stats, save/load.
    """

    def __init__(
        self,
        input_dim: int = 53,
        output_dim: int = 3,
        lr: float = 0.01,
        l2_reg: float = 1e-4,
        grad_clip: float = 1.0,
        min_samples: int = 50,
    ):
        self.input_dim = input_dim
        self.output_dim = output_dim
        self.lr = lr
        self.l2_reg = l2_reg
        self.grad_clip = grad_clip
        self.min_samples = min_samples

        # Xavier initialization
        self.W = np.random.randn(output_dim, input_dim) * np.sqrt(2.0 / input_dim)
        self.b = np.zeros(output_dim, dtype=np.float32)

        # Training state
        self._sample_count = 0
        self._loss_history: list[float] = []

    def predict(self, features: np.ndarray) -> np.ndarray:
        """Predict next state (valence, arousal, clarity).

        Args:
            features: Shape (input_dim,) or (batch_size, input_dim).

        Returns:
            Predictions shape (3,) or (batch_size, 3), dtype float32.
        """
        features = np.asarray(features, dtype=np.float32)
        if features.ndim == 1:
            features = features.reshape(1, -1)

        predictions = features @ self.W.T + self.b
        result = predictions.squeeze() if predictions.shape[0] == 1 else predictions
        return np.asarray(result.astype(np.float32, copy=False))

    def update(self, features: np.ndarray, target: np.ndarray, lr: float | None = None) -> float:
        """Single SGD step. Returns MSE loss."""
        lr = lr or self.lr

        features = np.asarray(features, dtype=np.float32)
        target = np.asarray(target, dtype=np.float32)

        if features.ndim == 1:
            features = features.reshape(1, -1)
        if target.ndim == 1:
            target = target.reshape(1, -1)

        batch_size = features.shape[0]

        pred = features @ self.W.T + self.b
        diff = pred - target
        loss = float(np.mean(diff**2))

        grad_W = (2.0 / batch_size) * diff.T @ features
        grad_b = (2.0 / batch_size) * np.sum(diff, axis=0)

        np.clip(grad_W, -self.grad_clip, self.grad_clip, out=grad_W)
        np.clip(grad_b, -self.grad_clip, self.grad_clip, out=grad_b)

        grad_W += self.l2_reg * self.W

        self.W -= lr * grad_W
        self.b -= lr * grad_b

        self._sample_count += batch_size
        self._loss_history.append(loss)
        if len(self._loss_history) > 1000:
            self._loss_history = self._loss_history[-1000:]

        return loss

    def batch_update(
        self, features_batch: np.ndarray, targets_batch: np.ndarray, lr: float | None = None
    ) -> float:
        """Batch update with multiple samples. Returns mean loss."""
        return self.update(features_batch, targets_batch, lr)

    @property
    def is_trained_enough(self) -> bool:
        """Whether model has enough training data."""
        return self._sample_count >= self.min_samples

    def get_input_dim(self) -> int:
        return self.input_dim

    def get_output_dim(self) -> int:
        return self.output_dim

    def get_stats(self) -> dict:
        return {
            "sample_count": self._sample_count,
            "loss_mean": float(np.mean(self._loss_history)) if self._loss_history else 0.0,
            "loss_std": float(np.std(self._loss_history)) if self._loss_history else 0.0,
            "recent_loss": float(self._loss_history[-1]) if self._loss_history else 0.0,
        }

    def reset(self) -> None:
        """Reset model to initial state."""
        self.W = np.random.randn(self.output_dim, self.input_dim) * np.sqrt(
            2.0 / self.input_dim
        )
        self.b = np.zeros(self.output_dim, dtype=np.float32)
        self._sample_count = 0
        self._loss_history = []

    def save(self, path: str | Path) -> None:
        """Save model to disk."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            path,
            W=self.W,
            b=self.b,
            sample_count=self._sample_count,
            lr=self.lr,
            l2_reg=self.l2_reg,
        )

    @classmethod
    def load(
        cls, path: str | Path, config: PredictLearnConfig | None = None
    ) -> "LinearForwardModel":
        """Load model from disk (config accepted for API symmetry; dims come from the file)."""
        del config  # dims/lr/l2 are restored from the file
        path = Path(path)
        data = np.load(path)
        model = cls(
            input_dim=int(data["W"].shape[1]),
            output_dim=int(data["W"].shape[0]),
            lr=float(data["lr"]),
            l2_reg=float(data["l2_reg"]),
        )
        model.W = data["W"]
        model.b = data["b"]
        model._sample_count = int(data["sample_count"])
        return model


class PrecisionWeighting:
    """
    Precision Weighting for prediction errors and predictions (Active Inference).

    Precision = inverse variance. ApperceptionLayer produces per-channel
    precision values (e.g. SOUL temperature modulation -> precision); this
    class applies them to modulate forward-model predictions and weight
    prediction errors before learning.

    - ``modulate``: confidence-blends a prediction toward the prior —
      ``precision * pred + (1 - precision) * prior`` per channel, with
      precision clipped to [0, 1] for the blend.
    - ``weight_errors``: scales raw per-channel prediction errors by precision
      (unclamped, so high-precision channels can exceed 1.0).
    """

    CHANNELS = ("valence", "arousal", "clarity")
    PRECISION_CLIP = (0.1, 5.0)  # storage clamp (matches coupling-architecture)

    def __init__(
        self,
        precision_map: dict[str, float] | None = None,
        default_precision: float = 1.0,
        prior: np.ndarray | None = None,
    ):
        self.default_precision = float(default_precision)
        self.prior = (
            np.zeros(3, dtype=np.float32) if prior is None else np.asarray(prior, dtype=np.float32)
        )
        self.precision: dict[str, float] = {}
        if precision_map:
            self.update_from_apperception(precision_map)

    def get_precision(self, channel: str) -> float:
        """Get precision for a channel (valence/arousal/clarity)."""
        return self.precision.get(channel, self.default_precision)

    def set_precision(self, channel: str, value: float) -> None:
        """Set precision for a channel, clamped to [0.1, 5.0]."""
        lo, hi = self.PRECISION_CLIP
        self.precision[channel] = max(lo, min(hi, float(value)))

    def get_all_precision(self) -> dict[str, float]:
        """Get all precision weights (copy)."""
        return self.precision.copy()

    def update_from_apperception(self, precision_map: dict[str, float]) -> int:
        """Merge precision values from ApperceptionLayer (returns count applied).

        Accepts any mapping; only CHANNELS keys are applied via set_precision
        (clamped). Unknown keys are ignored.
        """
        applied = 0
        for channel, value in precision_map.items():
            if channel in self.CHANNELS:
                self.set_precision(channel, value)
                applied += 1
        return applied

    def weight_errors(self, errors: dict[str, float]) -> dict[str, float]:
        """Weight prediction errors by precision per channel.

        Args:
            errors: Dict of channel -> raw prediction error.

        Returns:
            Dict of channel -> precision-weighted error.
        """
        return {
            channel: float(error) * self.get_precision(channel)
            for channel, error in errors.items()
        }

    def modulate(
        self,
        prediction: np.ndarray,
        precision_map: dict[str, float] | None = None,
        prior: np.ndarray | None = None,
    ) -> np.ndarray:
        """Confidence-modulated prediction.

        Blends each channel toward the prior according to precision:
        ``out = clip(precision, 0, 1) * pred + (1 - clip(precision, 0, 1)) * prior``.

        High precision -> trust the model prediction; low precision -> fall
        back to the prior (neutral state).

        Args:
            prediction: Shape (3,) predicted [valence, arousal, clarity].
            precision_map: Optional per-channel precision override (e.g. fresh
                ApperceptionLayer output); falls back to stored precision.
            prior: Optional prior override; falls back to self.prior.
        """
        pred = np.asarray(prediction, dtype=np.float32).reshape(-1)
        if pred.shape[0] != len(self.CHANNELS):
            raise ValueError(
                f"prediction must have {len(self.CHANNELS)} channels, got {pred.shape[0]}"
            )
        prior_vec = self.prior if prior is None else np.asarray(prior, dtype=np.float32).reshape(-1)
        if prior_vec.shape[0] != pred.shape[0]:
            raise ValueError("prior length must match prediction length")

        out = np.empty_like(pred)
        for i, channel in enumerate(self.CHANNELS):
            if precision_map is not None and channel in precision_map:
                precision = float(precision_map[channel])
            else:
                precision = self.get_precision(channel)
            blend = max(0.0, min(1.0, precision))
            out[i] = blend * pred[i] + (1.0 - blend) * prior_vec[i]
        return out.astype(np.float32)

    def confidence_from_precision(self, channel: str) -> float:
        """Blend confidence for a channel: precision clipped to [0, 1]."""
        return max(0.0, min(1.0, self.get_precision(channel)))


def build_forward_model(
    config: PredictLearnConfig | None = None,
    kind: str | None = None,
) -> ForwardModel | LinearForwardModel:
    """Build the Phase 4.8 forward model from config (G1 §1).

    Args:
        config: PredictLearnConfig (defaults to a fresh one).
        kind: 'mlp' or 'linear'; overrides config.forward_model_kind.

    Returns:
        ForwardModel (MLP) or LinearForwardModel with input dim from the
        resolved surface spec (default 53).
    """
    cfg = config or PredictLearnConfig()
    model_kind = (kind or cfg.forward_model_kind).lower()

    if model_kind == "linear":
        spec = load_surface_spec(cfg)
        return LinearForwardModel(
            input_dim=spec.input_dim,
            output_dim=spec.output_dim,
            lr=cfg.learning_rate,
        )
    if model_kind == "mlp":
        # MLP keeps its own hidden-dim config; input dim follows the surface.
        mlp_config = cfg.model_copy(update={"mlp_input_dim": cfg.forward_model_input_dim})
        return ForwardModel(mlp_config)

    raise ValueError(f"Unknown forward model kind: {model_kind!r} (expected 'mlp' or 'linear')")
