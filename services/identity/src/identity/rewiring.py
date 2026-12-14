"""
Rewiring Types — Measurable Topology Changes
Identity Service — Phase 5.1/5.2

Ported from coupling-architecture rewiring_controller.py.
Provides RewireProposal, RewireResult, RewiringMetrics dataclasses.
SOUL.md config loading for per-voice rewiring parameters.
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from eidos_shared.types import CouplingType, Voice

# Voice -> SOUL.md filename mapping
_VOICE_TO_SOUL_FILE = {
    Voice.TATSUYA: "tatsuya-shiba-soul.md",
    Voice.MIYUKI: "miyuki-shiba-soul.md",
    Voice.ERIKA: "erika-shiba-soul.md",
    Voice.MIKIHIKO: "mikihiko-shiba-soul.md",
    Voice.PIXIE: "pixie-shiba-soul.md",
    Voice.MAYUMI: "mayumi-shiba-soul.md",
}

# Possible locations for SOUL.md files
_SOUL_SEARCH_PATHS = [
    Path.home() / ".hermes" / "wiki" / "entities",
    Path("/home/erika/wiki/entities"),
    Path("/home/erika/.hermes/wiki/entities"),
]


@dataclass
class RewiringConfig:
    """Per-voice rewiring configuration loaded from SOUL.md."""

    enabled: bool = True
    trigger_threshold: float = 0.4
    prers_gate: str = "PRER-10"
    prers_gate_threshold: float = 0.5
    max_hops_per_cycle: int = 1
    stability_window: int = 5
    rollback_on_drift: bool = True
    rollback_threshold: float = 0.15
    allowed_couplings: list[CouplingType] = field(default_factory=list)
    forbidden_couplings: list[CouplingType] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "enabled": self.enabled,
            "trigger_threshold": self.trigger_threshold,
            "prers_gate": self.prers_gate,
            "prers_gate_threshold": self.prers_gate_threshold,
            "max_hops_per_cycle": self.max_hops_per_cycle,
            "stability_window": self.stability_window,
            "rollback_on_drift": self.rollback_on_drift,
            "rollback_threshold": self.rollback_threshold,
            "allowed_couplings": [c.value for c in self.allowed_couplings],
            "forbidden_couplings": [c.value for c in self.forbidden_couplings],
        }


def _find_soul_file(voice: Voice) -> Path | None:
    """Find the SOUL.md file for a given voice."""
    filename = _VOICE_TO_SOUL_FILE.get(voice)
    if not filename:
        return None

    for base_path in _SOUL_SEARCH_PATHS:
        candidate = base_path / filename
        if candidate.exists():
            return candidate
    return None


def _parse_yaml_frontmatter(content: str) -> dict[str, Any] | None:
    """Extract YAML frontmatter from --- delimited block."""
    match = re.match(r"^---\n(.*?)\n---", content, re.DOTALL)
    if match:
        try:
            return yaml.safe_load(match.group(1))
        except yaml.YAMLError:
            pass
    return None


def _parse_inline_yaml_blocks(content: str) -> list[dict[str, Any]]:
    """Extract YAML from ```yaml code blocks."""
    blocks = []
    pattern = r"```yaml\n(.*?)\n```"
    for match in re.finditer(pattern, content, re.DOTALL):
        try:
            parsed = yaml.safe_load(match.group(1))
            if isinstance(parsed, dict):
                blocks.append(parsed)
        except yaml.YAMLError:
            pass
    return blocks


def _extract_rewiring_config(soul_file: Path) -> RewiringConfig:
    """Extract rewiring configuration from a SOUL.md file."""
    config = RewiringConfig()  # Start with defaults

    try:
        content = soul_file.read_text(encoding="utf-8")
    except Exception:
        return config

    # Check YAML frontmatter for rewiring section
    frontmatter = _parse_yaml_frontmatter(content)
    if frontmatter and "rewiring" in frontmatter:
        _apply_rewiring_dict(config, frontmatter["rewiring"])

    # Check inline YAML blocks for rewiring section
    for block in _parse_inline_yaml_blocks(content):
        if "rewiring" in block:
            _apply_rewiring_dict(config, block["rewiring"])

    return config


def _apply_rewiring_dict(config: RewiringConfig, data: dict[str, Any]) -> None:
    """Apply rewiring configuration from a parsed YAML dict."""
    if not isinstance(data, dict):
        return

    # Simple fields
    if "enabled" in data:
        config.enabled = bool(data["enabled"])
    if "trigger_threshold" in data:
        config.trigger_threshold = float(data["trigger_threshold"])
    if "prers_gate" in data:
        config.prers_gate = str(data["prers_gate"])
    if "prers_gate_threshold" in data:
        config.prers_gate_threshold = float(data["prers_gate_threshold"])
    if "max_hops_per_cycle" in data:
        config.max_hops_per_cycle = int(data["max_hops_per_cycle"])
    if "stability_window" in data:
        config.stability_window = int(data["stability_window"])
    if "rollback_on_drift" in data:
        config.rollback_on_drift = bool(data["rollback_on_drift"])
    if "rollback_threshold" in data:
        config.rollback_threshold = float(data["rollback_threshold"])

    # Coupling type lists
    if "allowed_couplings" in data and isinstance(data["allowed_couplings"], list):
        config.allowed_couplings = [
            CouplingType(c) for c in data["allowed_couplings"]
            if c in CouplingType._value2member_map_
        ]
    if "forbidden_couplings" in data and isinstance(data["forbidden_couplings"], list):
        config.forbidden_couplings = [
            CouplingType(c) for c in data["forbidden_couplings"]
            if c in CouplingType._value2member_map_
        ]


# Coupling type -> relevant PRER numbers (1-11) for alignment scoring
_COUPLING_PRER_ALIGNMENT: dict[CouplingType, list[int]] = {
    CouplingType.STRATEGIC_A_W: [7, 8, 9, 11],
    CouplingType.TACTICAL_A_W: [1, 3, 4, 5],
    CouplingType.ETHICAL_A_O: [2, 6],
    CouplingType.PATTERN_A_W: [8, 10, 11],
    CouplingType.EXPLORATORY_A_W: [9, 10, 11],
    # INTRINSIC_A_A and TACTICAL_A_A have no specific PRER alignment defined
    # They will score 0 if not in allowed_couplings
}


def _select_alternative_coupling(
    voice: Voice,
    current_coupling: CouplingType,
    prers_profile: dict[str, float],
    config: RewiringConfig,
) -> CouplingType | None:
    """
    Select the best alternative coupling based on PRERS alignment.

    Args:
        voice: The voice requesting a coupling change
        current_coupling: The currently active coupling type
        prers_profile: Dict mapping PRER dimension keys to scores (0-1).
                       Accepts keys like "PRER-1", "PRER-1_objectness", or "PRER-1_Objectness".
        config: RewiringConfig for this voice containing allowed/forbidden couplings

    Returns:
        The best alternative CouplingType, or None if no valid alternative exists.
    """
    # Build the set of candidate couplings from allowed_couplings
    # If allowed_couplings is empty, consider all couplings except forbidden
    if config.allowed_couplings:
        candidates = set(config.allowed_couplings)
    else:
        candidates = set(CouplingType)

    # Exclude current coupling and forbidden couplings
    candidates.discard(current_coupling)
    for forbidden in config.forbidden_couplings:
        candidates.discard(forbidden)

    if not candidates:
        return None

    # Helper to extract PRER score from profile with flexible key matching
    def _get_prer_score(prer_num: int) -> float:
        # Try multiple key formats
        keys_to_try = [
            f"PRER-{prer_num}",           # Short form: "PRER-1"
            f"PRER-{prer_num}_objectness" if prer_num == 1 else None,
            f"PRER-{prer_num}_agentness" if prer_num == 2 else None,
            f"PRER-{prer_num}_geometry" if prer_num == 3 else None,
            f"PRER-{prer_num}_topology" if prer_num == 4 else None,
            f"PRER-{prer_num}_numbers" if prer_num == 5 else None,
            f"PRER-{prer_num}_social" if prer_num == 6 else None,
            f"PRER-{prer_num}_compositionality" if prer_num == 7 else None,
            f"PRER-{prer_num}_abstraction" if prer_num == 8 else None,
            f"PRER-{prer_num}_causal" if prer_num == 9 else None,
            f"PRER-{prer_num}_meta_learning" if prer_num == 10 else None,
            f"PRER-{prer_num}_reflexivity" if prer_num == 11 else None,
        ]
        # Filter None values
        keys_to_try = [k for k in keys_to_try if k is not None]

        # Also try case-insensitive match for full enum values
        for key in prers_profile:
            key_lower = key.lower()
            for try_key in keys_to_try:
                if try_key.lower() == key_lower:
                    return float(prers_profile[key])

        # Try direct match on short form
        short_key = f"PRER-{prer_num}"
        if short_key in prers_profile:
            return float(prers_profile[short_key])

        return 0.0

    # Score each candidate
    best_coupling: CouplingType | None = None
    best_score = -1.0

    for candidate in candidates:
        prer_nums = _COUPLING_PRER_ALIGNMENT.get(candidate, [])
        if not prer_nums:
            # No PRER alignment defined for this coupling type
            continue

        scores = [_get_prer_score(n) for n in prer_nums]
        if not scores:
            continue

        avg_score = sum(scores) / len(scores)

        if avg_score > best_score:
            best_score = avg_score
            best_coupling = candidate

    return best_coupling


# Module-level cache for loaded configs
_CONFIG_CACHE: dict[Voice, RewiringConfig] = {}
_CONFIGS_LOADED = False

# Track rewires per voice per cycle: voice -> {cycle: count}
_REWIRE_HISTORY: dict[Voice, dict[int, int]] = {}

# Track coupling history for stability checks: voice -> list of (cycle, coupling)
_COUPLING_HISTORY: dict[Voice, list[tuple[int, CouplingType]]] = {}

# In-memory voice -> current coupling mapping
VOICE_TO_COUPLING: dict[Voice, CouplingType] = {}


def _mayumi_approve_rewire(proposal: RewireProposal) -> bool:
    """
    Mayumi (Coordinator_A_A) meta-review for low-confidence rewire proposals.

    Triggered when proposal.confidence < 0.85.
    Uses Mayumi's weighted scoring formula with Mayumi's fixed PRER profile:
    - PRER-11 (Reflexivity): 0.95
    - PRER-10 (Meta-Learning): 0.85
    - PRER-7 (Compositionality): 0.85
    - PRER-9 (Causal): 0.90

    Formula:
    - 0.35 * PRER-11 * prers_gate_score
    - 0.25 * PRER-10 * confidence
    - 0.20 * PRER-7 * (1 - trigger_error)
    - 0.20 * PRER-9 * confidence

    Safety rules (hard constraints):
    - Never approve rewiring AWAY from ethical_A_O
    - Always approve rewiring TOWARD ethical_A_O

    Threshold: 0.70

    Args:
        proposal: The RewireProposal to review (contains voice, couplings, PRERS, confidence, etc.)

    Returns:
        True if approved, False if rejected
    """
    confidence = proposal.confidence

    # Mayumi gate only required for low confidence
    if confidence >= 0.85:
        return True  # Not required = implicitly approved

    # Mayumi's fixed PRER profile (from StressDetector)
    # These are constants representing Mayumi's cognitive strengths
    MAYUMI_PRER_11 = 0.95  # Reflexivity
    MAYUMI_PRER_10 = 0.85  # Meta-Learning
    MAYUMI_PRER_7 = 0.85   # Compositionality
    MAYUMI_PRER_9 = 0.90   # Causal

    prers_gate = proposal.prers_gate_score
    trigger_error = proposal.trigger_error
    confidence = proposal.confidence

    # Normalize coupling values for comparison
    current_is_ethical = _coupling_key(proposal.current_coupling) == "ethical_A_O"
    proposed_is_ethical = _coupling_key(proposal.proposed_coupling) == "ethical_A_O"

    # Safety: Never approve away from ethical_A_O
    if current_is_ethical and not proposed_is_ethical:
        return False

    # Safety: Always approve toward ethical_A_O
    if not current_is_ethical and proposed_is_ethical:
        return True

    # Mayumi's weighted scoring formula using HER fixed PRER profile
    mayumi_score = (
        0.35 * MAYUMI_PRER_11 * prers_gate
        + 0.25 * MAYUMI_PRER_10 * confidence
        + 0.20 * MAYUMI_PRER_7 * (1.0 - trigger_error)
        + 0.20 * MAYUMI_PRER_9 * confidence
    )

    # Threshold: 0.70
    return mayumi_score >= 0.70


def _coupling_key(coupling: Any) -> str:
    """Normalize a coupling value to its string key."""
    if isinstance(coupling, str):
        return coupling
    value = getattr(coupling, "value", coupling)
    return str(value)


def _update_soul_coupling(soul_file: Path, new_coupling: CouplingType) -> bool:
    """
    Update the coupling signature in a SOUL.md file.

    Finds current coupling type (regex: r"(\\w+_A_[WO]):") and replaces with new coupling.
    Also updates the '### Primary: X' header format.

    Returns True on success, False on failure.
    """
    try:
        content = soul_file.read_text(encoding="utf-8")
    except Exception as e:
        print(f"Failed to read SOUL.md {soul_file}: {e}")
        return False

    original_content = content

    # Pattern 1: YAML key format (e.g., "tactical_A_W:")
    pattern1 = re.compile(r"(\w+_A_[WO]):")
    match1 = pattern1.search(content)
    if match1:
        content = pattern1.sub(f"{new_coupling.value}:", content, count=1)
    else:
        # Pattern 2: Header format (e.g., "### Primary: tactical_A_W")
        pattern2 = re.compile(r"(### Primary:\s*)(\w+_A_[WO])")
        match2 = pattern2.search(content)
        if match2:
            content = pattern2.sub(rf"\1{new_coupling.value}", content, count=1)
        else:
            # Pattern 3: In yaml block under "Primary:"
            pattern3 = re.compile(r"(Primary:\s*)(\w+_A_[WO])")
            match3 = pattern3.search(content)
            if match3:
                content = pattern3.sub(rf"\1{new_coupling.value}", content, count=1)
            else:
                print(f"Could not find coupling signature in {soul_file}")
                return False

    # Verify something changed
    if content == original_content:
        print(f"No change made to {soul_file}")
        return False

    try:
        soul_file.write_text(content, encoding="utf-8")
        return True
    except Exception as e:
        print(f"Failed to write SOUL.md {soul_file}: {e}")
        return False


def _load_configs() -> dict[Voice, RewiringConfig]:
    """Load all voice configs from SOUL.md files."""
    global _CONFIGS_LOADED, _CONFIG_CACHE

    if _CONFIGS_LOADED:
        return _CONFIG_CACHE

    for voice in Voice:
        soul_file = _find_soul_file(voice)
        if soul_file:
            _CONFIG_CACHE[voice] = _extract_rewiring_config(soul_file)
        else:
            _CONFIG_CACHE[voice] = RewiringConfig()  # Defaults

    _CONFIGS_LOADED = True
    return _CONFIG_CACHE


def _get_config(voice: Voice) -> RewiringConfig:
    """Get rewiring config for a specific voice, loading if necessary."""
    if not _CONFIGS_LOADED:
        _load_configs()
    return _CONFIG_CACHE.get(voice, RewiringConfig())


@dataclass
class RewireProposal:
    """A proposed topology change for a voice."""

    voice: Voice
    current_coupling: CouplingType
    proposed_coupling: CouplingType
    trigger_error: float
    prers_gate_score: float
    confidence: float
    rationale: str
    prers_profile: dict[str, float] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {
            "voice": self.voice.value,
            "current_coupling": self.current_coupling.value,
            "proposed_coupling": self.proposed_coupling.value,
            "trigger_error": self.trigger_error,
            "prers_gate_score": self.prers_gate_score,
            "confidence": self.confidence,
            "rationale": self.rationale,
            "prers_profile": self.prers_profile,
            "timestamp": self.timestamp,
        }


@dataclass
class RewireResult:
    """Result of applying a rewire."""

    success: bool
    proposal: RewireProposal | None
    message: str
    previous_coupling: CouplingType
    new_coupling: CouplingType
    rolled_back: bool = False
    rollback_reason: str | None = None


@dataclass
class RewiringMetrics:
    """Accumulated rewiring metrics."""

    total_proposals: int = 0
    applied_rewires: int = 0
    rejected_proposals: int = 0
    rollbacks: int = 0
    stability_checks_passed: int = 0
    stability_checks_failed: int = 0
    last_rewire_cycle: int = -1
    last_rewire_timestamp: float = 0.0

    def to_dict(self) -> dict:
        return {
            "total_proposals": self.total_proposals,
            "applied_rewires": self.applied_rewires,
            "rejected_proposals": self.rejected_proposals,
            "rollbacks": self.rollbacks,
            "stability_checks_passed": self.stability_checks_passed,
            "stability_checks_failed": self.stability_checks_failed,
            "last_rewire_cycle": self.last_rewire_cycle,
            "last_rewire_timestamp": self.last_rewire_timestamp,
            "rewiring_success_rate": (
                self.applied_rewires / self.total_proposals
                if self.total_proposals > 0
                else 0.0
            ),
        }


# Module-level metrics instance
_METRICS: RewiringMetrics = RewiringMetrics()


def get_metrics() -> RewiringMetrics:
    """Get current rewiring metrics."""
    return _METRICS


def export_metrics(output_path: Path) -> None:
    """Export metrics to JSON file."""
    output_path = Path(output_path)
    output_path.write_text(json.dumps(_METRICS.to_dict(), indent=2))


def import_metrics(input_path: Path) -> None:
    """Import metrics from JSON file."""
    global _METRICS
    input_path = Path(input_path)
    data = json.loads(input_path.read_text())
    # Filter to only valid RewiringMetrics fields
    valid_fields = {k: v for k, v in data.items() if k in RewiringMetrics.__dataclass_fields__}
    _METRICS = RewiringMetrics(**valid_fields)


def _record_coupling(voice: Voice, cycle: int, coupling: CouplingType) -> None:
    """Record a coupling for a voice at a given cycle for stability tracking."""
    if voice not in _COUPLING_HISTORY:
        _COUPLING_HISTORY[voice] = []
    _COUPLING_HISTORY[voice].append((cycle, coupling))
    # Keep only recent history (stability_window + buffer)
    max_history = 20
    if len(_COUPLING_HISTORY[voice]) > max_history:
        _COUPLING_HISTORY[voice] = _COUPLING_HISTORY[voice][-max_history:]


def check_stability(voice: Voice, current_cycle: int, stability_window: int = 5) -> bool:
    """
    Check if a voice's coupling has been stable for the stability_window.

    Stability means the voice has maintained the same coupling type
    for the last `stability_window` completed cycles (current_cycle -
    stability_window to current_cycle - 1).
    """
    history = _COUPLING_HISTORY.get(voice, [])
    if not history:
        return True  # No history = stable by default

    # Get the most recent coupling (from the last completed cycle)
    current_coupling = history[-1][1]

    # Check the last `stability_window` completed cycles
    # These are cycles: current_cycle - stability_window, ..., current_cycle - 1
    min_cycle = current_cycle - stability_window
    max_cycle = current_cycle - 1

    # Count how many recent cycles have the same coupling
    stable_count = 0
    for cycle, coupling in reversed(history):
        if cycle < min_cycle:
            break  # Too old
        if cycle > max_cycle:
            continue  # Future cycle (shouldn't happen)
        if coupling == current_coupling:
            stable_count += 1
        else:
            break  # Broken stability chain

    # Stable if we've had the same coupling for the full window
    # (or all available cycles in the window if history is shorter)
    cycles_in_window = sum(1 for cycle, _ in history if min_cycle <= cycle <= max_cycle)
    required = min(stability_window, cycles_in_window)
    return stable_count >= required


def _calculate_confidence(
    trigger_error: float,
    prers_gate_score: float,
    stability_score: float,
    config: RewiringConfig,
) -> float:
    """
    Calculate confidence for a rewire proposal.

    Factors:
    - trigger_error: how far above threshold (normalized)
    - prers_gate_score: PRERS gate score (normalized)
    - stability_score: 1.0 if stable, 0.0 if not
    - config thresholds as normalization baselines
    """
    # Normalize trigger_error relative to threshold (cap at 2x threshold)
    trigger_norm = min(trigger_error / max(config.trigger_threshold, 0.001), 2.0) / 2.0

    # Normalize PRERS gate score relative to its threshold
    prers_norm = min(prers_gate_score / max(config.prers_gate_threshold, 0.001), 2.0) / 2.0

    # Stability is binary (0 or 1) but we use the passed score
    stability_norm = stability_score

    # Weighted combination
    confidence = (
        0.4 * trigger_norm +
        0.3 * prers_norm +
        0.3 * stability_norm
    )

    return max(0.0, min(1.0, confidence))


def _get_rewire_count(voice: Voice, cycle: int) -> int:
    """Get the number of rewires for a voice in a given cycle."""
    return _REWIRE_HISTORY.get(voice, {}).get(cycle, 0)


def _increment_rewire_count(voice: Voice, cycle: int) -> None:
    """Increment the rewire count for a voice in a given cycle."""
    if voice not in _REWIRE_HISTORY:
        _REWIRE_HISTORY[voice] = {}
    _REWIRE_HISTORY[voice][cycle] = _REWIRE_HISTORY[voice].get(cycle, 0) + 1


def propose_rewire(
    voice: Voice,
    current_coupling: CouplingType,
    trigger_error: float,
    prers_profile: dict[str, float],
    current_cycle: int,
) -> RewireProposal | None:
    """
    Propose a rewire for a voice if all conditions are met.

    Conditions:
    1. trigger_error > config.trigger_threshold (default 0.4)
    2. prers_profile[config.prers_gate] > config.prers_gate_threshold (default PRER-10 > 0.5)
    3. Voice hasn't rewired in current_cycle (max_hops_per_cycle = 1)
    4. Stability check: check_stability(voice, current_cycle, stability_window=5) -> True

    Returns RewireProposal if all conditions pass, None otherwise.
    """
    config = _get_config(voice)

    # Condition 0: rewiring enabled for this voice
    if not config.enabled:
        return None

    # Condition 1: trigger_error threshold (from config)
    trigger_threshold = config.trigger_threshold
    if trigger_error <= trigger_threshold:
        _METRICS.rejected_proposals += 1
        return None

    # Condition 2: PRERS gate (from config)
    prers_gate_key = config.prers_gate
    prers_gate_score = prers_profile.get(prers_gate_key, 0.0)
    prers_gate_threshold = config.prers_gate_threshold
    if prers_gate_score <= prers_gate_threshold:
        _METRICS.rejected_proposals += 1
        return None

    # Condition 3: Max hops per cycle (from config)
    max_hops = config.max_hops_per_cycle
    rewire_count = _get_rewire_count(voice, current_cycle)
    if rewire_count >= max_hops:
        _METRICS.rejected_proposals += 1
        return None

    # Condition 4: Stability check (window from config)
    stability_window = config.stability_window
    if not check_stability(voice, current_cycle, stability_window):
        _METRICS.stability_checks_failed += 1
        _METRICS.rejected_proposals += 1
        return None

    _METRICS.stability_checks_passed += 1

    # Select alternative coupling (uses PRERS alignment)
    proposed_coupling = _select_alternative_coupling(voice, current_coupling, prers_profile, config)
    if proposed_coupling is None:
        _METRICS.rejected_proposals += 1
        return None

    # Calculate confidence
    confidence = _calculate_confidence(
        trigger_error=trigger_error,
        prers_gate_score=prers_gate_score,
        stability_score=1.0,  # Passed stability check
        config=config,
    )

    # Build rationale
    rationale = (
        f"Voice {voice.value}: trigger_error={trigger_error:.3f} > {trigger_threshold}, "
        f"{prers_gate_key}={prers_gate_score:.3f} > {prers_gate_threshold}, "
        f"rewires_this_cycle={rewire_count}/{max_hops}, "
        f"stable_for_{stability_window}_cycles. "
        f"Proposing {current_coupling.value} -> {proposed_coupling.value}. "
        f"Confidence={confidence:.3f}"
    )

    # Update metrics
    _METRICS.total_proposals += 1

    # Create proposal
    proposal = RewireProposal(
        voice=voice,
        current_coupling=current_coupling,
        proposed_coupling=proposed_coupling,
        trigger_error=trigger_error,
        prers_gate_score=prers_gate_score,
        confidence=confidence,
        rationale=rationale,
        prers_profile=prers_profile,
    )

    return proposal


def apply_rewire(
    proposal: RewireProposal,
    prers_profile: dict[str, float],
    cycle: int | None = None,
) -> RewireResult:
    """
    Apply a rewire proposal to update in-memory state and SOUL.md.

    P2.3: For confidence < 0.85, call _mayumi_approve_rewire() — reject if not approved.
    Update VOICE_TO_COUPLING[voice] = new_coupling.
    Update SOUL.md via _update_soul_coupling().
    Return RewireResult with success, message, previous/new coupling.
    On SOUL.md failure: rollback VOICE_TO_COUPLING, return failure result.

    Args:
        proposal: The RewireProposal to apply (from propose_rewire())
        prers_profile: Current PRERS profile for the voice (for Mayumi review)

    Returns:
        RewireResult with success status and details
    """
    voice = proposal.voice
    previous_coupling = proposal.current_coupling
    new_coupling = proposal.proposed_coupling
    confidence = proposal.confidence

    # P2.3: Mayumi review for low confidence proposals
    if confidence < 0.85:
        approved = _mayumi_approve_rewire(proposal)
        if not approved:
            _METRICS.rejected_proposals += 1
            return RewireResult(
                success=False,
                proposal=proposal,
                message="Mayumi rejected rewire: score below threshold or safety violation",
                previous_coupling=previous_coupling,
                new_coupling=previous_coupling,
                rolled_back=False,
            )

    # Update in-memory mapping
    VOICE_TO_COUPLING[voice] = new_coupling

    # Update SOUL.md
    soul_file = _find_soul_file(voice)
    if soul_file is None:
        # Rollback in-memory change
        VOICE_TO_COUPLING[voice] = previous_coupling
        _METRICS.rollbacks += 1
        return RewireResult(
            success=False,
            proposal=proposal,
            message=f"SOUL.md not found for voice {voice.value}",
            previous_coupling=previous_coupling,
            new_coupling=previous_coupling,
            rolled_back=True,
            rollback_reason="SOUL.md not found",
        )

    if not _update_soul_coupling(soul_file, new_coupling):
        # Rollback in-memory change
        VOICE_TO_COUPLING[voice] = previous_coupling
        _METRICS.rollbacks += 1
        return RewireResult(
            success=False,
            proposal=proposal,
            message=f"Failed to update SOUL.md for voice {voice.value}",
            previous_coupling=previous_coupling,
            new_coupling=previous_coupling,
            rolled_back=True,
            rollback_reason="SOUL.md write failed",
        )

    # Track the rewire against the active cycle so max_hops_per_cycle is
    # enforced end-to-end. When cycle is provided, also record the new
    # coupling for stability/rollback history.
    if cycle is not None:
        _increment_rewire_count(voice, cycle)
        _record_coupling(voice, cycle, new_coupling)

    # Update metrics
    _METRICS.applied_rewires += 1
    _METRICS.last_rewire_timestamp = time.time()

    return RewireResult(
        success=True,
        proposal=proposal,
        message=(
            f"Successfully rewired {voice.value}: "
            f"{previous_coupling.value} -> {new_coupling.value}"
        ),
        previous_coupling=previous_coupling,
        new_coupling=new_coupling,
        rolled_back=False,
    )


def get_current_coupling(voice: Voice) -> CouplingType | None:
    """Get the current in-memory coupling for a voice."""
    return VOICE_TO_COUPLING.get(voice)


def check_drift_and_rollback(
    voice: Voice,
    drift: float,
    current_cycle: int | None = None,
) -> RewireResult:
    """
    Check if coupling drift exceeds threshold and rollback to most stable historical coupling.

    Args:
        voice: The voice to check for drift
        drift: The current drift value (0.0 to 1.0+)
        current_cycle: Optional current cycle number for recording

    Returns:
        RewireResult indicating whether rollback occurred
    """
    config = _get_config(voice)

    # Check if rollback on drift is enabled
    if not config.rollback_on_drift:
        return RewireResult(
            success=True,
            proposal=None,
            message=f"Rollback on drift disabled for {voice.value}",
            previous_coupling=VOICE_TO_COUPLING.get(voice, CouplingType.TACTICAL_A_W),
            new_coupling=VOICE_TO_COUPLING.get(voice, CouplingType.TACTICAL_A_W),
            rolled_back=False,
        )

    # Get rollback threshold from config (default 0.15)
    rollback_threshold = config.rollback_threshold

    # If drift <= threshold, no rollback needed
    if drift <= rollback_threshold:
        return RewireResult(
            success=True,
            proposal=None,
            message=(
                f"Drift {drift:.3f} <= threshold {rollback_threshold:.3f} "
                f"for {voice.value}, no rollback"
            ),
            previous_coupling=VOICE_TO_COUPLING.get(voice, CouplingType.TACTICAL_A_W),
            new_coupling=VOICE_TO_COUPLING.get(voice, CouplingType.TACTICAL_A_W),
            rolled_back=False,
        )

    # Get current coupling from VOICE_TO_COUPLING
    current_coupling = VOICE_TO_COUPLING.get(voice)
    if current_coupling is None:
        return RewireResult(
            success=False,
            proposal=None,
            message=f"No current coupling found for {voice.value}",
            previous_coupling=CouplingType.TACTICAL_A_W,
            new_coupling=CouplingType.TACTICAL_A_W,
            rolled_back=False,
            rollback_reason="No current coupling",
        )

    # Find most common historical coupling from _COUPLING_HISTORY (Counter)
    history = _COUPLING_HISTORY.get(voice, [])
    if not history:
        return RewireResult(
            success=False,
            proposal=None,
            message=f"No coupling history for {voice.value}, cannot determine stable coupling",
            previous_coupling=current_coupling,
            new_coupling=current_coupling,
            rolled_back=False,
            rollback_reason="No history",
        )

    # Count couplings in history using Counter
    coupling_counts = Counter(coupling for _, coupling in history)
    most_common_coupling, _ = coupling_counts.most_common(1)[0]

    # If most common is same as current, no rollback needed
    if most_common_coupling == current_coupling:
        return RewireResult(
            success=True,
            proposal=None,
            message=(
                f"Most common historical coupling ({most_common_coupling.value}) "
                f"matches current for {voice.value}, no rollback"
            ),
            previous_coupling=current_coupling,
            new_coupling=current_coupling,
            rolled_back=False,
        )

    # Rollback: update VOICE_TO_COUPLING to most common historical coupling
    VOICE_TO_COUPLING[voice] = most_common_coupling

    # Update SOUL.md
    soul_file = _find_soul_file(voice)
    if soul_file is None:
        # Rollback in-memory change
        VOICE_TO_COUPLING[voice] = current_coupling
        _METRICS.rollbacks += 1
        return RewireResult(
            success=False,
            proposal=None,
            message=f"SOUL.md not found for voice {voice.value}, rollback reverted",
            previous_coupling=current_coupling,
            new_coupling=current_coupling,
            rolled_back=True,
            rollback_reason="SOUL.md not found",
        )

    if not _update_soul_coupling(soul_file, most_common_coupling):
        # Rollback in-memory change
        VOICE_TO_COUPLING[voice] = current_coupling
        _METRICS.rollbacks += 1
        return RewireResult(
            success=False,
            proposal=None,
            message=f"Failed to update SOUL.md for voice {voice.value}, rollback reverted",
            previous_coupling=current_coupling,
            new_coupling=current_coupling,
            rolled_back=True,
            rollback_reason="SOUL.md write failed",
        )

    # Record the rolled-back coupling for stability tracking
    if current_cycle is not None:
        _record_coupling(voice, current_cycle, most_common_coupling)

    # Increment rollbacks metric
    _METRICS.rollbacks += 1

    return RewireResult(
        success=True,
        proposal=None,
        message=(
            f"Rolled back {voice.value} from {current_coupling.value} to "
            f"{most_common_coupling.value} (drift={drift:.3f} > "
            f"{rollback_threshold:.3f})"
        ),
        previous_coupling=current_coupling,
        new_coupling=most_common_coupling,
        rolled_back=True,
        rollback_reason=f"Drift {drift:.3f} exceeded threshold {rollback_threshold:.3f}",
    )
