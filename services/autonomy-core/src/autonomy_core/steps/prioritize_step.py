"""PRIORITIZE Step — coupling priority resolution (Epic 7.2.6).

Port of ``autonomous_v2/steps/prioritize_step.py``. Selects the priority
coupling from the stress couplings, informed by the leading motive.

Port notes (eidos adaptation):
- The source called ``CouplingMonitor.resolve_priority(stressed_couplings)``;
  eidos's ``CouplingMonitor`` instead exposes ``priority_score(coupling_id)``
  and ``rank_couplings()``. Resolution order here:
    1. an injected ``resolve_priority_fn`` or a duck-typed
       ``coupling_monitor.resolve_priority`` (source pattern, forward-compat
       with Epic 7.3 wiring);
    2. otherwise max ``priority_score`` across the stress couplings.
- Leading-motive override retained from source: when the leading motive is
  itself among the stressed couplings, it wins.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable

logger = logging.getLogger(__name__)


@dataclass
class PrioritizeResult:
    """Result of the PRIORITIZE step."""

    priority_coupling: str
    updated_context: dict = field(default_factory=dict)


class PrioritizeStep:
    """PRIORITIZE: resolve the coupling priority queue informed by motive.

    Responsibilities:
    - Get the priority coupling from the coupling monitor
    - Apply leading-motive influence
    - Update the apperception context for downstream steps
    """

    def __init__(
        self,
        coupling_monitor: Any | None = None,
        resolve_priority_fn: Callable[[list[str]], str] | None = None,
    ) -> None:
        """
        Args:
            coupling_monitor: eidos CouplingMonitor (uses ``priority_score``)
                or a source-shaped monitor exposing ``resolve_priority``.
            resolve_priority_fn: explicit override for priority resolution.
        """
        if coupling_monitor is None and resolve_priority_fn is None:
            raise ValueError(
                "PrioritizeStep requires a coupling_monitor or resolve_priority_fn"
            )
        self.coupling_monitor = coupling_monitor
        self.resolve_priority_fn = resolve_priority_fn

    def execute(
        self,
        stress_couplings: list[str],
        leading_motive_id: str,
        apperception_context: dict,
    ) -> PrioritizeResult:
        """Run the PRIORITIZE step.

        Args:
            stress_couplings: coupling names affected by the current stress.
            leading_motive_id: id of the leading motive (MOTIVE step).
            apperception_context: context dict updated in place with the
                resolution outcome (source contract).
        """
        priority_coupling = self._resolve_priority(stress_couplings)

        # Leading-motive influence (source semantics): if the motive's own
        # coupling is stressed, it takes priority.
        if leading_motive_id and leading_motive_id in stress_couplings:
            priority_coupling = leading_motive_id

        apperception_context.update(
            {"priority_coupling": priority_coupling, "leading_motive": leading_motive_id}
        )

        return PrioritizeResult(
            priority_coupling=priority_coupling,
            updated_context=apperception_context,
        )

    def _resolve_priority(self, stress_couplings: list[str]) -> str:
        if not stress_couplings:
            return ""

        resolve = self.resolve_priority_fn
        if resolve is None and self.coupling_monitor is not None:
            resolve = getattr(self.coupling_monitor, "resolve_priority", None)
        if callable(resolve):
            try:
                resolved = resolve(stress_couplings)
                if resolved:
                    return str(resolved)
            except Exception as exc:
                logger.warning("resolve_priority failed, falling back to scores: %s", exc)

        # Fallback: max priority_score across the stressed couplings.
        monitor = self.coupling_monitor
        if monitor is not None and callable(getattr(monitor, "priority_score", None)):
            scored = []
            for coupling in stress_couplings:
                try:
                    scored.append((float(monitor.priority_score(coupling)), coupling))
                except Exception as exc:
                    logger.debug("priority_score(%s) failed: %s", coupling, exc)
            if scored:
                return max(scored, key=lambda item: item[0])[1]

        # Last resort: first stressed coupling (stable, deterministic).
        return stress_couplings[0]


__all__ = ["PrioritizeStep", "PrioritizeResult"]