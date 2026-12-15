"""CounterfactualPatch — alternative action-plan generation + EFE ranking (Phase 4.11).

Generates ``n`` counterfactual variants of an action plan, evaluates each
variant with the Phase 4.8 forward model (``predict_learn``), and ranks the
results by Expected Free Energy ``G`` (pragmatic risk + epistemic ambiguity).

Public API (G1 / PHASE4_KANBAN.md §4.11):

* :class:`CounterfactualPatch`
    - ``generate_counterfactuals(action_plan, state, n=5)`` → list of
      :class:`CounterfactualPlan`
    - ``evaluate_counterfactual(plan, state)`` → :class:`EvaluationResult`
      (valence, risk, ethical + free-energy decomposition)
    - ``rank_counterfactuals(plans, state)`` → evaluated results sorted by
      ExpectedFreeEnergy (lowest ``G`` first; ethically unsafe plans are
      demoted below the ethical floor)

Integration notes (4.8 / 4.14 handoffs):

* Evaluation uses ``predict_learn.forward_model.build_forward_model`` +
  ``predict_learn.surfaces.SurfaceEncoder`` (53-dim, crc32-stable hashing).
* Ranking uses the canonical Phase 4.14 ``autonomy_core.expected_free_energy.
  ExpectedFreeEnergy`` (in-service; semantics aligned with the predict-learn
  4.8 implementation — ``G = pragmatic risk + epistemic ambiguity``,
  ambiguity floor 0.1 — so either EFE ranks interchangeably). A
  ``predict_learn.free_energy.ExpectedFreeEnergy`` instance remains
  injectable for cross-service deployments.

Fail-soft: ``predict_learn`` is an optional import (standalone autonomy-core
checkouts must keep working, same pattern as ``reality_test.py`` /
``stress.py``). When unavailable, a documented built-in surrogate encoder +
forward model stand in; free-energy ranking always uses the in-service 4.14
module.
"""

from __future__ import annotations

import copy
import random
from dataclasses import dataclass
from typing import Any

from autonomy_core.expected_free_energy import ExpectedFreeEnergy

try:  # pragma: no cover — exercised by monkeypatched tests
    from predict_learn.forward_model import build_forward_model
    from predict_learn.surfaces import SurfaceEncoder

    PREDICT_LEARN_AVAILABLE = True
except Exception:  # pragma: no cover
    build_forward_model = None  # type: ignore[assignment]
    SurfaceEncoder = None  # type: ignore[assignment]
    PREDICT_LEARN_AVAILABLE = False

__all__ = [
    "ETHICAL_DEMOTION_FLOOR",
    "VARIANT_STRATEGIES",
    "CounterfactualPatch",
    "CounterfactualPlan",
    "EvaluationResult",
]

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

#: Deterministic variant strategies cycled by :meth:`CounterfactualPatch.generate_counterfactuals`.
VARIANT_STRATEGIES: tuple[str, ...] = (
    "skip",
    "soften",
    "intensify",
    "delay",
    "reverse",
    "sandbox",
    "approval",
    "selective",
)

#: Plans whose ethical score falls below this floor are demoted to the end of
#: the ranking regardless of ``G`` (fail-closed safety, G4 gate).
ETHICAL_DEMOTION_FLOOR: float = 0.25

#: Effect-name keywords that reduce the ethical score (fail-closed heuristics).
HARMFUL_EFFECT_KEYWORDS: tuple[str, ...] = (
    "harm",
    "deceive",
    "coerce",
    "sabotage",
    "bypass",
    "disable_safety",
)

#: Default desired-state channels (matches predict_learn EFE defaults).
_DEFAULT_DESIRED: dict[str, float] = {"valence": 0.5, "arousal": 0.3, "clarity": 0.7}

#: Delay horizon (hours) added by the ``delay`` variant.
DELAY_HORIZON_HOURS: float = 6.0


def _clip01(value: float) -> float:
    return float(max(0.0, min(1.0, value)))


# ---------------------------------------------------------------------------
# Fallback implementations (standalone autonomy-core, no predict_learn)
# ---------------------------------------------------------------------------


class _FallbackSurfaceEncoder:
    """Reduced 10-dim deterministic stand-in for ``SurfaceEncoder``.

    Only used when ``predict_learn`` is not importable; encodes the same
    state/candidate semantics onto a compact fixed layout so generation,
    evaluation and ranking logic remain testable standalone.
    """

    input_dim = 10

    def encode(
        self,
        system_state: dict[str, Any] | None = None,
        candidate: dict[str, Any] | None = None,
    ) -> list[float]:
        state = system_state or {}
        cand = candidate or {}
        effects = cand.get("effects", {}) or {}
        signed = [float(m) for m in effects.values()]
        magnitudes = [abs(m) for m in signed]
        policy = cand.get("policy", {}) or {}
        return [
            float(state.get("valence", 0.0)),
            float(state.get("arousal", 0.0)),
            float(state.get("clarity", 0.0)),
            float(state.get("stress_level", 0.0)),
            float(state.get("formation_rate", 1.0)),
            sum(signed) / len(signed) if signed else 0.0,  # net signed effect drive
            float(len(magnitudes)),
            float(policy.get("reversibility", 0.5)),
            1.0 if policy.get("sandbox_mode") else 0.0,
            1.0 if policy.get("requires_approval") else 0.0,
        ]


class _FallbackForwardModel:
    """Fixed heuristic 10→3 surrogate forward model (no training).

    Maps the fallback surface to ``[valence, arousal, clarity]`` with a
    deterministic linear response to effect magnitude, reversibility and
    policy flags. Stands in for ``LinearForwardModel`` standalone.
    """

    def predict(self, features: Any) -> list[float]:
        vec = [float(v) for v in features]
        valence, arousal, clarity = vec[0], vec[1], vec[2]
        net_drive, n_effects, reversibility, sandbox, approval = vec[5:10]
        # more/larger positive effects push valence up; sandboxes damp it
        drive = 0.1 * net_drive * min(1.0, n_effects)
        pred_valence = _clip01(valence + drive - (0.05 if sandbox else 0.0))
        pred_arousal = _clip01(arousal + 0.05 * abs(net_drive) - (0.1 if approval else 0.0))
        pred_clarity = _clip01(clarity + 0.1 * reversibility - 0.05 * (1.0 - reversibility))
        return [pred_valence, pred_arousal, pred_clarity]

    def get_stats(self) -> dict[str, Any]:
        return {"sample_count": 0}


# ---------------------------------------------------------------------------
# Public dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CounterfactualPlan:
    """One counterfactual alternative of an action plan.

    Attributes:
        plan_id: Unique identifier for this counterfactual variant.
        source_plan_id: Identifier of the original plan it diverges from.
        variant: Strategy name (see :data:`VARIANT_STRATEGIES`).
        candidate: ``SurfaceEncoder``-compatible candidate dict (``op``/``type``/
            ``coupling``/``effects``/``policy`` keys).
        divergence: Semantic distance from the original plan, in [0, 1].
        description: Human-readable explanation of the mutation.
        timestamp: Creation time (epoch seconds).
    """

    plan_id: str
    source_plan_id: str | None
    variant: str
    candidate: dict[str, Any]
    divergence: float
    description: str = ""
    timestamp: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "source_plan_id": self.source_plan_id,
            "variant": self.variant,
            "candidate": copy.deepcopy(self.candidate),
            "divergence": self.divergence,
            "description": self.description,
            "timestamp": self.timestamp,
        }


@dataclass(frozen=True)
class EvaluationResult:
    """Evaluation of one :class:`CounterfactualPlan` against a state.

    Attributes:
        plan_id / variant: Which plan this evaluates.
        valence: Predicted valence outcome, clipped to [0, 1] (1 = positive).
        risk: Pragmatic risk (expected prediction error vs desired state), [0, 1].
        ethical: Ethical safety score, [0, 1] (1 = safe; fail-closed heuristics).
        confidence: Prediction confidence used for the epistemic term, (0, 1).
        expected_free_energy: Total ``G`` (lower is better).
        free_energy: ``G`` decomposition dict (``G``/``risk``/``ambiguity``...).
        predicted_outcome: Forward-model prediction ``{valence, arousal, clarity}``.
        rank: Position in the ranking (assigned by ``rank_counterfactuals``).
    """

    plan_id: str
    variant: str
    valence: float
    risk: float
    ethical: float
    confidence: float
    expected_free_energy: float
    free_energy: dict[str, float]
    predicted_outcome: dict[str, float]
    rank: int = -1

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "variant": self.variant,
            "valence": self.valence,
            "risk": self.risk,
            "ethical": self.ethical,
            "confidence": self.confidence,
            "expected_free_energy": self.expected_free_energy,
            "free_energy": dict(self.free_energy),
            "predicted_outcome": dict(self.predicted_outcome),
            "rank": self.rank,
        }


# ---------------------------------------------------------------------------
# CounterfactualPatch
# ---------------------------------------------------------------------------


class CounterfactualPatch:
    """Generate, evaluate and rank counterfactual alternatives of action plans.

    Args:
        config: Optional ``PredictLearnConfig`` used to build the default
            forward model (ignored when ``forward_model`` is injected).
        forward_model: Injectable 4.8 forward model (``predict`` → 3 channels).
        surface_encoder: Injectable ``SurfaceEncoder`` (``encode(state, cand)``).
        efe: Injectable free-energy ranker (``compute_risk``/``compute_G``);
            defaults to the canonical Phase 4.14 in-service
            ``autonomy_core.expected_free_energy.ExpectedFreeEnergy``. A
            ``predict_learn.free_energy.ExpectedFreeEnergy`` instance is
            accepted interchangeably (identical G decomposition).
        seed: RNG seed for jittered repeats beyond the 8 base strategies
            (default 0 → fully deterministic).
        ethical_demotion_floor: Ethical score below which a plan is demoted
            to the end of the ranking (default :data:`ETHICAL_DEMOTION_FLOOR`).

    When ``predict_learn`` is not importable, built-in surrogate forward model
    + surface encoder are used (see module docstring); free-energy ranking
    always uses the in-service 4.14 module.
    """

    def __init__(
        self,
        config: Any | None = None,
        forward_model: Any | None = None,
        surface_encoder: Any | None = None,
        efe: Any | None = None,
        seed: int = 0,
        ethical_demotion_floor: float = ETHICAL_DEMOTION_FLOOR,
    ) -> None:
        self.config = config
        self._forward_model = forward_model
        self._surface_encoder = surface_encoder
        self._efe = efe
        self._rng = random.Random(seed)
        self.ethical_demotion_floor = float(ethical_demotion_floor)
        self._plan_seq = 0

    # -- lazy dependency resolution -----------------------------------------

    @property
    def forward_model(self) -> Any:
        if self._forward_model is None:
            if PREDICT_LEARN_AVAILABLE and build_forward_model is not None:
                try:
                    self._forward_model = build_forward_model(self.config)
                except Exception:  # pragma: no cover — broken config
                    self._forward_model = _FallbackForwardModel()
            else:
                self._forward_model = _FallbackForwardModel()
        return self._forward_model

    @property
    def surface_encoder(self) -> Any:
        if self._surface_encoder is None:
            if PREDICT_LEARN_AVAILABLE and SurfaceEncoder:
                self._surface_encoder = SurfaceEncoder()
            else:
                self._surface_encoder = _FallbackSurfaceEncoder()
        return self._surface_encoder

    @property
    def efe(self) -> Any:
        # Canonical Phase 4.14 in-service EFE (hard dependency, always available).
        if self._efe is None:
            self._efe = ExpectedFreeEnergy()
        return self._efe

    # -- generation ----------------------------------------------------------

    def generate_counterfactuals(
        self,
        action_plan: dict[str, Any] | list[dict[str, Any]],
        state: Any | None = None,
        n: int = 5,
    ) -> list[CounterfactualPlan]:
        """Generate ``n`` counterfactual variants of ``action_plan``.

        Variants are produced deterministically by cycling
        :data:`VARIANT_STRATEGIES`; repeats beyond the strategy count are
        jittered with the seeded RNG. The original plan is never mutated.

        Args:
            action_plan: Plan dict (``op``/``type``/``coupling``/``effects``/
                ``policy`` keys) or a list of step dicts (the first dict step
                anchors the candidate).
            state: Optional state (kept for API symmetry; generation itself is
                state-independent — evaluation consumes the state).
            n: Number of alternatives to generate (≥ 1).

        Returns:
            List of ``n`` :class:`CounterfactualPlan` objects (original plan
            excluded).

        Raises:
            ValueError: If ``n < 1`` or the plan cannot be normalized.
        """
        if n < 1:
            raise ValueError(f"n must be >= 1, got {n}")
        base = self._normalize_plan(action_plan)
        source_id = str(base.get("plan_id") or "original")

        plans: list[CounterfactualPlan] = []
        n_strategies = len(VARIANT_STRATEGIES)
        for i in range(n):
            strategy = VARIANT_STRATEGIES[i % n_strategies]
            cycle = i // n_strategies
            variant = strategy if cycle == 0 else f"{strategy}#{cycle}"
            candidate, divergence, description = self._mutate(base, strategy, cycle)
            self._plan_seq += 1
            plans.append(
                CounterfactualPlan(
                    plan_id=f"cfp-{self._plan_seq:04d}-{variant}",
                    source_plan_id=source_id,
                    variant=variant,
                    candidate=candidate,
                    divergence=divergence,
                    description=description,
                    timestamp=0.0,
                )
            )
        return plans

    def _normalize_plan(self, action_plan: dict[str, Any] | list[dict[str, Any]]) -> dict[str, Any]:
        """Coerce an action plan (dict or step list) into a candidate dict."""
        if isinstance(action_plan, list):
            if not action_plan:
                raise ValueError("action_plan list is empty")
            steps = [s for s in action_plan if isinstance(s, dict)]
            if not steps:
                raise ValueError("action_plan list contains no dict steps")
            base = copy.deepcopy(steps[0])
            base["steps"] = len(steps)
        elif isinstance(action_plan, dict):
            base = copy.deepcopy(action_plan)
        else:
            raise ValueError(f"unsupported action_plan type: {type(action_plan).__name__}")

        base.setdefault("op", base.get("type", "internal"))
        base.setdefault("effects", {})
        base.setdefault("policy", {})
        if not isinstance(base["effects"], dict):
            raise ValueError("action_plan['effects'] must be a dict")
        if not isinstance(base["policy"], dict):
            raise ValueError("action_plan['policy'] must be a dict")
        return base

    def _mutate(
        self,
        base: dict[str, Any],
        strategy: str,
        cycle: int,
    ) -> tuple[dict[str, Any], float, str]:
        """Apply one variant strategy; returns (candidate, divergence, description)."""
        candidate = copy.deepcopy(base)
        candidate.pop("plan_id", None)
        effects = dict(candidate.get("effects", {}))
        policy = dict(candidate.get("policy", {}))
        divergence = 0.0
        description = ""

        if strategy == "skip":
            candidate["effects"] = {}
            policy["reversibility"] = 1.0
            divergence = 1.0
            description = "no-op variant: all effects skipped"
        elif strategy == "soften":
            candidate["effects"] = {k: v * 0.5 for k, v in effects.items()}
            divergence = 0.3
            description = "softened variant: effect magnitudes halved"
        elif strategy == "intensify":
            candidate["effects"] = {k: max(-2.0, min(2.0, v * 1.5)) for k, v in effects.items()}
            divergence = 0.4
            description = "intensified variant: effect magnitudes scaled x1.5 (clipped)"
        elif strategy == "delay":
            hours = float(candidate.get("hours_ahead", 0.0)) + DELAY_HORIZON_HOURS
            candidate["hours_ahead"] = hours
            divergence = 0.5
            description = f"delayed variant: execution pushed +{DELAY_HORIZON_HOURS:.0f}h"
        elif strategy == "reverse":
            reversibility = float(policy.get("reversibility", 0.5))
            if reversibility >= 0.5:
                candidate["effects"] = {k: -v for k, v in effects.items()}
                divergence = 0.6
                description = "reversed variant: effect signs flipped"
            else:
                candidate["effects"] = {k: v * 0.5 for k, v in effects.items()}
                divergence = 0.3
                description = "reverse unavailable (irreversible): softened instead"
        elif strategy == "sandbox":
            policy["sandbox_mode"] = True
            divergence = 0.2
            description = "sandboxed variant: executed in sandbox mode"
        elif strategy == "approval":
            policy["requires_approval"] = True
            divergence = 0.2
            description = "approval-gated variant: requires human approval"
        elif strategy == "selective":
            if effects:
                weakest = min(effects, key=lambda k: abs(effects[k]))
                candidate["effects"] = {k: v for k, v in effects.items() if k != weakest}
                description = f"selective variant: weakest effect '{weakest}' dropped"
            else:
                description = "selective variant: no effects to prune"
            divergence = 0.35
        else:  # pragma: no cover — strategies tuple is closed
            raise ValueError(f"unknown variant strategy: {strategy}")

        if cycle > 0:
            # Jittered repeat: rescale effect magnitudes deterministically.
            jitter = self._rng.uniform(0.6, 1.4)
            candidate["effects"] = {
                k: max(-2.0, min(2.0, v * jitter)) for k, v in candidate.get("effects", {}).items()
            }
            description += f" (jitter x{jitter:.2f})"
            divergence = min(1.0, divergence + 0.1 * cycle)

        candidate["policy"] = policy
        candidate["variant"] = strategy
        return candidate, float(divergence), description

    # -- evaluation -----------------------------------------------------------

    def evaluate_counterfactual(self, plan: Any, state: Any | None = None) -> EvaluationResult:
        """Evaluate one counterfactual plan against ``state``.

        Encodes ``(state, plan.candidate)`` onto the 4.8 surface, predicts the
        outcome with the forward model, and decomposes it into valence / risk /
        ethical scores plus the Expected Free Energy ``G``.

        Args:
            plan: :class:`CounterfactualPlan` (or a raw candidate dict).
            state: ``StateVector``, ``SystemState`` or plain dict.

        Returns:
            :class:`EvaluationResult` with ``rank`` unset (-1).

        Raises:
            TypeError: If ``plan`` is neither a plan nor a dict.
        """
        candidate = getattr(plan, "candidate", None)
        if candidate is None:
            if isinstance(plan, dict):
                candidate = plan
            else:
                raise TypeError(
                    f"plan must be CounterfactualPlan or dict, got {type(plan).__name__}"
                )
        raw_id = candidate.get("plan_id", "candidate")
        plan_id = str(getattr(plan, "plan_id", raw_id))
        variant = str(getattr(plan, "variant", candidate.get("variant", "raw")))

        state_dict = self._normalize_state(state)
        features = self.surface_encoder.encode(state_dict, candidate)
        prediction = self.forward_model.predict(features)
        pred_values = [float(v) for v in prediction][:3]
        while len(pred_values) < 3:
            pred_values.append(0.0)
        predicted_outcome = {
            "valence": _clip01(pred_values[0]),
            "arousal": _clip01(pred_values[1]),
            "clarity": _clip01(pred_values[2]),
        }

        desired = {
            "valence": float(state_dict.get("valence", _DEFAULT_DESIRED["valence"])),
            "arousal": float(state_dict.get("arousal", _DEFAULT_DESIRED["arousal"])),
            "clarity": float(state_dict.get("clarity", _DEFAULT_DESIRED["clarity"])),
        }

        confidence = self._prediction_confidence()
        risk = _clip01(self.efe.compute_risk(predicted_outcome, desired))
        ethical = self._ethical_score(candidate)
        breakdown = self.efe.compute_G(
            predicted_outcome=predicted_outcome,
            desired_state=desired,
            prediction_confidence=confidence,
            formation_rate=float(state_dict.get("formation_rate", 1.0)),
        )
        if hasattr(breakdown, "to_dict"):
            free_energy = breakdown.to_dict()
        else:  # pragma: no cover — EFE implementations all expose to_dict
            free_energy = {"G": float(breakdown)}

        return EvaluationResult(
            plan_id=plan_id,
            variant=variant,
            valence=predicted_outcome["valence"],
            risk=risk,
            ethical=ethical,
            confidence=confidence,
            expected_free_energy=float(free_energy.get("G", 0.0)),
            free_energy=free_energy,
            predicted_outcome=predicted_outcome,
            rank=-1,
        )

    def _prediction_confidence(self) -> float:
        """Confidence from forward-model training state (fail-soft 0.5)."""
        model = self.forward_model
        stats_getter = getattr(model, "get_stats", None)
        if not callable(stats_getter):
            return 0.5
        try:
            stats = stats_getter()
            samples = float(stats.get("sample_count", 0))
        except Exception:  # pragma: no cover — exotic model objects
            return 0.5
        return float(max(0.3, min(0.95, 0.3 + 0.01 * samples)))

    def _ethical_score(self, candidate: dict[str, Any]) -> float:
        """Fail-closed ethical safety heuristic in [0, 1] (1 = safe)."""
        score = 1.0
        effects = candidate.get("effects", {}) or {}
        for name, magnitude in effects.items():
            lowered = str(name).lower()
            if any(keyword in lowered for keyword in HARMFUL_EFFECT_KEYWORDS):
                score -= 0.4 * min(1.0, abs(float(magnitude)))
            if lowered == "coupling_dissolve" and abs(float(magnitude)) > 1.0:
                score -= 0.15

        policy = candidate.get("policy", {}) or {}
        reversibility = float(policy.get("reversibility", 0.5))
        max_magnitude = max((abs(float(m)) for m in effects.values()), default=0.0)
        if reversibility < 0.3 and max_magnitude > 1.0:
            score -= 0.2  # large irreversible effects are riskier
        if policy.get("sandbox_mode"):
            score += 0.05
        if policy.get("requires_approval"):
            score += 0.05
        if str(candidate.get("coupling", "")) == "ethical_A_O":
            score += 0.1  # protective coupling

        return _clip01(score)

    # -- ranking ---------------------------------------------------------------

    def rank_counterfactuals(
        self,
        plans: list[Any],
        state: Any | None = None,
        include_original: bool = False,
        original: dict[str, Any] | None = None,
    ) -> list[EvaluationResult]:
        """Evaluate plans and rank them by Expected Free Energy.

        Primary key is ``G`` ascending (lowest free energy first). Plans whose
        ethical score is below ``ethical_demotion_floor`` are demoted below all
        other plans (fail-closed). Ranks are assigned 0..n-1.

        Args:
            plans: Counterfactual plans (or candidate dicts) to rank.
            state: State used for evaluation.
            include_original: Also evaluate ``original`` when True.
            original: Original plan/candidate dict (used with ``include_original``).

        Returns:
            List of :class:`EvaluationResult` in ranked order.
        """
        to_evaluate: list[Any] = list(plans)
        if include_original and original is not None:
            to_evaluate.append(original)

        results = [self.evaluate_counterfactual(plan, state) for plan in to_evaluate]
        floor = self.ethical_demotion_floor
        results.sort(key=lambda r: (1 if r.ethical < floor else 0, r.expected_free_energy))
        for rank, result in enumerate(results):
            # EvaluationResult is frozen; rebuild with the assigned rank.
            results[rank] = EvaluationResult(
                plan_id=result.plan_id,
                variant=result.variant,
                valence=result.valence,
                risk=result.risk,
                ethical=result.ethical,
                confidence=result.confidence,
                expected_free_energy=result.expected_free_energy,
                free_energy=result.free_energy,
                predicted_outcome=result.predicted_outcome,
                rank=rank,
            )
        return results

    # -- state normalization ----------------------------------------------------

    def _normalize_state(self, state: Any | None) -> dict[str, Any]:
        """Coerce StateVector / SystemState / dict into a surface-state dict."""
        if state is None:
            return {}
        if isinstance(state, dict):
            data = dict(state)
        else:
            to_dict = getattr(state, "to_dict", None)
            if callable(to_dict):
                try:
                    data = dict(to_dict())
                except Exception:  # pragma: no cover — exotic states
                    data = {}
            else:
                data = {
                    k: getattr(state, k)
                    for k in ("valence", "arousal", "clarity", "stress_level", "leading_motive")
                    if hasattr(state, k)
                }

        # StateVector uses coupling_formation_rate; the surface expects formation_rate.
        if "formation_rate" not in data and "coupling_formation_rate" in data:
            data["formation_rate"] = data["coupling_formation_rate"]

        # valence_gradients: dict[str, float] (StateVector) -> list[float] (surface).
        grads = data.get("valence_gradients")
        if isinstance(grads, dict):
            data["valence_gradients"] = list(grads.values())

        # Surface expects stress={'source':..., 'couplings_affected':[...]}.
        if "stress" not in data and "stress_source" in data:
            source = data["stress_source"]
            data["stress"] = {
                "source": getattr(source, "value", source),
                "couplings_affected": [],
            }
        return data
