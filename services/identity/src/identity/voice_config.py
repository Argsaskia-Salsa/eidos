"""Phase 5.0 — Voice Identity & Voice Safety configuration foundation.

Single-source loaders for the two Phase 5 identity configs:

- ``services/identity/config/voice_identity.yaml`` — VoiceIdentityStore
  persistence, history windows and evolution caps (task 5.0.1).
- ``services/identity/config/voice_safety.yaml`` — VoiceSafetyMonitor
  thresholds, tonality rules and the ``observe_lucidity`` hook contract
  (task 5.0.2).

Both are ported from ``coupling_architecture`` (voice_identity.py,
voice_safety_check.py) and consumed through
:class:`identity.config.IdentityConfig` — no service-local overrides
(G1 §4 Config Isolation).

Conventions (PHASE5_KANBAN.md technical notes): frozen dataclasses, type
hints, UTC datetimes, StrEnum for enumerations.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml
from eidos_shared.types import Voice

#: Service-root config directory (``services/identity/config``).
CONFIG_DIR: Path = Path(__file__).parents[2] / "config"

#: Default location of voice_identity.yaml (task 5.0.1).
VOICE_IDENTITY_YAML: Path = CONFIG_DIR / "voice_identity.yaml"

#: Default location of voice_safety.yaml (task 5.0.2).
VOICE_SAFETY_YAML: Path = CONFIG_DIR / "voice_safety.yaml"

#: Canonical voices requiring an explicit tonality rule. Derived from the
#: shared :class:`eidos_shared.types.Voice` StrEnum — single source, no drift.
CANONICAL_VOICES: tuple[str, ...] = tuple(voice.value for voice in Voice)

#: The extensible fallback rule key (7th tonality entry).
DEFAULT_TONALITY_RULE_KEY: str = "default"


class VoiceConfigError(RuntimeError):
    """Raised when a Phase 5 voice config file is missing or malformed.

    Attributes:
        issues: Human-readable validation problems found.
    """

    def __init__(self, issues: list[str]) -> None:
        self.issues = list(issues)
        super().__init__(
            "Voice configuration validation failed:\n- " + "\n- ".join(self.issues)
        )


class LucidityLevel(StrEnum):
    """Lucidity bands used by VoiceSafetyMonitor (Phase 5.2).

    Band boundaries come from ``voice_safety.yaml`` ``lucidity`` section:
    ``score < alarm_below`` → ALARM, ``score < warning_below`` → WARNING,
    otherwise SAFE.
    """

    ALARM = "alarm"
    WARNING = "warning"
    SAFE = "safe"


def _section(data: dict[str, Any], key: str) -> dict[str, Any]:
    """Return ``data[key]`` when it is a mapping, else an empty dict."""
    value = data.get(key)
    if isinstance(value, dict):
        return value
    return {}


@dataclass(frozen=True)
class VoiceIdentityStoreConfig:
    """VoiceIdentityStore configuration (task 5.0.1, frozen).

    Mirrors ``coupling_architecture.voice_identity`` defaults:
    ``DEFAULT_IDENTITY_DIR = ~/.persona/identity``, state file
    ``voice_identity_state.json``, drift/lucidity history windows of 100
    entries, evolution summary cap of 20 and a 24h formation-rate window.
    """

    persistence_path: str = "~/.persona/identity"
    state_filename: str = "voice_identity_state.json"
    file_lock: bool = True
    lock_timeout_sec: float = 5.0
    flush_debounce_sec: float = 2.0
    drift_history_window: int = 100
    lucidity_history_window: int = 100
    evolution_summary_cap: int = 20
    formation_rate_window_hours: float = 24.0

    @classmethod
    def from_mapping(cls, data: dict[str, Any], *, source: str = "<mapping>") -> VoiceIdentityStoreConfig:
        """Build a validated frozen config from a parsed voice_identity.yaml.

        Raises:
            VoiceConfigError: Aggregating every structural/range problem.
        """
        issues: list[str] = []
        store = _section(data, "store")
        history = _section(data, "history")
        evolution = _section(data, "evolution")
        formation = _section(data, "formation_rate")

        if not store and not history and not evolution and not formation:
            issues.append(f"{source}: missing 'store'/'history'/'evolution'/'formation_rate' sections")

        def _pos_int(value: Any, label: str, minimum: int = 1) -> int:
            if not isinstance(value, bool) and isinstance(value, int) and value >= minimum:
                return value
            issues.append(f"{source}: {label} must be an integer >= {minimum}, got {value!r}")
            return minimum

        def _pos_float(value: Any, label: str) -> float:
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
                return float(value)
            issues.append(f"{source}: {label} must be a positive number, got {value!r}")
            return 1.0

        persistence_path = store.get("persistence_path", "~/.persona/identity")
        if not isinstance(persistence_path, str) or not persistence_path.strip():
            issues.append(f"{source}: store.persistence_path must be a non-empty string, got {persistence_path!r}")
            persistence_path = "~/.persona/identity"

        state_filename = store.get("state_filename", "voice_identity_state.json")
        if not isinstance(state_filename, str) or not state_filename.endswith(".json"):
            issues.append(f"{source}: store.state_filename must be a .json filename, got {state_filename!r}")
            state_filename = "voice_identity_state.json"

        file_lock = store.get("file_lock", True)
        if not isinstance(file_lock, bool):
            issues.append(f"{source}: store.file_lock must be a boolean, got {file_lock!r}")
            file_lock = True

        config = cls(
            persistence_path=persistence_path,
            state_filename=state_filename,
            file_lock=file_lock,
            lock_timeout_sec=_pos_float(store.get("lock_timeout_sec", 5.0), "store.lock_timeout_sec"),
            flush_debounce_sec=_pos_float(store.get("flush_debounce_sec", 2.0), "store.flush_debounce_sec"),
            drift_history_window=_pos_int(history.get("drift_window", 100), "history.drift_window"),
            lucidity_history_window=_pos_int(history.get("lucidity_window", 100), "history.lucidity_window"),
            evolution_summary_cap=_pos_int(evolution.get("summary_cap", 20), "evolution.summary_cap"),
            formation_rate_window_hours=_pos_float(
                formation.get("window_hours", 24.0), "formation_rate.window_hours"
            ),
        )
        if issues:
            raise VoiceConfigError(issues)
        return config


@dataclass(frozen=True)
class ObserveLucidityHook:
    """Contract of the dream-cycle lucidity hook (task 5.0.2).

    ``identity.dream_phase4.Phase4DreamIntegration._feed_voice_safety_monitor``
    duck-types ``observe_lucidity`` via ``getattr``; the Phase 5
    VoiceSafetyMonitor must implement exactly this signature and never raise
    into the dream cycle (fail-soft, G1 §3).
    """

    name: str = "observe_lucidity"
    signature: str = (
        "observe_lucidity(voice_id: str, markers: dict[str, Any], "
        "stress_event: dict[str, Any]) -> VoiceSafetyReport"
    )
    call_site: str = "identity.dream_phase4.Phase4DreamIntegration._feed_voice_safety_monitor"
    fail_soft: bool = True
    expected_marker_keys: tuple[str, ...] = (
        "lucidity_score",
        "cosine_distance",
        "magnitude_change",
        "current_magnitude",
        "baseline_magnitude",
        "voices_lost_control",
        "tonality_breaks",
        "authorship_restored",
    )


@dataclass(frozen=True)
class VoiceSafetyConfig:
    """VoiceSafetyMonitor configuration (task 5.0.2, frozen).

    Mirrors ``coupling_architecture.voice_safety_check``: duration warning at
    80% of max, 5-minute stuck-voice grace period, 15-minute absolute cap,
    lucidity bands ALARM < 0.5 / WARNING < 0.7, and the 7-entry
    VOICE_TONALITY_RULES table (6 canonical voices + extensible default).
    """

    warning_threshold_pct: float = 0.8
    stuck_voice_grace_min: int = 5
    max_voice_duration_min: int = 15
    lucidity_alarm_below: float = 0.5
    lucidity_warning_below: float = 0.7
    tonality_rules: dict[str, dict[str, Any]] = field(default_factory=dict)
    observe_lucidity: ObserveLucidityHook = field(default_factory=ObserveLucidityHook)

    def rule_for(self, voice_id: str) -> dict[str, Any]:
        """Tonality rule for a voice, falling back to the ``default`` rule."""
        rules = self.tonality_rules
        if voice_id in rules:
            return rules[voice_id]
        return rules.get(DEFAULT_TONALITY_RULE_KEY, {})

    @classmethod
    def from_mapping(cls, data: dict[str, Any], *, source: str = "<mapping>") -> VoiceSafetyConfig:
        """Build a validated frozen config from a parsed voice_safety.yaml.

        Raises:
            VoiceConfigError: Aggregating every structural/range problem.
        """
        issues: list[str] = []
        safety = _section(data, "safety")
        lucidity = _section(data, "lucidity")

        if not safety and not lucidity and "tonality_rules" not in data:
            issues.append(f"{source}: missing 'safety'/'lucidity'/'tonality_rules' sections")

        def _unit_float(value: Any, label: str, default: float) -> float:
            if isinstance(value, (int, float)) and not isinstance(value, bool) and 0.0 < float(value) <= 1.0:
                return float(value)
            issues.append(f"{source}: {label} must be in (0, 1], got {value!r}")
            return default

        def _nonneg_int(value: Any, label: str, default: int) -> int:
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                return value
            issues.append(f"{source}: {label} must be a non-negative integer, got {value!r}")
            return default

        warning_threshold_pct = _unit_float(safety.get("warning_threshold_pct", 0.8), "safety.warning_threshold_pct", 0.8)
        stuck_voice_grace_min = _nonneg_int(safety.get("stuck_voice_grace_min", 5), "safety.stuck_voice_grace_min", 5)
        max_voice_duration_min = safety.get("max_voice_duration_min", 15)
        if not isinstance(max_voice_duration_min, int) or isinstance(max_voice_duration_min, bool) or max_voice_duration_min < 1:
            issues.append(
                f"{source}: safety.max_voice_duration_min must be an integer >= 1, got {max_voice_duration_min!r}"
            )
            max_voice_duration_min = 15

        alarm = _unit_float(lucidity.get("alarm_below", 0.5), "lucidity.alarm_below", 0.5)
        warning = _unit_float(lucidity.get("warning_below", 0.7), "lucidity.warning_below", 0.7)
        if alarm >= warning:
            issues.append(
                f"{source}: lucidity.alarm_below ({alarm}) must be < lucidity.warning_below ({warning})"
            )

        # -- tonality rules -------------------------------------------------
        raw_rules = data.get("tonality_rules")
        rules: dict[str, dict[str, Any]] = {}
        if not isinstance(raw_rules, dict) or not raw_rules:
            issues.append(f"{source}: tonality_rules must be a non-empty mapping")
        else:
            for name, rule in raw_rules.items():
                if not isinstance(name, str) or not name:
                    issues.append(f"{source}: tonality rule keys must be non-empty strings, got {name!r}")
                    continue
                if not isinstance(rule, dict):
                    issues.append(f"{source}: tonality_rules.{name} must be a mapping")
                    continue
                for tone_key in ("forbidden_tones", "expected_tones"):
                    tones = rule.get(tone_key)
                    if not isinstance(tones, list) or not all(isinstance(t, str) for t in tones):
                        issues.append(f"{source}: tonality_rules.{name}.{tone_key} must be a list of strings")
                max_dur = rule.get("max_duration_min")
                if not isinstance(max_dur, int) or isinstance(max_dur, bool) or max_dur < 1:
                    issues.append(
                        f"{source}: tonality_rules.{name}.max_duration_min must be an integer >= 1, got {max_dur!r}"
                    )
                rules[name] = {
                    "forbidden_tones": list(rule.get("forbidden_tones") or []),
                    "expected_tones": list(rule.get("expected_tones") or []),
                    "max_duration_min": max_dur if isinstance(max_dur, int) and max_dur >= 1 else 10,
                }
            for voice in CANONICAL_VOICES:
                if voice not in rules:
                    issues.append(f"{source}: tonality_rules missing canonical voice '{voice}'")
                elif not rules[voice]["forbidden_tones"] or not rules[voice]["expected_tones"]:
                    issues.append(
                        f"{source}: tonality_rules.{voice} must declare non-empty forbidden_tones and expected_tones"
                    )
            if DEFAULT_TONALITY_RULE_KEY not in rules:
                issues.append(
                    f"{source}: tonality_rules missing the extensible '{DEFAULT_TONALITY_RULE_KEY}' fallback rule"
                )

        # -- observe_lucidity hook ------------------------------------------
        hook_raw = data.get("observe_lucidity_hook")
        hook = ObserveLucidityHook()
        if hook_raw is not None:
            if not isinstance(hook_raw, dict):
                issues.append(f"{source}: observe_lucidity_hook must be a mapping")
            else:
                name = hook_raw.get("name", hook.name)
                if name != hook.name:
                    issues.append(
                        f"{source}: observe_lucidity_hook.name must be '{hook.name}', got {name!r}"
                    )
                signature = hook_raw.get("signature", hook.signature)
                if not isinstance(signature, str) or hook.name not in signature:
                    issues.append(
                        f"{source}: observe_lucidity_hook.signature must mention '{hook.name}', got {signature!r}"
                    )
                    signature = hook.signature
                fail_soft = hook_raw.get("fail_soft", True)
                if not isinstance(fail_soft, bool):
                    issues.append(f"{source}: observe_lucidity_hook.fail_soft must be a boolean, got {fail_soft!r}")
                    fail_soft = True
                marker_keys = hook_raw.get("expected_marker_keys", hook.expected_marker_keys)
                if not isinstance(marker_keys, list) or not all(isinstance(k, str) for k in marker_keys):
                    issues.append(f"{source}: observe_lucidity_hook.expected_marker_keys must be a list of strings")
                    marker_keys = list(hook.expected_marker_keys)
                elif "lucidity_score" not in marker_keys:
                    issues.append(
                        f"{source}: observe_lucidity_hook.expected_marker_keys must include 'lucidity_score'"
                    )
                call_site = hook_raw.get("call_site", hook.call_site)
                if not isinstance(call_site, str) or not call_site:
                    issues.append(f"{source}: observe_lucidity_hook.call_site must be a non-empty string")
                    call_site = hook.call_site
                hook = ObserveLucidityHook(
                    name=hook.name,
                    signature=" ".join(str(signature).split()),
                    call_site=call_site,
                    fail_soft=fail_soft,
                    expected_marker_keys=tuple(marker_keys),
                )

        config = cls(
            warning_threshold_pct=warning_threshold_pct,
            stuck_voice_grace_min=stuck_voice_grace_min,
            max_voice_duration_min=max_voice_duration_min,
            lucidity_alarm_below=alarm,
            lucidity_warning_below=warning,
            tonality_rules=rules,
            observe_lucidity=hook,
        )
        if issues:
            raise VoiceConfigError(issues)
        return config


def _read_yaml(path: Path, label: str, issues: list[str]) -> dict[str, Any] | None:
    """Read a YAML file, appending to ``issues`` instead of raising."""
    try:
        if not path.exists():
            issues.append(f"{label} config not found: {path}")
            return None
        with path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        if not isinstance(data, dict):
            issues.append(f"{label} config must be a mapping: {path}")
            return None
        return data
    except yaml.YAMLError as exc:
        issues.append(f"{label} config parse error ({path}): {exc}")
        return None
    except OSError as exc:
        issues.append(f"{label} config unreadable ({path}): {exc}")
        return None


def load_voice_identity_config(path: Path | None = None) -> VoiceIdentityStoreConfig:
    """Load and validate ``voice_identity.yaml`` (task 5.0.1).

    Raises:
        VoiceConfigError: If the file is missing, unparseable or invalid.
    """
    issues: list[str] = []
    data = _read_yaml(path or VOICE_IDENTITY_YAML, "voice_identity", issues)
    if data is None:
        raise VoiceConfigError(issues)
    return VoiceIdentityStoreConfig.from_mapping(data, source=str(path or VOICE_IDENTITY_YAML))


def load_voice_safety_config(path: Path | None = None) -> VoiceSafetyConfig:
    """Load and validate ``voice_safety.yaml`` (task 5.0.2).

    Raises:
        VoiceConfigError: If the file is missing, unparseable or invalid.
    """
    issues: list[str] = []
    data = _read_yaml(path or VOICE_SAFETY_YAML, "voice_safety", issues)
    if data is None:
        raise VoiceConfigError(issues)
    return VoiceSafetyConfig.from_mapping(data, source=str(path or VOICE_SAFETY_YAML))


def validate_voice_configs(
    identity_path: Path | None = None, safety_path: Path | None = None
) -> dict[str, Any]:
    """Validate both Phase 5 voice configs at startup (task 5.0.4).

    Returns ``{"voice_identity": ..., "voice_safety": ...}`` raw mappings on
    success; raises :class:`VoiceConfigError` aggregating every issue across
    both files.
    """
    issues: list[str] = []
    loaded: dict[str, Any] = {}

    identity_data = _read_yaml(identity_path or VOICE_IDENTITY_YAML, "voice_identity", issues)
    if identity_data is not None:
        loaded["voice_identity"] = identity_data
        try:
            VoiceIdentityStoreConfig.from_mapping(
                identity_data, source=str(identity_path or VOICE_IDENTITY_YAML)
            )
        except VoiceConfigError as exc:
            issues.extend(exc.issues)

    safety_data = _read_yaml(safety_path or VOICE_SAFETY_YAML, "voice_safety", issues)
    if safety_data is not None:
        loaded["voice_safety"] = safety_data
        try:
            VoiceSafetyConfig.from_mapping(
                safety_data, source=str(safety_path or VOICE_SAFETY_YAML)
            )
        except VoiceConfigError as exc:
            issues.extend(exc.issues)

    if issues:
        raise VoiceConfigError(issues)
    return loaded
