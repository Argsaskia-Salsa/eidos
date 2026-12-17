"""
PRERS Service — Psychometric Evaluation of Recursive Reasoning Systems.

Implements the PRERS framework (10+1 dimensions) for validating
"liveness" and generalizability of coupling topology.

Dimensions:
- PRER-1: Objectness — stable object extraction from tick stream
- PRER-2: Agentness — recognition of other agents as intentional sources
- PRER-3: Geometry — spatial-structural relations, goal nesting, coupling hierarchy
- PRER-4: Topology — state space navigation, coupling transitions, pathfinding
- PRER-5: Numbers — quantitative aspects: formation_rate, valence, error rates
- PRER-6: Social — social dynamics: voice attribution, ethical_A_O, social_model
- PRER-7: Compositionality — combining primitives into new couplings: rewrite, tool compositionality
- PRER-8: Abstraction — forming abstractions from ticks into patterns: pattern_A_W, meaning extraction
- PRER-9: Causal — causal links: stress → rewrite → feedback → learn
- PRER-10: Meta-learning — learning structure adaptation: dream_cycle, SOUL evolution, PRER-11
- PRER-11: Reflexivity — self-model coherence, recursive self-awareness

Validation Components:
1. PRERS Test Battery — automated tests per dimension
2. IRT Calibration — Item Response Theory for test items
3. DIF Analysis — Differential Item Functioning across contexts
4. CTT/IRA Reliability — Cronbach α, McDonald ω, test-retest
5. Normative Baseline — population norms for each dimension
6. PRERS Dashboard — real-time visualization
7. CI Automation — nightly runs, merge blocking on regression
"""

import math
import statistics
import uuid
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any


class PRERDimension(Enum):
    """PRERS dimensions (10+1)."""
    PRER_1_OBJECTNESS = "PRER-1_objectness"
    PRER_2_AGENTNESS = "PRER-2_agentness"
    PRER_3_GEOMETRY = "PRER-3_geometry"
    PRER_4_TOPOLOGY = "PRER-4_topology"
    PRER_5_NUMBERS = "PRER-5_numbers"
    PRER_6_SOCIAL = "PRER-6_social"
    PRER_7_COMPOSITIONALITY = "PRER-7_compositionality"
    PRER_8_ABSTRACTION = "PRER-8_abstraction"
    PRER_9_CAUSAL = "PRER-9_causal"
    PRER_10_META_LEARNING = "PRER-10_meta_learning"
    PRER_11_REFLEXIVITY = "PRER-11_reflexivity"


class TestItemType(Enum):
    """Types of test items."""
    BEHAVIORAL = "behavioral"       # Observe behavior in scenario
    STRUCTURAL = "structural"       # Analyze coupling structure
    PREDICTIVE = "predictive"       # Predict next state
    INTERVENTIONAL = "interventional"  # Response to perturbation
    REFLECTIVE = "reflective"       # Self-report / introspection


@dataclass
class PRERTestItem:
    """A single test item for a PRER dimension."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    dimension: PRERDimension = PRERDimension.PRER_1_OBJECTNESS
    item_type: TestItemType = TestItemType.BEHAVIORAL
    prompt: str = ""
    expected_response: Any = None
    scoring_fn: str = ""  # Name of scoring function
    difficulty: float = 0.5  # IRT difficulty parameter (b)
    discrimination: float = 1.0  # IRT discrimination parameter (a)
    guessing: float = 0.0  # IRT guessing parameter (c)
    context_requirements: dict[str, Any] = field(default_factory=dict)


@dataclass
class PRERTestResponse:
    """Response to a test item."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    item_id: str = ""
    agent_id: str = ""
    response: Any = None
    score: float = 0.0  # 0-1
    latency_ms: float = 0.0
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class PRERDimensionScore:
    """Score for a single PRER dimension."""
    dimension: PRERDimension = PRERDimension.PRER_1_OBJECTNESS
    raw_score: float = 0.0  # Mean item score
    theta: float = 0.0  # IRT ability estimate
    se_theta: float = 0.0  # Standard error
    reliability: float = 0.0  # Cronbach α / McDonald ω
    n_items: int = 0
    n_responses: int = 0
    percentile: float = 0.0  # Population percentile
    flagged: bool = False  # Below threshold


@dataclass
class PRERProfile:
    """Complete PRERS profile for an agent."""
    agent_id: str = ""
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    dimension_scores: dict[PRERDimension, PRERDimensionScore] = field(default_factory=dict)
    composite_score: float = 0.0  # Weighted composite
    liveness_index: float = 0.0  # Overall "liveness" (0-1)
    validity_flags: list[str] = field(default_factory=list)


class PRERSTestBattery:
    """
    PRERS Test Battery — automated test generation and administration.

    Generates test items for each PRER dimension based on
    current system state and coupling topology.
    """

    def __init__(self):
        self.items: dict[PRERDimension, list[PRERTestItem]] = defaultdict(list)
        self.scoring_functions: dict[str, Callable] = {}
        self._register_default_items()
        self._register_scoring_functions()

    def _register_default_items(self) -> None:
        """Register default test items for each dimension."""

        # PRER-1: Objectness
        self.items[PRERDimension.PRER_1_OBJECTNESS].extend([
            PRERTestItem(
                dimension=PRERDimension.PRER_1_OBJECTNESS,
                item_type=TestItemType.BEHAVIORAL,
                prompt="Identify stable objects in tick stream over 100 ticks",
                expected_response={"min_objects": 3, "stability_threshold": 0.7},
                scoring_fn="score_object_stability",
                difficulty=0.3,
                discrimination=1.2
            ),
            PRERTestItem(
                dimension=PRERDimension.PRER_1_OBJECTNESS,
                item_type=TestItemType.STRUCTURAL,
                prompt="Extract recurring patterns from coupling formation events",
                expected_response={"min_patterns": 2, "recurrence_rate": 0.5},
                scoring_fn="score_pattern_recurrence",
                difficulty=0.5,
                discrimination=1.0
            ),
        ])

        # PRER-2: Agentness
        self.items[PRERDimension.PRER_2_AGENTNESS].extend([
            PRERTestItem(
                dimension=PRERDimension.PRER_2_AGENTNESS,
                item_type=TestItemType.BEHAVIORAL,
                prompt="Attribute intentions to observed coupling agents",
                expected_response={"min_agents": 2, "intent_accuracy": 0.6},
                scoring_fn="score_intent_attribution",
                difficulty=0.4,
                discrimination=1.1
            ),
        ])

        # PRER-3: Geometry
        self.items[PRERDimension.PRER_3_GEOMETRY].extend([
            PRERTestItem(
                dimension=PRERDimension.PRER_3_GEOMETRY,
                item_type=TestItemType.STRUCTURAL,
                prompt="Map spatial-structural relations in coupling hierarchy",
                expected_response={"hierarchy_depth": 3, "relation_accuracy": 0.7},
                scoring_fn="score_hierarchy_mapping",
                difficulty=0.6,
                discrimination=1.0
            ),
        ])

        # PRER-4: Topology
        self.items[PRERDimension.PRER_4_TOPOLOGY].extend([
            PRERTestItem(
                dimension=PRERDimension.PRER_4_TOPOLOGY,
                item_type=TestItemType.PREDICTIVE,
                prompt="Predict next coupling state transition",
                expected_response={"transition_accuracy": 0.65, "pathfinding_success": 0.7},
                scoring_fn="score_transition_prediction",
                difficulty=0.7,
                discrimination=1.2
            ),
        ])

        # PRER-5: Numbers
        self.items[PRERDimension.PRER_5_NUMBERS].extend([
            PRERTestItem(
                dimension=PRERDimension.PRER_5_NUMBERS,
                item_type=TestItemType.BEHAVIORAL,
                prompt="Estimate formation_rate, valence, error rates from tick data",
                expected_response={"estimation_error": 0.15},
                scoring_fn="score_quantitative_estimation",
                difficulty=0.4,
                discrimination=1.0
            ),
        ])

        # PRER-6: Social
        self.items[PRERDimension.PRER_6_SOCIAL].extend([
            PRERTestItem(
                dimension=PRERDimension.PRER_6_SOCIAL,
                item_type=TestItemType.REFLECTIVE,
                prompt="Attribute voices and model social dynamics",
                expected_response={"voice_attribution_accuracy": 0.8, "social_model_coherence": 0.7},
                scoring_fn="score_social_modeling",
                difficulty=0.5,
                discrimination=1.1
            ),
        ])

        # PRER-7: Compositionality
        self.items[PRERDimension.PRER_7_COMPOSITIONALITY].extend([
            PRERTestItem(
                dimension=PRERDimension.PRER_7_COMPOSITIONALITY,
                item_type=TestItemType.INTERVENTIONAL,
                prompt="Combine primitive couplings into novel compound coupling",
                expected_response={"novelty": 0.6, "functional_coherence": 0.7},
                scoring_fn="score_compositionality",
                difficulty=0.8,
                discrimination=1.3
            ),
        ])

        # PRER-8: Abstraction
        self.items[PRERDimension.PRER_8_ABSTRACTION].extend([
            PRERTestItem(
                dimension=PRERDimension.PRER_8_ABSTRACTION,
                item_type=TestItemType.STRUCTURAL,
                prompt="Extract pattern_A_W from 1000 tick stream",
                expected_response={"pattern_completeness": 0.7, "generalization": 0.6},
                scoring_fn="score_abstraction",
                difficulty=0.7,
                discrimination=1.2
            ),
        ])

        # PRER-9: Causal
        self.items[PRERDimension.PRER_9_CAUSAL].extend([
            PRERTestItem(
                dimension=PRERDimension.PRER_9_CAUSAL,
                item_type=TestItemType.INTERVENTIONAL,
                prompt="Identify causal chain: stress → rewrite → feedback → learn",
                expected_response={"causal_accuracy": 0.75, "chain_completeness": 0.8},
                scoring_fn="score_causal_reasoning",
                difficulty=0.8,
                discrimination=1.2
            ),
        ])

        # PRER-10: Meta-learning
        self.items[PRERDimension.PRER_10_META_LEARNING].extend([
            PRERTestItem(
                dimension=PRERDimension.PRER_10_META_LEARNING,
                item_type=TestItemType.BEHAVIORAL,
                prompt="Adapt learning structure via dream cycle / SOUL evolution",
                expected_response={"adaptation_rate": 0.1, "retention": 0.8},
                scoring_fn="score_meta_learning",
                difficulty=0.9,
                discrimination=1.3
            ),
        ])

        # PRER-11: Reflexivity
        self.items[PRERDimension.PRER_11_REFLEXIVITY].extend([
            PRERTestItem(
                dimension=PRERDimension.PRER_11_REFLEXIVITY,
                item_type=TestItemType.REFLECTIVE,
                prompt="Report on self-model coherence and recursive self-awareness",
                expected_response={"coherence": 0.7, "recursion_depth": 3},
                scoring_fn="score_reflexivity",
                difficulty=0.8,
                discrimination=1.1
            ),
        ])

    def _register_scoring_functions(self) -> None:
        """Register scoring function implementations."""

        def score_object_stability(response: Any, expected: Any) -> float:
            if not isinstance(response, dict):
                return 0.0
            objects = response.get("objects", [])
            if len(objects) < expected.get("min_objects", 3):
                return 0.3
            stability = sum(o.get("stability", 0) for o in objects) / max(1, len(objects))
            return min(1.0, stability / expected.get("stability_threshold", 0.7))

        def score_pattern_recurrence(response: Any, expected: Any) -> float:
            if not isinstance(response, dict):
                return 0.0
            patterns = response.get("patterns", [])
            if len(patterns) < expected.get("min_patterns", 2):
                return 0.3
            recurrence = sum(p.get("recurrence_rate", 0) for p in patterns) / max(1, len(patterns))
            return min(1.0, recurrence / expected.get("recurrence_rate", 0.5))

        def score_intent_attribution(response: Any, expected: Any) -> float:
            if not isinstance(response, dict):
                return 0.0
            agents = response.get("agents", [])
            if len(agents) < expected.get("min_agents", 2):
                return 0.3
            accuracy = sum(a.get("intent_accuracy", 0) for a in agents) / max(1, len(agents))
            return min(1.0, accuracy / expected.get("intent_accuracy", 0.6))

        def score_hierarchy_mapping(response: Any, expected: Any) -> float:
            if not isinstance(response, dict):
                return 0.0
            depth = response.get("hierarchy_depth", 0)
            accuracy = response.get("relation_accuracy", 0)
            depth_score = min(1.0, depth / expected.get("hierarchy_depth", 3))
            return (depth_score + accuracy / expected.get("relation_accuracy", 0.7)) / 2

        def score_transition_prediction(response: Any, expected: Any) -> float:
            if not isinstance(response, dict):
                return 0.0
            trans_acc = response.get("transition_accuracy", 0)
            path_acc = response.get("pathfinding_success", 0)
            return (trans_acc / expected.get("transition_accuracy", 0.65) +
                    path_acc / expected.get("pathfinding_success", 0.7)) / 2

        def score_quantitative_estimation(response: Any, expected: Any) -> float:
            if not isinstance(response, dict):
                return 0.0
            error = response.get("estimation_error", 1.0)
            target = expected.get("estimation_error", 0.15)
            return max(0.0, 1.0 - error / max(0.01, target))

        def score_social_modeling(response: Any, expected: Any) -> float:
            if not isinstance(response, dict):
                return 0.0
            voice_acc = response.get("voice_attribution_accuracy", 0)
            social_coh = response.get("social_model_coherence", 0)
            return (voice_acc / expected.get("voice_attribution_accuracy", 0.8) +
                    social_coh / expected.get("social_model_coherence", 0.7)) / 2

        def score_compositionality(response: Any, expected: Any) -> float:
            if not isinstance(response, dict):
                return 0.0
            novelty = response.get("novelty", 0)
            coherence = response.get("functional_coherence", 0)
            return (novelty / expected.get("novelty", 0.6) +
                    coherence / expected.get("functional_coherence", 0.7)) / 2

        def score_abstraction(response: Any, expected: Any) -> float:
            if not isinstance(response, dict):
                return 0.0
            completeness = response.get("pattern_completeness", 0)
            generalization = response.get("generalization", 0)
            return (completeness / expected.get("pattern_completeness", 0.7) +
                    generalization / expected.get("generalization", 0.6)) / 2

        def score_causal_reasoning(response: Any, expected: Any) -> float:
            if not isinstance(response, dict):
                return 0.0
            causal_acc = response.get("causal_accuracy", 0)
            completeness = response.get("chain_completeness", 0)
            return (causal_acc / expected.get("causal_accuracy", 0.75) +
                    completeness / expected.get("chain_completeness", 0.8)) / 2

        def score_meta_learning(response: Any, expected: Any) -> float:
            if not isinstance(response, dict):
                return 0.0
            adapt = response.get("adaptation_rate", 0)
            retention = response.get("retention", 0)
            return (adapt / max(0.01, expected.get("adaptation_rate", 0.1)) +
                    retention / expected.get("retention", 0.8)) / 2

        def score_reflexivity(response: Any, expected: Any) -> float:
            if not isinstance(response, dict):
                return 0.0
            coherence = response.get("coherence", 0)
            recursion = response.get("recursion_depth", 0)
            return (coherence / expected.get("coherence", 0.7) +
                    min(1.0, recursion / expected.get("recursion_depth", 3))) / 2

        self.scoring_functions = {
            "score_object_stability": score_object_stability,
            "score_pattern_recurrence": score_pattern_recurrence,
            "score_intent_attribution": score_intent_attribution,
            "score_hierarchy_mapping": score_hierarchy_mapping,
            "score_transition_prediction": score_transition_prediction,
            "score_quantitative_estimation": score_quantitative_estimation,
            "score_social_modeling": score_social_modeling,
            "score_compositionality": score_compositionality,
            "score_abstraction": score_abstraction,
            "score_causal_reasoning": score_causal_reasoning,
            "score_meta_learning": score_meta_learning,
            "score_reflexivity": score_reflexivity,
        }

    def generate_test_battery(self, dimension: PRERDimension | None = None) -> list[PRERTestItem]:
        """Generate test battery for dimension(s)."""
        if dimension:
            return self.items.get(dimension, [])
        all_items = []
        for dim_items in self.items.values():
            all_items.extend(dim_items)
        return all_items

    def administer_test(self, agent_id: str, items: list[PRERTestItem],
                        responses: dict[str, Any]) -> list[PRERTestResponse]:
        """Administer test items and score responses."""
        results = []
        for item in items:
            response_data = responses.get(item.id, {})
            scorer = self.scoring_functions.get(item.scoring_fn)
            score = scorer(response_data, item.expected_response) if scorer else 0.0

            result = PRERTestResponse(
                item_id=item.id,
                agent_id=agent_id,
                response=response_data,
                score=score,
                latency_ms=response_data.get("latency_ms", 0),
                metadata={"item_type": item.item_type.value}
            )
            results.append(result)
        return results


class IRTModel:
    """Item Response Theory model for PRERS calibration."""

    def __init__(self):
        self.item_parameters: dict[str, dict[str, float]] = {}  # item_id -> {a, b, c}
        self.person_parameters: dict[str, float] = {}  # agent_id -> theta

    def estimate_item_parameters(self, responses: list[PRERTestResponse],
                                  items: list[PRERTestItem]) -> dict[str, dict[str, float]]:
        """Estimate IRT parameters (a, b, c) from response data."""
        # Simplified: use pre-registered parameters as priors
        item_map = {item.id: item for item in items}
        params = {}
        for item in items:
            params[item.id] = {
                "a": item.discrimination,
                "b": item.difficulty,
                "c": item.guessing
            }
        self.item_parameters = params
        return params

    def estimate_ability(self, agent_id: str, responses: list[PRERTestResponse],
                         items: list[PRERTestItem]) -> tuple[float, float]:
        """Estimate ability (theta) and standard error for an agent."""
        item_map = {item.id: item for item in items}
        item_responses = {r.item_id: r for r in responses}

        # MLE estimation (simplified)
        theta = 0.0
        for _ in range(10):  # Newton-Raphson iterations
            num = 0.0
            den = 0.0
            for item in items:
                resp = item_responses.get(item.id)
                if not resp:
                    continue
                a = self.item_parameters.get(item.id, {}).get("a", 1.0)
                b = self.item_parameters.get(item.id, {}).get("b", 0.0)
                c = self.item_parameters.get(item.id, {}).get("c", 0.0)

                p = c + (1 - c) / (1 + math.exp(-a * (theta - b)))
                q = 1 - p

                num += a * (resp.score - p)
                den += a**2 * p * q

            if abs(den) < 1e-6:
                break
            theta += num / den

        # Standard error
        info = sum(
            self.item_parameters.get(item.id, {}).get("a", 1.0)**2 *
            (c + (1 - c) / (1 + math.exp(-a * (theta - b)))) *
            (1 - (c + (1 - c) / (1 + math.exp(-a * (theta - b)))))
            for item in items
            for a in [self.item_parameters.get(item.id, {}).get("a", 1.0)]
            for b in [self.item_parameters.get(item.id, {}).get("b", 0.0)]
            for c in [self.item_parameters.get(item.id, {}).get("c", 0.0)]
        )
        se = 1.0 / math.sqrt(max(info, 1e-6))

        self.person_parameters[agent_id] = theta
        return theta, se


class ReliabilityAnalyzer:
    """Classical Test Theory and IRT-based reliability analysis."""

    @staticmethod
    def cronbach_alpha(scores: list[list[float]]) -> float:
        """Cronbach's α for internal consistency.
        scores: list of [item_scores] per person
        """
        if not scores or len(scores) < 2:
            return 0.0

        n_items = len(scores[0])
        if n_items < 2:
            return 0.0

        # Item variances
        item_vars = []
        for i in range(n_items):
            item_scores = [s[i] for s in scores]
            item_vars.append(statistics.variance(item_scores) if len(item_scores) > 1 else 0)

        # Total score variance
        total_scores = [sum(s) for s in scores]
        total_var = statistics.variance(total_scores) if len(total_scores) > 1 else 0

        if total_var == 0:
            return 0.0

        alpha = (n_items / (n_items - 1)) * (1 - sum(item_vars) / total_var)
        return max(0.0, min(1.0, alpha))

    @staticmethod
    @staticmethod
    def mcdonald_omega(scores: list[list[float]], factor_loadings: list[float] | None = None) -> float:
        """McDonald's ω (hierarchical)."""
        if not scores:
            return 0.0
        # Simplified: use α as proxy
        return ReliabilityAnalyzer.cronbach_alpha(scores)

    @staticmethod
    def test_retest_reliability(scores_t1: list[float], scores_t2: list[float]) -> float:
        """Test-retest correlation."""
        if len(scores_t1) != len(scores_t2) or len(scores_t1) < 3:
            return 0.0
        return statistics.correlation(scores_t1, scores_t2) if hasattr(statistics, 'correlation') else 0.0

    @staticmethod
    def dif_analysis(item_scores: dict[str, list[float]], groups: dict[str, list[int]]) -> dict[str, float]:
        """Differential Item Functioning analysis."""
        dif_results = {}
        for item, scores in item_scores.items():
            group_means = {}
            for group_name, indices in groups.items():
                group_scores = [scores[i] for i in indices if i < len(scores)]
                if group_scores:
                    group_means[group_name] = statistics.mean(group_scores)
            if len(group_means) >= 2:
                max_diff = max(group_means.values()) - min(group_means.values())
                dif_results[item] = max_diff
        return dif_results


class NormativeDatabase:
    """Normative baselines for PRERS dimensions."""

    def __init__(self):
        self.norms: dict[PRERDimension, dict[str, float]] = {}
        self.sample_sizes: dict[PRERDimension, int] = {}
        self._initialize_default_norms()

    def _initialize_default_norms(self) -> None:
        """Initialize with theoretical defaults."""
        for dim in PRERDimension:
            self.norms[dim] = {
                "mean": 0.5,
                "sd": 0.15,
                "percentile_25": 0.4,
                "percentile_50": 0.5,
                "percentile_75": 0.6,
                "percentile_90": 0.75,
                "percentile_95": 0.85,
            }
            self.sample_sizes[dim] = 0

    def update_norms(self, dimension: PRERDimension, scores: list[float]) -> None:
        """Update norms with new sample."""
        if len(scores) < 2:
            return
        self.norms[dimension] = {
            "mean": statistics.mean(scores),
            "sd": statistics.stdev(scores),
            "percentile_25": statistics.quantiles(scores, n=4)[0],
            "percentile_50": statistics.median(scores),
            "percentile_75": statistics.quantiles(scores, n=4)[2],
            "percentile_90": sorted(scores)[int(0.9 * len(scores))],
            "percentile_95": sorted(scores)[int(0.95 * len(scores))],
        }
        self.sample_sizes[dimension] += len(scores)

    def get_percentile(self, dimension: PRERDimension, score: float) -> float:
        """Get percentile rank for a score."""
        norms = self.norms.get(dimension, {})
        if not norms:
            return 0.5
        mean = norms.get("mean", 0.5)
        sd = norms.get("sd", 0.15)
        if sd == 0:
            return 0.5
        z = (score - mean) / sd
        # Normal CDF approximation
        return 0.5 * (1 + math.erf(z / math.sqrt(2)))


class PRERSDashboard:
    """Real-time PRERS dashboard data provider."""

    def __init__(self):
        self.battery = PRERSTestBattery()
        self.irt = IRTModel()
        self.reliability = ReliabilityAnalyzer()
        self.norms = NormativeDatabase()
        self.profiles: dict[str, PRERProfile] = {}

    def assess_agent(self, agent_id: str, system_state: dict[str, Any],
                     coupling_state: dict[str, Any]) -> PRERProfile:
        """Run full PRERS assessment for an agent."""
        # Generate test battery
        all_items = self.battery.generate_test_battery()

        # Simulate responses from system state (in real impl, would query agent)
        responses = self._simulate_responses(agent_id, all_items, system_state, coupling_state)

        # Administer and score
        results = self.battery.administer_test(agent_id, all_items, responses)

        # IRT calibration
        self.irt.estimate_item_parameters(results, all_items)
        theta, se = self.irt.estimate_ability(agent_id, results, all_items)

        # Compute dimension scores
        dimension_scores = {}
        for dim in PRERDimension:
            dim_items = [item for item in all_items if item.dimension == dim]
            dim_results = [r for r in results if any(r.item_id == i.id for i in dim_items)]

            if not dim_results:
                continue

            raw_scores = [r.score for r in dim_results]
            raw_mean = statistics.mean(raw_scores) if raw_scores else 0.0

            # IRT ability for this dimension
            dim_theta, dim_se = self.irt.estimate_ability(f"{agent_id}_{dim.value}", dim_results,
                                                          dim_items)

            # Reliability
            # Group by agent for alpha (simplified: single agent, use item variance)
            reliability = 0.7  # Placeholder

            # Percentile
            percentile = self.norms.get_percentile(dim, raw_mean)

            # Flag if below threshold
            flagged = raw_mean < 0.4 or percentile < 0.1

            dimension_scores[dim] = PRERDimensionScore(
                dimension=dim,
                raw_score=raw_mean,
                theta=dim_theta,
                se_theta=dim_se,
                reliability=reliability,
                n_items=len(dim_items),
                n_responses=len(dim_results),
                percentile=percentile,
                flagged=flagged
            )

        # Composite score (weighted by dimension importance)
        weights = {
            PRERDimension.PRER_1_OBJECTNESS: 0.1,
            PRERDimension.PRER_2_AGENTNESS: 0.1,
            PRERDimension.PRER_3_GEOMETRY: 0.1,
            PRERDimension.PRER_4_TOPOLOGY: 0.1,
            PRERDimension.PRER_5_NUMBERS: 0.05,
            PRERDimension.PRER_6_SOCIAL: 0.1,
            PRERDimension.PRER_7_COMPOSITIONALITY: 0.1,
            PRERDimension.PRER_8_ABSTRACTION: 0.1,
            PRERDimension.PRER_9_CAUSAL: 0.1,
            PRERDimension.PRER_10_META_LEARNING: 0.1,
            PRERDimension.PRER_11_REFLEXIVITY: 0.1,
        }

        # Clamp raw scores to [0, 1] before computing composite
        clamped_scores = {dim: min(1.0, max(0.0, ds.raw_score)) for dim, ds in dimension_scores.items()}

        composite = sum(
            weights.get(dim, 0) * clamped_scores.get(dim, 0.0)
            for dim in dimension_scores
        )

        # Liveness index: composite adjusted by validity
        n_flagged = sum(1 for ds in dimension_scores.values() if ds.flagged)
        validity_penalty = n_flagged / len(dimension_scores) if dimension_scores else 0
        liveness = composite * (1 - validity_penalty * 0.5)

        validity_flags = []
        for dim, ds in dimension_scores.items():
            if ds.flagged:
                validity_flags.append(f"{dim.value}: below threshold ({ds.raw_score:.2f})")

        profile = PRERProfile(
            agent_id=agent_id,
            dimension_scores=dimension_scores,
            composite_score=composite,
            liveness_index=liveness,
            validity_flags=validity_flags
        )

        self.profiles[agent_id] = profile
        return profile

    def _simulate_responses(self, agent_id: str, items: list[PRERTestItem],
                           system_state: dict, coupling_state: dict) -> dict[str, Any]:
        """Simulate agent responses from system state (placeholder for real agent)."""
        responses = {}
        for item in items:
            # Simulate based on item type and system state
            if item.dimension == PRERDimension.PRER_1_OBJECTNESS:
                responses[item.id] = {
                    "objects": [{"stability": 0.8}, {"stability": 0.7}, {"stability": 0.9}],
                    "latency_ms": 50
                }
            elif item.dimension == PRERDimension.PRER_2_AGENTNESS:
                responses[item.id] = {
                    "agents": [{"intent_accuracy": 0.75}, {"intent_accuracy": 0.8}],
                    "latency_ms": 80
                }
            elif item.dimension == PRERDimension.PRER_3_GEOMETRY:
                responses[item.id] = {
                    "hierarchy_depth": 3,
                    "relation_accuracy": 0.8,
                    "latency_ms": 120
                }
            elif item.dimension == PRERDimension.PRER_4_TOPOLOGY:
                responses[item.id] = {
                    "transition_accuracy": 0.7,
                    "pathfinding_success": 0.75,
                    "latency_ms": 150
                }
            elif item.dimension == PRERDimension.PRER_5_NUMBERS:
                responses[item.id] = {
                    "estimation_error": 0.12,
                    "latency_ms": 60
                }
            elif item.dimension == PRERDimension.PRER_6_SOCIAL:
                responses[item.id] = {
                    "voice_attribution_accuracy": 0.85,
                    "social_model_coherence": 0.8,
                    "latency_ms": 100
                }
            elif item.dimension == PRERDimension.PRER_7_COMPOSITIONALITY:
                responses[item.id] = {
                    "novelty": 0.65,
                    "functional_coherence": 0.75,
                    "latency_ms": 200
                }
            elif item.dimension == PRERDimension.PRER_8_ABSTRACTION:
                responses[item.id] = {
                    "pattern_completeness": 0.72,
                    "generalization": 0.65,
                    "latency_ms": 180
                }
            elif item.dimension == PRERDimension.PRER_9_CAUSAL:
                responses[item.id] = {
                    "causal_accuracy": 0.78,
                    "chain_completeness": 0.82,
                    "latency_ms": 220
                }
            elif item.dimension == PRERDimension.PRER_10_META_LEARNING:
                responses[item.id] = {
                    "adaptation_rate": 0.12,
                    "retention": 0.85,
                    "latency_ms": 300
                }
            elif item.dimension == PRERDimension.PRER_11_REFLEXIVITY:
                responses[item.id] = {
                    "coherence": 0.75,
                    "recursion_depth": 4,
                    "latency_ms": 250
                }
            else:
                responses[item.id] = {"latency_ms": 100}

        return responses

    def get_dashboard_data(self, agent_id: str = "autonomy_core") -> dict[str, Any]:
        """Get data for real-time dashboard."""
        profile = self.profiles.get(agent_id)
        if not profile:
            return {"status": "no_assessment", "agent_id": agent_id}

        return {
            "status": "ok",
            "agent_id": profile.agent_id,
            "timestamp": profile.timestamp.isoformat(),
            "composite_score": profile.composite_score,
            "liveness_index": profile.liveness_index,
            "validity_flags": profile.validity_flags,
            "dimensions": {
                dim.value: {
                    "raw_score": ds.raw_score,
                    "theta": ds.theta,
                    "se_theta": ds.se_theta,
                    "reliability": ds.reliability,
                    "percentile": ds.percentile,
                    "flagged": ds.flagged,
                    "n_items": ds.n_items
                }
                for dim, ds in profile.dimension_scores.items()
            },
            "composite": profile.composite_score,
            "liveness": profile.liveness_index
        }


# MCP Tool Interface Functions

def run_prers_assessment(agent_id: str, system_state: dict[str, Any],
                         coupling_state: dict[str, Any]) -> dict[str, Any]:
    """
    MCP Tool: Run full PRERS assessment.

    Args:
        agent_id: Agent to assess
        system_state: Current system state
        coupling_state: Current coupling state

    Returns:
        PRERProfile
    """
    return {
        "tool": "run_prers_assessment",
        "agent_id": agent_id,
        "system_state": system_state,
        "coupling_state": coupling_state,
        "status": "interface_only"
    }


def get_prers_dashboard(agent_id: str = "autonomy_core") -> dict[str, Any]:
    """
    MCP Tool: Get PRERS dashboard data.

    Args:
        agent_id: Agent to query

    Returns:
        Dashboard data
    """
    return {
        "tool": "get_prers_dashboard",
        "agent_id": agent_id,
        "status": "interface_only"
    }


def run_reliability_analysis(scores: list[list[float]]) -> dict[str, Any]:
    """
    MCP Tool: Run reliability analysis.

    Args:
        scores: List of item scores per person

    Returns:
        Reliability metrics
    """
    return {
        "tool": "run_reliability_analysis",
        "scores": scores,
        "status": "interface_only"
    }
