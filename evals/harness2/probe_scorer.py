"""
ProbeScorer — PredictStep + Hindsight based candidate pre-filtering for Harness².

Implements the Harness² "probe" concept using CA's PredictStep.forward_model
and HindsightIntegration.recall() to predict candidate quality before
expensive rollouts.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import numpy as np

from harness2._compat import ForwardModelRegistry, ForwardFeatures
from harness2._compat import HindsightIntegration
from harness2.executor import RunView
from harness2.validator import HarnessEdit


@dataclass(frozen=True)
class ProbeScore:
    """Result of probe scoring a candidate."""
    candidate_id: str
    forward_model_score: float      # 0-1: PredictStep forward model prediction
    hindsight_similarity: float     # 0-1: similarity to successful past rollouts
    combined_score: float           # 0-1: weighted combination
    passed_threshold: bool          # whether candidate passes probe threshold
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class ProbeScorerConfig:
    """Configuration for probe scoring."""
    # Weight for forward model prediction (0-1)
    alpha: float = 0.6
    # Weight for hindsight similarity (0-1)
    beta: float = 0.4
    # Minimum combined score to pass probe (0-1)
    threshold: float = 0.3
    # Minimum hindsight matches required for similarity
    min_hindsight_matches: int = 1
    # Hindsight recall budget
    hindsight_budget: str = "mid"
    # Max tokens for hindsight recall
    hindsight_max_tokens: int = 2048


class ProbeScorer:
    """
    Scores harness candidates using PredictStep forward model + Hindsight recall.
    
    This implements the Harness² "probe" concept: simulated probe scoring
    before expensive actual rollouts.
    
    Flow:
    1. Extract trajectory features from candidate edit + context
    2. Use PredictStep.forward_model to predict rollout quality
    3. Use Hindsight.recall() to find similar successful past rollouts
    4. Combine scores: combined = α * forward_model + β * hindsight_similarity
    5. Filter candidates below threshold before expensive rollout
    """

    def __init__(
        self,
        config: ProbeScorerConfig | None = None,
        forward_model = None,
        hindsight: HindsightIntegration | None = None,
    ):
        self.config = config or ProbeScorerConfig()
        self.forward_model = forward_model or ForwardModelRegistry.get()
        self.hindsight = hindsight or HindsightIntegration()
        self._call_count = 0

    def score_candidate(
        self,
        edit: HarnessEdit,
        context: dict[str, Any],
        component_key: str,
        hindsight_tags: list[str] | None = None,
    ) -> ProbeScore:
        """
        Score a single candidate edit using forward model + hindsight.
        
        Args:
            edit: The harness edit to score
            context: Task context (metrics, failures, etc.)
            component_key: Surface component being edited (c1..c8)
            hindsight_tags: Optional tags for hindsight recall
            
        Returns:
            ProbeScore with forward_model, hindsight, and combined scores
        """
        self._call_count += 1
        
        # 1. Forward model prediction
        forward_score = self._predict_forward_model(edit, context, component_key)
        
        # 2. Hindsight similarity
        hindsight_score, hindsight_details = self._compute_hindsight_similarity(
            edit, context, component_key, hindsight_tags
        )
        
        # 3. Combine scores
        combined = (
            self.config.alpha * forward_score +
            self.config.beta * hindsight_score
        )
        
        passed = combined >= self.config.threshold
        
        return ProbeScore(
            candidate_id=f"{edit.component_key}:{edit.file_path}",
            forward_model_score=forward_score,
            hindsight_similarity=hindsight_score,
            combined_score=combined,
            passed_threshold=passed,
            details={
                "alpha": self.config.alpha,
                "beta": self.config.beta,
                "threshold": self.config.threshold,
                "hindsight_matches": hindsight_details.get("matches", 0),
                "hindsight_avg_score": hindsight_details.get("avg_score", 0.0),
                "forward_model_confidence": forward_score,  # proxy
            },
        )

    def score_batch(
        self,
        edits: list[HarnessEdit],
        context: dict[str, Any],
        component_key: str,
        hindsight_tags: list[str] | None = None,
    ) -> list[ProbeScore]:
        """Score multiple candidates."""
        return [
            self.score_candidate(edit, context, component_key, hindsight_tags)
            for edit in edits
        ]

    def filter_candidates(
        self,
        edits: list[HarnessEdit],
        context: dict[str, Any],
        component_key: str,
        hindsight_tags: list[str] | None = None,
    ) -> tuple[list[HarnessEdit], list[ProbeScore]]:
        """
        Filter candidates by probe score threshold.
        
        Returns:
            (passed_candidates, all_scores)
        """
        scores = self.score_batch(edits, context, component_key, hindsight_tags)
        passed = [edit for edit, score in zip(edits, scores) if score.passed_threshold]
        return passed, scores

    def _predict_forward_model(
        self,
        edit: HarnessEdit,
        context: dict[str, Any],
        component_key: str,
    ) -> float:
        """
        Use PredictStep forward model to predict candidate quality.
        
        Converts edit + context into ForwardFeatures and predicts
        next state quality (valence/arousal/clarity proxy).
        """
        try:
            # Build features from edit + context
            features = self._build_forward_features(edit, context, component_key)
            feature_array = features.to_array().reshape(1, -1).astype(np.float32)
            
            # Predict using forward model
            prediction = self.forward_model.predict(feature_array)
            
            # Extract predicted quality (valence/arousal/clarity average)
            # prediction shape: (1, 3) -> valence, arousal, clarity
            pred_quality = float(np.mean(prediction[0, :3])) if prediction.shape[1] >= 3 else 0.0
            
            # Normalize to 0-1 (valence/arousal/clarity are typically in [-1, 1] or [0, 1])
            # Clamp and scale
            normalized = np.clip((pred_quality + 1.0) / 2.0, 0.0, 1.0)
            
            return float(normalized)
            
        except Exception as e:
            # Fallback: return neutral score on error
            return 0.5

    def _build_forward_features(
        self,
        edit: HarnessEdit,
        context: dict[str, Any],
        component_key: str,
    ) -> ForwardFeatures:
        """Build ForwardFeatures from edit + context."""
        # Extract relevant context
        metrics = context.get("metrics", {})
        
        return ForwardFeatures(
            valence=context.get("valence", 0.0),
            arousal=context.get("arousal", 0.5),
            clarity=context.get("clarity", 0.5),
            stress_level=context.get("stress_level", 0.0),
            formation_rate=context.get("formation_rate", 1.0),
            hours_ahead=6.0,
            valence_mean=metrics.get("valence_mean", 0.0),
            valence_std=metrics.get("valence_std", 0.0),
            valence_trend=metrics.get("valence_trend", 0.0),
            valence_skew=metrics.get("valence_skew", 0.0),
            leading_motive=context.get("leading_motive", "adaptive_A_A"),
            active_goals_count=metrics.get("active_goals_count", 0),
            goals_valence=metrics.get("goals_valence", 0),
            goals_intrinsic=metrics.get("goals_intrinsic", 0),
            goals_error=metrics.get("goals_error", 0),
            goals_prer11=metrics.get("goals_prer11", 0),
            goals_ethical=metrics.get("goals_ethical", 0),
            goals_atrophy=metrics.get("goals_atrophy", 0),
            stress_source=context.get("stress_source", 0),
            couplings_affected=metrics.get("couplings_affected", 0),
            action_type=0,  # no action yet
            action_coupling=0,
        )

    def _compute_hindsight_similarity(
        self,
        edit: HarnessEdit,
        context: dict[str, Any],
        component_key: str,
        hindsight_tags: list[str] | None = None,
    ) -> tuple[float, dict[str, Any]]:
        """
        Compute similarity to successful past rollouts using Hindsight recall.
        
        Returns:
            (similarity_score, details_dict)
        """
        try:
            # Build query from edit + context
            query = self._build_hindsight_query(edit, context, component_key)
            
            # Build tags for recall
            tags = ["harness2", "rollout", "candidate", component_key]
            if hindsight_tags:
                tags.extend(hindsight_tags)
            
            # Recall from Hindsight
            response = self.hindsight.recall(
                query=query,
                budget=self.config.hindsight_budget,
                max_tokens=self.config.hindsight_max_tokens,
                tags=tags,
            )
            
            # Extract results and compute similarity
            results = response.get("facts", [])
            
            if not results:
                return 0.5, {"matches": 0, "avg_score": 0.0}
            
            # Filter for successful rollouts (high score)
            successful = [r for r in results if r.get("score", 0) > 0.6]
            
            if len(successful) < self.config.min_hindsight_matches:
                # Not enough successful matches
                avg_score = np.mean([r.get("score", 0) for r in results]) if results else 0.0
                return min(0.5, avg_score), {
                    "matches": len(results),
                    "successful_matches": len(successful),
                    "avg_score": avg_score,
                }
            
            # Compute similarity based on successful matches
            avg_score = np.mean([r.get("score", 0) for r in successful])
            
            # Bonus for more matches
            match_bonus = min(0.2, len(successful) * 0.05)
            
            similarity = min(1.0, avg_score + match_bonus)
            
            return similarity, {
                "matches": len(results),
                "successful_matches": len(successful),
                "avg_score": avg_score,
            }
            
        except Exception as e:
            return 0.5, {"matches": 0, "avg_score": 0.0, "error": str(e)}

    def _build_hindsight_query(
        self,
        edit: HarnessEdit,
        context: dict[str, Any],
        component_key: str,
    ) -> str:
        """Build Hindsight recall query from edit + context."""
        parts = [
            f"component:{component_key}",
            f"proposer:{edit.proposer_type}",
            f"rationale:{edit.rationale[:100]}",
        ]
        
        # Add context keywords
        if "task" in context:
            parts.append(f"task:{context['task']}")
        
        return " ".join(parts)


def create_probe_scorer(
    alpha: float = 0.6,
    beta: float = 0.4,
    threshold: float = 0.3,
) -> ProbeScorer:
    """Factory for ProbeScorer."""
    config = ProbeScorerConfig(
        alpha=alpha,
        beta=beta,
        threshold=threshold,
    )
    return ProbeScorer(config=config)


if __name__ == "__main__":
    # Quick test
    scorer = create_probe_scorer()
    print("ProbeScorer initialized")
    print(f"Config: alpha={scorer.config.alpha}, beta={scorer.config.beta}, threshold={scorer.config.threshold}")