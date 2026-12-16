"""Phase 5.2 — Voice safety monitor for voice activation periods.

Ported from ``coupling_architecture.voice_safety_check`` (Phase 5 Dream Cycle
Merge) with eidos upgrades:

- **Config single-source (G2):** every threshold (warning fraction, stuck-voice
  grace, absolute duration cap), the 7-entry tonality rules table and the
  lucidity bands come from ``identity/config/voice_safety.yaml`` via
  :func:`identity.voice_config.load_voice_safety_config` — no hardcoded
  constants (same convention as Phase 5.0/5.1).
- **Dream-cycle hook:** :meth:`VoiceSafetyMonitor.observe_lucidity` matches the
  duck-typed call ``hook(voice_id or "unknown", markers, stress_event)`` in
  :meth:`identity.dream_phase4.Phase4DreamIntegration._feed_voice_safety_monitor`
  (4.16.2) and never raises into the dream cycle (G1 §3 fail-soft).
- **Identity integration (5.2.7):** voice activation boundaries call
  ``VoiceIdentityStore.start_session`` / ``end_session`` so cross-session
  continuity (Phase 5.1) tracks every voice period; every store interaction is
  fail-soft.

Safety model (voice-disorder-vs-integration.md):

- Corollary-discharge safety: voices are attributed from stress signals and
  tracked while the stress attribution is active.
- Duration limits: per-voice tonality rules cap activation length, with an
  absolute global backstop (``max_voice_duration_min`` applies regardless of
  the per-voice rule).
- Tonality mismatch: a forbidden tonality marker for a voice raises an ALARM
  violation; expected markers feed ``VoiceActivationRecord.current_valence``.
- Stuck voice: high stress at start + low current stress past the grace period
  → CRITICAL.
- Lucidity: dream-cycle markers (4.16.2) map to IDENTITY_DRIFT / STUCK_VOICE /
  TONALITY_MISMATCH violations (:meth:`VoiceSafetyMonitor.observe_lucidity`).
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from eidos_shared.types import Voice

from identity.voice_config import VoiceSafetyConfig, load_voice_safety_config
from identity.voice_identity import VoiceIdentityStore, get_identity_store

logger = logging.getLogger(__name__)

#: Fallback per-voice max duration when neither the voice rule nor a default
#: rule declares one (matches the coupling-arch ``.get(..., 10)`` fallback).
FALLBACK_MAX_DURATION_MIN: int = 10

#: Fallback voice for lucidity violations that carry no resolvable voice_id
#: (ported executor-voice default from coupling_architecture).
DEFAULT_LUCIDITY_VOICE: Voice = Voice.ERIKA


class SafetyLevel(StrEnum):
    """Safety level for a voice activation period."""

    SAFE = "safe"  # Normal operation
    WARNING = "warning"  # Approaching limits
    ALARM = "alarm"  # Immediate action required
    CRITICAL = "critical"  # Stuck voice / disorder risk


class SafetyViolationType(StrEnum):
    """Type of a detected voice-safety violation."""

    DURATION_EXCEEDED = "duration_exceeded"  # Voice active too long
    TONALITY_MISMATCH = "tonality_mismatch"  # Voice tone violates signature
    STUCK_VOICE = "stuck_voice"  # Voice stuck after stress resolved
    UNAUTHORIZED_VOICE = "unauthorized_voice"  # Voice activated without trigger
    IDENTITY_DRIFT = "identity_drift"  # Voice attribution / lucidity mismatch
    CONSTRAINT_VIOLATION = "constraint_violation"  # Phase 2 ThreeFilter/EthicsGate failure


# ---------------------------------------------------------------------------
# Tonality rules (5.2.2) — single-source from voice_safety.yaml
# ---------------------------------------------------------------------------

_TONALITY_RULES_CACHE: dict[str, dict[str, Any]] | None = None


def load_tonality_rules() -> dict[str, dict[str, Any]]:
    """Return the 7-entry ``VOICE_TONALITY_RULES`` table from the config.

    Lazily loaded from ``voice_safety.yaml`` (single source, G2) and cached;
    :func:`reset_tonality_rules_cache` clears the cache for tests.
    """
    global _TONALITY_RULES_CACHE
    if _TONALITY_RULES_CACHE is None:
        _TONALITY_RULES_CACHE = dict(load_voice_safety_config().tonality_rules)
    return _TONALITY_RULES_CACHE


def reset_tonality_rules_cache() -> None:
    """Drop the cached tonality rules (testing)."""
    global _TONALITY_RULES_CACHE
    _TONALITY_RULES_CACHE = None


def __getattr__(name: str) -> Any:
    """PEP 562 module attribute: ``VOICE_TONALITY_RULES`` loads lazily."""
    if name == "VOICE_TONALITY_RULES":
        return load_tonality_rules()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ---------------------------------------------------------------------------
# Duck-typed stress accessors (StressSignal dataclass or dict payload)
# ---------------------------------------------------------------------------


def _stress_level(stress: Any) -> float:
    """Best-effort float stress level from an object or mapping."""
    level = getattr(stress, "level", None)
    if level is None and isinstance(stress, Mapping):
        level = stress.get("level")
    try:
        return float(level) if level is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def _stress_source(stress: Any) -> str:
    """Best-effort string stress source (enum ``.value`` or plain string)."""
    source = getattr(stress, "source", None)
    if source is None and isinstance(stress, Mapping):
        source = stress.get("source")
    if source is None:
        return "unknown"
    if hasattr(source, "value"):
        return str(source.value)
    return str(source)


def _resolve_voice(name: Any) -> Voice | None:
    """Map a voice name to :class:`Voice`, or ``None`` when unknown."""
    try:
        return Voice(name)  # type: ignore[arg-type]
    except (ValueError, TypeError):
        return None


# ---------------------------------------------------------------------------
# Records & reports (5.2.3 / 5.2.4)
# ---------------------------------------------------------------------------


@dataclass
class VoiceActivationRecord:
    """Record of a single voice activation period.

    ``rules`` optionally carries an explicit tonality-rules mapping (the
    monitor injects its config's rules); when ``None``, properties resolve the
    lazily-loaded module-level rules.
    """

    voice: Voice
    started_at: datetime  # UTC-aware in monitor-created records
    stress_signal_at_start: float  # stress level when the voice activated
    stress_source_at_start: str
    tonality_samples: list[str] = field(default_factory=list)  # observed markers
    stress_resolved_at: datetime | None = None  # set by on_stress_resolved
    rules: Mapping[str, Mapping[str, Any]] | None = None

    def _rules(self) -> Mapping[str, Mapping[str, Any]]:
        if self.rules is not None:
            return self.rules
        return load_tonality_rules()

    @property
    def duration_min(self) -> float:
        """Minutes since activation.

        N7 fix (ported): avoid mixing naive and timezone-aware datetimes —
        compare like-with-like so a naive stored timestamp cannot raise
        ``TypeError`` or produce wildly wrong deltas.
        """
        start = self.started_at
        if start.tzinfo is None:
            now = datetime.now()
        else:
            now = datetime.now(UTC)
        return (now - start).total_seconds() / 60

    @property
    def current_valence(self) -> float:
        """Valence in ``[-1, 1]`` from tonality samples.

        Positive = expected tones, negative = forbidden tones, 0.0 = neutral
        or no samples.
        """
        if not self.tonality_samples:
            return 0.0
        rules = self._rules()
        rule = rules.get(self.voice.value, {})
        forbidden = set(rule.get("forbidden_tones", []))
        expected = set(rule.get("expected_tones", []))
        score = 0.0
        for sample in self.tonality_samples:
            sample_lower = sample.lower()
            if sample_lower in forbidden:
                score -= 1.0
            elif sample_lower in expected:
                score += 1.0
        return max(-1.0, min(1.0, score / len(self.tonality_samples)))

    @property
    def is_stale(self) -> bool:
        """True when the activation exceeded this voice's max duration."""
        rules = self._rules()
        rule = rules.get(self.voice.value, {})
        max_dur = rule.get("max_duration_min", FALLBACK_MAX_DURATION_MIN)
        return self.duration_min > max_dur


@dataclass
class SafetyViolation:
    """A detected voice-safety violation."""

    violation_type: SafetyViolationType
    voice: Voice
    severity: SafetyLevel
    message: str
    details: dict[str, Any] = field(default_factory=dict)
    detected_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class VoiceSafetyReport:
    """Report on voice activation safety status."""

    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    active_voices: dict[str, VoiceActivationRecord] = field(default_factory=dict)
    violations: list[SafetyViolation] = field(default_factory=list)
    overall_level: SafetyLevel = SafetyLevel.SAFE

    @property
    def is_safe(self) -> bool:
        return self.overall_level == SafetyLevel.SAFE

    @property
    def has_alarms(self) -> bool:
        return any(v.severity in (SafetyLevel.ALARM, SafetyLevel.CRITICAL) for v in self.violations)

    @property
    def has_critical(self) -> bool:
        return any(v.severity == SafetyLevel.CRITICAL for v in self.violations)

    def summary(self) -> str:
        lines = [
            f"Voice Safety Report — {self.timestamp.strftime('%H:%M:%S')}",
            f"Overall: {self.overall_level.value.upper()}",
            f"Active voices: {len(self.active_voices)}",
            f"Violations: {len(self.violations)}",
        ]
        rules = load_tonality_rules()
        for voice_name, record in self.active_voices.items():
            dur = record.duration_min
            max_dur = rules.get(voice_name, {}).get("max_duration_min", FALLBACK_MAX_DURATION_MIN)
            pct = (dur / max_dur * 100) if max_dur > 0 else 0
            lines.append(f"  {voice_name}: {dur:.1f}/{max_dur} min ({pct:.0f}%)")
        for v in self.violations:
            lines.append(f"  ⚠ {v.severity.value.upper()}: {v.message}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Monitor (5.2.5 / 5.2.6 / 5.2.7)
# ---------------------------------------------------------------------------


class VoiceSafetyMonitor:
    """Monitors voice activations for safety violations.

    Integrates with:

    - stress attribution payloads (``on_stress_detected`` / ``on_stress_resolved``)
    - :mod:`identity.dream_phase4` via the duck-typed ``observe_lucidity`` hook
      (4.16.2 / 5.3.2) — never raises into the dream cycle (G1 §3)
    - :class:`identity.voice_identity.VoiceIdentityStore` for cross-session
      continuity at voice activation boundaries (5.2.7)
    """

    def __init__(
        self,
        identity_store: VoiceIdentityStore | None = None,
        config: VoiceSafetyConfig | None = None,
    ) -> None:
        self.config: VoiceSafetyConfig = (
            config if config is not None else load_voice_safety_config()
        )
        self.identity_store = identity_store
        self.active_voices: dict[str, VoiceActivationRecord] = {}
        self.voice_history: list[VoiceActivationRecord] = []
        self.violations_log: list[SafetyViolation] = []

    # -- identity-store boundaries (fail-soft, 5.2.7) -----------------------

    def _identity_start_session(self, voice: Voice) -> None:
        if self.identity_store is None:
            return
        try:
            self.identity_store.start_session(voice)
        except Exception:  # fail-soft: monitoring must never crash on store errors
            logger.exception("VoiceIdentityStore.start_session failed for %s", voice.value)

    def _identity_end_session(self, voice: Voice, active_hours: float) -> None:
        if self.identity_store is None:
            return
        try:
            self.identity_store.end_session(voice, active_hours)
        except Exception:
            logger.exception("VoiceIdentityStore.end_session failed for %s", voice.value)

    def _identity_record_lucidity(self, voice: Voice, lucidity: float) -> None:
        if self.identity_store is None:
            return
        try:
            self.identity_store.record_lucidity(voice, lucidity)
        except Exception:
            logger.exception("VoiceIdentityStore.record_lucidity failed for %s", voice.value)

    # -- stress flow (5.2.5) -------------------------------------------------

    def on_stress_detected(
        self, stress: Any, voice_attribution: Mapping[str, str]
    ) -> VoiceSafetyReport:
        """Track voices attributed to a detected stress signal.

        ``stress`` is duck-typed (``.level`` / ``.source`` or a mapping with
        ``level`` / ``source`` keys). Voices no longer attributed are ended;
        newly attributed voices start tracking and an identity session.
        """
        stress_source = _stress_source(stress)
        stress_level = _stress_level(stress)

        current_voice_names = set(voice_attribution.values())
        for voice_name in list(self.active_voices):
            if voice_name not in current_voice_names:
                self._end_voice_activation(voice_name)

        for _coupling, voice_name in voice_attribution.items():
            if voice_name in self.active_voices:
                continue
            voice = _resolve_voice(voice_name)
            if voice is None:
                logger.warning("Unknown voice in attribution: %s", voice_name)
                continue
            self.active_voices[voice_name] = VoiceActivationRecord(
                voice=voice,
                started_at=datetime.now(UTC),
                stress_signal_at_start=stress_level,
                stress_source_at_start=stress_source,
                rules=self.config.tonality_rules,
            )
            self._identity_start_session(voice)

        return self.generate_report()

    def on_stress_resolved(self, resolved_voice_names: Iterable[str]) -> VoiceSafetyReport:
        """Mark voices whose stress resolved; grace period starts.

        Does not immediately end the activation — :meth:`check_stuck_voices`
        flags a voice only after ``stuck_voice_grace_min`` elapsed since
        resolution (or since activation when no resolution event was seen).
        """
        now = datetime.now(UTC)
        for voice_name in resolved_voice_names:
            record = self.active_voices.get(voice_name)
            if record is not None:
                record.stress_resolved_at = now
                logger.info("Stress resolved for voice: %s, grace period started", voice_name)
        return self.generate_report()

    def record_tonality(self, voice_name: str, tonality_marker: str) -> None:
        """Record an observed tonality marker for an active voice."""
        record = self.active_voices.get(voice_name)
        if record is not None:
            record.tonality_samples.append(tonality_marker)

    def _end_voice_activation(self, voice_name: str) -> None:
        """End tracking for a voice and archive the record (identity end_session)."""
        record = self.active_voices.pop(voice_name, None)
        if record is None:
            return
        self.voice_history.append(record)
        self._identity_end_session(record.voice, record.duration_min / 60.0)

    # -- checks ---------------------------------------------------------------

    def _effective_max_duration_min(self, record: VoiceActivationRecord) -> int:
        """Per-voice rule max, capped by the absolute global backstop (G2)."""
        rule = self.config.rule_for(record.voice.value)
        rule_max = rule.get("max_duration_min", FALLBACK_MAX_DURATION_MIN)
        return min(int(rule_max), int(self.config.max_voice_duration_min))

    def _check_duration(self, record: VoiceActivationRecord) -> SafetyViolation | None:
        """Duration violation: approaching limit (WARNING) or exceeded (ALARM > 1.5x)."""
        max_dur = self._effective_max_duration_min(record)
        if record.duration_min > max_dur:
            return SafetyViolation(
                violation_type=SafetyViolationType.DURATION_EXCEEDED,
                voice=record.voice,
                severity=SafetyLevel.ALARM
                if record.duration_min > max_dur * 1.5
                else SafetyLevel.WARNING,
                message=(
                    f"Voice {record.voice.value} active for {record.duration_min:.1f} min "
                    f"(max: {max_dur} min)"
                ),
                details={"duration_min": record.duration_min, "max_duration_min": max_dur},
            )
        if record.duration_min > max_dur * self.config.warning_threshold_pct:
            return SafetyViolation(
                violation_type=SafetyViolationType.DURATION_EXCEEDED,
                voice=record.voice,
                severity=SafetyLevel.WARNING,
                message=(
                    f"Voice {record.voice.value} approaching duration limit "
                    f"({record.duration_min:.1f}/{max_dur} min)"
                ),
                details={"duration_min": record.duration_min, "max_duration_min": max_dur},
            )
        return None

    def _check_tonality(self, record: VoiceActivationRecord) -> SafetyViolation | None:
        """Forbidden-tonality violation (ALARM) on the first matching sample."""
        if not record.tonality_samples:
            return None
        rule = self.config.rule_for(record.voice.value)
        forbidden = rule.get("forbidden_tones", [])
        expected = rule.get("expected_tones", [])
        for sample in record.tonality_samples:
            sample_lower = sample.lower()
            for tone in forbidden:
                if tone in sample_lower:
                    return SafetyViolation(
                        violation_type=SafetyViolationType.TONALITY_MISMATCH,
                        voice=record.voice,
                        severity=SafetyLevel.ALARM,
                        message=(
                            f"Voice {record.voice.value} exhibited forbidden "
                            f"tonality: {sample}"
                        ),
                        details={"sample": sample, "forbidden": tone, "expected": expected},
                    )
        return None

    def _check_stuck_voice(
        self, record: VoiceActivationRecord, current_stress_level: float
    ) -> SafetyViolation | None:
        """Stuck-voice violation (CRITICAL) past the grace period.

        Conditions (ported): stress at start was high (``> 0.5``) while current
        stress is low (``< 0.2``), and the grace period — measured from
        ``stress_resolved_at`` when a resolution event was seen, else from
        ``started_at`` — has elapsed.
        """
        if record.stress_signal_at_start <= 0.5 or current_stress_level >= 0.2:
            return None
        grace_start = record.stress_resolved_at or record.started_at
        now = datetime.now(UTC) if grace_start.tzinfo is not None else datetime.now()
        grace_end = grace_start + timedelta(minutes=self.config.stuck_voice_grace_min)
        if now > grace_end:
            return SafetyViolation(
                violation_type=SafetyViolationType.STUCK_VOICE,
                voice=record.voice,
                severity=SafetyLevel.CRITICAL,
                message=(
                    f"Voice {record.voice.value} still active {record.duration_min:.1f} min "
                    f"after stress resolved"
                ),
                details={
                    "stress_at_start": record.stress_signal_at_start,
                    "current_stress": current_stress_level,
                    "duration_min": record.duration_min,
                    "grace_period_min": self.config.stuck_voice_grace_min,
                    "grace_start": grace_start.isoformat(),
                },
            )
        return None

    @staticmethod
    def _overall_level(violations: list[SafetyViolation]) -> SafetyLevel:
        """SAFE → WARNING → ALARM → CRITICAL escalation."""
        if any(v.severity == SafetyLevel.CRITICAL for v in violations):
            return SafetyLevel.CRITICAL
        if any(v.severity == SafetyLevel.ALARM for v in violations):
            return SafetyLevel.ALARM
        if any(v.severity == SafetyLevel.WARNING for v in violations):
            return SafetyLevel.WARNING
        return SafetyLevel.SAFE

    # -- reports (5.2.4) -------------------------------------------------------

    def generate_report(self) -> VoiceSafetyReport:
        """Duration + tonality report over active voices.

        Violations are appended to :attr:`violations_log`; alarm/warning
        summaries are logged (ported N6 semantics: stuck-voice detection is a
        separate explicit call via :meth:`check_stuck_voices`).
        """
        violations: list[SafetyViolation] = []
        for record in self.active_voices.values():
            dur_viol = self._check_duration(record)
            if dur_viol:
                violations.append(dur_viol)
            ton_viol = self._check_tonality(record)
            if ton_viol:
                violations.append(ton_viol)

        overall = self._overall_level(violations)
        self.violations_log.extend(violations)

        report = VoiceSafetyReport(
            active_voices=dict(self.active_voices),
            violations=violations,
            overall_level=overall,
        )
        if report.has_alarms:
            logger.warning(report.summary())
        elif overall == SafetyLevel.WARNING:
            logger.info(report.summary())
        return report

    def check_stuck_voices(self, current_stress_level: float) -> VoiceSafetyReport:
        """Explicit stuck-voice check with the current stress level.

        Also folds in duration and tonality violations (ported). Ported
        semantics: the returned violations are NOT appended to
        ``violations_log`` — the caller (dream cycle) owns logging of this
        on-demand check.
        """
        violations: list[SafetyViolation] = []
        for record in self.active_voices.values():
            stuck = self._check_stuck_voice(record, current_stress_level)
            if stuck:
                violations.append(stuck)
        for record in self.active_voices.values():
            dur = self._check_duration(record)
            if dur:
                violations.append(dur)
            ton = self._check_tonality(record)
            if ton:
                violations.append(ton)

        return VoiceSafetyReport(
            active_voices=dict(self.active_voices),
            violations=violations,
            overall_level=self._overall_level(violations),
        )

    def force_end_voice(self, voice_name: str) -> bool:
        """Forcefully end a stuck voice activation (manual override)."""
        if voice_name in self.active_voices:
            self._end_voice_activation(voice_name)
            logger.warning("Force-ended voice activation: %s", voice_name)
            return True
        return False

    def get_active_voice_names(self) -> list[str]:
        return list(self.active_voices.keys())

    # -- dream-cycle lucidity hook (5.2.5 / 5.2.6) -----------------------------

    def observe_lucidity(
        self, voice_id: str, markers: dict[str, Any], stress_event: dict[str, Any]
    ) -> VoiceSafetyReport:
        """Dream-cycle lucidity hook (called after ``measure_lucidity()``, 4.16.2).

        Signature contract (``voice_safety.yaml`` ``observe_lucidity_hook``,
        tested against ``dream_phase4._feed_voice_safety_monitor``):
        ``observe_lucidity(voice_id: str, markers: dict[str, Any],
        stress_event: dict[str, Any]) -> VoiceSafetyReport``.

        Maps the 5.2.6 marker set to violations:

        - ``lucidity_score`` below ``lucidity_alarm_below`` → IDENTITY_DRIFT
          ALARM; below ``lucidity_warning_below`` → WARNING;
        - ``voices_lost_control`` → STUCK_VOICE ALARM per resolvable voice;
        - ``tonality_breaks`` → TONALITY_MISMATCH ALARM per resolvable voice;
        - ``authorship_restored`` falsy → IDENTITY_DRIFT ALARM.

        Fail-soft (G1 §3): never raises into the dream cycle. On internal
        failure the exception is logged and a report of the current state is
        returned. Also records ``lucidity_score`` to the VoiceIdentityStore
        when ``voice_id`` resolves (fail-soft).
        """
        try:
            return self._observe_lucidity(voice_id, markers, stress_event)
        except Exception:
            logger.exception("observe_lucidity failed (fail-soft); returning state report")
            try:
                return self.generate_report()
            except Exception:
                logger.exception("observe_lucidity fallback report failed")
                return VoiceSafetyReport(overall_level=SafetyLevel.SAFE)

    def _observe_lucidity(
        self, voice_id: str, markers: Any, stress_event: Any
    ) -> VoiceSafetyReport:
        markers = markers if isinstance(markers, Mapping) else {}
        if not markers:
            # No lucidity markers → return current state (B4 fix: don't fake SAFE)
            return self.generate_report()

        violations: list[SafetyViolation] = []
        observed_voice = _resolve_voice(voice_id)
        drift_voice = observed_voice or DEFAULT_LUCIDITY_VOICE
        drift_details_extra = self._stress_event_details(stress_event)

        # -- lucidity score bands (5.2.6) --
        score: float | None = None
        raw_score = markers.get("lucidity_score")
        if raw_score is not None:
            try:
                score = float(raw_score)
            except (TypeError, ValueError):
                logger.warning("observe_lucidity: non-numeric lucidity_score %r", raw_score)
        if score is not None:
            if score < self.config.lucidity_alarm_below:
                violations.append(
                    SafetyViolation(
                        violation_type=SafetyViolationType.IDENTITY_DRIFT,
                        voice=drift_voice,
                        severity=SafetyLevel.ALARM,
                        message=(
                            f"Low lucidity score: {score:.2f} — possible identity drift"
                        ),
                        details={"lucidity_score": score, **drift_details_extra},
                    )
                )
            elif score < self.config.lucidity_warning_below:
                violations.append(
                    SafetyViolation(
                        violation_type=SafetyViolationType.IDENTITY_DRIFT,
                        voice=drift_voice,
                        severity=SafetyLevel.WARNING,
                        message=f"Lucidity score below optimal: {score:.2f}",
                        details={"lucidity_score": score, **drift_details_extra},
                    )
                )
            if observed_voice is not None:
                self._identity_record_lucidity(observed_voice, score)

        # -- voices that lost control (5.2.6) --
        for voice_name in markers.get("voices_lost_control") or []:
            voice = _resolve_voice(voice_name)
            if voice is None:
                logger.debug(
                    "observe_lucidity: unknown voice %r in voices_lost_control", voice_name
                )
                continue
            violations.append(
                SafetyViolation(
                    violation_type=SafetyViolationType.STUCK_VOICE,
                    voice=voice,
                    severity=SafetyLevel.ALARM,
                    message=f"Voice {voice_name} lost control during dream cycle",
                    details={"source": "dream_lucidity_markers"},
                )
            )

        # -- tonality breaks (5.2.6) --
        for voice_name in markers.get("tonality_breaks") or []:
            voice = _resolve_voice(voice_name)
            if voice is None:
                logger.debug("observe_lucidity: unknown voice %r in tonality_breaks", voice_name)
                continue
            violations.append(
                SafetyViolation(
                    violation_type=SafetyViolationType.TONALITY_MISMATCH,
                    voice=voice,
                    severity=SafetyLevel.ALARM,
                    message=f"Voice {voice_name} tonality broke during dream cycle",
                    details={"source": "dream_lucidity_markers"},
                )
            )

        # -- authorship not restored → identity drift (5.2.6) --
        if not markers.get("authorship_restored", True):
            violations.append(
                SafetyViolation(
                    violation_type=SafetyViolationType.IDENTITY_DRIFT,
                    voice=drift_voice,
                    severity=SafetyLevel.ALARM,
                    message=(
                        "Authorship not restored after dream cycle — possible identity drift"
                    ),
                    details={"authorship_restored": False, **drift_details_extra},
                )
            )

        # B4 fix: the report actually contains the new violations.
        self.violations_log.extend(violations)
        if not violations:
            overall = SafetyLevel.SAFE
        elif any(v.severity == SafetyLevel.CRITICAL for v in violations):
            overall = SafetyLevel.CRITICAL
        elif any(v.severity == SafetyLevel.ALARM for v in violations):
            overall = SafetyLevel.ALARM
        else:
            overall = SafetyLevel.WARNING

        return VoiceSafetyReport(
            timestamp=datetime.now(UTC),
            active_voices=dict(self.active_voices),
            violations=violations,
            overall_level=overall,
        )

    @staticmethod
    def _stress_event_details(stress_event: Any) -> dict[str, Any]:
        """Enrich drift-violation details with stress-event channel/level."""
        if not isinstance(stress_event, Mapping):
            return {}
        details: dict[str, Any] = {}
        channel = stress_event.get("channel")
        if channel is not None:
            details["stress_channel"] = channel
        level = stress_event.get("level")
        if level is not None:
            details["stress_level"] = level
        return details

    def check_lucidity(self, dream_report: Any) -> VoiceSafetyReport:
        """Compat shim: check lucidity from a dream report (5.3.2).

        Extracts ``lucidity_markers`` (attribute or mapping key) and delegates
        to :meth:`observe_lucidity`. Kept for the PHASE5_KANBAN verification
        table (``check_lucidity(dream_report)`` returns a ``VoiceSafetyReport``).
        """
        markers = getattr(dream_report, "lucidity_markers", None)
        voice_id = getattr(dream_report, "voice_id", None)
        if isinstance(dream_report, Mapping):
            markers = markers if markers is not None else dream_report.get("lucidity_markers")
            if voice_id is None:
                voice_id = dream_report.get("voice_id")
        stress_event: dict[str, Any] = {"source_module": "dream_report"}
        if isinstance(dream_report, Mapping):
            event = dream_report.get("stress_event")
            if isinstance(event, Mapping):
                stress_event = dict(event)
        else:
            event = getattr(dream_report, "stress_event", None)
            if isinstance(event, Mapping):
                stress_event = dict(event)
        return self.observe_lucidity(
            str(voice_id) if voice_id else "unknown",
            dict(markers) if isinstance(markers, Mapping) else {},
            stress_event,
        )


# ---------------------------------------------------------------------------
# Factory (5.2.8)
# ---------------------------------------------------------------------------


def create_voice_safety_monitor(
    identity_store: VoiceIdentityStore | None = None,
    config: VoiceSafetyConfig | None = None,
) -> VoiceSafetyMonitor:
    """Factory for a :class:`VoiceSafetyMonitor` (5.2.8).

    When ``identity_store`` is omitted the Phase 5.1 singleton
    (:func:`identity.voice_identity.get_identity_store`) is resolved here, so
    the monitor always has an explicit store reference; passing ``None``
    directly to :class:`VoiceSafetyMonitor` means "no identity tracking".
    """
    if identity_store is None:
        identity_store = get_identity_store()
    return VoiceSafetyMonitor(identity_store=identity_store, config=config)


__all__ = [
    "DEFAULT_LUCIDITY_VOICE",
    "FALLBACK_MAX_DURATION_MIN",
    "SafetyLevel",
    "SafetyViolation",
    "SafetyViolationType",
    "VoiceActivationRecord",
    "VoiceSafetyMonitor",
    "VoiceSafetyReport",
    "create_voice_safety_monitor",
    "load_tonality_rules",
    "reset_tonality_rules_cache",
]
