"""Phase 5.5 — Stress Detector voice profiles: verify & extend (G3 gate).

Validates the Phase 5.5 acceptance criteria against REAL components:

* **5.5.1** voice profiles load from ``config/stress_detector.yaml``
  (Erika PRER-5 boost, threshold scales) via ``AutonomyConfig``.
* **5.5.2** ``StressSignal`` carries ``voice_id`` for VoiceSafetyMonitor
  attribution — ``evaluate()``/``detect()`` signal paths, StateVector
  roundtrip, and backward compatibility for legacy constructors/snapshots.
* **5.5.3** the A_A channel computes identity stress through the REAL
  ``SOULManager.measure_signature_drift()`` (not a stub).
* **5.5.4 / G3 full loop** — StressDetector → VoiceSafetyMonitor →
  DreamCycle lucidity → SOULManager drift → StressDetector A_A, wired with
  real ``SOULManager``, real ``VoiceSafetyMonitor`` and real
  ``Phase4DreamIntegration``.

Run under plain pytest (no pytest-cov on this toolchain).
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
from eidos_shared.types import CouplingType, StressSignal, StressSource

# Cross-service imports (shared repo venv; same precedent as
# test_phase1_e2e.py / test_phase4_counterfactual_mayumi_integration.py).
from identity.dream_phase4 import Phase4DreamIntegration
from identity.soul_manager import SOULManager
from identity.voice_safety import VoiceSafetyMonitor

from autonomy_core.config import AutonomyConfig
from autonomy_core.state import StateVector
from autonomy_core.stress import CouplingStressDetector

SERVICE_ROOT = Path(__file__).parents[2]  # services/autonomy-core
CONFIG_DIR = SERVICE_ROOT / "config"
STRESS_CONFIG_PATH = CONFIG_DIR / "stress_detector.yaml"


@pytest.fixture
def repo_config() -> AutonomyConfig:
    """AutonomyConfig pointed at the REAL repo stress_detector.yaml."""
    return AutonomyConfig(stress_detector_path=STRESS_CONFIG_PATH)


def make_detector(
    tmp_path: Path,
    config: AutonomyConfig | None = None,
    soul_manager=None,
    voice_id: str = "erika",
    **kwargs,
) -> CouplingStressDetector:
    return CouplingStressDetector(
        config,
        soul_manager=soul_manager,
        events_path=tmp_path / "stress_events.jsonl",
        voice_id=voice_id,
        **kwargs,
    )


def orthogonal_signature(dim: int) -> np.ndarray:
    """A signature vector orthogonal-ish to the all-ones baseline."""
    vec = np.zeros(dim, dtype=np.float64)
    vec[0] = 1.0
    return vec


def make_real_soul(tmp_path: Path) -> SOULManager:
    """Real SOULManager in a tmp sandbox (no file load; baseline signature)."""
    return SOULManager(
        soul_path=tmp_path / "SOUL.md",
        state_path=tmp_path / "soul_state.json",
    )


# ======================================================================
# 5.5.1 — VOICE PROFILE LOADING FROM stress_detector.yaml
# ======================================================================


class TestVoiceProfileLoading:
    def test_erika_prer5_boost_loaded_from_repo_yaml(self, tmp_path, repo_config):
        detector = make_detector(tmp_path, config=repo_config)
        assert set(detector.voice_profiles) >= {
            "erika",
            "tatsuya",
            "miyuki",
            "mikihiko",
            "pixie",
        }
        # The Erika PRER-5 (Numbers/meaning) boost from the repo YAML.
        assert detector.apply_voice_profile_update("erika") == {"PRER-5": 0.15}

    def test_other_voices_have_empty_boosts(self, tmp_path, repo_config):
        detector = make_detector(tmp_path, config=repo_config)
        for voice in ("tatsuya", "miyuki", "mikihiko", "pixie"):
            assert detector.apply_voice_profile_update(voice) == {}

    def test_unknown_voice_no_boost(self, tmp_path, repo_config):
        detector = make_detector(tmp_path, config=repo_config)
        assert detector.apply_voice_profile_update("stranger") == {}

    def test_yaml_threshold_scale_modulates_effective_thresholds(
        self, tmp_path, repo_config
    ):
        detector = make_detector(tmp_path, config=repo_config, voice_id="erika")
        # Repo YAML ships threshold_scale 1.0 → thresholds unchanged.
        base = detector.effective_thresholds()
        assert base["A_A"] == pytest.approx(0.05)
        # A per-voice scale halves the emission thresholds.
        detector.voice_profiles["erika"].threshold_scale = 0.5
        scaled = detector.effective_thresholds()
        assert scaled["A_A"] == pytest.approx(0.025)
        assert scaled["A_W"] == pytest.approx(0.15)
        assert scaled["A_O"] == pytest.approx(0.2)

    def test_threshold_scale_only_applies_to_active_voice(self, tmp_path, repo_config):
        detector = make_detector(tmp_path, config=repo_config, voice_id="pixie")
        detector.voice_profiles["erika"].threshold_scale = 0.5
        # pixie's scale is 1.0 → erika's profile must not leak into thresholds.
        assert detector.effective_thresholds()["A_A"] == pytest.approx(0.05)


# ======================================================================
# 5.5.2 — StressSignal CARRIES voice_id
# ======================================================================


class TestStressSignalVoiceId:
    def test_evaluate_signal_carries_detector_voice(self, tmp_path, repo_config):
        detector = make_detector(tmp_path, config=repo_config, voice_id="erika")
        report = detector.evaluate(persist=False)
        assert report["signal"].voice_id == "erika"

    def test_evaluate_signal_honors_explicit_voice_override(self, tmp_path, repo_config):
        detector = make_detector(tmp_path, config=repo_config, voice_id="erika")
        report = detector.evaluate(voice_id="miyuki", persist=False)
        assert report["signal"].voice_id == "miyuki"
        # Events and the signal agree on attribution.
        for event in report["events"]:
            assert event["voice_id"] == "miyuki"

    def test_evaluate_signal_voice_id_from_context(self, tmp_path, repo_config):
        detector = make_detector(tmp_path, config=repo_config, voice_id="erika")
        report = detector.evaluate(context={"voice_id": "mikihiko"}, persist=False)
        assert report["signal"].voice_id == "mikihiko"

    def test_detect_signal_carries_voice_id(self, tmp_path, repo_config):
        soul = make_real_soul(tmp_path)
        detector = make_detector(tmp_path, config=repo_config, soul_manager=soul)
        # has_upstream is True → coupling-aware path; state unused.
        signal = detector.detect(None)  # type: ignore[arg-type]
        assert signal.voice_id == "erika"
        # All levels 0.0 → priority resolution still picks A_A (identity first).
        assert signal.source == StressSource.A_A

    def test_legacy_signal_without_voice_id_defaults_none(self):
        # Backward compatibility: legacy 4-field construction still works.
        signal = StressSignal(
            level=0.4,
            source=StressSource.A_A,
            coupling_type=CouplingType.INTRINSIC_A_A,
            timestamp=datetime.now(UTC),
        )
        assert signal.voice_id is None

    def test_state_vector_roundtrip_preserves_voice_id(self):
        signal = StressSignal(
            level=0.42,
            source=StressSource.A_A,
            coupling_type=CouplingType.INTRINSIC_A_A,
            timestamp=datetime.now(UTC),
            voice_id="erika",
        )
        vector = StateVector(stress_history=[signal])
        restored = StateVector.from_dict(vector.to_dict())
        assert restored.stress_history[0].voice_id == "erika"
        assert restored.stress_history[0].level == pytest.approx(0.42)

    def test_state_vector_legacy_snapshot_without_voice_id(self):
        data = StateVector().to_dict()
        data["stress_history"] = [
            {
                "level": 0.3,
                "source": "A_W",
                "coupling_type": "tactical_A_W",
                "timestamp": datetime.now(UTC).isoformat(),
                # no voice_id key — pre-5.5 snapshot
            }
        ]
        restored = StateVector.from_dict(data)
        assert restored.stress_history[0].voice_id is None


# ======================================================================
# 5.5.3 — A_A CHANNEL VIA REAL SOULManager.measure_signature_drift()
# ======================================================================


class TestAAChannelRealSoulManager:
    def test_fresh_soul_keeps_aa_quiet(self, tmp_path, repo_config):
        soul = make_real_soul(tmp_path)
        detector = make_detector(tmp_path, config=repo_config, soul_manager=soul)
        levels = detector.compute_channel_levels()
        assert levels["A_A"] == pytest.approx(0.0)
        report = detector.evaluate(persist=False)
        assert not report["active"]["A_A"]
        assert report["events"] == []

    def test_real_drift_raises_aa_and_emits_attributed_event(self, tmp_path, repo_config):
        soul = make_real_soul(tmp_path)
        detector = make_detector(tmp_path, config=repo_config, soul_manager=soul)
        soul.set_signature(orthogonal_signature(soul.signature_dim))

        drift = soul.measure_signature_drift()
        distance = float(drift["cosine_distance"])
        assert distance > 0.05  # above the A_A threshold

        levels = detector.compute_channel_levels()
        assert levels["A_A"] == pytest.approx(distance)

        report = detector.evaluate(persist=False)
        assert report["active"]["A_A"]
        aa_events = [e for e in report["events"] if e["channel"] == "A_A"]
        assert len(aa_events) == 1
        event = aa_events[0]
        assert event["voice_id"] == "erika"
        assert event["source_module"] == "soul_manager"
        assert event["level"] == pytest.approx(distance)
        # Drift context from the real SOULManager.drift_stress_event().
        assert "magnitude_change" in event["context"]
        assert report["signal"].voice_id == "erika"

    def test_drift_reset_returns_aa_to_quiet(self, tmp_path, repo_config):
        soul = make_real_soul(tmp_path)
        detector = make_detector(tmp_path, config=repo_config, soul_manager=soul)
        soul.set_signature(orthogonal_signature(soul.signature_dim))
        assert detector.compute_channel_levels()["A_A"] > 0.05
        soul.reset()
        assert detector.compute_channel_levels()["A_A"] == pytest.approx(0.0)


# ======================================================================
# 5.5.4 — FULL VOICE SAFETY LOOP (G3 acceptance criterion)
# StressDetector → VoiceSafetyMonitor → DreamCycle lucidity
#   → SOULManager drift → StressDetector A_A
# ======================================================================


class TestFullVoiceSafetyLoop:
    def test_full_loop_with_real_components(self, tmp_path, repo_config):
        soul = make_real_soul(tmp_path)
        monitor = VoiceSafetyMonitor()
        detector = make_detector(
            tmp_path, config=repo_config, soul_manager=soul, voice_id="erika"
        )
        integration = Phase4DreamIntegration(
            soul_manager=soul,
            voice_safety_monitor=monitor,
            stress_detector=detector,
        )

        # (1) Identity stress originates in SOULManager signature drift.
        soul.set_signature(orthogonal_signature(soul.signature_dim))
        distance = float(soul.measure_signature_drift()["cosine_distance"])
        assert distance > 0.05

        # (2) StressDetector sees it on A_A and emits a voice-attributed event.
        report = detector.evaluate(persist=False)
        assert report["active"]["A_A"]
        assert report["dominant_channel"] == "A_A"  # identity stress dominates
        assert report["events"][0]["voice_id"] == "erika"
        assert report["signal"].voice_id == "erika"

        # (3) DreamCycle integration feeds the attribution to the monitor (5.3.3).
        summary = integration.feed_stress_flow(detector=detector)
        assert summary["events_fed"] >= 1
        assert "erika" in summary["attributed_voices"]
        assert "erika" in monitor.active_voices
        record = monitor.active_voices["erika"]
        assert record.stress_source_at_start in ("A_A", "unknown")
        assert record.stress_signal_at_start > 0.0

        # (4) DreamCycle lucidity measurement runs through the REAL soul and
        #     feeds the monitor's observe_lucidity hook (4.16.2 / 5.3.2).
        lucidity = integration.measure_lucidity(voice_id="erika")
        markers = lucidity["markers"]
        assert markers["cosine_distance"] == pytest.approx(distance)
        assert markers["lucidity_score"] == pytest.approx(1.0 - distance)
        assert lucidity["monitor_fed"] is True
        assert integration._last_lucidity_report is not None

        # (5) Loop closes: the drift is still resident in SOULManager, so the
        #     detector's A_A channel remains stressed (feedback stable).
        levels = detector.compute_channel_levels()
        thresholds = detector.effective_thresholds()
        assert levels["A_A"] >= thresholds["A_A"]
        assert levels["A_A"] == pytest.approx(distance)

    def test_loop_monitor_resolution_ends_when_voice_reattributed(
        self, tmp_path, repo_config
    ):
        soul = make_real_soul(tmp_path)
        monitor = VoiceSafetyMonitor()
        detector = make_detector(
            tmp_path, config=repo_config, soul_manager=soul, voice_id="erika"
        )
        integration = Phase4DreamIntegration(
            soul_manager=soul,
            voice_safety_monitor=monitor,
            stress_detector=detector,
        )
        soul.set_signature(orthogonal_signature(soul.signature_dim))
        detector.evaluate(persist=False)
        integration.feed_stress_flow(detector=detector)
        assert "erika" in monitor.active_voices

        # Resolution event starts the grace period (monitor contract).
        monitor.on_stress_resolved(["erika"])
        record = monitor.active_voices["erika"]
        assert record.stress_resolved_at is not None
