"""
StateManager — Centralized SystemState Construction
Autonomous Core v2 — Core Component

Single source of truth for SystemState construction.
Builds through StateVector.to_system_state() conversion path.
Eliminates duplicate SystemState construction across components.
"""

import logging
from datetime import UTC, datetime
from typing import Any, Callable

from eidos_shared.types import (
    NeuromodulatorState,
    RhythmicState,
    SelfEfficacyState,
    StressSignal,
    SystemState,
)

from autonomy_core.neuromodulator import (
    estimate_neuromodulator_state,
    measure_actual_arousal,
    measure_actual_clarity,
    measure_actual_valence,
)
from autonomy_core.generative_types import AffordanceSpace, CognitomeMap, GenerativeFS

logger = logging.getLogger(__name__)


# Type alias for the RhythmicState provider interface (pure function)
# This avoids circular dependency on GenerativeCore
RhythmicStateProvider = Callable[[], RhythmicState | None]
AffordanceSpaceProvider = Callable[[], dict[str, Any] | None]


class StateManager:
    """
    Centralized SystemState construction and management.

    Takes RhythmicStateProvider interface (pure function) — NOT GenerativeCore
    to avoid circular dependency. Calls neuromodulator estimation and
    actual measurement helpers.

    GenerativeCore is attached later via attach_generative_core helper (7.4.3).

    Builds SystemState through StateVector.to_system_state() conversion path
    (single source of truth, per Honoka's design note).
    """

    def __init__(
        self,
        motive_hierarchy: Any,
        apperception_layer: Any | None = None,
        rhythmic_state_provider: RhythmicStateProvider | None = None,
        affordance_space_provider: AffordanceSpaceProvider | None = None,
    ):
        self.motive_hierarchy = motive_hierarchy
        self.apperception_layer = apperception_layer
        self._rhythmic_state_provider = rhythmic_state_provider
        self._affordance_space_provider = affordance_space_provider

    def build_system_state(
        self,
        stress: StressSignal,
        leading_motive_id: str,
        active_goals: list,
        valence: float,
        arousal: float,
        clarity: float,
        coupling_formation_rate: float,
        ethical_A_O_idle_hours: float,
        strategic_A_W_idle_hours: float,
        prer11_activation: float,
        valence_gradients: dict[str, float],
        prediction_error_rate: float,
        prers_scores: dict[str, float],
        active_couplings: dict[str, float],
        meaning_stats: dict[str, Any] | None = None,
        # StateVector fields for to_system_state() path
        state_vector_timestamp: datetime | None = None,
        state_vector_stress_source: StressSignal | None = None,
        state_vector_stress_level: float | None = None,
    ) -> SystemState:
        """
        Build SystemState for goal generation with real measurements.

        Single source of truth for SystemState construction.
        All generative fields populated from providers.
        """
        # Real measurements for Acceptor Comparator (Anokhin's acceptor of results)
        actual_valence = self._measure_actual_valence()
        actual_arousal = self._measure_actual_arousal(stress)
        actual_clarity = self._measure_actual_clarity()

        # Neuromodulator state estimation
        neuromodulator = estimate_neuromodulator_state(
            actual_valence=actual_valence,
            actual_arousal=actual_arousal,
            actual_clarity=actual_clarity,
            stress_level=stress.level,
        )

        # Generative FS - rhythmic state & affordance space
        rhythmic_state = self._get_rhythmic_state()
        affordance_space_summary = self._get_affordance_space_summary()

        return SystemState(
            timestamp=state_vector_timestamp or datetime.now(UTC),
            valence=valence,
            arousal=arousal,
            clarity=clarity,
            stress_level=state_vector_stress_level if state_vector_stress_level is not None else stress.level,
            stress_source=state_vector_stress_source.source if state_vector_stress_source else stress.source,
            leading_motive=leading_motive_id,
            coupling_formation_rate=coupling_formation_rate,
            ethical_A_O_idle_hours=ethical_A_O_idle_hours,
            valence_gradients=valence_gradients,
            prediction_error_rate=prediction_error_rate,
            prers_scores=prers_scores,
            active_couplings=active_couplings,
            prer11_activation=prer11_activation,
            actual_valence=actual_valence,
            actual_arousal=actual_arousal,
            actual_clarity=actual_clarity,
            neuromodulator=neuromodulator,
            rhythmic_state=rhythmic_state,
            affordance_space_summary=affordance_space_summary,
            meaning_stats=meaning_stats or {},
            strategic_A_W_idle_hours=strategic_A_W_idle_hours,
            A_W_prediction_error=0.0,
            A_O_prediction_error=0.0,
            A_A_signature_drift=0.0,
            rumination_score=0.0,
            time_of_day="",
            body_state={},
            body_desire=None,
            metadata={"active_goals": active_goals},
        )

    def _get_rhythmic_state(self) -> RhythmicState | None:
        """Get rhythmic state from provider (pure function)."""
        if self._rhythmic_state_provider:
            return self._rhythmic_state_provider()
        return None

    def _get_affordance_space_summary(self) -> dict[str, Any] | None:
        """Get affordance space summary from provider."""
        if self._affordance_space_provider:
            return self._affordance_space_provider()
        return None

    def _measure_actual_valence(self) -> float:
        """Measure actual system valence from motive hierarchy signatures."""
        if not self.motive_hierarchy or not hasattr(self.motive_hierarchy, "signatures"):
            return 0.0
        signatures = getattr(self.motive_hierarchy, "signatures", [])
        if not signatures:
            return 0.0
        return measure_actual_valence(signatures)

    def _measure_actual_arousal(self, stress: StressSignal) -> float:
        """Measure actual system arousal from stress level."""
        return measure_actual_arousal(stress.level)

    def _measure_actual_clarity(self) -> float:
        """Measure actual system clarity from apperception coherence."""
        return measure_actual_clarity(self.apperception_layer)

    # --- Provider setters for late binding (avoid circular deps) ---

    def set_rhythmic_state_provider(self, provider: RhythmicStateProvider) -> None:
        """Set the rhythmic state provider (called after GenerativeCore is created)."""
        self._rhythmic_state_provider = provider

    def set_affordance_space_provider(self, provider: AffordanceSpaceProvider) -> None:
        """Set the affordance space provider (called after GenerativeCore is created)."""
        self._affordance_space_provider = provider


def create_state_manager(
    motive_hierarchy: Any,
    apperception_layer: Any | None = None,
) -> StateManager:
    """Factory function to create StateManager with default providers."""
    return StateManager(
        motive_hierarchy=motive_hierarchy,
        apperception_layer=apperception_layer,
        rhythmic_state_provider=None,  # Set later via set_rhythmic_state_provider
        affordance_space_provider=None,  # Set later via set_affordance_space_provider
    )