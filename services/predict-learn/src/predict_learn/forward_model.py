"""
ForwardModel — MLP + Online SGD with Replay Buffer and Hindsight Integration.

Architecture: Input (50) -> Linear(64) -> ReLU -> Linear(64) -> ReLU -> Linear(3)
Outputs: [valence, arousal, clarity]
"""

from collections import deque
from pathlib import Path

import numpy as np

from .config import PredictLearnConfig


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
