from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import numpy as np
from eidos_shared.types import CouplingType, StressSignal, StressSource, SystemState

from autonomy_core.config import AutonomyConfig


@dataclass
class StressChannel:
    """A single stress computation channel."""

    source: StressSource
    coupling_types: list[CouplingType]
    weight: float
    variance_window: int = 10
    _history: list[float] = field(default_factory=list)

    def compute(self, state: SystemState) -> StressSignal:
        """Compute stress signal for this channel."""
        couplings = [state.active_couplings.get(ct.value, 0.0) for ct in self.coupling_types]
        mean_coupling = float(np.mean(couplings)) if couplings else 0.5

        valence_var = self._variance(state.valence)
        arousal_var = self._variance(state.arousal)
        clarity_var = self._variance(state.clarity)

        variance = float(np.mean([valence_var, arousal_var, clarity_var]))

        stress_level = variance * (1.0 - mean_coupling)
        stress_level = max(0.0, min(1.0, stress_level))

        coupling_type = (
            self.coupling_types[0] if self.coupling_types else CouplingType.TACTICAL_A_W
        )
        signal = StressSignal(
            level=stress_level,
            source=self.source,
            coupling_type=coupling_type,
            timestamp=datetime.now(UTC),
        )

        self._history.append(stress_level)
        if len(self._history) > self.variance_window:
            self._history.pop(0)

        return signal

    def _variance(self, value: float) -> float:
        """Compute rolling variance of a single value (using history)."""
        self._history.append(value)
        if len(self._history) > self.variance_window:
            self._history.pop(0)
        if len(self._history) < 2:
            return 0.0
        return float(np.var(self._history))


class StressDetector:
    """Detects stress from three channels: A_W, A_O, A_A."""

    def __init__(self, config: AutonomyConfig | None = None):
        self.config = config or AutonomyConfig()

        self.channel_A_W = StressChannel(
            source=StressSource.A_W,
            coupling_types=[CouplingType.TACTICAL_A_W, CouplingType.STRATEGIC_A_W],
            weight=0.4,
        )
        self.channel_A_O = StressChannel(
            source=StressSource.A_O,
            coupling_types=[CouplingType.ETHICAL_A_O],
            weight=0.3,
        )
        self.channel_A_A = StressChannel(
            source=StressSource.A_A,
            coupling_types=[CouplingType.INTRINSIC_A_A, CouplingType.TACTICAL_A_A],
            weight=0.3,
        )

        self.channels = [self.channel_A_W, self.channel_A_O, self.channel_A_A]

    def detect(self, state: SystemState) -> StressSignal:
        """Detect aggregate stress from all channels."""
        signals = [channel.compute(state) for channel in self.channels]

        weighted_sum = sum(s.level * c.weight for s, c in zip(signals, self.channels, strict=False))
        max_channel = max(s.level for s in signals)

        combined = weighted_sum * 0.7 + max_channel * 0.3
        combined = max(0.0, min(1.0, combined))

        dominant = max(signals, key=lambda s: s.level)

        return StressSignal(
            level=combined,
            source=dominant.source,
            coupling_type=dominant.coupling_type,
            timestamp=datetime.now(UTC),
        )

    def get_channel_signals(self, state: SystemState) -> dict[StressSource, StressSignal]:
        """Get individual channel signals."""
        return {channel.source: channel.compute(state) for channel in self.channels}

    def is_high_stress(self, state: SystemState) -> bool:
        """Check if stress exceeds high threshold."""
        signal = self.detect(state)
        return signal.level >= self.config.stress_threshold_high

    def is_critical_stress(self, state: SystemState) -> bool:
        """Check if stress exceeds critical threshold."""
        signal = self.detect(state)
        return signal.level >= self.config.stress_threshold_critical

    def get_stress_breakdown(self, state: SystemState) -> dict[str, Any]:
        """Get detailed stress breakdown for debugging."""
        signals = self.get_channel_signals(state)
        aggregate = self.detect(state)

        return {
            "aggregate_level": aggregate.level,
            "aggregate_source": aggregate.source.value,
            "channels": {
                src.value: {"level": sig.level, "coupling_type": sig.coupling_type.value}
                for src, sig in signals.items()
            },
            "weights": {c.source.value: c.weight for c in self.channels},
            "thresholds": {
                "high": self.config.stress_threshold_high,
                "critical": self.config.stress_threshold_critical,
            },
        }
