import math
from collections import deque

import numpy as np


class OrnsteinUhlenbeck:
    """Ornstein-Uhlenbeck process for mean-reverting stochastic motion."""

    def __init__(
        self,
        theta: float = 0.15,
        mu: float = 0.0,
        sigma: float = 0.3,
        dim: int = 512,
        seed: int | None = None,
    ):
        self.theta = theta
        self.mu = mu
        self.sigma = sigma
        self.dim = dim
        self._rng = np.random.default_rng(seed)
        self.state = self._rng.normal(mu, 0.01, dim).astype(np.float32)

    def step(self, dt: float = 1.0) -> np.ndarray:
        """
        OU step: dX = -theta * (X - mu) * dt + sigma * sqrt(dt) * dW
        """
        drift = -self.theta * (self.state - self.mu) * dt
        noise = self._rng.normal(0, self.sigma * math.sqrt(dt), self.dim)
        self.state = (self.state + drift + noise).astype(np.float32)
        return self.state.copy()

    def reset(self, near_mu: bool = True) -> None:
        if near_mu:
            self.state = self._rng.normal(self.mu, 0.01, self.dim).astype(np.float32)
        else:
            self._rng.normal(0, 1.0, self.dim).astype(np.float32)


class WhiteNoiseField:
    """
    Subconscious background during apperceptive pause.
    Continuous stochastic fluctuations in embedding space.
    Implements Ornstein-Uhlenbeck process: mean-reverting stochastic motion.
    """

    def __init__(
        self,
        dim: int,
        ground: np.ndarray,
        temperature: float = 0.3,
        momentum: float = 0.9,
        seed: int | None = None,
    ):
        self.dim = dim
        self.ground = ground.astype(np.float32)
        self.temperature = temperature
        self.momentum = momentum
        self._rng = np.random.default_rng(seed)

        self.state = self.ground + self._rng.normal(0, 0.01, dim).astype(np.float32)
        self._history: deque[np.ndarray] = deque(maxlen=200)

    def step(self, dt: float = 1.0) -> np.ndarray:
        """
        Ornstein-Uhlenbeck step: mean-reverting stochastic motion.
        Fluctuations drift, but are pulled toward ground.

        dX = -momentum * (X - ground) * dt + temperature * sqrt(dt) * dW
        """
        drift = -self.momentum * (self.state - self.ground) * dt
        noise = self._rng.normal(0, self.temperature * math.sqrt(dt), self.dim)
        self.state = (self.state + drift + noise.astype(np.float32)).astype(np.float32)
        self._history.append(self.state.copy())
        return self.state.copy()

    def set_temperature(self, temperature: float) -> None:
        """
        Set noise temperature (modulation by stress level).
        Higher temperature = more exploration/noise.
        Lower temperature = more focused/exploitation.
        """
        self.temperature = max(0.01, min(1.0, temperature))

    def sample_trajectory(self, steps: int, dt: float = 1.0) -> list[np.ndarray]:
        """Generate full trajectory during pause."""
        return [self.step(dt) for _ in range(steps)]

    def get_current_state(self) -> np.ndarray:
        return self.state.copy()

    def get_history_array(self) -> np.ndarray:
        """Return history as array [steps, dim]."""
        if not self._history:
            return np.zeros((0, self.dim), dtype=np.float32)
        return np.stack(list(self._history))

    def reset(self, near_ground: bool = True) -> None:
        """Reset to initial state."""
        if near_ground:
            self.state = self.ground + self._rng.normal(0, 0.01, self.dim).astype(np.float32)
        else:
            self.state = self._rng.normal(0, 1.0, self.dim).astype(np.float32)
        self._history.clear()

    def inject(self, signal: np.ndarray, noise_ratio: float = 0.1) -> np.ndarray:
        """Inject noise into signal."""
        noise = self._rng.normal(0, self.temperature * noise_ratio, self.dim)
        return (signal + noise).astype(np.float32)
