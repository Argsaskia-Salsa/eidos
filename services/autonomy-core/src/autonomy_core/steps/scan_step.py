"""SCAN Step — coupling stress detection (Epic 7.2.1).

Port of ``autonomous_v2/steps/scan_step.py``.

Port notes (eidos adaptation):
- The source ``ScanStep`` took a ``CouplingMonitor`` and called
  ``monitor.detect_stress(context)``; eidos splits stress detection into
  dedicated detectors (``autonomy_core.stress.StressDetector`` /
  ``CouplingStressDetector``, wired by phase4_tick). This step accepts
  EITHER an explicit ``stress_detector`` (duck-typed ``.detect(state)``
  returning a ``StressSignal``) OR a ``coupling_monitor`` exposing a
  ``.stress_detector`` attribute (the source CouplingMonitor pattern).
- ContractValidator governance (Epic 7.10, ``governance/``) is not wired
  yet. Per Honoka's Epic 7.2 design note the contract check is a defined
  fail-open seam: an injected ``contract_validator`` exposing
  ``validate_stress(stress) -> bool | None`` is consulted when present —
  ``False``/exception logs a warning and NEVER blocks the tick; ``None``
  is treated as "no opinion". Hardening lands at G2 / Epic 7.10.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class ScanResult:
    """Result of the SCAN step."""

    stress: Any  # eidos_shared.types.StressSignal
    context: Any  # system state / context handed to the detector
    channel_levels: dict[str, float] | None = None
    """Per-channel stress levels (A_W / A_O / A_A) when the detector can
    compute them (CouplingStressDetector, Phase 4.6). ``None`` for legacy
    detectors — fail-soft, used by Phase 8C-2 stress history persistence."""
    contract_check: dict[str, Any] = field(default_factory=dict)
    """Governance seam record: {"checked": bool, "passed": bool|None, "note": str}."""


class ScanStep:
    """SCAN: detect coupling prediction errors (stress).

    Responsibilities:
    - Build (or receive) the context for stress detection
    - Detect stress via the injected detector
    - Consult the optional contract validator (fail-open, G2 hardening)
    """

    def __init__(
        self,
        stress_detector: Any | None = None,
        coupling_monitor: Any | None = None,
        build_context_fn: Callable[[], Any] | None = None,
        contract_validator: Any | None = None,
    ) -> None:
        """
        Args:
            stress_detector: duck-typed ``.detect(state) -> StressSignal``.
            coupling_monitor: alternative source of the detector via its
                ``stress_detector`` attribute (source-architecture pattern).
            build_context_fn: callable returning the detection context when
                the step builds it itself; otherwise ``execute(system_state)``
                passes the caller's state straight through.
            contract_validator: optional governance seam (Epic 7.10).
        """
        detector = stress_detector
        if detector is None and coupling_monitor is not None:
            detector = getattr(coupling_monitor, "stress_detector", None)
        if detector is None:
            raise ValueError(
                "ScanStep requires either stress_detector or a coupling_monitor "
                "exposing .stress_detector"
            )
        self.stress_detector = detector
        self.coupling_monitor = coupling_monitor
        self.build_context_fn = build_context_fn
        self.contract_validator = contract_validator

    def execute(self, system_state: Any = None) -> ScanResult:
        """Run the SCAN step.

        Args:
            system_state: current SystemState (used directly when no
                ``build_context_fn`` was injected).
        """
        context = self.build_context_fn() if self.build_context_fn else system_state
        stress = self.stress_detector.detect(context)

        # Per-channel levels (Phase 4.6 / 8C-2): duck-typed so legacy
        # StressDetector implementations keep working unchanged.
        channel_levels: dict[str, float] | None = None
        compute_levels = getattr(self.stress_detector, "compute_channel_levels", None)
        if callable(compute_levels):
            try:
                channel_levels = compute_levels() or None
            except Exception:
                logger.warning(
                    "ScanStep: compute_channel_levels() failed; "
                    "channel levels unset", exc_info=True
                )

        return ScanResult(
            stress=stress,
            context=context,
            channel_levels=channel_levels,
            contract_check=self._contract_check(stress),
        )

    def _contract_check(self, stress: Any) -> dict[str, Any]:
        """Fail-open contract seam (Honoka design note, Epic 7.2).

        Interface contract (frozen for Epic 7.10):
        ``contract_validator.validate_stress(stress) -> bool | None``
        — ``True``/``None`` pass, ``False`` or an exception records a
        warning and never blocks stress detection.
        """
        record: dict[str, Any] = {"checked": False, "passed": None, "note": ""}
        if self.contract_validator is None:
            record["note"] = "no contract validator wired (fail-open stub; 7.10 hardens)"
            return record

        validate = getattr(self.contract_validator, "validate_stress", None)
        if not callable(validate):
            record["note"] = "validator lacks validate_stress(stress) — fail-open"
            logger.warning("ScanStep contract validator lacks validate_stress(); fail-open")
            return record

        record["checked"] = True
        try:
            verdict = validate(stress)
        except Exception as exc:
            record["passed"] = None
            record["note"] = f"validator raised: {exc} (fail-open)"
            logger.warning("ScanStep contract validation failed open: %s", exc)
            return record

        record["passed"] = None if verdict is None else bool(verdict)
        if verdict is False:
            record["note"] = "contract check FAILED (fail-open at 7.2; hardens at G2/7.10)"
            logger.warning("ScanStep stress failed contract validation (fail-open)")
        return record


__all__ = ["ScanResult", "ScanStep"]
