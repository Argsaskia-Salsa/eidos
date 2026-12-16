"""Phase 5.9.2 — VoiceSafetyMonitor + StressDetector integration E2E (G5 gate).

The full voice-safety loop with REAL components across services:

    SOULManager signature drift
      → CouplingStressDetector A_A event (voice-attributed, 5.5)
      → Phase4DreamIntegration.feed_stress_flow (5.3.3)
      → VoiceSafetyMonitor.on_stress_detected (active voices tracked)
      → stuck-voice detection (check_stuck_voices)
      → DreamCycle lucidity check (measure_lucidity → observe_lucidity)

Run under plain pytest (no pytest-cov on this toolchain).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import ClassVar

import numpy as np
import pytest
from autonomy_core.config import AutonomyConfig
from autonomy_core.stress import CouplingStressDetector

# Cross-service imports (shared repo venv; same precedent as
# services/autonomy-core/tests/integration/test_phase5_stress_voice_profiles.py).
from identity.dream_phase4 import Phase4DreamIntegration
from identity.soul_manager import SOULManager
from identity.voice_identity import VoiceIdentityStore
from identity.voice_safety import (
    SafetyLevel,
    SafetyViolationType,
    VoiceSafetyMonitor,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
STRESS_CONFIG_PATH = REPO_ROOT / "services" / "autonomy-core" / "config" / "stress_detector.yaml"


@pytest.fixture
def repo_config() -> AutonomyConfig:
    """AutonomyConfig pointed at the REAL repo stress_detector.yaml."""
    return AutonomyConfig(stress_detector_path=STRESS_CONFIG_PATH)


def orthogonal_signature(dim: int) -> np.ndarray:
    """A signature vector orthogonal-ish to the all-ones baseline."""
    vec = np.zeros(dim, dtype=np.float64)
    vec[0] = 1.0
    return vec


def make_real_soul(tmp_path: Path, voice_id: str = "erika") -> SOULManager:
    return SOULManager(
        soul_path=tmp_path / "SOUL.md",
        state_path=tmp_path / "soul_state.json",
        voice_id=voice_id,
    )


def make_detector(
    tmp_path: Path,
    config: AutonomyConfig | None = None,
    soul_manager=None,
    voice_id: str = "erika",
) -> CouplingStressDetector:
    return CouplingStressDetector(
        config,
        soul_manager=soul_manager,
        events_path=tmp_path / "stress_events.jsonl",
        voice_id=voice_id,
    )


# ---------------------------------------------------------------------------
# 5.9.2 — stress → attribution → tracking → stuck → lucidity
# ---------------------------------------------------------------------------


class TestVoiceSafetyLoopE2E:
    def test_stress_attribution_to_stuck_voice_detection(
        self, tmp_path, repo_config
    ):
        """Drift → attributed A_A event → monitor tracks → stuck detected."""
        soul = make_real_soul(tmp_path)
        soul.load()
        monitor = VoiceSafetyMonitor(
            identity_store=VoiceIdentityStore(identity_dir=tmp_path / "identity")
        )
        detector = make_detector(tmp_path, config=repo_config, soul_manager=soul)
        integration = Phase4DreamIntegration(
            soul_manager=soul,
            voice_safety_monitor=monitor,
            stress_detector=detector,
        )

        # (1) Identity stress originates in SOULManager signature drift.
        soul.set_signature(orthogonal_signature(soul.signature_dim))
        distance = float(soul.measure_signature_drift()["cosine_distance"])
        assert distance > 0.05

        # (2) Detector sees it on A_A and emits a voice-attributed event.
        report = detector.evaluate(persist=False)
        assert report["active"]["A_A"]
        assert report["events"][0]["voice_id"] == "erika"

        # (3) feed_stress_flow attributes the voice to the monitor (5.3.3).
        summary = integration.feed_stress_flow(detector=detector)
        assert "erika" in summary["attributed_voices"]
        assert "erika" in monitor.active_voices

        # (4) Stuck-voice detection: high stress at start, current stress low,
        #     grace period elapsed → CRITICAL STUCK_VOICE violation.
        record = monitor.active_voices["erika"]
        record.stress_signal_at_start = 0.8
        grace = timedelta(minutes=monitor.config.stuck_voice_grace_min + 5)
        record.started_at = datetime.now(UTC) - grace
        record.stress_resolved_at = datetime.now(UTC) - grace
        stuck_report = monitor.check_stuck_voices(current_stress_level=0.1)
        stuck = [
            v
            for v in stuck_report.violations
            if v.violation_type == SafetyViolationType.STUCK_VOICE
        ]
        assert stuck, "stuck voice not detected"
        assert stuck[0].severity == SafetyLevel.CRITICAL
        assert stuck[0].voice.value == "erika"

        # (5) Lucidity check after dream: measure_lucidity feeds the monitor's
        #     observe_lucidity hook and the verdict is captured (4.16.2/5.3.2).
        lucidity = integration.measure_lucidity(voice_id="erika")
        assert lucidity["monitor_fed"] is True
        assert lucidity["markers"]["cosine_distance"] == pytest.approx(distance)
        assert integration._last_lucidity_report is not None

        # (6) Loop closes: drift still resident → A_A channel remains stressed.
        levels = detector.compute_channel_levels()
        thresholds = detector.effective_thresholds()
        assert levels["A_A"] >= thresholds["A_A"]

    def test_lucidity_report_flows_into_dream_outcome(self, tmp_path, repo_config):
        """A stress-fed monitor produces a non-empty safety verdict for the cycle."""
        soul = make_real_soul(tmp_path)
        soul.load()
        monitor = VoiceSafetyMonitor()
        detector = make_detector(tmp_path, config=repo_config, soul_manager=soul)
        integration = Phase4DreamIntegration(
            soul_manager=soul,
            voice_safety_monitor=monitor,
            stress_detector=detector,
        )

        soul.set_signature(orthogonal_signature(soul.signature_dim))
        detector.evaluate(persist=False)
        integration.feed_stress_flow(detector=detector)
        assert monitor.active_voices  # stress attribution landed

        lucidity = integration.measure_lucidity(voice_id="erika")
        verdict = integration.collect_safety_report(lucidity)
        assert verdict is not None
        # Duck-typed serialization (dream_phase4) yields a JSON-safe dict
        from identity.dream_phase4 import _serialize_safety_report

        serialized = _serialize_safety_report(verdict)
        assert isinstance(serialized, dict)
        assert serialized  # non-empty verdict once a voice was tracked

    def test_monitor_resolution_ends_stress_tracking(self, tmp_path, repo_config):
        """on_stress_resolved marks grace; resolution closes the loop safely."""
        soul = make_real_soul(tmp_path)
        soul.load()
        monitor = VoiceSafetyMonitor()
        detector = make_detector(tmp_path, config=repo_config, soul_manager=soul)
        integration = Phase4DreamIntegration(
            soul_manager=soul,
            voice_safety_monitor=monitor,
            stress_detector=detector,
        )

        soul.set_signature(orthogonal_signature(soul.signature_dim))
        detector.evaluate(persist=False)
        integration.feed_stress_flow(detector=detector)
        assert "erika" in monitor.active_voices

        resolved = monitor.on_stress_resolved(["erika"])
        record = monitor.active_voices["erika"]
        assert record.stress_resolved_at is not None
        assert resolved is not None  # report returned, never raises

    def test_failing_monitor_never_raises_into_integration(self, tmp_path, repo_config):
        """Fail-soft governance: monitor exceptions stay inside the integration."""

        class ExplodingMonitor:
            active_voices: ClassVar[dict] = {}

            def on_stress_detected(self, *args, **kwargs):
                raise RuntimeError("monitor exploded")

            def on_stress_resolved(self, *args, **kwargs):
                raise RuntimeError("monitor exploded")

            def observe_lucidity(self, *args, **kwargs):
                raise RuntimeError("monitor exploded")

        soul = make_real_soul(tmp_path)
        soul.load()
        detector = make_detector(tmp_path, config=repo_config, soul_manager=soul)
        integration = Phase4DreamIntegration(
            soul_manager=soul,
            voice_safety_monitor=ExplodingMonitor(),
            stress_detector=detector,
        )

        soul.set_signature(orthogonal_signature(soul.signature_dim))
        detector.evaluate(persist=False)
        # feed_stress_flow is fail-soft on monitor errors (5.3.3 contract)
        summary = integration.feed_stress_flow(detector=detector)
        assert isinstance(summary, dict)
        # measure_lucidity still completes; verdict collection degrades to None/empty
        lucidity = integration.measure_lucidity(voice_id="erika")
        assert lucidity["markers"]["lucidity_score"] >= 0.0