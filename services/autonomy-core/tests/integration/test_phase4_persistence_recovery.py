"""Phase 4.17.6 — Persistence recovery integration (G7).

Validates the G1 §7 persistence contract across a REAL process boundary:

    session 1: populate every reality-grounding module
               (RealityTestingLayer, SocialModel, SelfEfficacyTracker,
               RuminationDetector, StateVector Phase 4 fields)
               -> atomic shared-snapshot save + StateVector save
               -> hard process exit (os._exit — no graceful shutdown)
    session 2 ("restart"): fresh instances, load from disk
               -> verify EVERY piece of grounding state survived

Plus in-process recovery contracts: shared-snapshot section coexistence,
corrupt-snapshot fail-soft (load_error, no crash), backup rotation, and
atomic-write hygiene (no temp leftovers).

Run under plain pytest (no pytest-cov on this toolchain).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from autonomy_core.config import AutonomyConfig
from autonomy_core.reality_testing import RealityTestingLayer
from autonomy_core.rumination import RuminationDetector
from autonomy_core.self_efficacy import SelfEfficacyTracker
from autonomy_core.social_model import SocialModel
from autonomy_core.state import StateVector, StateVectorPersistence

# ======================================================================
# SUBPROCESS SCRIPTS — two genuinely separate processes
# ======================================================================

SESSION1_SCRIPT = '''
import json, os, sys
from pathlib import Path

BASE = Path(sys.argv[1])
SNAP = BASE / "snapshot.json"
STATE = BASE / "state_vector.json"

from autonomy_core.config import AutonomyConfig
from autonomy_core.reality_testing import RealityTestingLayer
from autonomy_core.social_model import SocialModel
from autonomy_core.self_efficacy import SelfEfficacyTracker
from autonomy_core.rumination import RuminationDetector
from autonomy_core.stress import CouplingStressDetector
from autonomy_core.state import StateVector, StateVectorPersistence

config = AutonomyConfig(state_vector_path=STATE)
layer = RealityTestingLayer(config=config, state_dir=BASE, session_id="persist")
social = SocialModel(config=config, state_dir=BASE, session_id="persist")
tracker = SelfEfficacyTracker(config=config, state_dir=BASE, session_id="persist")
rum = RuminationDetector(config=config, state_dir=BASE, session_id="persist")
stress = CouplingStressDetector(
    config,
    reality_testing=layer,
    social_model=social,
    events_path=BASE / "stress_events.jsonl",
)

# -- populate every grounding surface ----------------------------------
layer.execute_and_measure("file_read", actual_outcome=True)
layer.execute_and_measure("file_read", actual_outcome=True)
layer.execute_and_measure("file_read", actual_outcome=False)
for _ in range(5):
    social.observe_outcome("coordinate", success=True)
social.observe_outcome("request", success=False)
for _ in range(10):
    tracker.update_mastery(True, domain="file_read")
tracker.update_mastery(False)
for i in range(6):
    rum.observe({
        "direction": [0.1 * i, 0.2, 0.3],
        "ground_alignment": 0.8,
        "persistence": 0.2,
    })

# -- G1 §7: one shared atomic snapshot, per-module sections -------------
layer.save_state(path=SNAP)
social.save_state(path=SNAP)
tracker.save_state(path=SNAP)
rum.save_state(path=SNAP)

# -- StateVector: every Phase 4 field written back ----------------------
sv = StateVector()
sv.reality_testing_state = layer.get_coupling_quality_report()
sv.social_model_state = social.get_social_coupling_report()
sv.apperception_vector = {
    "status": "ok", "coherence": 0.77, "thought_vector": [0.1, 0.2, 0.3],
}
stress.sync_to_state_vector(sv)
rum.sync_to_state_vector(sv)
tracker.sync_to_state_vector(sv)
StateVectorPersistence(config).save(sv)

# -- report session-1 values, then HARD-exit (kill semantics) -----------
rate = layer.get_tool_rate("file_read")
out = {
    "tool_ewma": rate.ewma_rate,
    "tool_total": rate.total_count,
    "tool_reliability": layer.get_tool_reliability("file_read"),
    "coordinate_reliability": social.get_intent_reliability("coordinate"),
    "request_reliability": social.get_intent_reliability("request"),
    "mastery_file_read": tracker.get_mastery("file_read"),
    "rum_window": len(rum._window),
    "sv_coherence": sv.apperception_vector["coherence"],
    "sv_dominant": sv.stress_3channel.get("dominant_channel"),
    "snapshot_keys": sorted(json.loads(SNAP.read_text()).keys()),
}
sys.stdout.write("SESSION1:" + json.dumps(out))
sys.stdout.flush()
os._exit(0)  # hard kill: no atexit, no graceful shutdown
'''

SESSION2_SCRIPT = '''
import json, sys
from pathlib import Path

BASE = Path(sys.argv[1])
SNAP = BASE / "snapshot.json"
STATE = BASE / "state_vector.json"

from autonomy_core.config import AutonomyConfig
from autonomy_core.reality_testing import RealityTestingLayer
from autonomy_core.social_model import SocialModel
from autonomy_core.self_efficacy import SelfEfficacyTracker
from autonomy_core.rumination import RuminationDetector
from autonomy_core.state import StateVectorPersistence

config = AutonomyConfig(state_vector_path=STATE)

# Fresh instances — nothing carried in memory across the process boundary
layer = RealityTestingLayer(config=config, state_dir=BASE, session_id="persist")
social = SocialModel(config=config, state_dir=BASE, session_id="persist")
tracker = SelfEfficacyTracker(config=config, state_dir=BASE, session_id="persist")
rum = RuminationDetector(config=config, state_dir=BASE, session_id="persist")

loaded = {
    "reality_testing": layer.load_state(path=SNAP),
    "social_model": social.load_state(path=SNAP),
    "self_efficacy": tracker.load_state(path=SNAP),
    "rumination": rum.load_state(path=SNAP),
}
sv = StateVectorPersistence(config).load()
snapshot = json.loads(SNAP.read_text())

rate = layer.get_tool_rate("file_read")
out = {
    "loaded": loaded,
    "load_errors": {
        "reality_testing": layer.load_error,
        "social_model": social.load_error,
        "self_efficacy": tracker.load_error,
        "rumination": rum.load_error,
    },
    "tool_ewma": rate.ewma_rate if rate else None,
    "tool_total": rate.total_count if rate else None,
    "tool_reliability": layer.get_tool_reliability("file_read") if rate else None,
    "coordinate_reliability": social.get_intent_reliability("coordinate"),
    "request_reliability": social.get_intent_reliability("request"),
    "mastery_file_read": tracker.get_mastery("file_read"),
    "rum_window": len(rum._window),
    "sv_coherence": sv.apperception_vector.get("coherence"),
    "sv_thought_vector": sv.apperception_vector.get("thought_vector"),
    "sv_dominant": sv.stress_3channel.get("dominant_channel"),
    "sv_rumination_status": bool(sv.rumination_status),
    "sv_self_efficacy": bool(sv.self_efficacy_scores),
    "sv_reality_testing_state": bool(sv.reality_testing_state),
    "sv_social_model_state": bool(sv.social_model_state),
    "snapshot_sections": {
        k: (k in snapshot)
        for k in ("reality_testing", "social_model", "self_efficacy", "rumination")
    },
}
sys.stdout.write("SESSION2:" + json.dumps(out))
'''


def run_script(base: Path, script: str) -> str:
    script_path = base / f"_session_{abs(hash(script)) % 10**8}.py"
    script_path.write_text(script)
    proc = subprocess.run(
        [sys.executable, str(script_path), str(base)],
        capture_output=True,
        text=True,
        cwd=str(base),
        timeout=120,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"session script failed rc={proc.returncode}\n"
            f"STDOUT: {proc.stdout[-2000:]}\nSTDERR: {proc.stderr[-2000:]}"
        )
    return proc.stdout


# ======================================================================
# 4.17.6 — SAVE → KILL PROCESS → RESTART → VERIFY
# ======================================================================


class TestProcessRestartRecovery:
    def test_full_grounding_state_survives_hard_restart(self, tmp_path):
        """The core G7 acceptance test: two separate OS processes."""
        out1 = run_script(tmp_path, SESSION1_SCRIPT)
        assert out1.startswith("SESSION1:")
        s1 = json.loads(out1.removeprefix("SESSION1:"))

        # Session 1 hard-exited via os._exit(0): no graceful shutdown ran.
        # Everything below must come from disk only.
        out2 = run_script(tmp_path, SESSION2_SCRIPT)
        assert out2.startswith("SESSION2:")
        s2 = json.loads(out2.removeprefix("SESSION2:"))

        # -- every module loaded its section cleanly -----------------------
        assert s2["loaded"] == {
            "reality_testing": True,
            "social_model": True,
            "self_efficacy": True,
            "rumination": True,
        }
        assert all(err is None for err in s2["load_errors"].values())

        # -- RealityTestingLayer: tool success rates restored ---------------
        assert s2["tool_ewma"] == pytest.approx(s1["tool_ewma"])
        assert s2["tool_total"] == s1["tool_total"] == 3
        assert s2["tool_reliability"] == pytest.approx(s1["tool_reliability"])

        # -- SocialModel: intent outcome stats restored ----------------------
        assert s2["coordinate_reliability"] == pytest.approx(
            s1["coordinate_reliability"]
        )
        assert s2["request_reliability"] == pytest.approx(s1["request_reliability"])

        # -- SelfEfficacyTracker: mastery restored ---------------------------
        assert s2["mastery_file_read"] == pytest.approx(s1["mastery_file_read"])

        # -- RuminationDetector: thought window restored ---------------------
        assert s2["rum_window"] == s1["rum_window"] == 6

        # -- StateVector: all Phase 4 fields restored -------------------------
        assert s2["sv_coherence"] == pytest.approx(s1["sv_coherence"])
        assert s2["sv_thought_vector"] == [0.1, 0.2, 0.3]
        assert s2["sv_dominant"] == s1["sv_dominant"]
        assert s2["sv_rumination_status"] is True
        assert s2["sv_self_efficacy"] is True
        assert s2["sv_reality_testing_state"] is True
        assert s2["sv_social_model_state"] is True

        # -- shared snapshot holds all four module sections ------------------
        assert s2["snapshot_sections"] == {
            "reality_testing": True,
            "social_model": True,
            "self_efficacy": True,
            "rumination": True,
        }

    def test_restart_without_prior_state_starts_clean(self, tmp_path):
        """No snapshot on disk => load_state returns False (fail-soft),
        fresh instances keep their priors; nothing crashes."""
        config = AutonomyConfig(state_vector_path=tmp_path / "sv.json")
        layer = RealityTestingLayer(
            config=config, state_dir=tmp_path, session_id="fresh"
        )
        assert layer.load_state(path=tmp_path / "missing.json") is False
        assert layer.load_error is not None
        reliability = layer.get_tool_reliability("file_read")
        assert 0.0 <= reliability <= 1.0  # prior-based, no crash on missing state
        sv = StateVectorPersistence(config).load()  # no file => default StateVector
        assert sv.apperception_vector == {}
        assert sv.tick_count == 0


# ======================================================================
# IN-PROCESS PERSISTENCE CONTRACTS
# ======================================================================


class TestSnapshotContracts:
    def test_shared_snapshot_sections_coexist(self, tmp_path):
        """G1 §7: one JSON file, per-module sections, no clobbering."""
        config = AutonomyConfig(state_vector_path=tmp_path / "sv.json")
        snap = tmp_path / "snapshot.json"
        layer = RealityTestingLayer(
            config=config, state_dir=tmp_path, session_id="s"
        )
        social = SocialModel(config=config, state_dir=tmp_path, session_id="s")
        tracker = SelfEfficacyTracker(
            config=config, state_dir=tmp_path, session_id="s"
        )
        rum = RuminationDetector(config=config, state_dir=tmp_path, session_id="s")

        layer.execute_and_measure("file_read", actual_outcome=True)
        social.observe_outcome("coordinate", success=True)
        tracker.update_mastery(True, domain="file_read")
        rum.observe({"direction": [0.1, 0.2], "ground_alignment": 0.9})

        layer.save_state(path=snap)
        social.save_state(path=snap)
        tracker.save_state(path=snap)
        rum.save_state(path=snap)

        data = json.loads(snap.read_text())
        for section in (
            "reality_testing",
            "social_model",
            "self_efficacy",
            "rumination",
        ):
            assert section in data, f"section {section} missing from snapshot"

        # All four reload independently from the SAME file
        layer2 = RealityTestingLayer(
            config=config, state_dir=tmp_path, session_id="s"
        )
        social2 = SocialModel(config=config, state_dir=tmp_path, session_id="s")
        tracker2 = SelfEfficacyTracker(
            config=config, state_dir=tmp_path, session_id="s"
        )
        rum2 = RuminationDetector(config=config, state_dir=tmp_path, session_id="s")
        assert layer2.load_state(path=snap) is True
        assert social2.load_state(path=snap) is True
        assert tracker2.load_state(path=snap) is True
        assert rum2.load_state(path=snap) is True
        rate = layer2.get_tool_rate("file_read")
        assert rate is not None and rate.total_count == 1
        assert tracker2.get_mastery("file_read") > tracker2.prior

    def test_corrupt_snapshot_fail_soft(self, tmp_path):
        """Garbage on disk => load_state False + load_error, no crash."""
        config = AutonomyConfig(state_vector_path=tmp_path / "sv.json")
        snap = tmp_path / "snapshot.json"
        snap.write_text("{not valid json!!")
        layer = RealityTestingLayer(
            config=config, state_dir=tmp_path, session_id="s"
        )
        assert layer.load_state(path=snap) is False
        assert layer.load_error
        # Module stays usable with priors
        rate = layer.execute_and_measure("file_read", actual_outcome=True)
        assert rate.total_count == 1

    def test_save_is_atomic_no_tmp_leftovers(self, tmp_path):
        config = AutonomyConfig(state_vector_path=tmp_path / "sv.json")
        layer = RealityTestingLayer(
            config=config, state_dir=tmp_path, session_id="s"
        )
        layer.execute_and_measure("file_read", actual_outcome=True)
        snap = tmp_path / "snapshot.json"
        layer.save_state(path=snap)
        leftovers = [p for p in tmp_path.iterdir() if p.name.startswith(".snapshot_")]
        assert leftovers == []
        assert snap.exists()

    def test_state_vector_backup_rotation(self, tmp_path):
        config = AutonomyConfig(state_vector_path=tmp_path / "sv.json")
        persistence = StateVectorPersistence(config)
        for i in range(3):
            sv = StateVector()
            sv.tick_count = i
            persistence.save(sv)
        assert (tmp_path / "sv.json").exists()
        assert (tmp_path / "sv.bak1").exists()
        # Latest state is the live file
        assert persistence.load().tick_count == 2

    def test_default_snapshot_paths_are_session_scoped(self, tmp_path, monkeypatch):
        """Default save path (no explicit arg) is <state_dir>/snapshot_<session>.json."""
        config = AutonomyConfig(state_vector_path=tmp_path / "sv.json")
        layer = RealityTestingLayer(
            config=config, state_dir=tmp_path, session_id="sess-42"
        )
        layer.execute_and_measure("file_read", actual_outcome=True)
        result = layer.save_state()
        assert Path(result["path"]).name == "snapshot_sess-42.json"
        assert Path(result["path"]).parent == tmp_path
