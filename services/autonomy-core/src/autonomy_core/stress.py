"""Stress detection for the coupling architecture.

Two generations live here:

* :class:`StressDetector` — the original variance-based detector (SystemState
  driven). Kept intact for backward compatibility (tick loop, RealityTest,
  Phase 1 regression suite).
* :class:`CouplingStressDetector` (Phase 4.6) — extends the detector with the
  3-channel coupling architecture (A_W tool / A_O social / A_A identity),
  voice attribution per G1 §5 (:class:`StressEvent`), RealityTestingLayer /
  SocialModel / SOULManager integration, priority resolution
  (A_A > A_W > A_O), per-channel cooldown (anti-flapping), the ARC-AGI-3
  action-efficiency metric, and voice profile updates from
  ``config/stress_detector.yaml``. Phase 4.12 additionally modulates the A_A
  channel with :class:`~autonomy_core.self_efficacy.SelfEfficacyTracker`
  (low mastery = higher identity stress) and
  :class:`~autonomy_core.rumination.RuminationDetector` (detected stuck
  loops raise A_A by severity).

Storage (G1 §5): emitted events are appended as JSONL to
``~/.config/eidos/stress_events.jsonl`` (rotating, 10k entries) for the
Phase 5 VoiceSafetyMonitor. StateVector contract (G1 §4):
:pyattr:`StateVector.stress_3channel` is written by
:meth:`CouplingStressDetector.sync_to_state_vector`.
"""

import json
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from eidos_shared.types import CouplingType, StressSignal, StressSource, SystemState

from autonomy_core.config import AutonomyConfig

logger = logging.getLogger(__name__)

try:  # optional dependency — standalone autonomy-core checkouts may lack identity
    from identity.soul_manager import SOULManager
except Exception:  # pragma: no cover
    SOULManager = None  # type: ignore[assignment]


@dataclass
class StressChannel:
    """A single stress computation channel."""

    source: StressSource
    coupling_types: list[CouplingType]
    weight: float
    variance_window: int = 10
    _history: list[float] = field(default_factory=list)

    def compute(self, state: SystemState) -> StressSignal:
        """Compute stress signal for this channel."""
        couplings = [state.active_couplings.get(ct.value, 0.0) for ct in self.coupling_types]
        mean_coupling = float(np.mean(couplings)) if couplings else 0.5

        valence_var = self._variance(state.valence)
        arousal_var = self._variance(state.arousal)
        clarity_var = self._variance(state.clarity)

        variance = float(np.mean([valence_var, arousal_var, clarity_var]))

        stress_level = variance * (1.0 - mean_coupling)
        stress_level = max(0.0, min(1.0, stress_level))

        coupling_type = (
            self.coupling_types[0] if self.coupling_types else CouplingType.TACTICAL_A_W
        )
        signal = StressSignal(
            level=stress_level,
            source=self.source,
            coupling_type=coupling_type,
            timestamp=datetime.now(UTC),
        )

        self._history.append(stress_level)
        if len(self._history) > self.variance_window:
            self._history.pop(0)

        return signal

    def _variance(self, value: float) -> float:
        """Compute rolling variance of a single value (using history)."""
        self._history.append(value)
        if len(self._history) > self.variance_window:
            self._history.pop(0)
        if len(self._history) < 2:
            return 0.0
        return float(np.var(self._history))


class StressDetector:
    """Detects stress from three channels: A_W, A_O, A_A."""

    def __init__(self, config: AutonomyConfig | None = None):
        self.config = config or AutonomyConfig()

        self.channel_A_W = StressChannel(
            source=StressSource.A_W,
            coupling_types=[CouplingType.TACTICAL_A_W, CouplingType.STRATEGIC_A_W],
            weight=0.4,
        )
        self.channel_A_O = StressChannel(
            source=StressSource.A_O,
            coupling_types=[CouplingType.ETHICAL_A_O],
            weight=0.3,
        )
        self.channel_A_A = StressChannel(
            source=StressSource.A_A,
            coupling_types=[CouplingType.INTRINSIC_A_A, CouplingType.TACTICAL_A_A],
            weight=0.3,
        )

        self.channels = [self.channel_A_W, self.channel_A_O, self.channel_A_A]

    def detect(self, state: SystemState) -> StressSignal:
        """Detect aggregate stress from all channels."""
        signals = [channel.compute(state) for channel in self.channels]

        weighted_sum = sum(s.level * c.weight for s, c in zip(signals, self.channels, strict=False))
        max_channel = max(s.level for s in signals)

        combined = weighted_sum * 0.7 + max_channel * 0.3
        combined = max(0.0, min(1.0, combined))

        dominant = max(signals, key=lambda s: s.level)

        return StressSignal(
            level=combined,
            source=dominant.source,
            coupling_type=dominant.coupling_type,
            timestamp=datetime.now(UTC),
        )

    def get_channel_signals(self, state: SystemState) -> dict[StressSource, StressSignal]:
        """Get individual channel signals."""
        return {channel.source: channel.compute(state) for channel in self.channels}

    def is_high_stress(self, state: SystemState) -> bool:
        """Check if stress exceeds high threshold."""
        signal = self.detect(state)
        return signal.level >= self.config.stress_threshold_high

    def is_critical_stress(self, state: SystemState) -> bool:
        """Check if stress exceeds critical threshold."""
        signal = self.detect(state)
        return signal.level >= self.config.stress_threshold_critical

    def get_stress_breakdown(self, state: SystemState) -> dict[str, Any]:
        """Get detailed stress breakdown for debugging."""
        signals = self.get_channel_signals(state)
        aggregate = self.detect(state)

        return {
            "aggregate_level": aggregate.level,
            "aggregate_source": aggregate.source.value,
            "channels": {
                src.value: {"level": sig.level, "coupling_type": sig.coupling_type.value}
                for src, sig in signals.items()
            },
            "weights": {c.source.value: c.weight for c in self.channels},
            "thresholds": {
                "high": self.config.stress_threshold_high,
                "critical": self.config.stress_threshold_critical,
            },
        }


# ============================================================================
# Phase 4.6 — Coupling 3-Channel Stress Detector (A_W / A_O / A_A)
# ============================================================================

CHANNEL_A_W = "A_W"
CHANNEL_A_O = "A_O"
CHANNEL_A_A = "A_A"

#: Canonical channel order (evaluation/emission order).
STRESS_CHANNELS: tuple[str, ...] = (CHANNEL_A_W, CHANNEL_A_O, CHANNEL_A_A)

#: Priority resolution order — identity stress dominates (4.6.7): A_A > A_W > A_O.
CHANNEL_PRIORITY: tuple[str, ...] = (CHANNEL_A_A, CHANNEL_A_W, CHANNEL_A_O)

#: G1 §5 source_module per channel.
CHANNEL_SOURCE_MODULE: dict[str, str] = {
    CHANNEL_A_W: "reality_testing",
    CHANNEL_A_O: "social_model",
    CHANNEL_A_A: "soul_manager",
}

#: Representative coupling type per channel (StressSignal contract).
CHANNEL_COUPLING_TYPE: dict[str, CouplingType] = {
    CHANNEL_A_W: CouplingType.TACTICAL_A_W,
    CHANNEL_A_O: CouplingType.ETHICAL_A_O,
    CHANNEL_A_A: CouplingType.INTRINSIC_A_A,
}

#: Fail-soft defaults — mirror config/stress_detector.yaml (Phase 1 §6.2).
DEFAULT_STRESS_THRESHOLDS: dict[str, float] = {"A_W": 0.3, "A_O": 0.4, "A_A": 0.05}
DEFAULT_COOLDOWN_SECONDS: float = 30.0
DEFAULT_MAX_EVENTS: int = 10_000
DEFAULT_EVENTS_RELPATH = Path("~/.config/eidos/stress_events.jsonl")

#: Mastery level below which the A_A channel ramps on low self-efficacy
#: (Phase 4.12.5; mirrors the RealityTest factor-7 default threshold;
#: overridable via ``stress_detector.yaml`` ``self_efficacy.mastery_threshold``).
DEFAULT_SELF_EFFICACY_MASTERY_THRESHOLD: float = 0.3

#: Default voice profile updates (4.6.9) when config omits the section.
DEFAULT_VOICE_PROFILES: dict[str, dict[str, Any]] = {
    "erika": {"prer_boost": {"PRER-5": 0.15}, "threshold_scale": 1.0},
}


def _clamp01(value: float) -> float:
    """Clamp a float into [0.0, 1.0]."""
    return max(0.0, min(1.0, float(value)))


def default_events_path() -> Path:
    """Resolve the G1 §5 stress event store path (~/.config/eidos/...)."""
    return DEFAULT_EVENTS_RELPATH.expanduser()


@dataclass(frozen=True)
class StressEvent:
    """Standardized stress event — G1 §5 (Phase 5 VoiceSafetyMonitor contract).

    Emitted by :class:`CouplingStressDetector` whenever a channel crosses its
    effective threshold (subject to per-channel cooldown). ``voice_id``
    carries voice attribution: the voice responsible for the stressed
    coupling, one of ``tatsuya``/``miyuki``/``erika``/``mikihiko``/``pixie``
    (or a caller-supplied id).
    """

    voice_id: str
    channel: str  # Literal["A_W", "A_O", "A_A"]
    level: float  # 0.0 - 1.0 (normalized)
    timestamp: float  # UTC epoch seconds
    context: dict[str, Any] = field(default_factory=dict)
    source_module: str = "unknown"  # reality_testing / social_model / soul_manager

    def to_dict(self) -> dict[str, Any]:
        """JSON-serializable copy (context is copied, not aliased)."""
        return {
            "voice_id": self.voice_id,
            "channel": self.channel,
            "level": self.level,
            "timestamp": self.timestamp,
            "context": dict(self.context),
            "source_module": self.source_module,
        }


@dataclass
class VoiceProfile:
    """Per-voice stress profile loaded from ``config/stress_detector.yaml``.

    Attributes:
        voice_id: Voice the profile belongs to (e.g. ``erika``).
        prer_boost: PRER dimension name -> additive boost applied when the
            voice profile system updates that voice's PRERS profile
            (e.g. Erika's PRER-5 "Numbers" boost, 4.6.9).
        threshold_scale: Multiplier on this voice's stress emission
            thresholds (< 1 = more sensitive, > 1 = less sensitive).
    """

    voice_id: str
    prer_boost: dict[str, float] = field(default_factory=dict)
    threshold_scale: float = 1.0


def parse_voice_profiles(raw: Any) -> dict[str, VoiceProfile]:
    """Parse the ``voice_profiles`` config mapping into :class:`VoiceProfile`s.

    Fail-soft: unknown shapes are skipped; a non-mapping input yields the
    :data:`DEFAULT_VOICE_PROFILES` baseline.
    """
    if raw is None:
        raw = DEFAULT_VOICE_PROFILES
    if not isinstance(raw, dict):
        raw = DEFAULT_VOICE_PROFILES
    profiles: dict[str, VoiceProfile] = {}
    for voice_id, data in raw.items():
        if not isinstance(data, dict):
            continue
        boosts: dict[str, float] = {}
        raw_boost = data.get("prer_boost")
        if isinstance(raw_boost, dict):
            for dim, value in raw_boost.items():
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    boosts[str(dim)] = float(value)
        scale = data.get("threshold_scale", 1.0)
        if not isinstance(scale, (int, float)) or isinstance(scale, bool) or scale <= 0.0:
            scale = 1.0
        profiles[str(voice_id)] = VoiceProfile(
            voice_id=str(voice_id), prer_boost=boosts, threshold_scale=float(scale)
        )
    return profiles


class ArcAgi3Metric:
    """ARC-AGI-3 action efficiency metric (4.6.6).

    Tracks actions taken against valence improvement over a window:

    * ``actions_per_unit_valence_improvement`` = actions / valence
      improvement (``None`` when the window shows no improvement — the
      pathological "lots of actions, no valence gain" case).
    * ``efficiency_ratio`` = valence improvement / actions — compared
      against ``efficiency_threshold`` (config ``arc_agi3``) to flag
      efficient windows.
    """

    def __init__(self, enabled: bool = True, efficiency_threshold: float = 0.7):
        self.enabled = bool(enabled)
        self.efficiency_threshold = float(efficiency_threshold)
        self._actions: int = 0
        self._valence_start: float | None = None
        self._valence_latest: float | None = None

    def record_action(self, count: int = 1) -> None:
        """Record ``count`` actions taken in the current window."""
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise ValueError(f"action count must be a non-negative int, got {count!r}")
        self._actions += count

    def record_valence(self, valence: float) -> None:
        """Anchor the window start (first call) and update the latest valence."""
        valence = float(valence)
        if self._valence_start is None:
            self._valence_start = valence
        self._valence_latest = valence

    def reset(self) -> None:
        """Clear the window (start a fresh measurement period)."""
        self._actions = 0
        self._valence_start = None
        self._valence_latest = None

    def compute(self) -> dict[str, Any]:
        """Compute the ARC-AGI-3 efficiency report for the current window."""
        improvement: float | None = None
        if self._valence_start is not None and self._valence_latest is not None:
            improvement = max(0.0, self._valence_latest - self._valence_start)

        actions_per_unit: float | None = None
        if improvement is not None and improvement > 0.0 and self._actions > 0:
            actions_per_unit = self._actions / improvement

        efficiency_ratio: float | None = None
        if improvement is not None and self._actions > 0:
            efficiency_ratio = improvement / self._actions

        efficient = efficiency_ratio is not None and efficiency_ratio >= self.efficiency_threshold
        return {
            "enabled": self.enabled,
            "actions": self._actions,
            "valence_start": self._valence_start,
            "valence_latest": self._valence_latest,
            "valence_improvement": improvement,
            "actions_per_unit_valence_improvement": actions_per_unit,
            "efficiency_ratio": efficiency_ratio,
            "efficiency_threshold": self.efficiency_threshold,
            "efficient": efficient,
        }


def read_stress_events_file(path: str | os.PathLike[str], limit: int | None = None) -> list[dict]:
    """Read the G1 §5 stress event JSONL store (Phase 5 VoiceSafetyMonitor helper).

    Malformed/unparseable lines are skipped. ``limit`` keeps the most recent
    N events.
    """
    path = Path(path)
    if not path.exists():
        return []
    events: list[dict] = []
    try:
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(entry, dict):
                    events.append(entry)
    except OSError:
        return []
    if limit is not None and limit >= 0:
        events = events[-limit:]
    return events


class CouplingStressDetector(StressDetector):
    """3-channel coupling stress detector with voice attribution (Phase 4.6).

    Extends the variance-based :class:`StressDetector` with coupling-grounded
    channel levels:

    * **A_W (tool)** — from ``RealityTestingLayer.get_coupling_quality_report()``
      / ``get_tool_reliability()``: stress rises as measured tool reliability
      drops (``1 - min_reliability``) or A↔W prediction error grows.
    * **A_O (social)** — from ``SocialModel.get_social_coupling_report()`` /
      ``get_intent_reliability()``: same shape over intent reliabilities.
    * **A_A (identity/SOUL)** — from ``SOULManager.measure_signature_drift()``:
      signature cosine distance (threshold 0.05 — identity stress is the
      most sensitive channel).

    Behaviors:

    * **Priority resolution (4.6.7):** A_A > A_W > A_O — when several channels
      are active, the dominant source follows this order, not raw magnitude.
    * **Cooldown / anti-flapping (4.6.8):** per-channel minimum interval
      between emitted events (``cooldown_seconds``, default 30); crossings
      inside cooldown are suppressed and counted.
    * **Threshold modulation:** SOULManager ``get_evolution_modulation()``
      ``stress_threshold_mod`` (per channel, [0.8, 1.0]) and the active
      voice's ``threshold_scale`` scale the effective thresholds.
    * **Voice attribution (G1 §5):** every :class:`StressEvent` carries a
      ``voice_id`` (explicit argument, ``context['voice_id']``, or the
      detector's default voice).
    * **ARC-AGI-3 (4.6.6):** :meth:`record_action` / :meth:`record_valence`
      feed :attr:`arc_metric`; the report includes
      ``actions_per_unit_valence_improvement``.

    All upstream integrations are optional and fail-soft: a missing module
    contributes level 0.0 to its channel. With no upstream modules wired the
    detector degrades to the legacy variance-based ``StressDetector``
    behavior (``detect``/``get_stress_breakdown`` fall through to the parent).
    """

    def __init__(
        self,
        config: AutonomyConfig | None = None,
        reality_testing: Any | None = None,
        social_model: Any | None = None,
        soul_manager: Any | None = None,
        events_path: str | os.PathLike[str] | None = None,
        voice_id: str = "pixie",
        clock: Any | None = None,
        thresholds: dict[str, float] | None = None,
        cooldown_seconds: float | None = None,
        max_events: int = DEFAULT_MAX_EVENTS,
        self_efficacy_tracker: Any | None = None,
        rumination_detector: Any | None = None,
    ):
        super().__init__(config)
        self.reality_testing = reality_testing
        self.social_model = social_model
        self.soul_manager = soul_manager
        # Phase 4.12 — A_A channel modulation inputs (duck-typed; both
        # optional and fail-soft): low self-efficacy mastery and detected
        # rumination both raise identity stress.
        self.self_efficacy_tracker = self_efficacy_tracker
        self.rumination_detector = rumination_detector
        self.voice_id = str(voice_id)
        self._clock = clock or time.time
        self.max_events = int(max_events)
        self.events_path = (
            Path(events_path) if events_path is not None else default_events_path()
        )

        self._events: list[StressEvent] = []
        self._last_emitted: dict[str, float] = {}
        self._suppressed_counts: dict[str, int] = dict.fromkeys(STRESS_CHANNELS, 0)

        self.thresholds = dict(DEFAULT_STRESS_THRESHOLDS)
        self.cooldown_seconds = DEFAULT_COOLDOWN_SECONDS
        self.arc_agi3_enabled = True
        self.arc_agi3_efficiency_threshold = 0.7
        # Phase 4.12 — A_A modulation: mastery below this ramps stress.
        self.self_efficacy_mastery_threshold = DEFAULT_SELF_EFFICACY_MASTERY_THRESHOLD
        self.voice_profiles = parse_voice_profiles(DEFAULT_VOICE_PROFILES)
        self._load_settings(config, thresholds, cooldown_seconds)

        self.arc_metric = ArcAgi3Metric(
            enabled=self.arc_agi3_enabled,
            efficiency_threshold=self.arc_agi3_efficiency_threshold,
        )

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------
    def _load_settings(
        self,
        config: AutonomyConfig | None,
        thresholds: dict[str, float] | None,
        cooldown_seconds: float | None,
    ) -> None:
        """Load thresholds/cooldown/ARC-AGI-3/voice profiles — fail-soft."""
        profiles_raw: Any = None
        if config is not None:
            try:
                stress_cfg = config.stress_thresholds
                if isinstance(stress_cfg, dict) and stress_cfg:
                    self.thresholds.update(
                        {k: float(v) for k, v in stress_cfg.items() if k in self.thresholds}
                    )
                self.cooldown_seconds = float(config.stress_cooldown_seconds)
                self.arc_agi3_enabled = bool(config.arc_agi3_enabled)
                self.arc_agi3_efficiency_threshold = float(config.arc_agi3_efficiency_threshold)
                stress_config = config.load_stress_detector_config()
                profiles_raw = stress_config.get("voice_profiles")
                self._apply_self_efficacy_settings(stress_config)
            except Exception:  # fail-soft: defaults stay in place
                profiles_raw = DEFAULT_VOICE_PROFILES
        if thresholds:
            self.thresholds.update(
                {k: _clamp01(v) for k, v in thresholds.items() if k in self.thresholds}
            )
        if cooldown_seconds is not None:
            self.cooldown_seconds = float(cooldown_seconds)
        if profiles_raw is None:
            profiles_raw = DEFAULT_VOICE_PROFILES
        self.voice_profiles = parse_voice_profiles(profiles_raw)

    def _apply_self_efficacy_settings(self, stress_config: Any) -> None:
        """Apply optional ``self_efficacy`` section (Phase 4.12, fail-soft).

        Reads ``self_efficacy.mastery_threshold`` — the mastery level below
        which the A_A channel starts ramping on low self-efficacy.
        """
        if not isinstance(stress_config, dict):
            return
        section = stress_config.get("self_efficacy")
        if not isinstance(section, dict):
            return
        value = section.get("mastery_threshold")
        if (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and 0.0 < float(value) <= 1.0
        ):
            self.self_efficacy_mastery_threshold = float(value)

    @property
    def has_upstream(self) -> bool:
        """True when at least one coupling-grounded upstream module is wired."""
        return any(
            module is not None
            for module in (
                self.reality_testing,
                self.social_model,
                self.soul_manager,
                self.self_efficacy_tracker,
                self.rumination_detector,
            )
        )

    # ------------------------------------------------------------------
    # Channel levels (4.6.3 / 4.6.4 / 4.6.5)
    # ------------------------------------------------------------------
    def compute_channel_levels(self) -> dict[str, float]:
        """Compute the current 3-channel coupling stress levels, each in [0, 1]."""
        return {
            CHANNEL_A_W: self._aw_level(),
            CHANNEL_A_O: self._ao_level(),
            CHANNEL_A_A: self._aa_level(),
        }

    def _aw_level(self) -> float:
        """A_W (tool) stress from RealityTestingLayer tool reliability (4.6.3)."""
        layer = self.reality_testing
        if layer is None:
            return 0.0
        try:
            report = layer.get_coupling_quality_report()
        except Exception:
            return 0.0
        tools = report.get("tools") if isinstance(report, dict) else None
        if not isinstance(tools, dict):
            return 0.0
        measured = [
            entry
            for entry in tools.values()
            if isinstance(entry, dict) and entry.get("total_count", 0) > 0
        ]
        if not measured:
            return 0.0
        min_reliability = min(float(entry.get("reliability", 1.0)) for entry in measured)
        mean_error = report.get("mean_aw_error")
        error = float(mean_error) if isinstance(mean_error, (int, float)) else 0.0
        return _clamp01(max(1.0 - min_reliability, error))

    def _ao_level(self) -> float:
        """A_O (social) stress from SocialModel intent reliability (4.6.4)."""
        model = self.social_model
        if model is None:
            return 0.0
        try:
            report = model.get_social_coupling_report()
        except Exception:
            return 0.0
        intents = report.get("intents") if isinstance(report, dict) else None
        if not isinstance(intents, dict):
            return 0.0
        measured = [
            entry
            for entry in intents.values()
            if isinstance(entry, dict) and entry.get("total_count", 0) > 0
        ]
        if not measured:
            return 0.0
        min_reliability = min(float(entry.get("reliability", 1.0)) for entry in measured)
        mean_error = report.get("mean_ao_error")
        error = float(mean_error) if isinstance(mean_error, (int, float)) else 0.0
        return _clamp01(max(1.0 - min_reliability, error))

    def _aa_level(self) -> float:
        """A_A (identity) stress: signature drift, low mastery, rumination.

        Phase 4.12.5 composition: the channel level is the maximum of

        * SOULManager signature cosine drift (4.6.5),
        * the low-self-efficacy ramp (:meth:`_self_efficacy_stress`),
        * detected-rumination severity (:meth:`_rumination_stress`),

        so any wired 4.12 upstream can raise identity stress without
        diluting the drift signal.
        """
        return _clamp01(
            max(
                self._aa_drift_level(),
                self._self_efficacy_stress(),
                self._rumination_stress(),
            )
        )

    def _aa_drift_level(self) -> float:
        """A_A signature-drift component from SOULManager (4.6.5)."""
        manager = self.soul_manager
        if manager is None:
            return 0.0
        try:
            drift = manager.measure_signature_drift()
        except Exception:
            return 0.0
        if not isinstance(drift, dict):
            return 0.0
        return _clamp01(float(drift.get("cosine_distance", 0.0)))

    def _self_efficacy_stress(self) -> float:
        """A_A stress ramp from low self-efficacy mastery (4.12.5).

        Zero when mastery is at/above ``self_efficacy_mastery_threshold``;
        otherwise the tracker's linear ramp (1.0 at mastery 0.0). Fail-soft:
        a missing or raising tracker contributes 0.0.
        """
        tracker = self.self_efficacy_tracker
        if tracker is None:
            return 0.0
        try:
            return _clamp01(
                float(
                    tracker.get_stress_level(self.self_efficacy_mastery_threshold)
                )
            )
        except Exception:
            return 0.0

    def _rumination_stress(self) -> float:
        """A_A stress from detected rumination (4.12.5).

        Detected stuck loops raise the channel by their severity; no
        detection (or a missing/raising detector) contributes 0.0.
        """
        detector = self.rumination_detector
        if detector is None:
            return 0.0
        try:
            result = detector.detect()
        except Exception:
            return 0.0
        if isinstance(result, dict):
            detected = bool(result.get("detected"))
            severity = result.get("severity", 0.0)
        else:
            detected = bool(getattr(result, "detected", False))
            severity = getattr(result, "severity", 0.0)
        if not detected:
            return 0.0
        try:
            return _clamp01(float(severity))
        except (TypeError, ValueError):
            return 0.0

    # ------------------------------------------------------------------
    # Thresholds: evolution modulation + voice profile scale
    # ------------------------------------------------------------------
    def effective_thresholds(self) -> dict[str, float]:
        """Per-channel emission thresholds after evolution + voice modulation."""
        thresholds = dict(self.thresholds)
        evolution_mod = self._evolution_threshold_mod()
        voice_scale = self._voice_threshold_scale()
        for channel in STRESS_CHANNELS:
            factor = evolution_mod.get(channel, 1.0)
            if not isinstance(factor, (int, float)) or isinstance(factor, bool) or factor <= 0.0:
                factor = 1.0
            thresholds[channel] = _clamp01(thresholds[channel] * float(factor) * voice_scale)
        return thresholds

    def _evolution_threshold_mod(self) -> dict[str, float]:
        """SOULManager ``stress_threshold_mod`` per channel (4.4 handoff)."""
        manager = self.soul_manager
        if manager is None:
            return {}
        try:
            modulation = manager.get_evolution_modulation()
            mod = modulation.get("stress_threshold_mod", {}) if isinstance(modulation, dict) else {}
        except Exception:
            return {}
        if not isinstance(mod, dict):
            return {}
        return {
            k: float(v)
            for k, v in mod.items()
            if k in STRESS_CHANNELS and isinstance(v, (int, float)) and not isinstance(v, bool)
        }

    def _voice_threshold_scale(self) -> float:
        """Threshold scale of the detector's active voice profile (4.6.9)."""
        profile = self.voice_profiles.get(self.voice_id)
        return profile.threshold_scale if profile is not None else 1.0

    # ------------------------------------------------------------------
    # Voice profiles (4.6.9)
    # ------------------------------------------------------------------
    def get_voice_profile(self, voice_id: str) -> VoiceProfile | None:
        """Return the loaded profile for ``voice_id`` (or None)."""
        return self.voice_profiles.get(str(voice_id))

    def list_voice_profiles(self) -> list[str]:
        """Sorted voice ids with loaded profiles."""
        return sorted(self.voice_profiles)

    def apply_voice_profile_update(self, voice_id: str) -> dict[str, float]:
        """Return the PRER boost mapping to apply for ``voice_id`` (4.6.9).

        Voice-profile consumers (e.g. the PRERS profile updater) add these
        boosts to the voice's PRERS dimensions. Unknown voices → empty dict.
        """
        profile = self.voice_profiles.get(str(voice_id))
        return dict(profile.prer_boost) if profile is not None else {}

    # ------------------------------------------------------------------
    # Priority resolution (4.6.7)
    # ------------------------------------------------------------------
    def resolve_priority(
        self, levels: dict[str, float], thresholds: dict[str, float] | None = None
    ) -> str | None:
        """Return the dominant ACTIVE channel by priority A_A > A_W > A_O.

        A channel is active when its level reaches its (effective) threshold.
        Returns None when no channel is active.
        """
        eff = thresholds if thresholds is not None else self.effective_thresholds()
        for channel in CHANNEL_PRIORITY:
            if levels.get(channel, 0.0) >= eff.get(channel, 1.0):
                return channel
        return None

    def dominant_channel(
        self, levels: dict[str, float], thresholds: dict[str, float] | None = None
    ) -> str:
        """Priority-resolved dominant channel, with magnitude fallback.

        When no channel crosses its threshold, the highest-level channel wins
        (priority order breaks ties) so callers always get a usable source.
        """
        dominant = self.resolve_priority(levels, thresholds)
        if dominant is not None:
            return dominant
        return max(
            STRESS_CHANNELS,
            key=lambda ch: (levels.get(ch, 0.0), -CHANNEL_PRIORITY.index(ch)),
        )

    # ------------------------------------------------------------------
    # Evaluation + event emission (G1 §5)
    # ------------------------------------------------------------------
    def evaluate(
        self,
        state: SystemState | None = None,
        voice_id: str | None = None,
        context: dict[str, Any] | None = None,
        persist: bool = True,
    ) -> dict[str, Any]:
        """Run one 3-channel evaluation, emitting StressEvents where due.

        Args:
            state: Optional SystemState (unused by coupling levels; kept for
                API parity with the legacy detector).
            voice_id: Voice attribution override for emitted events.
            context: Extra context merged into each emitted event (a
                ``voice_id`` key here is honored when ``voice_id`` is None).
            persist: Append emitted events to the JSONL store (default True).

        Returns:
            Report dict: ``timestamp``, ``levels``, ``thresholds``,
            ``active``, ``dominant_channel``, ``aggregate_level``, ``signal``
            (StressSignal), ``events`` (new StressEvent dicts), ``suppressed``
            (cumulative per-channel cooldown suppressions), ``arc_agi3``.
        """
        now = float(self._clock())
        levels = self.compute_channel_levels()
        thresholds = self.effective_thresholds()
        active = {ch: levels[ch] >= thresholds[ch] for ch in STRESS_CHANNELS}

        emitted: list[StressEvent] = []
        for channel in CHANNEL_PRIORITY:  # identity stress first
            if not active[channel]:
                continue
            last = self._last_emitted.get(channel)
            if last is not None and (now - last) < self.cooldown_seconds:
                self._suppressed_counts[channel] += 1
                continue
            event = StressEvent(
                voice_id=str(voice_id or (context or {}).get("voice_id") or self.voice_id),
                channel=channel,
                level=_clamp01(levels[channel]),
                timestamp=now,
                context={**self._channel_context(channel), **(context or {})},
                source_module=CHANNEL_SOURCE_MODULE[channel],
            )
            self._events.append(event)
            self._trim_events()
            self._last_emitted[channel] = now
            if persist:
                self._append_event_file(event)
            emitted.append(event)

        dominant = self.dominant_channel(levels, thresholds)
        aggregate = _clamp01(max(levels.values()))
        # Phase 5.5.2 — the aggregate signal carries the detector's voice
        # attribution so VoiceSafetyMonitor consumers can trace it.
        signal = StressSignal(
            level=aggregate,
            source=StressSource(dominant),
            coupling_type=CHANNEL_COUPLING_TYPE[dominant],
            timestamp=datetime.fromtimestamp(now, tz=UTC),
            voice_id=str(voice_id or (context or {}).get("voice_id") or self.voice_id),
        )
        return {
            "timestamp": now,
            "levels": dict(levels),
            "thresholds": thresholds,
            "active": active,
            "dominant_channel": dominant,
            "aggregate_level": aggregate,
            "signal": signal,
            "events": [event.to_dict() for event in emitted],
            "suppressed": dict(self._suppressed_counts),
            "arc_agi3": self.arc_metric.compute(),
        }

    def _channel_context(self, channel: str) -> dict[str, Any]:
        """Channel-specific context for emitted events (G1 §5 context field)."""
        context: dict[str, Any] = {}
        try:
            if channel == CHANNEL_A_W and self.reality_testing is not None:
                report = self.reality_testing.get_coupling_quality_report()
                least = report.get("least_reliable") or []
                if least and isinstance(least[0], dict):
                    context["tool_name"] = least[0].get("tool")
                    context["tool_reliability"] = least[0].get("reliability")
            elif channel == CHANNEL_A_O and self.social_model is not None:
                report = self.social_model.get_social_coupling_report()
                least = report.get("least_reliable") or []
                if least and isinstance(least[0], dict):
                    context["intent_type"] = least[0].get("intent")
                    context["intent_reliability"] = least[0].get("reliability")
            elif channel == CHANNEL_A_A:
                if self.soul_manager is not None:
                    event = self.soul_manager.drift_stress_event()
                    if isinstance(event, dict) and isinstance(event.get("context"), dict):
                        context.update(event["context"])
                # Phase 4.12.5 — attribute A_A stress to its true upstream
                # (self-efficacy / rumination) in addition to SOUL drift.
                self._augment_aa_context(context)
        except Exception:
            return {}
        return context

    def _augment_aa_context(self, context: dict[str, Any]) -> None:
        """Add self-efficacy + rumination attribution to an A_A context.

        Fail-soft per source: a raising tracker/detector simply omits its
        keys and never wipes the drift context already collected.
        """
        if self.self_efficacy_tracker is not None:
            try:
                context["self_efficacy_score"] = float(
                    self.self_efficacy_tracker.get_mastery_score()
                )
            except Exception:
                pass
        if self.rumination_detector is not None:
            try:
                result = self.rumination_detector.detect()
                if isinstance(result, dict):
                    context["rumination_detected"] = bool(result.get("detected"))
                    context["rumination_severity"] = float(result.get("severity", 0.0))
                    context["rumination_pattern"] = result.get("pattern", "")
                else:
                    context["rumination_detected"] = bool(getattr(result, "detected", False))
                    context["rumination_severity"] = float(
                        getattr(result, "severity", 0.0)
                    )
                    context["rumination_pattern"] = str(getattr(result, "pattern", ""))
            except Exception:
                pass

    def _trim_events(self) -> None:
        if len(self._events) > self.max_events:
            del self._events[: len(self._events) - self.max_events]

    def _append_event_file(self, event: StressEvent) -> None:
        """Append one event to the JSONL store, rotating at ``max_events``."""
        try:
            self.events_path.parent.mkdir(parents=True, exist_ok=True)
            with self.events_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(event.to_dict(), ensure_ascii=False) + "\n")
            self._rotate_event_file()
        except OSError:
            pass  # fail-soft: in-memory events remain authoritative this run

    def _rotate_event_file(self) -> None:
        """Keep only the most recent ``max_events`` lines (G1 §5 rotation)."""
        try:
            with self.events_path.open("r", encoding="utf-8") as fh:
                lines = fh.readlines()
            if len(lines) > self.max_events:
                tmp = self.events_path.with_suffix(".jsonl.tmp")
                with tmp.open("w", encoding="utf-8") as fh:
                    fh.writelines(lines[-self.max_events:])
                os.replace(tmp, self.events_path)
        except OSError:
            pass

    # ------------------------------------------------------------------
    # Event access
    # ------------------------------------------------------------------
    def get_stress_events(
        self,
        limit: int | None = None,
        channel: str | None = None,
        voice_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """In-memory emitted events (chronological), optionally filtered."""
        events = self._events
        if channel is not None:
            events = [event for event in events if event.channel == channel]
        if voice_id is not None:
            events = [event for event in events if event.voice_id == voice_id]
        if limit is not None and limit >= 0:
            events = events[-limit:]
        return [event.to_dict() for event in events]

    def get_suppressed_counts(self) -> dict[str, int]:
        """Cumulative per-channel cooldown suppressions (anti-flapping stats)."""
        return dict(self._suppressed_counts)

    # ------------------------------------------------------------------
    # ARC-AGI-3 convenience (4.6.6)
    # ------------------------------------------------------------------
    def record_action(self, count: int = 1) -> None:
        """Record actions for the ARC-AGI-3 efficiency window."""
        self.arc_metric.record_action(count)

    def record_valence(self, valence: float) -> None:
        """Record a valence sample for the ARC-AGI-3 efficiency window."""
        self.arc_metric.record_valence(valence)

    def get_arc_agi3_report(self) -> dict[str, Any]:
        """ARC-AGI-3 action efficiency report (``actions_per_unit_valence_improvement``)."""
        return self.arc_metric.compute()

    # ------------------------------------------------------------------
    # Legacy API integration
    # ------------------------------------------------------------------
    def detect(self, state: SystemState) -> StressSignal:
        """Coupling-aware detection when upstream modules are wired.

        With no upstream modules, falls through to the legacy variance-based
        parent implementation (backward compatibility).
        """
        if not self.has_upstream:
            return super().detect(state)
        levels = self.compute_channel_levels()
        thresholds = self.effective_thresholds()
        dominant = self.dominant_channel(levels, thresholds)
        aggregate = _clamp01(max(levels.values()))
        # Phase 5.5.2 — voice attribution on the legacy-API signal path too.
        return StressSignal(
            level=aggregate,
            source=StressSource(dominant),
            coupling_type=CHANNEL_COUPLING_TYPE[dominant],
            timestamp=datetime.now(UTC),
            voice_id=self.voice_id,
        )

    def get_stress_breakdown(self, state: SystemState) -> dict[str, Any]:
        """Legacy breakdown + coupling levels when upstream modules are wired.

        When upstream modules are present, ``channels[*].level`` is overlaid
        with the coupling-grounded level so consumers (e.g. RealityTest 4.5
        stress factor) see the 3-channel state; legacy keys are preserved.
        """
        breakdown = super().get_stress_breakdown(state)
        if not self.has_upstream:
            return breakdown
        levels = self.compute_channel_levels()
        thresholds = self.effective_thresholds()
        breakdown["coupling_levels"] = dict(levels)
        breakdown["coupling_thresholds"] = thresholds
        breakdown["dominant_channel"] = self.dominant_channel(levels, thresholds)
        channels = breakdown.get("channels", {})
        for channel, level in levels.items():
            entry = channels.get(channel)
            if isinstance(entry, dict):
                entry["level"] = level
        return breakdown

    # ------------------------------------------------------------------
    # StateVector contract (G1 §4)
    # ------------------------------------------------------------------
    def sync_to_state_vector(self, state_vector: Any) -> dict[str, Any]:
        """Write ``stress_3channel`` into the StateVector (G1 §4).

        Also updates ``stress_level`` / ``stress_source`` from the
        priority-resolved aggregate so downstream readers see one consistent
        view. Returns the written ``stress_3channel`` mapping.
        """
        levels = self.compute_channel_levels()
        thresholds = self.effective_thresholds()
        dominant = self.dominant_channel(levels, thresholds)
        aggregate = _clamp01(max(levels.values()))
        stress_3channel = {
            "levels": dict(levels),
            "thresholds": thresholds,
            "active": {ch: levels[ch] >= thresholds[ch] for ch in STRESS_CHANNELS},
            "dominant_channel": dominant,
            "aggregate_level": aggregate,
            "updated_at": datetime.now(UTC).isoformat(),
        }
        state_vector.stress_3channel = stress_3channel
        state_vector.stress_level = aggregate
        state_vector.stress_source = StressSource(dominant)
        return stress_3channel


# ============================================================================
# Phase 8C-2 — voice-profile staleness detection over stress_history
# ============================================================================

#: Voice role identifiers carried in stress_history attribution. Role ids
#: only — Miyuki's ethical review on voice attribution: attribution stays
#: minimal (which voice role drove stress at time T), operational, never
#: personal data, never surveillance beyond the designed staleness query.
STRESS_HISTORY_VOICES: tuple[str, ...] = (
    "tatsuya",
    "miyuki",
    "erika",
    "mikihiko",
    "pixie",
)


class VoiceProfileStalenessDetector:
    """Voice-profile staleness detection over ``stress_history`` rows.

    Pure over row dicts — no database dependency. The caller fetches rows
    (e.g. via temporal-store ``get_stress_trend`` / ``query_stress_trend``)
    and passes them in, which keeps this class unit-testable and safe
    across service boundaries.

    A profile is **stale** when:

    * no ``stress_history`` rows exist within ``staleness_window_hours`` —
      the active voice has not been observed driving stress recently, or
    * ``dominant_voice(window)`` differs from the active voice — the
      active voice is no longer the dominant stress driver; recommend
      re-calibration.
    """

    def __init__(
        self,
        active_voice_id: str,
        staleness_window_hours: int = 24,
    ) -> None:
        self.active_voice_id = str(active_voice_id)
        self.staleness_window_hours = int(staleness_window_hours)

    def assess(
        self,
        rows: list[dict[str, Any]],
        now: float | None = None,
    ) -> dict[str, Any]:
        """Assess staleness of the active voice profile against ``rows``.

        Each row may carry ``voice_attribution`` (parsed dict with
        ``voice_id``) or a bare ``voice_id`` key. Returns a dict with
        ``stale``, ``active_voice``, ``dominant_voice``, ``rows_in_window``
        and a human ``reason``.
        """
        now = time.time() if now is None else float(now)
        cutoff = now - self.staleness_window_hours * 3600.0
        window = [
            row
            for row in rows
            if float(row.get("timestamp", 0.0)) >= cutoff
        ]

        votes: dict[str, int] = {}
        for row in window:
            attribution = row.get("voice_attribution")
            voice_id = (
                attribution.get("voice_id")
                if isinstance(attribution, dict)
                else row.get("voice_id")
            )
            if isinstance(voice_id, str) and voice_id:
                votes[voice_id] = votes.get(voice_id, 0) + 1

        dominant: str | None = None
        if votes:
            dominant = max(votes, key=lambda voice_id: votes[voice_id])

        fresh = bool(window) and dominant == self.active_voice_id
        if not window:
            reason = f"no stress_history rows in the last {self.staleness_window_hours} h"
        elif dominant != self.active_voice_id:
            reason = (
                f"dominant voice {dominant} != active voice "
                f"{self.active_voice_id}"
            )
        else:
            reason = "fresh"

        return {
            "stale": not fresh,
            "active_voice": self.active_voice_id,
            "dominant_voice": dominant,
            "rows_in_window": len(window),
            "window_hours": self.staleness_window_hours,
            "reason": reason,
        }

    # ------------------------------------------------------------------
    # Phase 8D-3: Observability as Metacognition
    # ------------------------------------------------------------------

    def update_from_tick_metrics(
        self,
        tick_duration_seconds: float,
        coherence: float,
        active_goals: int,
        voice_id: str | None = None,
    ) -> StressSignal:
        """Update stress detector from per-tick observability metrics.

        Converts tick-level metrics (duration, coherence, active goals) into
        3-channel stress levels (A_W/A_O/A_A) for metacognition: the system
        monitors itself via tick metrics and adjusts its own stress state.

        Args:
            tick_duration_seconds: Duration of the last tick in seconds.
            coherence: Kantian apperception coherence (0.0-1.0).
            active_goals: Number of active goals in the agenda.
            voice_id: Optional voice attribution for this tick.

        Returns:
            StressSignal with 3-channel levels derived from tick metrics.
        """
        now = datetime.now(UTC)

        # A_W (world/tool stress): high tick duration or high goal count
        # indicates world/operational stress.
        tick_duration_factor = min(tick_duration_seconds / 5.0, 1.0)
        goals_factor = min(active_goals / 50.0, 1.0)
        a_w_level = _clamp01((tick_duration_factor + goals_factor) / 2.0)

        # A_O (social stress): low coherence indicates social/apperception stress.
        a_o_level = _clamp01(1.0 - coherence)

        # A_A (identity stress): overall stress level based on aggregate.
        a_a_level = _clamp01(max(a_w_level, a_o_level))

        signal = StressSignal(
            level=a_a_level,
            source=StressSource.A_A,
            coupling_type=CouplingType.INTRINSIC_A_A,
            timestamp=now,
            voice_id=voice_id,
        )

        # Store per-channel levels for downstream consumers
        self._last_tick_metrics = {
            "timestamp": now.timestamp(),
            "tick_duration_seconds": tick_duration_seconds,
            "coherence": coherence,
            "active_goals": active_goals,
            "a_w_level": a_w_level,
            "a_o_level": a_o_level,
            "a_a_level": a_a_level,
            "voice_id": voice_id,
        }

        logger.debug(
            "Tick stress metrics: A_W=%.3f A_O=%.3f A_A=%.3f (tick=%.3fs, coherence=%.3f, goals=%d)",
            a_w_level,
            a_o_level,
            a_a_level,
            tick_duration_seconds,
            coherence,
            active_goals,
        )

        return signal

    def get_tick_metrics(self) -> dict[str, Any] | None:
        """Get the last tick metrics recorded via update_from_tick_metrics."""
        return getattr(self, "_last_tick_metrics", None)
