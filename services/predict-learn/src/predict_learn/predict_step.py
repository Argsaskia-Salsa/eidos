"""
PredictStep — Preventive Branching for Action Candidates.

Implements Anokhin's "generative functional system" logic:
- Forward prediction of valence/arousal/clarity for each action candidate
- Hindsight recall for confidence boost
- Acceptor evaluation for viability filtering
- Generates preventive plans for viable actions

Phase 4.8 additions (G1 §8 PREDICT budget 8000ms):
- ``predict_trajectory``: horizon=5 multi-step rollout with discount=0.95
- ``select_action``: UCB-style exploration bonus over action candidates
- 53-dim surface features via ``SurfaceEncoder`` (surfaces.yaml, G1 §1)
"""

import math
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import numpy as np

from .acceptor import Acceptor, AcceptorScore
from .config import PredictLearnConfig
from .forward_model import ForwardModel, load_surface_spec
from .hindsight_client import HindsightClient
from .surfaces import STATE_AROUSAL_IDX, STATE_CLARITY_IDX, STATE_VALENCE_IDX, SurfaceEncoder


@dataclass
class PredictiveContext:
    """Result of the PREDICT phase — forward model output for a single action."""

    predicted_valence: float = 0.0
    predicted_arousal: float = 0.0
    predicted_clarity: float = 0.0
    prediction_horizon_hours: float = 6.0
    confidence: float = 0.5
    predicted_needs: list[str] = field(default_factory=list)
    predicted_risks: list[dict[str, Any]] = field(default_factory=list)
    coherence_break_risk: float = 0.0
    goal_boosts: dict[str, float] = field(default_factory=dict)
    preventive_plans: list[dict] = field(default_factory=list)
    training_features: np.ndarray | None = None
    generated_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    source_tick_stress: float = 0.0
    source_leading_motive: str = ""

    def to_dict(self) -> dict:
        return {
            "predicted_valence": self.predicted_valence,
            "predicted_arousal": self.predicted_arousal,
            "predicted_clarity": self.predicted_clarity,
            "prediction_horizon_hours": self.prediction_horizon_hours,
            "confidence": self.confidence,
            "predicted_needs": self.predicted_needs,
            "predicted_risks": self.predicted_risks,
            "coherence_break_risk": self.coherence_break_risk,
            "goal_boosts": self.goal_boosts,
            "preventive_plans": self.preventive_plans,
            "generated_at": self.generated_at,
            "source_tick_stress": self.source_tick_stress,
            "source_leading_motive": self.source_leading_motive,
        }


@dataclass
class PreventivePlan:
    """A preventive plan for an action candidate."""

    action: dict[str, Any]
    predicted_state: dict[str, float]
    acceptor_score: AcceptorScore
    confidence: float
    hindsight_confidence_boost: float = 0.0


@dataclass
class TrajectoryStep:
    """One step of a multi-step forward prediction (Phase 4.8)."""

    step: int  # 1-based
    predicted_valence: float
    predicted_arousal: float
    predicted_clarity: float
    value: float  # raw value of this step (predicted valence)
    discounted_value: float  # discount**step * value


@dataclass
class Trajectory:
    """Discounted multi-step rollout of the forward model."""

    steps: list[TrajectoryStep]
    horizon: int
    discount: float
    total_discounted_value: float

    def to_dict(self) -> dict:
        return {
            "horizon": self.horizon,
            "discount": self.discount,
            "total_discounted_value": self.total_discounted_value,
            "steps": [
                {
                    "step": s.step,
                    "predicted_valence": s.predicted_valence,
                    "predicted_arousal": s.predicted_arousal,
                    "predicted_clarity": s.predicted_clarity,
                    "value": s.value,
                    "discounted_value": s.discounted_value,
                }
                for s in self.steps
            ],
        }


@dataclass
class ScoredCandidate:
    """An action candidate scored by value + UCB-style exploration bonus."""

    candidate_id: str
    candidate: dict[str, Any]
    predicted_state: dict[str, float]
    value: float
    exploration_bonus: float
    score: float
    visit_count: int

    def to_dict(self) -> dict:
        return {
            "candidate_id": self.candidate_id,
            "predicted_state": self.predicted_state,
            "value": self.value,
            "exploration_bonus": self.exploration_bonus,
            "score": self.score,
            "visit_count": self.visit_count,
        }


class PredictStep:
    """
    PREDICT step executor with preventive branching.

    For each action candidate:
    1. Simulate outcome using ForwardModel
    2. Query Hindsight for confidence boost
    3. Evaluate with Acceptor
    4. Filter by viability threshold
    """

    def __init__(
        self,
        forward_model: ForwardModel,
        acceptor: Acceptor,
        hindsight_client: HindsightClient | None = None,
        config: PredictLearnConfig | None = None,
        encoder: SurfaceEncoder | None = None,
    ):
        self.forward_model = forward_model
        self.acceptor = acceptor
        self.hindsight_client = hindsight_client
        self.config = config or PredictLearnConfig()
        self.prediction_horizon_hours = self.config.predict_horizon_hours
        self.viability_threshold = self.config.viability_threshold
        # Phase 4.8: 53-dim surface encoder + UCB visit tracking
        self.encoder = encoder or SurfaceEncoder(load_surface_spec(self.config))
        self._visit_counts: dict[str, int] = {}

    def preventive_branching(
        self,
        action_candidates: list[dict[str, Any]],
        system_state: dict[str, Any],
    ) -> list[PreventivePlan]:
        """
        Generate preventive plans for action candidates.

        Args:
            action_candidates: List of action dicts with 'id', 'type', 'params', 'description'
            system_state: Current system state with valence, arousal, clarity, stress_level, etc.

        Returns:
            List of PreventivePlan for viable actions
        """
        plans = []

        for candidate in action_candidates:
            plan = self._evaluate_candidate(candidate, system_state)
            if plan and plan.acceptor_score.viability >= self.viability_threshold:
                plans.append(plan)

        return plans

    def _evaluate_candidate(
        self, candidate: dict[str, Any], system_state: dict[str, Any]
    ) -> PreventivePlan | None:
        """Evaluate a single action candidate."""
        # Build features for forward model
        features = self._build_features(candidate, system_state)

        # Forward model prediction
        prediction = self.forward_model.predict(features)
        predicted_valence = float(prediction[0])
        predicted_arousal = float(prediction[1])
        predicted_clarity = float(prediction[2])

        predicted_state = {
            "valence": predicted_valence,
            "arousal": predicted_arousal,
            "clarity": predicted_clarity,
        }

# Hindsight recall for confidence boost
        hindsight_boost = 0.0
        if self.hindsight_client:
            memories = self.hindsight_client.recall(
                query=candidate.get("description", ""),
                budget=self.config.hindsight_recall_budget,
                top_k=self.config.hindsight_recall_top_k,
            )
            # Handle both sync and async recall methods
            import asyncio
            import inspect
            if inspect.iscoroutine(memories):
                try:
                    memories = asyncio.get_event_loop().run_until_complete(memories)
                except RuntimeError:
                    memories = asyncio.run(memories)  # type: ignore[arg-type]
            # Handle both dict and Memory objects
            # After asyncio handling, memories should be a list
            if memories is not None:
                # Type ignore because mypy doesn't know memories is now a list
                for m in memories:  # type: ignore[attr-defined,union-attr]
                    if hasattr(m, 'score'):
                        hindsight_boost += m.score * 0.1
                    elif isinstance(m, dict):
                        hindsight_boost += m.get("score", 0.0) * 0.1

        # Base confidence from forward model training status
        base_confidence = 0.5
        if self.forward_model.is_trained_enough:
            base_confidence += 0.1

        # Apply hindsight boost
        confidence = min(1.0, base_confidence + hindsight_boost)

        predicted_state["confidence"] = confidence

        # Acceptor evaluation
        acceptor_score = self.acceptor.evaluate(predicted_state)

        return PreventivePlan(
            action=candidate,
            predicted_state=predicted_state,
            acceptor_score=acceptor_score,
            confidence=confidence,
            hindsight_confidence_boost=hindsight_boost,
        )

    def _build_features(
        self, candidate: dict[str, Any], system_state: dict[str, Any]
    ) -> np.ndarray:
        """Build feature vector for forward model from action candidate and system state."""
        features = np.zeros(self.config.mlp_input_dim, dtype=np.float32)

        # Current state (indices 0-2)
        features[0] = system_state.get("valence", 0.0)
        features[1] = system_state.get("arousal", 0.0)
        features[2] = system_state.get("clarity", 0.0)

        # System dynamics (indices 3-5)
        features[3] = system_state.get("stress_level", 0.0)
        features[4] = system_state.get("coupling_formation_rate", 1.0)
        features[5] = self.prediction_horizon_hours

        # Valence gradients stats (indices 6-9)
        valence_gradients = system_state.get("valence_gradients", {})
        if valence_gradients:
            valences = list(valence_gradients.values())
            if valences:
                features[6] = float(np.mean(valences))
                features[7] = float(np.std(valences))
                features[8] = float(valences[-1] - valences[0]) if len(valences) > 1 else 0.0

        # Motivation context (indices 10-11)
        features[10] = float(hash(system_state.get("leading_motive", "")) % 1000) / 1000.0
        features[11] = float(len(system_state.get("active_goals", [])))

        # Goals by source (indices 12-17)
        active_goals = system_state.get("active_goals", [])
        if active_goals:
            source_counts: dict[str, int] = {}
            for goal in active_goals:
                src = goal.get("source", "unknown")
                source_counts[src] = source_counts.get(src, 0) + 1
            source_order = [
                "atrophy",
                "error_pressure",
                "valence",
                "prer11",
                "ethical_drive",
                "exploration",
            ]
            for i, src in enumerate(source_order):
                features[12 + i] = float(source_counts.get(src, 0))

        # Stress context (indices 18-19)
        stress = system_state.get("stress", {})
        if stress:
            source_val = stress.get("source", "")
            features[18] = float(hash(source_val) % 1000) / 1000.0
            features[19] = float(len(stress.get("couplings_affected", [])))

        # Action context (indices 20-21)
        features[20] = 1.0  # has_action
        action_type = candidate.get("type", "")
        features[21] = float(hash(action_type) % 1000) / 1000.0

        return features

    # ------------------------------------------------------------------
    # Phase 4.8: trajectory prediction + UCB action selection
    # ------------------------------------------------------------------

    def build_surface_features(
        self, candidate: dict[str, Any], system_state: dict[str, Any]
    ) -> np.ndarray:
        """Encode candidate + state onto the 53-dim surfaces.yaml input surface."""
        return self.encoder.encode(system_state, candidate)

    def predict_trajectory(
        self,
        features: np.ndarray,
        horizon: int | None = None,
        discount: float | None = None,
    ) -> Trajectory:
        """Multi-step forward rollout (Phase 4.8, horizon=5, discount=0.95).

        Each step predicts [valence, arousal, clarity]; the predicted state
        overwrites the state block (indices 0-2) of the feature vector for the
        next step (context features stay fixed). Values are discounted by
        ``discount ** step`` and summed.

        Args:
            features: input surface vector (>= 3 dims; typically 53).
            horizon: number of steps (default config.predict_horizon_steps = 5).
            discount: per-step discount in (0, 1] (default config.predict_discount = 0.95).

        Returns:
            Trajectory with one TrajectoryStep per step and the total
            discounted value.

        Raises:
            ValueError: horizon < 1 or discount outside (0, 1].
        """
        horizon = int(horizon if horizon is not None else self.config.predict_horizon_steps)
        discount = float(discount if discount is not None else self.config.predict_discount)
        if horizon < 1:
            raise ValueError(f"horizon must be >= 1, got {horizon}")
        if not (0.0 < discount <= 1.0):
            raise ValueError(f"discount must be in (0, 1], got {discount}")

        current = np.asarray(features, dtype=np.float32).copy()
        steps: list[TrajectoryStep] = []
        total = 0.0

        for step in range(1, horizon + 1):
            prediction = np.asarray(self.forward_model.predict(current), dtype=np.float32)
            prediction = prediction.reshape(-1)
            if prediction.shape[0] < 3:
                raise ValueError(
                    f"forward model must output 3 channels, got {prediction.shape[0]}"
                )
            valence = float(prediction[0])
            arousal = float(prediction[1])
            clarity = float(prediction[2])
            discounted = (discount**step) * valence
            total += discounted
            steps.append(
                TrajectoryStep(
                    step=step,
                    predicted_valence=valence,
                    predicted_arousal=arousal,
                    predicted_clarity=clarity,
                    value=valence,
                    discounted_value=discounted,
                )
            )
            # Roll the state block forward for the next step
            if current.shape[0] >= 3:
                current[STATE_VALENCE_IDX] = valence
                current[STATE_AROUSAL_IDX] = arousal
                current[STATE_CLARITY_IDX] = clarity

        return Trajectory(
            steps=steps, horizon=horizon, discount=discount, total_discounted_value=total
        )

    def select_action(
        self,
        candidates: list[dict[str, Any]],
        system_state: dict[str, Any],
        note_selection: bool = True,
    ) -> list[ScoredCandidate]:
        """Rank action candidates by value + UCB-style exploration bonus.

        Score = predicted valence (the value proxy) + exploration bonus, where
        the bonus follows UCB1 with +1 smoothing:
        ``w * sqrt(log(t + 1) / (n_a + 1))`` — t is the total number of
        selections including the current round, n_a the selections of this
        candidate. Unvisited candidates receive the largest bonus (explore
        first); the bonus of a frequently selected candidate decays.

        Args:
            candidates: action candidate dicts (each may carry 'id').
            system_state: current system state dict.
            note_selection: when True (default), the top-ranked candidate is
                recorded as selected (increments its visit count), matching
                UCB semantics where the bonus decays with actual selections.

        Returns:
            Candidates sorted by score descending (deterministic tie-break by
            candidate id).
        """
        if not candidates:
            return []

        scored: list[ScoredCandidate] = []
        for idx, candidate in enumerate(candidates):
            candidate_id = str(candidate.get("id", f"cand_{idx}"))
            features = self.build_surface_features(candidate, system_state)
            prediction = np.asarray(self.forward_model.predict(features), dtype=np.float32)
            prediction = prediction.reshape(-1)
            predicted_state = {
                "valence": float(prediction[0]) if prediction.shape[0] > 0 else 0.0,
                "arousal": float(prediction[1]) if prediction.shape[0] > 1 else 0.0,
                "clarity": float(prediction[2]) if prediction.shape[0] > 2 else 0.0,
            }
            value = predicted_state["valence"]
            visit_count = self._visit_counts.get(candidate_id, 0)
            total_selections = sum(self._visit_counts.values())
            # t includes the current round's selection (UCB1 +1 smoothing)
            t = total_selections + 1
            exploration_weight = self.config.ucb_exploration_weight
            bonus = exploration_weight * math.sqrt(
                math.log(t + 1) / (visit_count + 1)
            )
            scored.append(
                ScoredCandidate(
                    candidate_id=candidate_id,
                    candidate=candidate,
                    predicted_state=predicted_state,
                    value=value,
                    exploration_bonus=bonus,
                    score=value + bonus,
                    visit_count=visit_count,
                )
            )

        # Deterministic ordering: score desc, then candidate_id asc
        scored.sort(key=lambda s: (-s.score, s.candidate_id))

        if note_selection and scored:
            winner = scored[0].candidate_id
            self._visit_counts[winner] = self._visit_counts.get(winner, 0) + 1

        return scored

    def get_visit_counts(self) -> dict[str, int]:
        """Selection counts used by the UCB exploration bonus (copy)."""
        return dict(self._visit_counts)

    def reset_visits(self) -> None:
        """Clear UCB visit tracking (e.g. between episodes)."""
        self._visit_counts.clear()
