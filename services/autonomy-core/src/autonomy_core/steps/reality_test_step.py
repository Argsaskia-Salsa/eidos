"""REALITY TEST Step — viability checking (Epic 7.2.7).

Port of ``autonomous_v2/steps/reality_test_step.py``. Wraps the eidos
``RealityTest`` 7-factor A1 gate (fail-closed, G1 §3) and returns a
``ViabilityResult`` plus the activation decision.

Port notes (eidos adaptation):
- eidos ``RealityTest.test(action_plan, state, reality_testing=None,
  social_model=None, soul_manager=None, stress_detector=None)`` consumes a
  governance-shaped ``ActionPlan`` + SystemState; the source surface was
  ``(coupling_type, context, prers_profile, stress_estimate)``. This step
  adapts: it builds a minimal ``ActionPlan``-compatible object from the
  coupling type + context (PRERS profile and stress estimate travel in
  ``params`` for traceability) and forwards the context as system state.
- An injected ``plan_builder(coupling_type, context, prers_profile,
  stress_estimate) -> ActionPlan`` replaces the default plan construction
  (Epic 7.3 can wire the agenda's intent-built plans).
- Optional overrides (reality_testing, social_model, soul_manager,
  stress_detector) are forwarded to ``RealityTest.test`` when injected.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Callable

from autonomy_core.reality_test import RealityTest, ViabilityResult

logger = logging.getLogger(__name__)


@dataclass
class RealityTestResult:
    """Result of the REALITY TEST step."""

    viability: ViabilityResult
    should_activate: bool


class RealityTestStep:
    """REALITY TEST: check viability of a proposed coupling activation.

    Responsibilities:
    - Build/adapt the action plan for the eidos 7-factor gate
    - Run viability via ``RealityTest.test``
    - Return the viability result and the activation decision
    """

    def __init__(
        self,
        reality_test: RealityTest | Any,
        plan_builder: Callable[..., Any] | None = None,
        reality_testing: Any | None = None,
        social_model: Any | None = None,
        soul_manager: Any | None = None,
        stress_detector: Any | None = None,
        ethics_gate: Any | None = None,
    ) -> None:
        self.reality_test = reality_test
        self.plan_builder = plan_builder
        self.reality_testing = reality_testing
        self.social_model = social_model
        self.soul_manager = soul_manager
        self.stress_detector = stress_detector
        self.ethics_gate = ethics_gate

    def execute(
        self,
        coupling_type: str,
        context: Any,
        prers_profile: dict | None = None,
        stress_estimate: float = 0.0,
    ) -> RealityTestResult:
        """Run the REALITY TEST step.

        Args:
            coupling_type: coupling proposed for activation.
            context: SystemState (also passed as the gate's ``state``).
            prers_profile: optional PRERS coverage vector for the plan params.
            stress_estimate: optional stress estimate for the plan params.
        """
        action_plan = self._build_action_plan(
            coupling_type, context, prers_profile, stress_estimate
        )

        kwargs: dict[str, Any] = {}
        if self.reality_testing is not None:
            kwargs["reality_testing"] = self.reality_testing
        if self.social_model is not None:
            kwargs["social_model"] = self.social_model
        if self.soul_manager is not None:
            kwargs["soul_manager"] = self.soul_manager
        if self.stress_detector is not None:
            kwargs["stress_detector"] = self.stress_detector
        if self.ethics_gate is not None and hasattr(self.reality_test, "__init__"):
            # RealityTest takes ethics_gate at construction; expose as a
            # test-time override only when the instance accepts it.
            if getattr(self.reality_test, "ethics_gate", None) is None:
                try:
                    self.reality_test.ethics_gate = self.ethics_gate
                except Exception:
                    pass

        viability = self.reality_test.test(action_plan, context, **kwargs)
        return RealityTestResult(viability=viability, should_activate=bool(viability.viable))

    def _build_action_plan(
        self,
        coupling_type: str,
        context: Any,
        prers_profile: dict | None,
        stress_estimate: float,
    ) -> Any:
        if self.plan_builder is not None:
            return self.plan_builder(coupling_type, context, prers_profile, stress_estimate)

        params: dict[str, Any] = {"coupling_type": coupling_type}
        if prers_profile:
            params["prers_profile"] = dict(prers_profile)
        params["stress_estimate"] = float(stress_estimate)

        try:
            from autonomy_core.governance.types import ActionPlan

            return ActionPlan(
                action_id=f"step_reality_test_{uuid.uuid4().hex[:8]}",
                action_type="coupling_activation",
                coupling_type=coupling_type,
                tool_name="",
                params=params,
                description=f"Activate {coupling_type} (steps.RealityTestStep)",
                metadata={"source": "steps.reality_test_step", "context_coupling": str(
                    getattr(context, "leading_motive", "") or ""
                )},
            )
        except Exception as exc:  # pragma: no cover — governance import fail-soft
            logger.debug("ActionPlan import failed, using namespace plan: %s", exc)
            return SimpleNamespace(
                action_id=f"step_reality_test_{uuid.uuid4().hex[:8]}",
                action_type="coupling_activation",
                coupling_type=coupling_type,
                tool_name="",
                params=params,
                effects=[],
                description="Activate coupling (steps.RealityTestStep)",
                metadata={},
            )


__all__ = ["RealityTestStep", "RealityTestResult"]