"""Phase 4.4 — SOULManager unit tests.

Covers: signature init, signature drift (A_A channel), PRERS delta
application, evolution vector, evolution modulation, identity anchors
(Ghost Anchors), SOUL.md parsing (frontmatter + evolution log caps/dedup/
7-day window), facade API compatibility (G1 §3), persistence (G1 §7),
and thread safety.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from identity.config import IdentityConfig
from identity.soul import SoulManager
from identity.soul_manager import (
    DEFAULT_GHOST_ANCHORS,
    EVOLUTION_LOG_WINDOW_DAYS,
    MAX_EVOLUTION_LOG_ENTRIES,
    PRERS_DIMENSIONS,
    SNAPSHOT_VERSION,
    SOULManager,
    create_soul_manager,
)

DIM = len(PRERS_DIMENSIONS)


@pytest.fixture
def soul_path(tmp_path: Path) -> Path:
    return tmp_path / "SOUL.md"


@pytest.fixture
def config(soul_path: Path) -> IdentityConfig:
    return IdentityConfig(soul_path=soul_path)


@pytest.fixture
def manager(config: IdentityConfig) -> SOULManager:
    return SOULManager(config=config)


@pytest.fixture
def state_path(tmp_path: Path) -> Path:
    return tmp_path / "snapshot.json"


# ==========================================================================
# 1. Signature initialization
# ==========================================================================
class TestSignatureInit:
    def test_default_starts_at_baseline(self, manager: SOULManager) -> None:
        assert np.allclose(manager.current_signature, manager.baseline_signature)

    def test_baseline_is_uniform_unit_norm(self, manager: SOULManager) -> None:
        assert np.allclose(manager.baseline_signature, 1.0 / np.sqrt(DIM))
        assert np.isclose(np.linalg.norm(manager.baseline_signature), 1.0)

    def test_signature_dim_is_prers_11(self, manager: SOULManager) -> None:
        assert manager.signature_dim == 11
        assert len(PRERS_DIMENSIONS) == 11

    def test_wrong_signature_dim_raises(self, config: IdentityConfig) -> None:
        with pytest.raises(ValueError, match="must match PRERS_DIMENSIONS"):
            SOULManager(config=config, signature_dim=10)

    def test_deterministic_from_voice_id(self, config: IdentityConfig) -> None:
        m1 = SOULManager(config=config, voice_id="erika")
        m2 = SOULManager(config=config, voice_id="erika")
        assert np.allclose(m1.current_signature, m2.current_signature)

    def test_different_voice_ids_differ(self, config: IdentityConfig) -> None:
        m1 = SOULManager(config=config, voice_id="erika")
        m2 = SOULManager(config=config, voice_id="miyuki")
        assert not np.allclose(m1.current_signature, m2.current_signature)

    def test_voice_signature_is_unit_norm(self, config: IdentityConfig) -> None:
        m = SOULManager(config=config, voice_id="pixie")
        assert np.isclose(np.linalg.norm(m.current_signature), 1.0)

    def test_load_signature_from_file(self, config: IdentityConfig, tmp_path: Path) -> None:
        sig_file = tmp_path / "sig.json"
        sig = np.linspace(-1, 1, DIM)
        sig = sig / np.linalg.norm(sig)
        sig_file.write_text(json.dumps({"current_signature": sig.tolist()}))
        m = SOULManager(config=config, load_from_file=str(sig_file))
        assert np.allclose(m.current_signature, sig)

    def test_load_signature_dim_mismatch_falls_back(
        self, config: IdentityConfig, tmp_path: Path
    ) -> None:
        sig_file = tmp_path / "sig.json"
        sig_file.write_text(json.dumps({"current_signature": [0.1, 0.2]}))
        m = SOULManager(config=config, voice_id="erika", load_from_file=str(sig_file))
        assert len(m.current_signature) == DIM
        assert np.allclose(
            m.current_signature, SOULManager(config=config, voice_id="erika").current_signature
        )

    def test_save_signature_roundtrip(self, config: IdentityConfig, tmp_path: Path) -> None:
        sig_file = tmp_path / "sig.json"
        manager = SOULManager(config=config, voice_id="erika")
        manager.save_signature(str(sig_file))
        m2 = SOULManager(config=config, load_from_file=str(sig_file))
        assert np.allclose(m2.current_signature, manager.current_signature)

    def test_get_signature_returns_copy(self, manager: SOULManager) -> None:
        sig = manager.get_signature()
        sig[0] = 99.0
        assert manager.get_signature()[0] != 99.0

    def test_set_signature_validates_dim(self, manager: SOULManager) -> None:
        with pytest.raises(ValueError, match="dimensions"):
            manager.set_signature([0.1, 0.2, 0.3])

    def test_set_signature_replaces(self, manager: SOULManager) -> None:
        vec = np.ones(DIM) / np.sqrt(DIM)
        manager.set_signature(vec)
        assert np.allclose(manager.get_signature(), vec.tolist())

    def test_reset_restores_baseline(self, config: IdentityConfig) -> None:
        m = SOULManager(config=config, voice_id="erika")
        m.apply_prers_deltas({0: 1.0})
        m.reset()
        assert np.allclose(m.current_signature, m.baseline_signature)
        assert m.history == []
        assert m.evolution_history == []
        assert np.allclose(m.evolution_vector, 0.0)

    def test_factory_function(self, config: IdentityConfig) -> None:
        m = create_soul_manager(config=config, voice_id="pixie")
        assert isinstance(m, SOULManager)
        assert m.voice_id == "pixie"


# ==========================================================================
# 2. Signature drift (A_A stress channel)
# ==========================================================================
class TestSignatureDrift:
    def test_baseline_drift_is_zero(self, manager: SOULManager) -> None:
        drift = manager.measure_signature_drift()
        assert drift["cosine_distance"] == pytest.approx(0.0, abs=1e-9)
        assert drift["magnitude_change"] == pytest.approx(0.0, abs=1e-9)

    def test_drift_dict_keys(self, manager: SOULManager) -> None:
        drift = manager.measure_signature_drift()
        assert set(drift) == {
            "cosine_distance",
            "magnitude_change",
            "current_magnitude",
            "baseline_magnitude",
        }

    def test_orthogonal_vector_drift_is_one(self, manager: SOULManager) -> None:
        e1 = np.zeros(DIM)
        e1[0] = 1.0
        # baseline is uniform-positive; make an orthogonal-ish vector
        ortho = e1 - e1.dot(manager.baseline_signature) * manager.baseline_signature
        ortho = ortho / np.linalg.norm(ortho)
        drift = manager.measure_signature_drift(ortho, manager.baseline_signature)
        assert drift["cosine_distance"] == pytest.approx(1.0, abs=1e-6)

    def test_opposite_vector_drift_clamped_to_one(self, manager: SOULManager) -> None:
        drift = manager.measure_signature_drift(
            -manager.baseline_signature, manager.baseline_signature
        )
        assert drift["cosine_distance"] == 1.0

    def test_zero_vector_drift_is_one(self, manager: SOULManager) -> None:
        drift = manager.measure_signature_drift(np.zeros(DIM), manager.baseline_signature)
        assert drift["cosine_distance"] == 1.0

    def test_magnitude_change_signed(self, manager: SOULManager) -> None:
        base_norm = np.linalg.norm(manager.baseline_signature)
        drift = manager.measure_signature_drift(
            manager.baseline_signature * 2, manager.baseline_signature
        )
        assert drift["magnitude_change"] == pytest.approx(base_norm, abs=1e-9)
        assert drift["current_magnitude"] == pytest.approx(2 * base_norm, abs=1e-9)

    def test_magnitude_change_negative_for_shrunk(self, manager: SOULManager) -> None:
        drift = manager.measure_signature_drift(
            manager.baseline_signature * 0.5, manager.baseline_signature
        )
        assert drift["magnitude_change"] < 0

    def test_cosine_distance_bounded_zero_one(self, manager: SOULManager) -> None:
        rng = np.random.RandomState(42)
        for _ in range(20):
            vec = rng.randn(DIM)
            drift = manager.measure_signature_drift(vec, manager.baseline_signature)
            assert 0.0 <= drift["cosine_distance"] <= 1.0

    def test_explicit_baseline_argument(self, manager: SOULManager) -> None:
        vec = np.ones(DIM) / np.sqrt(DIM)
        drift = manager.measure_signature_drift(vec, vec)
        assert drift["cosine_distance"] == pytest.approx(0.0, abs=1e-9)

    def test_wrong_dim_raises(self, manager: SOULManager) -> None:
        with pytest.raises(ValueError, match="dimensions"):
            manager.measure_signature_drift([0.1, 0.2], manager.baseline_signature)

    def test_drift_increases_with_evolution(self, config: IdentityConfig) -> None:
        m = SOULManager(config=config)  # baseline start -> zero drift
        before = m.get_signature_drift()["cosine_distance"]
        assert before == pytest.approx(0.0, abs=1e-9)
        # Push hard toward one dimension
        for _ in range(10):
            m.apply_prers_deltas({0: 1.0}, learning_rate=0.5)
        after = m.get_signature_drift()["cosine_distance"]
        assert after > before

    def test_drift_stress_event_schema(self, config: IdentityConfig) -> None:
        m = SOULManager(config=config, voice_id="erika")
        event = m.drift_stress_event()
        assert event["voice_id"] == "erika"
        assert event["channel"] == "A_A"
        assert event["source_module"] == "soul_manager"
        assert 0.0 <= event["level"] <= 1.0
        assert "timestamp" in event
        assert "magnitude_change" in event["context"]

    def test_drift_stress_event_explicit_voice(self, manager: SOULManager) -> None:
        event = manager.drift_stress_event(voice_id="miyuki")
        assert event["voice_id"] == "miyuki"

    def test_get_signature_drift_matches_measure(self, manager: SOULManager) -> None:
        assert manager.get_signature_drift() == manager.measure_signature_drift()


# ==========================================================================
# 3. PRERS delta application (dream cycle integration)
# ==========================================================================
class TestPrersDeltas:
    def test_int_key_moves_signature(self, manager: SOULManager) -> None:
        before = manager.get_signature()
        manager.apply_prers_deltas({0: 1.0})
        after = manager.get_signature()
        assert before != after

    def test_str_key_accepted(self, manager: SOULManager) -> None:
        manager.apply_prers_deltas({"PRER-1": 1.0})
        assert manager.evolution_vector[0] != 0.0

    def test_str_key_case_insensitive(self, manager: SOULManager) -> None:
        manager.apply_prers_deltas({"prer-5": 1.0})
        assert manager.evolution_vector[4] != 0.0

    def test_str_key_underscore_variant(self, manager: SOULManager) -> None:
        manager.apply_prers_deltas({"prer_11": 1.0})
        assert manager.evolution_vector[10] != 0.0

    def test_bare_number_string_key(self, manager: SOULManager) -> None:
        manager.apply_prers_deltas({"1": 1.0})  # PRER-1 -> index 0
        assert manager.evolution_vector[0] != 0.0

    def test_unknown_dim_skipped(self, manager: SOULManager) -> None:
        before = manager.get_signature()
        manager.apply_prers_deltas({"PRER-99": 1.0})
        assert manager.get_signature() == before

    def test_out_of_range_int_skipped(self, manager: SOULManager) -> None:
        before = manager.get_signature()
        manager.apply_prers_deltas({99: 1.0})
        assert manager.get_signature() == before

    def test_empty_deltas_noop(self, manager: SOULManager) -> None:
        before = manager.get_signature()
        manager.apply_prers_deltas({})
        assert manager.get_signature() == before
        assert manager.history == []

    def test_all_unknown_noop(self, manager: SOULManager) -> None:
        before = manager.get_signature()
        manager.apply_prers_deltas({"nope": 1.0})
        assert manager.get_signature() == before

    def test_signature_renormalized_to_unit_sphere(self, manager: SOULManager) -> None:
        manager.apply_prers_deltas({0: 1.0, 3: -0.5}, learning_rate=0.4)
        assert np.isclose(np.linalg.norm(manager.get_signature()), 1.0, atol=1e-9)

    def test_positive_delta_strengthens_dimension(self, manager: SOULManager) -> None:
        manager.apply_prers_deltas({2: 1.0})
        assert manager.evolution_vector[2] > 0

    def test_negative_delta_weakens_dimension(self, manager: SOULManager) -> None:
        manager.apply_prers_deltas({2: -1.0})
        assert manager.evolution_vector[2] < 0

    def test_history_entry_dream_cycle(self, manager: SOULManager) -> None:
        manager.apply_prers_deltas({0: 1.0})
        entry = manager.history[-1]
        assert entry["coupling_type"] == "dream_cycle"
        assert entry["success"] is True
        assert entry["prers_deltas"] == {"PRER-1": 1.0}

    def test_evolution_history_recorded(self, manager: SOULManager) -> None:
        manager.apply_prers_deltas({0: 1.0})
        assert len(manager.evolution_history) == 1
        assert manager.evolution_history[0]["source"] == "dream_cycle"
        assert len(manager.evolution_history[0]["delta_vector"]) == DIM

    def test_evolution_history_capped_at_100(self, config: IdentityConfig) -> None:
        m = SOULManager(config=config)
        for i in range(120):
            m.apply_prers_deltas({i % DIM: 1.0}, learning_rate=0.3)
        assert len(m.evolution_history) <= 100

    def test_learning_rate_scales_effect(self, manager: SOULManager) -> None:
        m_small = SOULManager(config=manager.config)
        m_large = SOULManager(config=manager.config)
        m_small.apply_prers_deltas({0: 1.0}, learning_rate=0.01)
        m_large.apply_prers_deltas({0: 1.0}, learning_rate=0.9)
        small_delta = np.linalg.norm(np.array(m_small.get_signature()) - m_small.baseline_signature)
        large_delta = np.linalg.norm(np.array(m_large.get_signature()) - m_large.baseline_signature)
        assert large_delta > small_delta


# ==========================================================================
# 4. Evolution vector (trajectory)
# ==========================================================================
class TestEvolutionVector:
    def test_empty_trajectory_shape(self, manager: SOULManager) -> None:
        traj = manager.get_evolution_vector()
        assert set(traj) == {"direction", "magnitude", "confidence", "components"}
        assert len(traj["direction"]) == DIM
        assert traj["magnitude"] == 0.0
        assert traj["confidence"] == 0.0

    def test_empty_direction_is_zeros(self, manager: SOULManager) -> None:
        assert all(v == 0.0 for v in manager.get_evolution_vector()["direction"])

    def test_components_have_all_prers_keys(self, manager: SOULManager) -> None:
        manager.apply_prers_deltas({0: 1.0})
        traj = manager.get_evolution_vector()
        assert set(traj["components"]) == set(PRERS_DIMENSIONS)

    def test_magnitude_grows_with_updates(self, manager: SOULManager) -> None:
        before = manager.get_evolution_vector()["magnitude"]
        manager.apply_prers_deltas({0: 1.0}, learning_rate=0.3)
        after = manager.get_evolution_vector()["magnitude"]
        assert after > before

    def test_direction_is_unit_vector(self, manager: SOULManager) -> None:
        manager.apply_prers_deltas({0: 1.0}, learning_rate=0.3)
        direction = np.array(manager.get_evolution_vector()["direction"])
        assert np.isclose(np.linalg.norm(direction), 1.0, atol=1e-9)

    def test_confidence_in_unit_interval(self, manager: SOULManager) -> None:
        for _ in range(5):
            manager.apply_prers_deltas({0: 1.0}, learning_rate=0.3)
        confidence = manager.get_evolution_vector()["confidence"]
        assert 0.0 <= confidence <= 1.0

    def test_confidence_grows_with_history(self, config: IdentityConfig) -> None:
        few = SOULManager(config=config)
        few.apply_prers_deltas({0: 1.0}, learning_rate=0.3)
        many = SOULManager(config=config)
        for _ in range(12):
            many.apply_prers_deltas({0: 1.0}, learning_rate=0.3)
        assert (
            many.get_evolution_vector()["confidence"]
            > few.get_evolution_vector()["confidence"]
        )

    def test_confidence_positive_after_updates(self, manager: SOULManager) -> None:
        manager.apply_prers_deltas({1: 1.0}, learning_rate=0.3)
        assert manager.get_evolution_vector()["confidence"] > 0.0

    def test_trajectory_survives_reset(self, manager: SOULManager) -> None:
        manager.apply_prers_deltas({0: 1.0}, learning_rate=0.3)
        manager.reset()
        traj = manager.get_evolution_vector()
        assert traj["magnitude"] == 0.0
        assert traj["confidence"] == 0.0


# ==========================================================================
# 5. Evolution modulation (apperception / bicameral factors)
# ==========================================================================
class TestEvolutionModulation:
    def test_default_no_modulation(self, manager: SOULManager) -> None:
        mod = manager.get_evolution_modulation()
        assert mod["stress_threshold_mod"] == {"A_W": 1.0, "A_O": 1.0, "A_A": 1.0}
        assert mod["apperception_coherence_mod"] == 0.0
        assert mod["apperception_temperature_mod"] == 0.0
        assert mod["prers_focus"] == []

    def test_modulation_keys(self, manager: SOULManager) -> None:
        mod = manager.get_evolution_modulation()
        assert set(mod) == {
            "stress_threshold_mod",
            "apperception_coherence_mod",
            "apperception_temperature_mod",
            "prers_focus",
        }

    def test_prers_focus_threshold(self, config: IdentityConfig) -> None:
        m = SOULManager(config=config)
        m.evolution_vector[3] = 0.5  # above 0.3 threshold
        mod = m.get_evolution_modulation()
        assert 3 in mod["prers_focus"]

    def test_prers_focus_excludes_weak(self, config: IdentityConfig) -> None:
        m = SOULManager(config=config)
        m.evolution_vector[3] = 0.2  # below 0.3 threshold
        assert m.get_evolution_modulation()["prers_focus"] == []

    def test_aw_focused_evolution_lowers_aw_threshold(self, config: IdentityConfig) -> None:
        m = SOULManager(config=config)
        # Only A_W dimensions (PRER-1,3,4,5,7 -> idx 0,2,3,4,6)
        for i in (0, 2, 3):
            m.evolution_vector[i] = 0.5
        mod = m.get_evolution_modulation()
        assert mod["stress_threshold_mod"]["A_W"] < 1.0
        assert mod["stress_threshold_mod"]["A_O"] == pytest.approx(1.0)
        assert mod["stress_threshold_mod"]["A_A"] == pytest.approx(1.0)

    def test_ao_focused_evolution(self, config: IdentityConfig) -> None:
        m = SOULManager(config=config)
        m.evolution_vector[1] = 0.6  # PRER-2 -> A_O
        m.evolution_vector[5] = 0.4  # PRER-6 -> A_O
        mod = m.get_evolution_modulation()
        assert mod["stress_threshold_mod"]["A_O"] < 1.0

    def test_aa_focused_evolution(self, config: IdentityConfig) -> None:
        m = SOULManager(config=config)
        m.evolution_vector[9] = 0.6  # PRER-10 -> A_A
        mod = m.get_evolution_modulation()
        assert mod["stress_threshold_mod"]["A_A"] < 1.0

    def test_threshold_mod_bounds(self, config: IdentityConfig) -> None:
        m = SOULManager(config=config)
        m.evolution_vector[:] = 0.4
        mod = m.get_evolution_modulation()
        for channel, value in mod["stress_threshold_mod"].items():
            assert 0.7 <= value <= 1.0, channel

    def test_high_evolution_apperception_mod(self, config: IdentityConfig) -> None:
        m = SOULManager(config=config)
        m.evolution_vector[0] = 1.0  # magnitude > 0.5
        mod = m.get_evolution_modulation()
        assert mod["apperception_coherence_mod"] < 0.0
        assert mod["apperception_temperature_mod"] > 0.0

    def test_low_evolution_apperception_mod(self, manager: SOULManager) -> None:
        manager.evolution_vector[0] = 0.05  # magnitude < 0.1
        mod = manager.get_evolution_modulation()
        assert mod["apperception_coherence_mod"] == 0.02
        assert mod["apperception_temperature_mod"] == -0.02

    def test_apperception_mod_bounds(self, config: IdentityConfig) -> None:
        m = SOULManager(config=config)
        m.evolution_vector[0] = 1.5
        mod = m.get_evolution_modulation()
        assert -0.1 <= mod["apperception_coherence_mod"] <= 0.1
        assert -0.1 <= mod["apperception_temperature_mod"] <= 0.1

    def test_modulation_from_real_updates(self, manager: SOULManager) -> None:
        for _ in range(8):
            manager.apply_prers_deltas({0: 1.0}, learning_rate=0.2)
        mod = manager.get_evolution_modulation()
        # PRER-1 focused evolution must produce some focus or lowered A_W
        assert mod["prers_focus"] or mod["stress_threshold_mod"]["A_W"] < 1.0


# ==========================================================================
# 6. Identity anchors (Ghost Anchor grounding, 4.4.6)
# ==========================================================================
class TestIdentityAnchors:
    def test_seven_anchors_returned(self, manager: SOULManager) -> None:
        anchors = manager.get_identity_anchors()
        assert len(anchors) == 7

    def test_anchor_keys_one_to_seven(self, manager: SOULManager) -> None:
        assert sorted(manager.get_identity_anchors().keys()) == [1, 2, 3, 4, 5, 6, 7]

    def test_default_anchor_values(self, manager: SOULManager) -> None:
        anchors = manager.get_identity_anchors()
        assert anchors[1] == "tea_punctuation"
        assert anchors[4] == "hand_on_hand"
        assert anchors[7] == "boundary_phonemes"

    def test_defaults_match_dream_cycle(self) -> None:
        # The canonical 7 ghost anchors from DreamCycle
        expected = {
            1: "tea_punctuation",
            2: "four_corners_square",
            3: "leo_at_door",
            4: "hand_on_hand",
            5: "voluntary_commitment",
            6: "three_swords",
            7: "boundary_phonemes",
        }
        assert DEFAULT_GHOST_ANCHORS == expected

    def test_anchors_returned_as_copy(self, manager: SOULManager) -> None:
        anchors = manager.get_identity_anchors()
        anchors[1] = "tampered"
        assert manager.get_identity_anchors()[1] == "tea_punctuation"

    def test_set_ghost_anchors_override(self, manager: SOULManager) -> None:
        manager.set_ghost_anchors({1: "custom", 2: "custom2"})
        assert manager.get_identity_anchors()[1] == "custom"

    def test_set_ghost_anchors_coerces_str_keys(self, manager: SOULManager) -> None:
        manager.set_ghost_anchors({"3": "leo"})
        assert manager.get_identity_anchors()[3] == "leo"

    def test_set_empty_anchors_raises(self, manager: SOULManager) -> None:
        with pytest.raises(ValueError):
            manager.set_ghost_anchors({})

    def test_reset_ghost_anchors(self, manager: SOULManager) -> None:
        manager.set_ghost_anchors({1: "custom"})
        manager.reset_ghost_anchors()
        assert manager.get_identity_anchors() == DEFAULT_GHOST_ANCHORS

    def test_frontmatter_ghost_anchor_override(
        self, config: IdentityConfig, soul_path: Path
    ) -> None:
        soul_path.write_text(
            "# SOUL.md\n---\n"
            "evolution_vector:\n  architectural_clarity: 0.5\n"
            "ghost_anchors:\n  1: frontmatter_anchor\n"
            "---\n",
            encoding="utf-8",
        )
        m = SOULManager(config=config)
        m.load()
        assert m.get_identity_anchors()[1] == "frontmatter_anchor"

    def test_soul_anchors_separate_from_ghost_anchors(self, manager: SOULManager) -> None:
        manager.load()
        soul_anchors = manager.get_soul_anchors()
        assert soul_anchors["name"] == "Erika Chiba"
        assert len(manager.get_identity_anchors()) == 7


# ==========================================================================
# 7. SOUL.md parsing (frontmatter + evolution log, 4.4.7)
# ==========================================================================
class TestSoulMdParsing:
    def test_load_creates_default_if_missing(self, manager: SOULManager, soul_path: Path) -> None:
        result = manager.load()
        assert soul_path.exists()
        assert result["evolution_vector"]["architectural_clarity"] == 0.5
        assert result["identity_anchors"]["name"] == "Erika Chiba"

    def test_load_legacy_format(self, config: IdentityConfig, soul_path: Path) -> None:
        soul_path.write_text(
            "# SOUL.md\n"
            "evolution_vector:\n  architectural_clarity: 0.82\n"
            "identity_anchors:\n  name: \"Test\"\n"
            "last_updated: 12345.0\n",
            encoding="utf-8",
        )
        result = SOULManager(config=config).load()
        assert result["evolution_vector"]["architectural_clarity"] == 0.82
        assert result["identity_anchors"]["name"] == "Test"
        assert result["last_updated"] == 12345.0

    def test_load_frontmatter_format(self, config: IdentityConfig, soul_path: Path) -> None:
        soul_path.write_text(
            "# SOUL.md\n---\nevolution_vector:\n  risk_calibration: 0.9\n---\n\n"
            "## Evolution Log\n\n- 2026-12-14T05:00:00+00:00 | first entry\n",
            encoding="utf-8",
        )
        result = SOULManager(config=config).load()
        assert result["evolution_vector"]["risk_calibration"] == 0.9
        assert len(result["evolution_log"]) == 1

    def test_load_empty_file(self, config: IdentityConfig, soul_path: Path) -> None:
        soul_path.write_text("# SOUL.md\n", encoding="utf-8")
        result = SOULManager(config=config).load()
        assert result["evolution_vector"] == {}

    def test_malformed_frontmatter_tolerated(self, config: IdentityConfig, soul_path: Path) -> None:
        soul_path.write_text("# SOUL.md\n---\n: : : not yaml {{\n---\n", encoding="utf-8")
        result = SOULManager(config=config).load()
        assert result["evolution_vector"] == {}

    def test_save_writes_frontmatter_and_log(self, manager: SOULManager, soul_path: Path) -> None:
        manager.load()
        manager.save({"architectural_clarity": 0.7})
        content = soul_path.read_text(encoding="utf-8")
        assert "---" in content
        assert "## Evolution Log" in content
        assert content.count("evolution_vector:") == 1
        assert "irreducible_core:" in content

    def test_save_clamps_values(self, manager: SOULManager) -> None:
        manager.load()
        manager.save({"x": 1.5, "y": -0.2})
        raw = manager.get_soul_evolution_vector_raw()
        assert raw["x"] == 1.0
        assert raw["y"] == 0.0

    def test_save_appends_log_entry(self, manager: SOULManager) -> None:
        manager.load()
        manager.save({"architectural_clarity": 0.9})
        log = manager.get_evolution_log()
        assert len(log) == 1
        assert "evolution_update" in log[0]["content"]
        assert "architectural_clarity=0.9" in log[0]["content"]

    def test_save_log_entry_dedup(self, manager: SOULManager) -> None:
        manager.load()
        manager.save({"architectural_clarity": 0.9})
        manager.save({"architectural_clarity": 0.9})
        assert len(manager.get_evolution_log()) == 1

    def test_log_evolution_manual_entry(self, manager: SOULManager) -> None:
        manager.load()
        assert manager.log_evolution("dream cycle complete") is True
        assert manager.log_evolution("dream cycle complete") is False  # dedup
        assert manager.log_evolution("other") is True
        assert len(manager.get_evolution_log()) == 2

    def test_log_empty_content_rejected(self, manager: SOULManager) -> None:
        manager.load()
        assert manager.log_evolution("   ") is False

    def test_evolution_log_entry_cap(self, manager: SOULManager) -> None:
        manager.load()
        for i in range(MAX_EVOLUTION_LOG_ENTRIES + 50):
            manager.log_evolution(f"entry-{i}")
        log = manager.get_evolution_log()
        assert len(log) <= MAX_EVOLUTION_LOG_ENTRIES
        assert log[-1]["content"] == f"entry-{MAX_EVOLUTION_LOG_ENTRIES + 49}"

    def test_evolution_log_seven_day_window(self, manager: SOULManager) -> None:
        manager.load()
        old = time.time() - (EVOLUTION_LOG_WINDOW_DAYS + 1) * 86400
        manager.log_evolution("ancient", timestamp=old)
        manager.log_evolution("fresh")
        log = manager.get_evolution_log()
        contents = [e["content"] for e in log]
        assert "ancient" not in contents
        assert "fresh" in contents

    def test_evolution_log_window_prunes_on_load(
        self, config: IdentityConfig, soul_path: Path
    ) -> None:
        old_iso = "2020-01-01T00:00:00+00:00"
        recent = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())
        soul_path.write_text(
            f"# SOUL.md\n---\n{{}}\n---\n\n## Evolution Log\n\n"
            f"- {old_iso} | ancient\n- {recent} | recent\n",
            encoding="utf-8",
        )
        result = SOULManager(config=config).load()
        contents = [e["content"] for e in result["evolution_log"]]
        assert "ancient" not in contents
        assert "recent" in contents

    def test_evolution_log_size_cap(self, manager: SOULManager) -> None:
        manager.load()
        big = "x" * 2000
        for i in range(20):
            manager.log_evolution(f"{big}-{i}")
        total = sum(len(e["content"]) for e in manager.get_evolution_log())
        assert total / 1024.0 <= 8.0 + 1.0  # 8 KB cap (+ entry overhead slack)

    def test_malformed_log_lines_skipped(self, config: IdentityConfig, soul_path: Path) -> None:
        soul_path.write_text(
            "# SOUL.md\n---\n{}\n---\n\n## Evolution Log\n\n"
            "- not a timestamp | broken\n- just text\n",
            encoding="utf-8",
        )
        result = SOULManager(config=config).load()
        assert result["evolution_log"] == []

    def test_crystallized_concepts_dedup(self, manager: SOULManager) -> None:
        manager.load()
        concept = {"concept_id": "c1", "text": "idea"}
        manager.save({}, [concept])
        manager.save({}, [dict(concept)])
        core = manager.get_irreducible_core()
        assert len(core) == 1
        assert "crystallized_at" in core[0]

    def test_irreducible_core_persists(self, manager: SOULManager) -> None:
        manager.load()
        manager.save({}, [{"concept_id": "c1", "text": "idea"}])
        m2 = SOULManager(config=manager.config)
        m2.load()
        assert len(m2.get_irreducible_core()) == 1

    def test_time_decay_after_24h(self, config: IdentityConfig) -> None:
        m = SOULManager(config=config)
        m.load()
        m.save({"architectural_clarity": 1.0})
        # Simulate 48h elapsed -> two half-lives -> 25% of deviation remains
        m._last_updated = time.time() - 48 * 3600
        decayed = m.get_soul_evolution_vector()
        assert decayed["architectural_clarity"] == pytest.approx(0.625, abs=0.01)

    def test_no_decay_under_one_hour(self, config: IdentityConfig) -> None:
        m = SOULManager(config=config)
        m.load()
        m.save({"architectural_clarity": 1.0})
        assert m.get_soul_evolution_vector()["architectural_clarity"] == 1.0

    def test_raw_vector_no_decay(self, config: IdentityConfig) -> None:
        m = SOULManager(config=config)
        m.load()
        m.save({"architectural_clarity": 1.0})
        m._last_updated = time.time() - 100 * 3600
        assert m.get_soul_evolution_vector_raw()["architectural_clarity"] == 1.0

    def test_get_last_updated(self, manager: SOULManager) -> None:
        manager.load()
        manager.save({"x": 0.5})
        assert manager.get_last_updated() > 0


# ==========================================================================
# 8. Facade API compatibility (G1 §3, condition C3)
# ==========================================================================
class TestFacadeApiCompatibility:
    def test_facade_import_path(self) -> None:
        from identity.soul import SoulManager as FacadeSoulManager

        assert FacadeSoulManager is SoulManager

    def test_facade_default_content_reexported(self) -> None:
        from identity import soul as soul_module

        assert soul_module.DEFAULT_SOUL_CONTENT.startswith("# SOUL.md")

    def test_package_exports_both_classes(self) -> None:
        import identity

        assert identity.SoulManager is SoulManager
        assert identity.SOULManager is SOULManager

    def test_facade_load_same_as_manager(self, config: IdentityConfig) -> None:
        facade = SoulManager(config)
        result = facade.load()
        assert result["evolution_vector"]["architectural_clarity"] == 0.5
        assert result["identity_anchors"]["name"] == "Erika Chiba"
        assert "irreducible_core" in result
        assert "last_updated" in result

    def test_facade_save_and_reload(self, config: IdentityConfig) -> None:
        facade = SoulManager(config)
        facade.load()
        facade.save({"architectural_clarity": 0.9, "risk_calibration": 0.85})
        result = facade.load()
        assert result["evolution_vector"]["architectural_clarity"] == 0.9
        assert result["evolution_vector"]["risk_calibration"] == 0.85
        assert result["evolution_vector"]["long_term_coherence"] == 0.5

    def test_facade_save_clamps(self, config: IdentityConfig) -> None:
        facade = SoulManager(config)
        facade.load()
        facade.save({"architectural_clarity": 1.5, "risk_calibration": -0.2})
        result = facade.load()
        assert result["evolution_vector"]["architectural_clarity"] == 1.0
        assert result["evolution_vector"]["risk_calibration"] == 0.0

    def test_facade_anchors_immutable_copy(self, config: IdentityConfig) -> None:
        facade = SoulManager(config)
        facade.load()
        anchors1 = facade.get_identity_anchors()
        anchors1["name"] = "Modified"
        assert facade.get_identity_anchors()["name"] == "Erika Chiba"

    def test_facade_evolution_vector_immutable_copy(self, config: IdentityConfig) -> None:
        facade = SoulManager(config)
        facade.load()
        ev1 = facade.get_evolution_vector()
        ev1["architectural_clarity"] = 0.99
        assert facade.get_evolution_vector()["architectural_clarity"] == 0.5

    def test_facade_decay_constants_preserved(self) -> None:
        assert SoulManager.DECAY_HALF_LIFE_HOURS == 24.0
        assert SoulManager.BASELINE == 0.5

    def test_facade_new_api_passthroughs(self, config: IdentityConfig) -> None:
        facade = SoulManager(config)
        assert len(facade.get_signature()) == DIM
        facade.apply_prers_deltas({0: 1.0})
        # Rich trajectory lives on the underlying SOULManager; the facade's
        # get_evolution_vector() keeps legacy (decayed SOUL.md dict) semantics
        assert facade.manager.get_evolution_vector()["magnitude"] > 0
        assert "cosine_distance" in facade.measure_signature_drift()
        assert isinstance(facade.get_evolution_modulation(), dict)
        assert len(facade.get_ghost_anchors()) == 7

    def test_facade_exposes_manager(self, config: IdentityConfig) -> None:
        facade = SoulManager(config)
        assert isinstance(facade.manager, SOULManager)
        assert facade.manager.config is config

    def test_facade_soul_path_attribute(self, config: IdentityConfig, soul_path: Path) -> None:
        facade = SoulManager(config)
        assert facade.soul_path == soul_path

    def test_facade_atomic_write_format(self, config: IdentityConfig, soul_path: Path) -> None:
        facade = SoulManager(config)
        facade.load()
        facade.save({"architectural_clarity": 0.7})
        content = soul_path.read_text(encoding="utf-8")
        assert "architectural_clarity: 0.7" in content
        assert "irreducible_core:" in content
        assert content.count("evolution_vector:") == 1

    def test_dream_module_still_imports(self) -> None:
        from identity.dream import DreamCycle

        assert DreamCycle is not None

    def test_manager_without_config_uses_default_path(self) -> None:
        m = SOULManager()
        assert m.soul_path is not None
        assert m.soul_path.name == "SOUL.md"


# ==========================================================================
# 9. Persistence (G1 §7 atomic snapshot + Hindsight)
# ==========================================================================
class TestPersistence:
    def test_save_state_creates_file(self, manager: SOULManager, state_path: Path) -> None:
        path = manager.save_state(state_path)
        assert path.exists()
        data = json.loads(path.read_text())
        assert data["version"] == SNAPSHOT_VERSION
        assert data["signature_dim"] == DIM

    def test_snapshot_schema_keys(self, manager: SOULManager, state_path: Path) -> None:
        manager.save({"x": 0.6})
        data = json.loads(manager.save_state(state_path).read_text())
        assert set(data) >= {
            "version",
            "timestamp",
            "voice_id",
            "signature_dim",
            "current_signature",
            "baseline_signature",
            "evolution_vector",
            "soul",
        }
        assert set(data["soul"]) >= {
            "evolution_vector",
            "identity_anchors",
            "irreducible_core",
            "last_updated",
        }

    def test_roundtrip_restores_signature(self, config: IdentityConfig, state_path: Path) -> None:
        m1 = SOULManager(config=config, voice_id="erika")
        m1.apply_prers_deltas({0: 1.0}, learning_rate=0.4)
        m1.save_state(state_path)

        m2 = SOULManager(config=config)
        assert m2.load_state(state_path) is True
        assert np.allclose(m2.current_signature, m1.current_signature)

    def test_roundtrip_restores_evolution(self, config: IdentityConfig, state_path: Path) -> None:
        m1 = SOULManager(config=config)
        m1.apply_prers_deltas({3: 1.0}, learning_rate=0.5)
        m1.save_state(state_path)

        m2 = SOULManager(config=config)
        m2.load_state(state_path)
        assert np.allclose(m2.evolution_vector, m1.evolution_vector)
        assert len(m2.evolution_history) == len(m1.evolution_history)

    def test_roundtrip_restores_soul_data(self, config: IdentityConfig, state_path: Path) -> None:
        m1 = SOULManager(config=config)
        m1.load()
        m1.save({"risk_calibration": 0.8})
        m1.save_state(state_path)

        m2 = SOULManager(config=config)
        m2.load_state(state_path)
        assert m2.get_soul_evolution_vector_raw()["risk_calibration"] == 0.8
        assert m2.get_identity_anchors() == DEFAULT_GHOST_ANCHORS

    def test_load_state_missing_file(self, manager: SOULManager, tmp_path: Path) -> None:
        assert manager.load_state(tmp_path / "nope.json") is False

    def test_load_state_corrupt_file(self, manager: SOULManager, state_path: Path) -> None:
        state_path.write_text("{not json")
        assert manager.load_state(state_path) is False

    def test_load_state_wrong_version(self, manager: SOULManager, state_path: Path) -> None:
        state_path.write_text(json.dumps({"version": 99, "signature_dim": DIM}))
        assert manager.load_state(state_path) is False

    def test_load_state_dim_mismatch(self, manager: SOULManager, state_path: Path) -> None:
        state_path.write_text(
            json.dumps(
                {
                    "version": SNAPSHOT_VERSION,
                    "signature_dim": 5,
                    "current_signature": [0.0] * 5,
                    "baseline_signature": [0.0] * 5,
                    "evolution_vector": [0.0] * 5,
                }
            )
        )
        assert manager.load_state(state_path) is False

    def test_load_state_failure_keeps_current_state(
        self, config: IdentityConfig, state_path: Path
    ) -> None:
        m = SOULManager(config=config, voice_id="erika")
        before = m.get_signature()
        state_path.write_text(json.dumps({"version": 99}))
        assert m.load_state(state_path) is False
        assert m.get_signature() == before

    def test_save_state_atomic_no_tmp_leftover(
        self, manager: SOULManager, state_path: Path
    ) -> None:
        manager.save_state(state_path)
        leftovers = list(state_path.parent.glob("*.tmp"))
        assert leftovers == []

    def test_default_state_path_used(self, manager: SOULManager) -> None:
        assert manager.state_path.name == "snapshot_soul_manager.json"

    def test_hindsight_fn_called_on_retain(self, config: IdentityConfig, state_path: Path) -> None:
        calls: list[dict] = []
        m = SOULManager(config=config, hindsight_retain_fn=calls.append)
        m.save_state(state_path, retain_hindsight=True)
        assert len(calls) == 1
        assert calls[0]["metadata"]["source"] == "soul_manager"

    def test_hindsight_auto_retain_when_fn_injected(
        self, config: IdentityConfig, state_path: Path
    ) -> None:
        calls: list[dict] = []
        m = SOULManager(config=config, hindsight_retain_fn=calls.append)
        m.save_state(state_path)  # auto -> retain because fn exists
        assert len(calls) == 1

    def test_hindsight_failure_does_not_break_save(
        self, config: IdentityConfig, state_path: Path
    ) -> None:
        def boom(payload: dict) -> None:
            raise RuntimeError("hindsight down")

        m = SOULManager(config=config, hindsight_retain_fn=boom)
        path = m.save_state(state_path, retain_hindsight=True)
        assert path.exists()

    def test_hindsight_disabled_by_default(self, config: IdentityConfig, state_path: Path) -> None:
        m = SOULManager(config=config)  # no fn, config URL not reachable in tests
        path = m.save_state(state_path, retain_hindsight=False)
        assert path.exists()


# ==========================================================================
# 10. Thread safety (N13 pattern)
# ==========================================================================
class TestThreadSafety:
    def test_concurrent_prers_deltas_no_corruption(self, config: IdentityConfig) -> None:
        m = SOULManager(config=config)
        errors: list[Exception] = []

        def worker(dim: int) -> None:
            try:
                for _ in range(25):
                    m.apply_prers_deltas({dim % DIM: 1.0}, learning_rate=0.2)
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        assert errors == []
        assert np.isclose(np.linalg.norm(m.get_signature()), 1.0, atol=1e-6)
        assert len(m.evolution_history) <= 100

    def test_concurrent_updates_and_reads(self, config: IdentityConfig) -> None:
        m = SOULManager(config=config, voice_id="erika")
        errors: list[Exception] = []
        stop = threading.Event()

        def writer() -> None:
            try:
                for i in range(50):
                    m.update_signature("tactical_A_W", {"success": i % 2 == 0})
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        def reader() -> None:
            try:
                while not stop.is_set():
                    m.get_evolution_modulation()
                    m.get_signature_drift()
                    m.get_signature()
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        readers = [threading.Thread(target=reader) for _ in range(3)]
        for t in readers:
            t.start()
        writer_thread = threading.Thread(target=writer)
        writer_thread.start()
        writer_thread.join(timeout=15)
        stop.set()
        for t in readers:
            t.join(timeout=5)
        assert errors == []

    def test_concurrent_save_state(self, config: IdentityConfig, tmp_path: Path) -> None:
        m = SOULManager(config=config)
        errors: list[Exception] = []

        def worker(n: int) -> None:
            try:
                m.apply_prers_deltas({n % DIM: 1.0})
                m.save_state(tmp_path / f"state_{n}.json")
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        assert errors == []
        assert len(list(tmp_path.glob("state_*.json"))) == 6
