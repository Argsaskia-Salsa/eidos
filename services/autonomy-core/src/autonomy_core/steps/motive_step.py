"""MOTIVE Step — leading motive selection (Epic 7.2.2).

Port of ``autonomous_v2/steps/motive_step.py``. Wraps
``autonomy_core.motive.MotiveHierarchy.select_leading`` and tracks
leading-motive shift events across ticks.

Port notes (eidos adaptation):
- eidos ``motive.Context`` carries the same fields as the source
  (prediction_error_rate, coupling_formation_rate, requires_immediate_action,
  requires_long_horizon, previous_leading) — mapping is 1:1.
- eidos ``MotiveHierarchy.select_leading`` returns a
  ``LeadingMotiveResult(leading, all_scores, shift_event, rationale)`` and
  internally injects/tracks ``previous_leading``. The step keeps its own
  ``previous_leading`` for shift detection and only synthesizes a
  ``MotiveShift`` when the hierarchy did not report one.
- The source's ``valence_gradients`` execute() parameter was dead code
  (never read); kept for API compatibility and documented.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from autonomy_core.motive import (
    Context as MotiveContext,
    CouplingSignature,
    LeadingMotiveResult,
    MotiveHierarchy,
    MotiveShift,
)

logger = logging.getLogger(__name__)


@dataclass
class MotiveResult:
    """Result of the MOTIVE step."""

    leading: CouplingSignature
    rationale: str
    shift_event: MotiveShift | None = None
    all_scores: dict[str, float] = field(default_factory=dict)
    hierarchy_result: LeadingMotiveResult | None = None
    """Raw ``LeadingMotiveResult`` from the hierarchy (acceptance 7.2.2)."""


class MotiveStep:
    """MOTIVE: select the leading motive via MotiveHierarchy.

    Responsibilities:
    - Build a MotiveContext from system state + stress
    - Select the leading motive
    - Track shift events across ticks
    """

    def __init__(self, motive_hierarchy: MotiveHierarchy | Any) -> None:
        self.motive_hierarchy = motive_hierarchy
        self.previous_leading: CouplingSignature | None = None

    def execute(
        self,
        stress: Any,
        system_state: Any,
        valence_gradients: dict | None = None,  # noqa: ARG002 — source API compat (dead param)
    ) -> MotiveResult:
        """Run the MOTIVE step.

        Args:
            stress: StressSignal from SCAN (level drives the tactical/strategic
                bias flags, source semantics: >0.5 immediate, <0.3 long-horizon).
            system_state: SystemState snapshot (prediction/formation rates).
            valence_gradients: retained for source API compatibility; the
                hierarchy reads valence context from its own signatures.
        """
        context = MotiveContext(
            prediction_error_rate=float(getattr(system_state, "prediction_error_rate", 0.0)),
            coupling_formation_rate=float(getattr(system_state, "coupling_formation_rate", 1.0)),
            requires_immediate_action=bool(stress.level > 0.5),
            requires_long_horizon=bool(stress.level < 0.3),
            previous_leading=self.previous_leading,
        )

        result = self.motive_hierarchy.select_leading(context)

        # Track shift (source semantics; eidos select_leading may already
        # populate shift_event — do not overwrite a reported shift).
        if (
            self.previous_leading is not None
            and result.leading.id != self.previous_leading.id
            and result.shift_event is None
        ):
            result.shift_event = MotiveShift(
                from_motive=self.previous_leading.id,
                to_motive=result.leading.id,
                reason=result.rationale or "leading motive shifted",
            )
            logger.info(
                "Leading motive shifted: %s -> %s",
                self.previous_leading.id,
                result.leading.id,
            )

        self.previous_leading = result.leading
        return MotiveResult(
            leading=result.leading,
            rationale=result.rationale,
            shift_event=result.shift_event,
            all_scores=dict(getattr(result, "all_scores", {}) or {}),
            hierarchy_result=result,
        )


__all__ = ["MotiveStep", "MotiveResult"]