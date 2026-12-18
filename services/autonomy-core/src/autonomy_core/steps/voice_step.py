"""VOICE Step — bicameral voice spawning (Epic 7.2.11).

Port of ``autonomous_v2/steps/voice_step.py``.

Acceptance 7.2.11: bicameral spawning via the ``identity`` service;
stress-triggered with a specified threshold.

Port notes (eidos adaptation):
- **Threshold**: defaults to ``thresholds.yaml`` ``voice.spawn_threshold``
  (0.35) via the injected config or the explicit constructor parameter;
  minimum spawn interval defaults to ``voice.min_interval_seconds`` (300s).
- **Spawning**: the source fired ``script_hooks.spawn_voices(task)``
  (subprocess, fire-and-forget). eidos routes through the injected
  ``voice_spawn_fn(task)`` seam — the identity service
  (``BicameralOrchestrator.spawn_voices`` / MCP ``deliberate``). Errors are
  logged and reported, never raised into the tick (fail-soft).
- **Rate limiting**: an injected ``rate_limiters`` object with
  ``check_voice_spawn()`` is preferred; otherwise an internal monotonic
  min-interval tracker enforces the storm guard.
- **VoiceContract / ContractValidator are NOT ported here**: Epic 7.10 owns
  ``governance/voice_contract.py`` + the extended ContractValidator (eidos
  governance already carries ``VoiceContractRegistry``). The source defined
  them in voice_step but never invoked them from ``execute()``; the
  governance seam for stress-side checks lives in ScanStep (fail-open stub,
  Honoka design note).
- Stress field adaptation: ``couplings_affected`` / ``voice_attribution``
  read through :mod:`.adapters` (native eidos StressSignal falls back to
  ``coupling_type`` / ``voice_id``).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

from .adapters import stress_couplings, stress_source_name, stress_voice_attribution
from .constants import VOICE_COUPLING_MAP, VOICE_MIN_INTERVAL_SECONDS, VOICE_SPAWN_THRESHOLD

logger = logging.getLogger(__name__)


@dataclass
class VoiceResult:
    """Result of the VOICE step."""

    spawned: bool
    voices_requested: list[str] = field(default_factory=list)
    task: str = ""
    reason: str = ""
    """'spawned' | 'below_threshold' | 'rate_limited' | 'no_handler' | 'spawn_error'."""


class VoiceStep:
    """VOICE: spawn bicameral-agent voices when stress crosses the threshold.

    Responsibilities:
    - Check stress level against the spawn threshold
    - Build the task context from the stress signal
    - Fire-and-forget voice spawn via the identity seam
    - Rate-limit to prevent spawn storms
    - Map affected couplings → requested voices (VOICE_COUPLING_MAP)
    """

    def __init__(
        self,
        voice_spawn_fn: Any | None = None,
        voice_spawn_threshold: float | None = None,
        voice_spawn_min_interval_s: float | None = None,
        rate_limiters: Any | None = None,
        config: Any | None = None,
    ) -> None:
        """
        Args:
            voice_spawn_fn: ``callable(task) -> Any`` identity-service seam.
            voice_spawn_threshold: stress level trigger (default: config
                ``voice.spawn_threshold`` → 0.35).
            voice_spawn_min_interval_s: minimum seconds between spawns
                (default: config ``voice.min_interval_seconds`` → 300).
            rate_limiters: optional external limiter with ``check_voice_spawn()``.
            config: duck-typed thresholds config (``voice`` section).
        """
        voice_cfg: dict[str, Any] = {}
        if config is not None:
            voice_cfg = (
                config.get("voice") if isinstance(config, dict) else (getattr(config, "voice", None) or {})
            )
        if not isinstance(voice_cfg, dict):
            voice_cfg = {}

        self.voice_spawn_fn = voice_spawn_fn
        self.voice_spawn_threshold = float(
            voice_spawn_threshold
            if voice_spawn_threshold is not None
            else voice_cfg.get("spawn_threshold", VOICE_SPAWN_THRESHOLD)
        )
        self.voice_spawn_min_interval_s = float(
            voice_spawn_min_interval_s
            if voice_spawn_min_interval_s is not None
            else voice_cfg.get("min_interval_seconds", VOICE_MIN_INTERVAL_SECONDS)
        )
        self.rate_limiters = rate_limiters
        self._last_spawn_mono: float = 0.0

    def execute(self, stress: Any) -> VoiceResult:
        """Run the VOICE step.

        Args:
            stress: StressSignal from SCAN.
        """
        stress_level = float(getattr(stress, "level", 0.0))
        couplings = stress_couplings(stress)

        # Voices requested is computed for observability even when not spawning.
        voices_requested = self._voices_for_couplings(couplings)

        if stress_level < self.voice_spawn_threshold:
            return VoiceResult(
                spawned=False,
                voices_requested=voices_requested,
                task="",
                reason="below_threshold",
            )

        if not self._check_rate_limit():
            return VoiceResult(
                spawned=False,
                voices_requested=voices_requested,
                task="",
                reason="rate_limited",
            )

        if self.voice_spawn_fn is None:
            logger.warning(
                "VOICE: stress %.2f above threshold %.2f but no voice_spawn_fn "
                "wired — spawn skipped (fail-soft)",
                stress_level,
                self.voice_spawn_threshold,
            )
            return VoiceResult(
                spawned=False,
                voices_requested=voices_requested,
                task="",
                reason="no_handler",
            )

        task = self._build_task(stress, couplings)
        try:
            self.voice_spawn_fn(task)
        except Exception as exc:
            logger.warning("Voice spawn failed (fail-soft): %s", exc)
            return VoiceResult(
                spawned=False,
                voices_requested=voices_requested,
                task=task,
                reason="spawn_error",
            )

        self._last_spawn_mono = time.monotonic()
        logger.info(
            "Bicameral voices spawned (stress=%.2f, voices=%s)",
            stress_level,
            voices_requested or "default-set",
        )
        return VoiceResult(
            spawned=True,
            voices_requested=voices_requested,
            task=task,
            reason="spawned",
        )

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _check_rate_limit(self) -> bool:
        """External limiter when injected; else internal min-interval tracker."""
        if self.rate_limiters is not None:
            check = getattr(self.rate_limiters, "check_voice_spawn", None)
            if callable(check):
                try:
                    return bool(check())
                except Exception as exc:
                    logger.warning("voice rate limiter failed (fail-closed): %s", exc)
                    return False

        if self.voice_spawn_min_interval_s <= 0:
            return True
        return (time.monotonic() - self._last_spawn_mono) >= self.voice_spawn_min_interval_s

    @staticmethod
    def _voices_for_couplings(couplings: list[str]) -> list[str]:
        voices: list[str] = []
        for coupling in couplings:
            for voice_name, voice_coupling in VOICE_COUPLING_MAP.items():
                if voice_coupling == coupling:
                    voices.append(voice_name)
        return voices

    @staticmethod
    def _build_task(stress: Any, couplings: list[str]) -> str:
        voice_attr = stress_voice_attribution(stress) or {}
        return (
            f"Stress level {float(getattr(stress, 'level', 0.0)):.2f} on couplings "
            f"{couplings}. Source: {stress_source_name(stress)}. "
            f"Voice attribution: {voice_attr}. Provide strategic + ethical guidance."
        )


__all__ = ["VoiceStep", "VoiceResult"]