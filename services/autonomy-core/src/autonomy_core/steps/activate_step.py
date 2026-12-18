"""ACTIVATE Step — coupling activation and blending (Epic 7.2.8).

Port of ``autonomous_v2/steps/activate_step.py``.

Port notes (eidos adaptation):
- **G-minimization via ExpectedFreeEnergy (acceptance 7.2.8)**: the source's
  inline ``ExpectedFreeEnergy`` class is NOT ported — eidos owns a richer
  implementation (``autonomy_core.expected_free_energy``, Epic 7.7) whose
  ``select_coupling`` affordance path was built specifically for this step.
  Selection order:
    1. ``efe.select_coupling(affordance_space, ...)`` when the system state
       carries an affordance space and the EFE exposes the 7.7 API →
       G-minimized coupling + softmax blend vector;
    2. otherwise source-style candidates (valence recovery / atrophy
       prevention / goal pursuit / exploration + preventive-plan candidates)
       ranked via ``efe.rank_candidates`` with predicted outcomes from the
       injected forward model or honest predict-last-value fallback.
- **EffectGateway integration**: execution happens ONLY through the
  injected ``effect_gateway.execute(action_plan, state)`` (G1 §3 single
  governed execution path; fail-closed — no gateway means no execution,
  mirroring phase4_tick). An optional ``activate_fn`` seam supports
  factory-style activation, and a duck-typed ``coupling_factory.activate``
  is honored when present (source pattern).
- Blend vector: from the G-selection (softmax weights) or built from active
  goals via ``GOAL_SOURCE_TO_COUPLING`` (source contract).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from autonomy_core.expected_free_energy import ExpectedFreeEnergy

from .adapters import stress_couplings
from .constants import (
    BANKRUPTCY_FORMATION_RATE_MIN,
    GOAL_SOURCE_TO_COUPLING,
)

logger = logging.getLogger(__name__)


@dataclass
class ActivateResult:
    """Result of the ACTIVATE step."""

    success: bool
    primary_coupling: str | None
    blend_vector: dict = field(default_factory=dict)
    activated_couplings: list[str] = field(default_factory=list)
    internal_goal: dict | None = None
    execution: dict | None = None
    """Governed execution outcome (``ExecutionResult.to_dict()``) when executed."""
    g_minimization: dict | None = None
    """G-selection metadata: {"chosen_coupling", "G", "risk", "ambiguity", "mode"}."""


class ActivateStep:
    """ACTIVATE: activate the primary coupling, build the blend vector.

    Responsibilities:
    - Generate action candidates from state, goals and preventive plans
    - Select via Expected Free Energy minimization (G = Risk + Ambiguity)
    - Execute through the governed EffectGateway path (fail-closed)
    - Build the blend vector from active goals / G-selection
    - Apply the Mayumi meta-review hook and internal-goal fallback
    """

    def __init__(
        self,
        effect_gateway: Any | None = None,
        coupling_monitor: Any | None = None,
        efe: ExpectedFreeEnergy | Any | None = None,
        activate_fn: Any | None = None,
        coupling_factory: Any | None = None,
        maybe_spawn_voices_fn: Any | None = None,
        mayumi_meta_review_fn: Any | None = None,
        enable_action: bool = False,
        config: Any | None = None,
    ) -> None:
        """
        Args:
            effect_gateway: governed execution seam (``execute(action_plan,
                state)`` async, returns ExecutionResult-like).
            coupling_monitor: formation-rate provider for candidates/G.
            efe: ExpectedFreeEnergy instance (default: constructed without
                config overrides).
            activate_fn: alternative execution seam ``(coupling_type,
                context) -> dict`` (used only when no gateway is wired).
            coupling_factory: source-pattern factory; its ``activate`` method
                is used when neither gateway nor activate_fn is wired.
            maybe_spawn_voices_fn: held for source API compatibility — the
                VOICE step (7.2.11) owns spawning; the source never called
                this hook from execute().
            mayumi_meta_review_fn: ``(blend_vector) -> dict`` meta-review hook
                (fail-soft).
            enable_action: source flag retained for pipeline compatibility.
            config: duck-typed thresholds config (bankruptcy section).
        """
        self.effect_gateway = effect_gateway
        self.coupling_monitor = coupling_monitor
        self.efe = efe if efe is not None else ExpectedFreeEnergy()
        self.activate_fn = activate_fn
        self.coupling_factory = coupling_factory
        self.maybe_spawn_voices_fn = maybe_spawn_voices_fn  # noqa: ARG002 — held, unused (source parity)
        self.mayumi_meta_review_fn = mayumi_meta_review_fn
        self.enable_action = enable_action
        self.config = config

    async def execute(
        self,
        priority_coupling: str,
        viability_ok: bool,
        stress: Any,
        leading_motive_id: str,
        active_goals: list,
        context: Any,
        preventive_plans: list[dict] | None = None,
        predictive_context: Any | None = None,
        system_state: Any | None = None,
    ) -> ActivateResult:
        """Run the ACTIVATE step.

        Args:
            priority_coupling: coupling resolved by PRIORITIZE.
            viability_ok: RealityTest verdict (fail → no execution, G1 §3).
            stress: StressSignal from SCAN.
            leading_motive_id: leading motive id from MOTIVE.
            active_goals: current active goals.
            context: coupling/step context passed to execution.
            preventive_plans: preventive plans from PREDICT (candidate pool).
            predictive_context: PredictiveContext from PREDICT.
            system_state: SystemState snapshot.
        """
        if not viability_ok:
            return ActivateResult(
                success=False,
                primary_coupling=None,
                blend_vector={},
                activated_couplings=[],
                internal_goal=None,
            )

        # Candidate pool: state/goal-driven + preventive-plan candidates
        candidates = self._generate_action_candidates(
            stress, active_goals, system_state, predictive_context
        )
        if preventive_plans:
            for plan in preventive_plans:
                candidate = plan.get("plan_data", {}).get("candidate", {})
                if candidate:
                    candidates.append(candidate)

        # G-minimization (Epic 7.7 EFE)
        chosen_coupling, blend_vector, g_meta = self._select_via_free_energy(
            priority_coupling=priority_coupling,
            candidates=candidates,
            stress=stress,
            leading_motive_id=leading_motive_id,
            active_goals=active_goals,
            system_state=system_state,
            predictive_context=predictive_context,
        )
        if chosen_coupling:
            priority_coupling = chosen_coupling
            logger.info(
                "G-selected coupling: %s (mode=%s, G=%s)",
                priority_coupling,
                g_meta.get("mode"),
                g_meta.get("G"),
            )

        # Preventive-plan match (source semantics): a plan whose coupling
        # matches the priority coupling is executed in its place.
        if preventive_plans:
            matching_plan = self._match_preventive_plan(
                priority_coupling, preventive_plans, context
            )
            if matching_plan:
                plan_coupling = (
                    matching_plan.get("plan_data", {})
                    .get("candidate", {})
                    .get("coupling")
                )
                if plan_coupling:
                    logger.info(
                        "Using preventive plan: %s",
                        matching_plan.get("title", "unknown"),
                    )
                    priority_coupling = plan_coupling

        # Governed execution (fail-closed: gateway is the single path, G1 §3)
        activation = await self._execute_activation(
            priority_coupling=priority_coupling,
            context=context,
            candidate=(candidates[0] if candidates else None),
            system_state=system_state,
        )

        # Blend vector: G-selection softmax wins; else source goal-based build
        if not blend_vector:
            blend_vector = self._build_blend_vector(active_goals, activation)

        # Mayumi meta-review (fail-soft hook)
        if self.mayumi_meta_review_fn is not None:
            try:
                review = self.mayumi_meta_review_fn(blend_vector)
                if isinstance(review, dict) and review.get("requires_manual_override"):
                    logger.warning("Mayumi meta-review requires manual override")
            except Exception as exc:
                logger.warning("Mayumi meta-review failed (fail-soft): %s", exc)

        # Internal-goal fallback when no active goals address critical sources
        internal_goal = None
        if not active_goals:
            internal_goal = {"type": "exploratory_A_W", "context": context}

        success = bool(activation.get("success", False))
        return ActivateResult(
            success=success,
            primary_coupling=priority_coupling if success else None,
            blend_vector=blend_vector,
            activated_couplings=[priority_coupling] if success else [],
            internal_goal=internal_goal,
            execution=activation.get("execution"),
            g_minimization=g_meta,
        )

    # ------------------------------------------------------------------
    # G-minimization
    # ------------------------------------------------------------------

    def _select_via_free_energy(
        self,
        priority_coupling: str,
        candidates: list[dict],
        stress: Any,
        leading_motive_id: str,
        active_goals: list,
        system_state: Any,
        predictive_context: Any,
    ) -> tuple[str | None, dict, dict]:
        """Select the action via Expected Free Energy. Returns (coupling, blend, meta).

        Mode ``affordance``: EFE.select_coupling over the state's affordance
        space (7.7 API). Mode ``ranked``: source-style candidates ranked by
        ``efe.rank_candidates`` with predicted outcomes. Falls back to the
        PRIORITIZE-resolved coupling when neither yields a choice.
        """
        meta: dict[str, Any] = {"mode": "fallback", "chosen_coupling": priority_coupling}
        formation_rate = self._formation_rate()
        stress_level = float(getattr(stress, "level", 0.0)) if stress is not None else 0.0

        bankruptcy_threshold = self._bankruptcy_formation_threshold()
        novelty = 0.5 if stress_level > bankruptcy_threshold else 0.2

        # Mode 1: affordance-space G-minimization (7.7 select_coupling)
        affordance_space = getattr(system_state, "affordance_space", None)
        select_coupling = getattr(self.efe, "select_coupling", None)
        if affordance_space is not None and callable(select_coupling):
            try:
                rhythmic = getattr(system_state, "rhythmic_state", None)
                fs_id = getattr(rhythmic, "current_fs_id", None)
                neuromodulator = getattr(system_state, "neuromodulator", None)
                prediction_confidence = (
                    float(getattr(predictive_context, "confidence", 0.7))
                    if predictive_context is not None
                    else 0.7
                )
                selection = select_coupling(
                    affordance_space,
                    fs_id=fs_id,
                    neuromodulator=neuromodulator,
                    prediction_confidence=prediction_confidence,
                    formation_rate=formation_rate,
                    novelty=novelty,
                )
                if selection is not None and getattr(selection, "chosen_coupling", None):
                    breakdown = getattr(selection, "breakdown", None)
                    meta.update(
                        {
                            "mode": "affordance",
                            "chosen_coupling": selection.chosen_coupling,
                            "G": getattr(breakdown, "G", None),
                            "risk": getattr(breakdown, "risk", None),
                            "ambiguity": getattr(breakdown, "ambiguity", None),
                            "n_candidates": getattr(selection, "n_candidates", 0),
                        }
                    )
                    blend = dict(getattr(selection, "blend_vector", {}) or {})
                    return selection.chosen_coupling, blend, meta
            except Exception as exc:
                logger.warning("EFE.select_coupling failed, falling back to ranked: %s", exc)

        # Mode 2: ranked candidates (source G = Risk + Ambiguity semantics)
        if candidates:
            ranked_pool = []
            for candidate in candidates:
                predicted_outcome = self._predict_candidate_outcome(
                    candidate, stress, predictive_context, system_state
                )
                ranked_pool.append(
                    {
                        **candidate,
                        "predicted_outcome": predicted_outcome,
                        "prediction_confidence": (
                            float(getattr(predictive_context, "confidence", 0.7))
                            if predictive_context is not None
                            else 0.7
                        ),
                        "formation_rate": formation_rate,
                        "novelty": novelty,
                    }
                )
            try:
                ranked = self.efe.rank_candidates(ranked_pool)
                if ranked:
                    best = ranked[0]
                    breakdown = best.get("free_energy")
                    meta.update(
                        {
                            "mode": "ranked",
                            "chosen_coupling": best.get("coupling") or priority_coupling,
                            "G": getattr(breakdown, "G", None),
                            "risk": getattr(breakdown, "risk", None),
                            "ambiguity": getattr(breakdown, "ambiguity", None),
                            "n_candidates": len(ranked),
                        }
                    )
                    return meta["chosen_coupling"], {}, meta
            except Exception as exc:
                logger.warning("EFE.rank_candidates failed (fail-soft): %s", exc)

        return priority_coupling, {}, meta

    def _predict_candidate_outcome(
        self,
        candidate: dict,
        stress: Any,
        predictive_context: Any,
        system_state: Any,
    ) -> dict[str, float]:
        """Predicted outcome channels for a candidate.

        Source semantics (``ExpectedFreeEnergy._simulate_outcome``): base
        prediction from the PREDICT context (or state-derived fallback) plus
        per-type deltas for the candidate family. No learned model here —
        the source never used one in ACTIVATE (the 7.7 ``select_coupling``
        affordance path covers model-driven selection).
        """
        if predictive_context is not None:
            base = {
                "valence": float(getattr(predictive_context, "predicted_valence", 0.0)),
                "arousal": float(getattr(predictive_context, "predicted_arousal", 0.0)),
                "clarity": float(getattr(predictive_context, "predicted_clarity", 0.0)),
            }
        else:
            gradients = getattr(system_state, "valence_gradients", None) or {}
            base = {
                "valence": float(next(iter(gradients.values()), 0.0)) if gradients else 0.0,
                "arousal": min(1.0, float(getattr(stress, "level", 0.0)) * 1.2)
                if stress is not None
                else 0.0,
                "clarity": 0.7,
            }

        deltas = {
            "valence_recovery": (0.3, -0.1, 0.1),
            "atrophy_prevention": (0.1, 0.1, 0.15),
            "goal_pursuit": (0.2, 0.05, 0.1),
            "exploration": (0.1, 0.2, 0.2),
        }
        dv, da, dc = deltas.get(candidate.get("type", ""), (0.0, 0.0, 0.0))
        return {
            "valence": max(-1.0, min(1.0, base["valence"] + dv)),
            "arousal": max(0.0, min(1.0, base["arousal"] + da)),
            "clarity": max(0.0, min(1.0, base["clarity"] + dc)),
        }

    # ------------------------------------------------------------------
    # Execution (governed, fail-closed)
    # ------------------------------------------------------------------

    async def _execute_activation(
        self,
        priority_coupling: str,
        context: Any,
        candidate: dict | None,
        system_state: Any,
    ) -> dict[str, Any]:
        """Execute via the governed path. Fail-closed: no seam → no execution."""
        # 1. EffectGateway — the single governed execution path (G1 §3)
        if self.effect_gateway is not None:
            execute = getattr(self.effect_gateway, "execute", None)
            if callable(execute):
                action_plan = self._build_action_plan(priority_coupling, candidate)
                try:
                    result = await execute(action_plan, system_state)
                except TypeError:
                    # Gateways with a single-arg execute contract
                    result = await execute(action_plan)
                except Exception as exc:
                    logger.warning("EffectGateway execution raised: %s", exc)
                    return {"success": False, "execution": {"error": str(exc)}}
                executed = bool(getattr(result, "executed", False))
                payload = (
                    result.to_dict()
                    if hasattr(result, "to_dict")
                    else {"status": str(getattr(result, "status", result))}
                )
                return {"success": executed, "execution": payload}
            logger.warning("effect_gateway has no callable execute() — fail-closed")
            return {
                "success": False,
                "execution": {"error": "effect_gateway_unusable"},
            }

        # 2. activate_fn seam (factory-style activation)
        if self.activate_fn is not None:
            try:
                result = self.activate_fn(coupling_type=priority_coupling, context=context)
                if hasattr(result, "__await__"):
                    result = await result
                if isinstance(result, dict):
                    return {"success": bool(result.get("success", False)), "execution": result}
                return {"success": bool(result)}
            except Exception as exc:
                logger.warning("activate_fn failed: %s", exc)
                return {"success": False, "execution": {"error": str(exc)}}

        # 3. Source-pattern coupling_factory.activate (when wired)
        factory_activate = getattr(self.coupling_factory, "activate", None)
        if callable(factory_activate):
            try:
                result = factory_activate(coupling_type=priority_coupling, context=context)
                if hasattr(result, "__await__"):
                    result = await result
                if isinstance(result, dict):
                    return {"success": bool(result.get("success", False)), "execution": result}
            except Exception as exc:
                logger.warning("coupling_factory.activate failed: %s", exc)
                return {"success": False, "execution": {"error": str(exc)}}

        # Fail-closed: no execution path wired (mirrors phase4_tick)
        logger.warning(
            "ACTIVATE: no execution seam wired (effect_gateway/activate_fn/"
            "coupling_factory) — fail-closed, no effect executed"
        )
        return {
            "success": False,
            "execution": {"error": "effect_gateway_unavailable"},
        }

    @staticmethod
    def _build_action_plan(coupling_type: str, candidate: dict | None) -> Any:
        """Build a governance ActionPlan for the gateway from the candidate."""
        params: dict[str, Any] = dict((candidate or {}).get("params", {}) or {})
        params.setdefault("coupling_type", coupling_type)
        description = (candidate or {}).get(
            "description", f"Activate {coupling_type} (steps.ActivateStep)"
        )
        try:
            from autonomy_core.governance.types import ActionPlan

            return ActionPlan(
                action_id=f"step_activate_{uuid.uuid4().hex[:8]}",
                action_type="coupling_activation",
                coupling_type=coupling_type,
                tool_name=str((candidate or {}).get("tool", "") or ""),
                params=params,
                description=description,
                metadata={"source": "steps.activate_step"},
            )
        except Exception:
            from types import SimpleNamespace

            return SimpleNamespace(
                action_id=f"step_activate_{uuid.uuid4().hex[:8]}",
                action_type="coupling_activation",
                coupling_type=coupling_type,
                tool_name="",
                params=params,
                effects=[],
                description=description,
                metadata={"source": "steps.activate_step"},
            )

    # ------------------------------------------------------------------
    # Blend vector + preventive matching (source contracts)
    # ------------------------------------------------------------------

    def _build_blend_vector(self, active_goals: list, activation_result: dict) -> dict:
        """Build the blend vector from active goals (source contract)."""
        weights: dict[str, float] = {}
        for goal in active_goals or []:
            source = getattr(goal, "source", None)
            coupling = GOAL_SOURCE_TO_COUPLING.get(str(source), "strategic_A_W")
            weights[coupling] = weights.get(coupling, 0) + 0.1

        total = sum(weights.values())
        if total > 0:
            weights = {k: v / total for k, v in weights.items()}

        primary = (
            activation_result.get("primary_coupling")
            if isinstance(activation_result, dict)
            else None
        )
        return {
            "weights": weights,
            "primary_coupling": primary or "strategic_A_W",
        }

    @staticmethod
    def _match_preventive_plan(
        priority_coupling: str, preventive_plans: list[dict], context: Any
    ) -> dict | None:
        """Match a preventive plan to the current action (source contract)."""
        del context  # source signature compatibility
        for plan in preventive_plans:
            candidate = plan.get("plan_data", {}).get("candidate", {})
            plan_coupling = candidate.get("coupling")
            if plan_coupling and plan_coupling == priority_coupling:
                return plan
        return None

    # ------------------------------------------------------------------
    # Candidate generation (source family)
    # ------------------------------------------------------------------

    def _generate_action_candidates(
        self,
        stress: Any,
        active_goals: list | None,
        system_state: Any,
        predictive_context: Any | None = None,
    ) -> list[dict]:
        """Generate candidate actions from current state and goals."""
        del stress, predictive_context  # source signature compatibility
        candidates: list[dict] = []

        # 1. Valence recovery
        gradients = getattr(system_state, "valence_gradients", None) or {}
        if gradients:
            avg_valence = sum(gradients.values()) / len(gradients)
            if avg_valence < -0.2:
                candidates.append(
                    {
                        "type": "valence_recovery",
                        "description": "Engage ethical_A_O coupling for valence recovery",
                        "coupling": "ethical_A_O",
                        "params": {"intensity": "moderate"},
                    }
                )

        # 2. Atrophy prevention
        formation_rate = self._formation_rate()
        if formation_rate < 0.5:
            candidates.append(
                {
                    "type": "atrophy_prevention",
                    "description": "Inject synthetic perturbation to prevent topology collapse",
                    "coupling": "strategic_A_W",
                    "params": {"perturbation_type": "exploratory_A_W"},
                }
            )

        # 3. Goal-directed actions
        for goal in active_goals or []:
            coupling_type = getattr(goal, "coupling_type", None)
            if coupling_type:
                candidates.append(
                    {
                        "type": "goal_pursuit",
                        "description": (
                            f"Pursue goal {getattr(goal, 'name', goal.id)} via {coupling_type}"
                        ),
                        "coupling": str(getattr(coupling_type, "value", coupling_type)),
                        "params": {"goal_id": goal.id},
                    }
                )

        # 4. Exploration (PRER-11)
        if not active_goals or len(active_goals) < 2:
            candidates.append(
                {
                    "type": "exploration",
                    "description": "Exploratory coupling formation for continual learning",
                    "coupling": "exploratory_A_W",
                    "params": {"intensity": "low"},
                }
            )

        return candidates

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _formation_rate(self) -> float:
        if self.coupling_monitor is None:
            return 1.0
        try:
            stats = self.coupling_monitor.get_formation_rate()
            return float(stats.get("rate_per_hour", 1.0))
        except Exception as exc:
            logger.debug("formation rate lookup failed: %s", exc)
            return 1.0

    def _bankruptcy_formation_threshold(self) -> float:
        """Novelty threshold key mapping: source ``bankruptcy.formation_rate_threshold``
        → eidos ``bankruptcy.formation_rate_min`` (same 0.5 value)."""
        section: dict[str, Any] = {}
        if self.config is not None:
            section = (
                self.config.get("bankruptcy")
                if isinstance(self.config, dict)
                else (getattr(self.config, "bankruptcy", None) or {})
            )
        if not isinstance(section, dict):
            section = {}
        value = section.get("formation_rate_min", section.get("formation_rate_threshold"))
        return float(value) if value is not None else BANKRUPTCY_FORMATION_RATE_MIN


__all__ = ["ActivateStep", "ActivateResult"]