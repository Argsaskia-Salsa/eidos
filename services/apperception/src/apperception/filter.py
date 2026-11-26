from collections import deque

import numpy as np

from .types import ThoughtVector


class ApperceptionFilter:
    """
    Separates random fluctuations from emerging thought vectors.
    The filter IS the apperception operation.
    """

    def __init__(
        self,
        ground: np.ndarray,
        window: int = 50,
        coherence_threshold: float = 0.72,
        min_steps: int = 20,
    ):
        self.ground = ground.astype(np.float32)
        self.window = window
        self.coherence_threshold = coherence_threshold
        self.min_steps = min_steps
        self._history: deque[np.ndarray] = deque(maxlen=window)
        self._crystallization_count = 0
        self._false_crystallizations = 0
        self.dim = ground.shape[0]

    def update(self, noise_state: np.ndarray) -> ThoughtVector | None:
        """
        Returns ThoughtVector if coherence threshold crossed,
        else None (continue accumulating).
        """
        self._history.append(noise_state.copy())

        if len(self._history) < self.min_steps:
            return None

        states = np.stack(list(self._history))

        coherence_metrics = self._compute_coherence(states)

        coherence = (
            0.30 * min(coherence_metrics["persistence"] / 10.0, 1.0)
            + 0.30 * max(coherence_metrics["ground_alignment"], 0.0)
            + 0.20 * coherence_metrics["velocity_coherence"]
            + 0.20 * (1.0 - min(coherence_metrics["entropy_rate"] / 10.0, 1.0))
        )
        coherence = float(np.clip(coherence, 0.0, 1.0))

        adaptive_threshold = self._adaptive_threshold()

        if coherence > max(self.coherence_threshold, adaptive_threshold):
            mean_state = np.mean(self._history, axis=0)

            thought = ThoughtVector(
                direction=mean_state / (np.linalg.norm(mean_state) + 1e-8),
                magnitude=coherence,
                persistence=coherence_metrics["persistence"],
                ground_alignment=coherence_metrics["ground_alignment"],
                birth_step=len(self._history),
                metadata={
                    "velocity_coherence": coherence_metrics["velocity_coherence"],
                    "entropy_rate": coherence_metrics["entropy_rate"],
                    "adaptive_threshold": adaptive_threshold,
                },
            )

            self._crystallization_count += 1
            self._history.clear()
            return thought

        return None

    def _compute_coherence(self, states: np.ndarray) -> dict[str, float]:
        """Compute all coherence metrics from state trajectory."""
        _window, _dim = states.shape

        centered = states - np.mean(states, axis=0, keepdims=True)
        acf = np.sum(centered * np.roll(centered, 1, axis=0), axis=1)
        acf = acf / (acf[0] + 1e-8)
        positive_acf = acf[1:][acf[1:] > 0]
        persistence = (
            float(np.sum(positive_acf) / (len(positive_acf) + 1e-8))
            if len(positive_acf) > 0
            else 0.0
        )

        mean_state = np.mean(states, axis=0)
        ground_alignment = float(
            np.dot(mean_state, self.ground)
            / (np.linalg.norm(mean_state) * np.linalg.norm(self.ground) + 1e-8)
        )

        velocities = states[1:] - states[:-1]
        if len(velocities) > 1:
            velocity_norms = np.linalg.norm(velocities, axis=1, keepdims=True) + 1e-8
            velocity_cosines = np.sum(velocities[:-1] * velocities[1:], axis=1) / (
                velocity_norms[:-1].flatten() * velocity_norms[1:].flatten() + 1e-8
            )
            velocity_coherence = float(np.mean(np.clip(velocity_cosines, -1, 1)))
        else:
            velocity_coherence = 0.0

        cov = np.cov(states.T)
        eigvals = np.linalg.eigvalsh(cov)
        eigvals = np.clip(eigvals, 1e-10, None)
        entropy_rate = float(0.5 * np.sum(np.log(2 * np.pi * np.e * eigvals)))

        return {
            "persistence": persistence,
            "ground_alignment": ground_alignment,
            "velocity_coherence": velocity_coherence,
            "entropy_rate": entropy_rate,
        }

    def _adaptive_threshold(self) -> float:
        """Adjust threshold based on crystallization history."""
        if self._crystallization_count == 0:
            return 0.0
        false_rate = self._false_crystallizations / max(self._crystallization_count, 1)
        return 0.15 * false_rate

    def register_crystallization(self, validated: bool) -> None:
        """Call after crystallization to update adaptive threshold."""
        if not validated:
            self._false_crystallizations += 1

    def get_history_array(self) -> np.ndarray:
        if not self._history:
            return np.zeros((0, self.dim), dtype=np.float32)
        return np.stack(list(self._history))

    def reset(self) -> None:
        self._history.clear()
        self._crystallization_count = 0
        self._false_crystallizations = 0
