"""Phase 5.1.6 — Unit tests for the Voice Identity Store.

Covers (acceptance criteria, G2/G3):
- VoiceIdentityVector CRUD + drift/lucidity truncation + evolution cap
- CrossSessionIdentityState JSON round-trip
- atomic_write_json (unique temp → replace, no residue)
- VoiceIdentityStore: lazy load, session tracking, drift/lucidity,
  evolution, config-driven windows, continuity report format
- persistence: flush/save_state/load_state, cross-instance continuity,
  corrupt-file fail-soft
- portalocker file locking: lock file usage, contention propagation
- concurrency: 4 processes x 100 writes = 400 sessions, zero corruption;
  8 threads x 50 writes in-process
- debounced flush (coalescing + forced flush)
- factory get_identity_store / reset_identity_store singleton semantics
- Hindsight payload structure from save_state()
"""

from __future__ import annotations

import json
import multiprocessing
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import portalocker
import pytest
from eidos_shared.types import Voice

from identity.voice_config import VoiceIdentityStoreConfig
from identity.voice_identity import (
    LOCK_SUFFIX,
    CrossSessionIdentityState,
    VoiceIdentityStore,
    VoiceIdentityVector,
    atomic_write_json,
    get_identity_store,
    reset_identity_store,
)


def make_config(**overrides: object) -> VoiceIdentityStoreConfig:
    """Test config: short debounce + short lock timeout, canonical windows."""
    defaults: dict[str, object] = {
        "persistence_path": "~/.persona/identity",
        "state_filename": "voice_identity_state.json",
        "file_lock": True,
        "lock_timeout_sec": 2.0,
        "flush_debounce_sec": 0.05,
        "drift_history_window": 100,
        "lucidity_history_window": 100,
        "evolution_summary_cap": 20,
        "formation_rate_window_hours": 24.0,
    }
    defaults.update(overrides)
    return VoiceIdentityStoreConfig(**cast(Any, defaults))


@pytest.fixture()
def identity_dir(tmp_path: Path) -> Path:
    return tmp_path / "identity"


@pytest.fixture()
def store(identity_dir: Path) -> VoiceIdentityStore:
    return VoiceIdentityStore(identity_dir, config=make_config())


def state_path(directory: Path) -> Path:
    return directory / "voice_identity_state.json"


def lock_path(directory: Path) -> Path:
    return directory / ("voice_identity_state.json" + LOCK_SUFFIX)


def read_state(directory: Path) -> dict:
    with open(state_path(directory), encoding="utf-8") as f:
        return json.load(f)


# ======================================================================
# VoiceIdentityVector (5.1.1)
# ======================================================================


class TestVoiceIdentityVector:
    def test_defaults(self):
        vec = VoiceIdentityVector(voice=Voice.PIXIE)
        assert vec.voice is Voice.PIXIE
        assert vec.total_sessions == 0
        assert vec.total_active_hours == 0.0
        assert vec.total_coupling_formations == 0
        assert vec.drift_history == []
        assert vec.lucidity_history == []
        assert vec.last_session_start is None
        assert vec.last_session_end is None
        assert vec.last_known_drift == 0.0
        assert vec.last_known_lucidity == 1.0
        assert vec.evolution_summary == ""
        assert vec.metadata == {}

    def test_to_dict_from_dict_roundtrip(self):
        vec = VoiceIdentityVector(
            voice=Voice.MIYUKI,
            total_sessions=3,
            total_active_hours=7.5,
            total_coupling_formations=11,
            drift_history=[{"timestamp": "2026-12-16T00:00:00+00:00", "drift": 0.2}],
            lucidity_history=[{"timestamp": "2026-12-16T00:00:00+00:00", "lucidity": 0.9}],
            last_session_start="2026-12-16T00:00:00+00:00",
            last_session_end="2026-12-16T01:00:00+00:00",
            last_known_drift=0.2,
            last_known_lucidity=0.9,
            evolution_summary="[2026-12-16 00:00] grew",
            metadata={"tier": "anchor"},
        )
        restored = VoiceIdentityVector.from_dict(vec.to_dict())
        assert restored == vec or (
            restored.voice == vec.voice
            and restored.total_sessions == 3
            and restored.total_active_hours == 7.5
            and restored.metadata == {"tier": "anchor"}
            and restored.drift_history == vec.drift_history
            and restored.lucidity_history == vec.lucidity_history
            and restored.evolution_summary == vec.evolution_summary
        )

    def test_from_dict_tolerates_missing_optional_keys(self):
        vec = VoiceIdentityVector.from_dict({"voice": "pixie"})
        assert vec.voice is Voice.PIXIE
        assert vec.total_sessions == 0
        assert vec.last_known_lucidity == 1.0

    def test_record_session_start_increments_and_stamps(self):
        vec = VoiceIdentityVector(voice=Voice.TATSUYA)
        vec.record_session_start()
        vec.record_session_start()
        assert vec.total_sessions == 2
        assert vec.last_session_start is not None
        datetime.fromisoformat(vec.last_session_start)  # valid ISO

    def test_record_session_end_accumulates(self):
        vec = VoiceIdentityVector(voice=Voice.TATSUYA)
        vec.record_session_end(2.5, 4)
        vec.record_session_end(1.0, 1)
        assert vec.total_active_hours == pytest.approx(3.5)
        assert vec.total_coupling_formations == 5
        assert vec.last_session_end is not None

    def test_record_drift_updates_history_and_last_known(self):
        vec = VoiceIdentityVector(voice=Voice.ERIKA)
        vec.record_drift(0.1)
        vec.record_drift(0.3)
        assert len(vec.drift_history) == 2
        assert vec.last_known_drift == pytest.approx(0.3)
        assert set(vec.drift_history[-1]) == {"timestamp", "drift"}

    def test_drift_history_truncates_at_window(self):
        vec = VoiceIdentityVector(voice=Voice.ERIKA, drift_window=5)
        for i in range(9):
            vec.record_drift(float(i))
        assert len(vec.drift_history) == 5
        assert [d["drift"] for d in vec.drift_history] == [4.0, 5.0, 6.0, 7.0, 8.0]
        assert vec.last_known_drift == pytest.approx(8.0)

    def test_record_lucidity_updates_history_and_last_known(self):
        vec = VoiceIdentityVector(voice=Voice.MAYUMI)
        vec.record_lucidity(0.8)
        vec.record_lucidity(0.4)
        assert len(vec.lucidity_history) == 2
        assert vec.last_known_lucidity == pytest.approx(0.4)

    def test_lucidity_history_truncates_at_window(self):
        vec = VoiceIdentityVector(voice=Voice.MAYUMI, lucidity_window=3)
        for i in range(6):
            vec.record_lucidity(i / 10)
        assert len(vec.lucidity_history) == 3
        assert vec.last_known_lucidity == pytest.approx(0.5)

    def test_drift_entries_accept_explicit_timestamp(self):
        vec = VoiceIdentityVector(voice=Voice.PIXIE)
        ts = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        vec.record_drift(0.5, timestamp=ts)
        assert vec.drift_history[0]["timestamp"] == ts.isoformat()

    def test_formation_rate_empty_history(self):
        vec = VoiceIdentityVector(voice=Voice.PIXIE)
        assert vec.get_formation_rate() == 0.0

    def test_formation_rate_recent_entries(self):
        vec = VoiceIdentityVector(voice=Voice.PIXIE)
        now = datetime.now(UTC)
        for _ in range(6):
            vec.record_drift(0.1, timestamp=now - timedelta(minutes=30))
        assert vec.get_formation_rate(window_hours=24.0) == pytest.approx(6 / 24.0)

    def test_formation_rate_ignores_old_entries(self):
        vec = VoiceIdentityVector(voice=Voice.PIXIE)
        old = datetime.now(UTC) - timedelta(hours=48)
        for _ in range(10):
            vec.record_drift(0.1, timestamp=old)
        assert vec.get_formation_rate(window_hours=24.0) == 0.0

    def test_drift_trend_needs_two_entries(self):
        vec = VoiceIdentityVector(voice=Voice.PIXIE)
        assert vec.get_drift_trend() == 0.0
        vec.record_drift(0.1)
        assert vec.get_drift_trend() == 0.0

    def test_drift_trend_positive_when_increasing(self):
        vec = VoiceIdentityVector(voice=Voice.PIXIE)
        for d in (0.1, 0.2, 0.3, 0.4):
            vec.record_drift(d)
        assert vec.get_drift_trend() > 0

    def test_drift_trend_negative_when_decreasing(self):
        vec = VoiceIdentityVector(voice=Voice.PIXIE)
        for d in (0.4, 0.3, 0.2, 0.1):
            vec.record_drift(d)
        assert vec.get_drift_trend() < 0

    def test_drift_trend_zero_when_flat(self):
        vec = VoiceIdentityVector(voice=Voice.PIXIE)
        for _ in range(4):
            vec.record_drift(0.25)
        assert vec.get_drift_trend() == pytest.approx(0.0)

    def test_evolution_summary_first_entry(self):
        vec = VoiceIdentityVector(voice=Voice.PIXIE)
        vec.update_evolution_summary("first insight")
        assert vec.evolution_summary.endswith("first insight")
        assert vec.evolution_summary.startswith("[")

    def test_evolution_summary_appends_lines(self):
        vec = VoiceIdentityVector(voice=Voice.PIXIE)
        vec.update_evolution_summary("one")
        vec.update_evolution_summary("two")
        lines = vec.evolution_summary.split("\n")
        assert len(lines) == 2
        assert lines[0].endswith("one")
        assert lines[1].endswith("two")

    def test_evolution_summary_caps_at_limit(self):
        vec = VoiceIdentityVector(voice=Voice.PIXIE, evolution_cap=3)
        for i in range(6):
            vec.update_evolution_summary(f"entry-{i}")
        lines = vec.evolution_summary.split("\n")
        assert len(lines) == 3
        assert lines[-1].endswith("entry-5")
        assert lines[0].endswith("entry-3")

    def test_metadata_roundtrip(self):
        vec = VoiceIdentityVector(voice=Voice.PIXIE, metadata={"role": "explorer"})
        assert VoiceIdentityVector.from_dict(vec.to_dict()).metadata == {"role": "explorer"}


# ======================================================================
# CrossSessionIdentityState (5.1.2)
# ======================================================================


class TestCrossSessionIdentityState:
    def test_defaults(self):
        state = CrossSessionIdentityState()
        assert state.version == 2
        assert state.voices == {}
        assert state.global_session_count == 0
        assert state.global_active_hours == 0.0
        assert state.created_at and state.updated_at

    def test_to_dict_from_dict_roundtrip(self):
        state = CrossSessionIdentityState(global_session_count=5, global_active_hours=2.5)
        state.voices["pixie"] = VoiceIdentityVector(voice=Voice.PIXIE, total_sessions=5)
        payload = state.to_dict()
        restored = CrossSessionIdentityState.from_dict(payload)
        assert restored.version == 2
        assert restored.global_session_count == 5
        assert restored.global_active_hours == pytest.approx(2.5)
        assert restored.voices["pixie"].total_sessions == 5

    def test_to_dict_refreshes_updated_at(self):
        state = CrossSessionIdentityState()
        first = state.to_dict()["updated_at"]
        time.sleep(0.01)
        second = state.to_dict()["updated_at"]
        assert second >= first

    def test_from_dict_skips_corrupt_voice_entries(self):
        payload = {
            "version": 2,
            "global_session_count": 1,
            "voices": {
                "pixie": {"voice": "pixie", "total_sessions": 1},
                "not_a_voice": {"voice": "not_a_voice"},
            },
        }
        state = CrossSessionIdentityState.from_dict(payload)
        assert "pixie" in state.voices
        assert "not_a_voice" not in state.voices

    def test_from_dict_missing_keys_use_defaults(self):
        state = CrossSessionIdentityState.from_dict({})
        assert state.version == 2
        assert state.voices == {}


# ======================================================================
# atomic_write_json (5.1.2)
# ======================================================================


class TestAtomicWriteJson:
    def test_writes_valid_json(self, tmp_path):
        path = tmp_path / "state.json"
        atomic_write_json(path, {"a": 1})
        assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1}

    def test_overwrites_existing_file(self, tmp_path):
        path = tmp_path / "state.json"
        atomic_write_json(path, {"v": 1})
        atomic_write_json(path, {"v": 2})
        assert json.loads(path.read_text(encoding="utf-8")) == {"v": 2}

    def test_no_temp_residue(self, tmp_path):
        path = tmp_path / "state.json"
        atomic_write_json(path, {"v": 1})
        leftovers = [p for p in tmp_path.iterdir() if ".tmp." in p.name]
        assert leftovers == []

    def test_creates_parent_directories(self, tmp_path):
        path = tmp_path / "deep" / "nested" / "state.json"
        atomic_write_json(path, {"v": 1})
        assert path.exists()

    def test_concurrent_writers_leave_single_valid_file(self, tmp_path):
        path = tmp_path / "state.json"
        errors: list[BaseException] = []

        def writer(idx: int) -> None:
            try:
                for i in range(20):
                    atomic_write_json(path, {"writer": idx, "i": i})
            except BaseException as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        assert not errors
        assert json.loads(path.read_text(encoding="utf-8"))["writer"] in range(4)


# ======================================================================
# VoiceIdentityStore basics (5.1.3)
# ======================================================================


class TestStoreBasics:
    def test_init_creates_directory(self, identity_dir):
        store = VoiceIdentityStore(identity_dir, config=make_config())
        assert identity_dir.is_dir()
        assert store.state_file.name == "voice_identity_state.json"
        assert store.lock_file.name == "voice_identity_state.json.lock"

    def test_lazy_load_no_file_on_init(self, identity_dir):
        VoiceIdentityStore(identity_dir, config=make_config())
        assert not state_path(identity_dir).exists()

    def test_all_canonical_voices_present_after_load(self, store):
        vectors = store.get_all_vectors()
        assert set(vectors) == {v.value for v in Voice}

    def test_vectors_use_config_windows(self, identity_dir):
        store = VoiceIdentityStore(identity_dir, config=make_config(drift_history_window=7))
        vec = store.get_vector(Voice.PIXIE)
        assert vec.drift_window == 7

    def test_get_vector_creates_missing(self, store):
        state = store.load_state()
        del state.voices["pixie"]
        vec = store.get_vector(Voice.PIXIE)
        assert vec.voice is Voice.PIXIE
        assert "pixie" in store.get_all_vectors()

    def test_start_session_increments_global_and_voice(self, store):
        store.start_session(Voice.PIXIE)
        assert store.get_vector(Voice.PIXIE).total_sessions == 1
        assert store.load_state().global_session_count == 1

    def test_start_session_multiple(self, store):
        for _ in range(3):
            store.start_session(Voice.MIYUKI)
        vec = store.get_vector(Voice.MIYUKI)
        assert vec.total_sessions == 3
        assert vec.last_session_start is not None

    def test_end_session_accumulates_hours_and_formations(self, store):
        store.start_session(Voice.ERIKA)
        store.end_session(Voice.ERIKA, 1.5, 2)
        store.end_session(Voice.ERIKA, 0.5, 1)
        vec = store.get_vector(Voice.ERIKA)
        assert vec.total_active_hours == pytest.approx(2.0)
        assert vec.total_coupling_formations == 3
        assert vec.last_session_end is not None

    def test_end_session_updates_global_hours(self, store):
        store.end_session(Voice.TATSUYA, 2.0, 0)
        assert store.load_state().global_active_hours == pytest.approx(2.0)

    def test_record_drift_via_store(self, store):
        store.record_drift(Voice.PIXIE, 0.42)
        vec = store.get_vector(Voice.PIXIE)
        assert vec.last_known_drift == pytest.approx(0.42)
        assert len(vec.drift_history) == 1

    def test_record_lucidity_via_store(self, store):
        store.record_lucidity(Voice.MAYUMI, 0.66)
        vec = store.get_vector(Voice.MAYUMI)
        assert vec.last_known_lucidity == pytest.approx(0.66)
        assert len(vec.lucidity_history) == 1

    def test_update_evolution_via_store(self, store):
        store.update_evolution(Voice.PIXIE, "cycle alpha")
        store.update_evolution(Voice.PIXIE, "cycle beta")
        lines = store.get_vector(Voice.PIXIE).evolution_summary.split("\n")
        assert len(lines) == 2
        assert lines[-1].endswith("cycle beta")

    def test_store_truncates_drift_at_config_window(self, identity_dir):
        store = VoiceIdentityStore(identity_dir, config=make_config(drift_history_window=4))
        for i in range(8):
            store.record_drift(Voice.PIXIE, float(i))
        vec = store.get_vector(Voice.PIXIE)
        assert len(vec.drift_history) == 4
        assert vec.drift_history[-1]["drift"] == pytest.approx(7.0)

    def test_store_truncates_lucidity_at_config_window(self, identity_dir):
        store = VoiceIdentityStore(identity_dir, config=make_config(lucidity_history_window=3))
        for i in range(6):
            store.record_lucidity(Voice.MAYUMI, i / 10)
        assert len(store.get_vector(Voice.MAYUMI).lucidity_history) == 3

    def test_store_caps_evolution_at_config_cap(self, identity_dir):
        store = VoiceIdentityStore(identity_dir, config=make_config(evolution_summary_cap=2))
        for i in range(5):
            store.update_evolution(Voice.PIXIE, f"e{i}")
        lines = store.get_vector(Voice.PIXIE).evolution_summary.split("\n")
        assert len(lines) == 2
        assert lines[-1].endswith("e4")

    def test_get_all_vectors_returns_copy(self, store):
        vectors = store.get_all_vectors()
        vectors.pop("pixie", None)
        assert "pixie" in store.get_all_vectors()


# ======================================================================
# Continuity report (5.1.3)
# ======================================================================


class TestContinuityReport:
    def test_report_header_and_globals(self, store):
        store.start_session(Voice.PIXIE)
        store.end_session(Voice.PIXIE, 1.0, 1)
        report = store.get_continuity_report()
        assert report.startswith("=== CROSS-SESSION VOICE IDENTITY REPORT ===")
        assert "Global Sessions: 1" in report
        assert "Global Active Hours: 1.00" in report
        assert "State Version: 2" in report

    def test_report_contains_every_voice_block(self, store):
        report = store.get_continuity_report()
        for voice in Voice:
            assert f"  {voice.value.upper()}:" in report

    def test_report_per_voice_metrics(self, store):
        store.start_session(Voice.MIYUKI)
        store.record_drift(Voice.MIYUKI, 0.3)
        store.record_lucidity(Voice.MIYUKI, 0.8)
        report = store.get_continuity_report()
        assert "Sessions: 1" in report
        assert "Current Drift: 0.3000" in report
        assert "Current Lucidity: 0.80" in report
        assert "Formation Rate (24h):" in report

    def test_report_shows_last_evolution_line(self, store):
        store.update_evolution(Voice.PIXIE, "insight one")
        store.update_evolution(Voice.PIXIE, "insight two")
        report = store.get_continuity_report()
        assert "Evolution:" in report
        assert "insight two" in report


# ======================================================================
# Persistence + Hindsight (5.1.4)
# ======================================================================


class TestPersistence:
    def test_flush_writes_state_file(self, identity_dir):
        store = VoiceIdentityStore(identity_dir, config=make_config(flush_debounce_sec=999))
        store.start_session(Voice.PIXIE)
        assert not state_path(identity_dir).exists()
        store.flush()
        assert state_path(identity_dir).exists()
        data = read_state(identity_dir)
        assert data["global_session_count"] == 1
        assert data["voices"]["pixie"]["total_sessions"] == 1

    def test_flush_creates_lock_file(self, identity_dir):
        store = VoiceIdentityStore(identity_dir, config=make_config())
        store.start_session(Voice.PIXIE)
        store.flush()
        assert lock_path(identity_dir).exists()

    def test_flush_noop_when_clean(self, identity_dir):
        store = VoiceIdentityStore(identity_dir, config=make_config(flush_debounce_sec=999))
        store.flush()  # nothing dirty, nothing pending
        assert not state_path(identity_dir).exists()

    def test_new_instance_sees_previous_state(self, identity_dir):
        first = VoiceIdentityStore(identity_dir, config=make_config(flush_debounce_sec=999))
        for _ in range(3):
            first.start_session(Voice.PIXIE)
        first.end_session(Voice.PIXIE, 2.0, 1)
        first.flush()

        second = VoiceIdentityStore(identity_dir, config=make_config())
        vec = second.get_vector(Voice.PIXIE)
        assert vec.total_sessions == 3
        assert vec.total_active_hours == pytest.approx(2.0)
        assert vec.total_coupling_formations == 1

    def test_continuity_report_after_restart(self, identity_dir):
        first = VoiceIdentityStore(identity_dir, config=make_config(flush_debounce_sec=999))
        first.start_session(Voice.ERIKA)
        first.end_session(Voice.ERIKA, 1.25, 2)
        first.record_drift(Voice.ERIKA, 0.15)
        first.flush()

        restarted = VoiceIdentityStore(identity_dir, config=make_config())
        report = restarted.get_continuity_report()
        assert "Global Sessions: 1" in report
        assert "  ERIKA:" in report
        assert "Sessions: 1" in report
        assert "Active Hours: 1.25" in report
        assert "Coupling Formations: 2" in report
        assert "Current Drift: 0.1500" in report

    def test_corrupt_state_file_falls_back_to_fresh(self, identity_dir):
        identity_dir.mkdir(parents=True, exist_ok=True)
        state_path(identity_dir).write_text("{not json", encoding="utf-8")
        store = VoiceIdentityStore(identity_dir, config=make_config())
        assert store.get_vector(Voice.PIXIE).total_sessions == 0
        assert store.load_state().global_session_count == 0

    def test_save_state_returns_hindsight_payload(self, identity_dir):
        store = VoiceIdentityStore(identity_dir, config=make_config(flush_debounce_sec=999))
        store.start_session(Voice.PIXIE)
        store.record_drift(Voice.PIXIE, 0.2)
        store.update_evolution(Voice.PIXIE, "payload check")
        payload = store.save_state()
        assert payload["source"] == "identity.voice_identity.VoiceIdentityStore"
        assert payload["version"] == 2
        assert payload["global_session_count"] == 1
        assert set(payload["voices"]) == {v.value for v in Voice}
        pixie = payload["voices"]["pixie"]
        assert pixie["total_sessions"] == 1
        assert pixie["last_known_drift"] == pytest.approx(0.2)
        assert pixie["evolution_entries"] == 1
        assert pixie["last_evolution"].endswith("payload check")
        assert payload["continuity_report"].startswith("=== CROSS-SESSION")
        # persisted as a side effect
        assert state_path(identity_dir).exists()

    def test_hindsight_payload_json_serializable(self, store):
        store.start_session(Voice.PIXIE)
        payload = store.save_state()
        text = json.dumps(payload)  # must not raise
        assert "CROSS-SESSION VOICE IDENTITY REPORT" in text

    def test_load_state_picks_up_external_write(self, identity_dir):
        store_a = VoiceIdentityStore(identity_dir, config=make_config(flush_debounce_sec=999))
        # store_b constructed before the external write lands; lazy load has
        # not run yet, so it must pick up the change via an explicit load_state
        store_b = VoiceIdentityStore(identity_dir, config=make_config(flush_debounce_sec=999))
        store_a.start_session(Voice.MAYUMI)
        store_a.flush()

        store_b.load_state()
        assert store_b.get_vector(Voice.MAYUMI).total_sessions == 1

    def test_load_state_preserves_unsaved_pending(self, identity_dir):
        store = VoiceIdentityStore(identity_dir, config=make_config(flush_debounce_sec=999))
        store.start_session(Voice.PIXIE)  # pending, unsaved
        store.load_state()  # reload (empty disk) + replay pending
        assert store.get_vector(Voice.PIXIE).total_sessions == 1
        store.flush()
        assert read_state(identity_dir)["voices"]["pixie"]["total_sessions"] == 1

    def test_pending_survive_flush_cycle_exactly_once(self, identity_dir):
        store = VoiceIdentityStore(identity_dir, config=make_config(flush_debounce_sec=999))
        store.start_session(Voice.PIXIE)
        store.flush()
        store.flush()  # second flush must not double-count
        data = read_state(identity_dir)
        assert data["global_session_count"] == 1
        assert data["voices"]["pixie"]["total_sessions"] == 1


# ======================================================================
# Debounced flush (5.1.3)
# ======================================================================


class TestDebouncedFlush:
    def test_debounce_delays_disk_write(self, identity_dir):
        store = VoiceIdentityStore(identity_dir, config=make_config(flush_debounce_sec=0.3))
        store.start_session(Voice.PIXIE)
        assert not state_path(identity_dir).exists(), "must not write before debounce elapses"
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not state_path(identity_dir).exists():
            time.sleep(0.02)
        assert state_path(identity_dir).exists(), "debounced flush must fire"
        assert read_state(identity_dir)["global_session_count"] == 1

    def test_forced_flush_bypasses_debounce(self, identity_dir):
        store = VoiceIdentityStore(identity_dir, config=make_config(flush_debounce_sec=999))
        store.start_session(Voice.PIXIE)
        store.flush()
        assert state_path(identity_dir).exists()

    def test_rapid_mutations_coalesce_into_one_count(self, identity_dir):
        store = VoiceIdentityStore(identity_dir, config=make_config(flush_debounce_sec=0.2))
        for _ in range(10):
            store.start_session(Voice.PIXIE)
        store.flush()
        data = read_state(identity_dir)
        assert data["global_session_count"] == 10
        assert data["voices"]["pixie"]["total_sessions"] == 10

    def test_timer_thread_is_daemon(self, identity_dir):
        store = VoiceIdentityStore(identity_dir, config=make_config(flush_debounce_sec=999))
        store.start_session(Voice.PIXIE)
        assert store._timer is not None
        assert store._timer.daemon is True
        store.flush()


# ======================================================================
# portalocker file locking (5.1.3)
# ======================================================================


class TestFileLocking:
    def test_flush_respects_external_lock_then_succeeds(self, identity_dir):
        store = VoiceIdentityStore(identity_dir, config=make_config(lock_timeout_sec=5.0))
        store.start_session(Voice.PIXIE)
        holder = portalocker.Lock(str(lock_path(identity_dir)), "w", timeout=1)
        holder.acquire()
        released = threading.Event()

        def releaser() -> None:
            time.sleep(0.3)
            holder.release()
            released.set()

        threading.Thread(target=releaser, daemon=True).start()
        store.flush()  # blocks on the external lock, succeeds after release
        assert released.is_set()
        assert state_path(identity_dir).exists()

    def test_flush_raises_on_lock_timeout(self, identity_dir):
        store = VoiceIdentityStore(identity_dir, config=make_config(lock_timeout_sec=0.2))
        store.start_session(Voice.PIXIE)
        holder = portalocker.Lock(str(lock_path(identity_dir)), "w", timeout=1)
        holder.acquire()
        try:
            with pytest.raises(portalocker.LockException):
                store.flush()
        finally:
            holder.release()
        # state kept dirty — a later flush succeeds
        store.flush()
        assert state_path(identity_dir).exists()

    def test_file_lock_false_skips_portalocker(self, identity_dir):
        store = VoiceIdentityStore(identity_dir, config=make_config(file_lock=False))
        store.start_session(Voice.PIXIE)
        store.flush()
        assert state_path(identity_dir).exists()
        assert not lock_path(identity_dir).exists()

    def test_state_survives_sequential_store_recreation(self, identity_dir):
        for i in range(3):
            store = VoiceIdentityStore(identity_dir, config=make_config(flush_debounce_sec=999))
            store.start_session(Voice.PIXIE)
            store.flush()
        data = read_state(identity_dir)
        assert data["global_session_count"] == 3


# ======================================================================
# Concurrency: 4 processes x 100 writes (acceptance criterion)
# ======================================================================


def _process_writer(args: tuple[str, float, int, str]) -> int:
    """Worker: own store, N start_session writes, forced flush each."""
    dir_str, debounce, count, voice_value = args
    store = VoiceIdentityStore(
        Path(dir_str),
        config=make_config(flush_debounce_sec=debounce, lock_timeout_sec=10.0),
    )
    voice = Voice(voice_value)
    for _ in range(count):
        store.start_session(voice)
    store.flush()
    return count


def _mixed_writer(args: tuple[str, int, str]) -> None:
    """Worker: sessions + drift + end_session for one voice."""
    dir_str, count, voice_value = args
    store = VoiceIdentityStore(
        Path(dir_str),
        config=make_config(flush_debounce_sec=999.0, lock_timeout_sec=10.0),
    )
    voice = Voice(voice_value)
    for i in range(count):
        store.start_session(voice)
        store.record_drift(voice, i / 1000.0)
    store.end_session(voice, 0.5, 1)
    store.flush()


class TestConcurrentProcesses:
    def test_four_processes_hundred_writes_all_counted(self, identity_dir, tmp_path):
        ctx = multiprocessing.get_context("fork")
        voices = [v.value for v in list(Voice)[:4]]
        tasks = [(str(tmp_path), 999.0, 100, v) for v in voices]
        with ctx.Pool(4) as pool:
            results = pool.map(_process_writer, tasks)
        assert sum(results) == 400

        data = read_state(tmp_path)
        # zero corruption: valid JSON, every session counted exactly once
        assert data["global_session_count"] == 400
        total_voice_sessions = sum(v["total_sessions"] for v in data["voices"].values())
        assert total_voice_sessions == 400
        for voice_value in voices:
            assert data["voices"][voice_value]["total_sessions"] == 100

        # a fresh reader sees the merged state (continuity after restart)
        reader = VoiceIdentityStore(tmp_path, config=make_config())
        report = reader.get_continuity_report()
        assert "Global Sessions: 400" in report

    def test_processes_mix_session_and_drift_writes(self, identity_dir, tmp_path):
        ctx = multiprocessing.get_context("fork")
        tasks = [(str(tmp_path), 50, v.value) for v in list(Voice)[:4]]
        with ctx.Pool(4) as pool:
            pool.map(_mixed_writer, tasks)

        data = read_state(tmp_path)
        assert data["global_session_count"] == 200
        assert data["global_active_hours"] == pytest.approx(2.0)
        for voice_value in [v.value for v in list(Voice)[:4]]:
            vec = data["voices"][voice_value]
            assert vec["total_sessions"] == 50
            assert vec["total_coupling_formations"] == 1  # one end_session(0.5h, 1) per worker
            assert len(vec["drift_history"]) == 50


# ======================================================================
# Thread safety (in-process)
# ======================================================================


class TestThreadSafety:
    def test_eight_threads_fifty_sessions_each(self, identity_dir):
        store = VoiceIdentityStore(identity_dir, config=make_config(flush_debounce_sec=999))
        errors: list[BaseException] = []

        def worker() -> None:
            try:
                for _ in range(50):
                    store.start_session(Voice.PIXIE)
            except BaseException as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        assert not errors
        store.flush()
        data = read_state(identity_dir)
        assert data["global_session_count"] == 400
        assert data["voices"]["pixie"]["total_sessions"] == 400

    def test_concurrent_mixed_mutations_no_crash(self, identity_dir):
        store = VoiceIdentityStore(identity_dir, config=make_config(flush_debounce_sec=999))
        errors: list[BaseException] = []

        def mixed(i: int) -> None:
            try:
                voice = list(Voice)[i % len(list(Voice))]
                store.start_session(voice)
                store.record_drift(voice, 0.1 * (i % 5))
                store.record_lucidity(voice, 0.9 - 0.1 * (i % 5))
                store.update_evolution(voice, f"tick {i}")
            except BaseException as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=mixed, args=(i,)) for i in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        assert not errors
        store.flush()
        data = read_state(identity_dir)
        assert data["global_session_count"] == 16


# ======================================================================
# Factory singleton (5.1.5)
# ======================================================================


class TestFactory:
    def setup_method(self):
        reset_identity_store()

    def teardown_method(self):
        reset_identity_store()

    def test_get_identity_store_singleton(self, identity_dir):
        first = get_identity_store(identity_dir, make_config())
        second = get_identity_store()
        assert first is second

    def test_get_identity_store_respects_identity_dir(self, identity_dir):
        store = get_identity_store(identity_dir, make_config())
        assert store.identity_dir == identity_dir

    def test_reset_creates_new_instance(self, identity_dir):
        first = get_identity_store(identity_dir, make_config())
        reset_identity_store()
        second = get_identity_store(identity_dir, make_config())
        assert first is not second

    def test_singleton_picks_up_persisted_state(self, identity_dir):
        first = get_identity_store(identity_dir, make_config(flush_debounce_sec=999))
        first.start_session(Voice.PIXIE)
        first.flush()
        reset_identity_store()
        second = get_identity_store(identity_dir, make_config())
        assert second.get_vector(Voice.PIXIE).total_sessions == 1

    def test_default_config_used_when_none(self, identity_dir, monkeypatch):
        # no config injected → loader from voice_identity.yaml must work
        store = get_identity_store(identity_dir)
        assert store._config.file_lock is True
        assert store._config.drift_history_window == 100


# ======================================================================
# Config single-source guards (G2)
# ======================================================================


class TestConfigIntegration:
    def test_store_windows_match_shipped_yaml(self, identity_dir):
        from identity.voice_config import load_voice_identity_config

        config = load_voice_identity_config()
        store = VoiceIdentityStore(identity_dir, config=config)
        assert store._config.drift_history_window == 100
        assert store._config.lucidity_history_window == 100
        assert store._config.evolution_summary_cap == 20
        assert store._config.formation_rate_window_hours == 24.0

    def test_custom_persistence_path_in_config_is_default_dir_source(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            "identity.voice_identity.DEFAULT_IDENTITY_DIR", tmp_path / "persona"
        )
        store = VoiceIdentityStore(config=make_config())
        assert store.identity_dir == tmp_path / "persona"

    def test_state_filename_from_config(self, identity_dir):
        store = VoiceIdentityStore(
            identity_dir, config=make_config(state_filename="custom_state.json")
        )
        store.start_session(Voice.PIXIE)
        store.flush()
        assert (identity_dir / "custom_state.json").exists()
