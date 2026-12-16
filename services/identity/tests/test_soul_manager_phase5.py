"""Phase 5.4 — SOULManager frontmatter + evolution log (5.4.1-5.4.5).

Covers: frontmatter title/version/evolution_log-config parsing with
roundtrip preservation (5.4.1), apply_prers_deltas evolution log entries
with the full record format (5.4.2), get_identity_anchors 7-Ghost-Anchor
invariant from frontmatter (5.4.3), and day-based log dedup / window /
caps tests (5.4.5).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from identity.config import IdentityConfig
from identity.soul import SoulManager
from identity.soul_manager import (
    DEFAULT_GHOST_ANCHORS,
    EVOLUTION_LOG_WINDOW_DAYS,
    MAX_EVOLUTION_LOG_ENTRIES,
    MAX_EVOLUTION_LOG_SIZE_KB,
    PRERS_DIMENSIONS,
    SNAPSHOT_VERSION,
    SOULManager,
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


def _parse_entry(content: str) -> dict[str, Any]:
    """Parse a ``dream_cycle_update`` log entry into its typed fields."""
    assert content.startswith("dream_cycle_update: ")
    body = content[len("dream_cycle_update: ") :]
    fields: dict[str, str] = {}
    for part in body.split("; "):
        key, _, value = part.partition("=")
        fields[key] = value
    assert set(fields) == {
        "drift",
        "prers",
        "coupling_changes",
        "lucidity_markers",
        "insights",
    }
    return {
        "drift": float(fields["drift"]),
        "prers": json.loads(fields["prers"]),
        "coupling_changes": json.loads(fields["coupling_changes"]),
        "lucidity_markers": json.loads(fields["lucidity_markers"]),
        "insights": json.loads(fields["insights"]),
    }


# ==========================================================================
# 1. Frontmatter title / version (5.4.1)
# ==========================================================================
class TestFrontmatterTitleVersion:
    def test_default_content_has_title_and_version(
        self, manager: SOULManager
    ) -> None:
        manager.load()
        assert manager.get_title() == "SOUL.md"
        assert manager.get_version() == 1

    def test_parse_title_and_version_from_frontmatter(
        self, config: IdentityConfig, soul_path: Path
    ) -> None:
        soul_path.write_text(
            "# SOUL.md\n---\ntitle: \"Pixie Soul\"\nversion: 3\n"
            "evolution_vector:\n  architectural_clarity: 0.6\n---\n",
            encoding="utf-8",
        )
        m = SOULManager(config=config)
        m.load()
        assert m.get_title() == "Pixie Soul"
        assert m.get_version() == 3

    def test_roundtrip_preserves_title_and_version(
        self, config: IdentityConfig, soul_path: Path
    ) -> None:
        soul_path.write_text(
            "# SOUL.md\n---\ntitle: \"Pixie Soul\"\nversion: 3\n"
            "evolution_vector:\n  architectural_clarity: 0.6\n---\n",
            encoding="utf-8",
        )
        m = SOULManager(config=config)
        m.load()
        m.save({"architectural_clarity": 0.7})
        content = soul_path.read_text(encoding="utf-8")
        assert "title: Pixie Soul" in content
        assert "version: 3" in content
        m2 = SOULManager(config=config)
        m2.load()
        assert m2.get_title() == "Pixie Soul"
        assert m2.get_version() == 3

    def test_legacy_file_without_title_omits_on_save(
        self, config: IdentityConfig, soul_path: Path
    ) -> None:
        soul_path.write_text(
            "# SOUL.md\nevolution_vector:\n  architectural_clarity: 0.8\n",
            encoding="utf-8",
        )
        m = SOULManager(config=config)
        m.load()
        assert m.get_title() is None
        assert m.get_version() is None
        m.save({"architectural_clarity": 0.9})
        content = soul_path.read_text(encoding="utf-8")
        assert "title:" not in content
        assert "version:" not in content

    def test_title_getter_triggers_load(self, manager: SOULManager) -> None:
        # No explicit load() call: getters lazily load the soul file.
        assert manager.get_title() == "SOUL.md"


# ==========================================================================
# 2. Frontmatter evolution_log config (5.4.1)
# ==========================================================================
class TestEvolutionLogConfig:
    def _write_config(self, soul_path: Path, cfg_yaml: str) -> None:
        soul_path.write_text(
            f"# SOUL.md\n---\nevolution_vector: {{}}\nevolution_log:\n{cfg_yaml}---\n",
            encoding="utf-8",
        )

    def test_config_parsed_and_exposed(
        self, config: IdentityConfig, soul_path: Path
    ) -> None:
        self._write_config(soul_path, "  max_entries: 5\n  window_days: 2\n")
        m = SOULManager(config=config)
        m.load()
        cfg = m.get_evolution_log_config()
        assert cfg == {"max_entries": 5, "window_days": 2}
        # Returned as a copy
        cfg["max_entries"] = 99
        assert m.get_evolution_log_config()["max_entries"] == 5

    def test_custom_max_entries_enforced(
        self, config: IdentityConfig, soul_path: Path
    ) -> None:
        self._write_config(soul_path, "  max_entries: 3\n")
        m = SOULManager(config=config)
        m.load()
        for i in range(6):
            m.log_evolution(f"entry-{i}")
        log = m.get_evolution_log()
        assert len(log) == 3
        assert log[-1]["content"] == "entry-5"

    def test_custom_window_days_enforced(
        self, config: IdentityConfig, soul_path: Path
    ) -> None:
        self._write_config(soul_path, "  window_days: 2\n")
        m = SOULManager(config=config)
        m.load()
        old = time.time() - 3 * 86400.0
        assert m.log_evolution("stale", timestamp=old) is True
        assert m.get_evolution_log() == []
        assert m.log_evolution("recent") is True
        assert len(m.get_evolution_log()) == 1

    def test_custom_size_cap_enforced(
        self, config: IdentityConfig, soul_path: Path
    ) -> None:
        self._write_config(soul_path, "  max_size_kb: 0.05\n")
        m = SOULManager(config=config)
        m.load()
        for i in range(10):
            m.log_evolution("x" * 100 + f"-{i}")
        total = sum(len(e["content"]) for e in m.get_evolution_log())
        assert total / 1024.0 <= 0.05 + 0.02

    def test_invalid_config_falls_back_to_constants(
        self, config: IdentityConfig, soul_path: Path
    ) -> None:
        self._write_config(
            soul_path,
            "  max_entries: 0\n  window_days: \"abc\"\n  max_size_kb: -1\n",
        )
        m = SOULManager(config=config)
        m.load()
        assert m._ev_limits == (
            MAX_EVOLUTION_LOG_ENTRIES,
            EVOLUTION_LOG_WINDOW_DAYS,
            MAX_EVOLUTION_LOG_SIZE_KB,
        )

    def test_config_roundtrip_through_file(
        self, config: IdentityConfig, soul_path: Path
    ) -> None:
        self._write_config(soul_path, "  max_entries: 7\n")
        m = SOULManager(config=config)
        m.load()
        m.save({"architectural_clarity": 0.5})
        content = soul_path.read_text(encoding="utf-8")
        assert "evolution_log:" in content
        m2 = SOULManager(config=config)
        m2.load()
        assert m2.get_evolution_log_config() == {"max_entries": 7}


# ==========================================================================
# 3. apply_prers_deltas evolution log entries (5.4.2)
# ==========================================================================
class TestApplyPrersDeltasEvolutionLog:
    def test_applied_patch_logs_entry(self, manager: SOULManager) -> None:
        manager.load()
        manager.apply_prers_deltas({0: 1.0})
        log = manager.get_evolution_log()
        assert len(log) == 1
        parsed = _parse_entry(log[0]["content"])
        assert parsed["prers"] == {"PRER-1": 1.0}
        # Optional fields present but empty when not given
        assert parsed["coupling_changes"] == {}
        assert parsed["lucidity_markers"] == {}
        assert parsed["insights"] == []
        assert 0.0 <= parsed["drift"] <= 1.0

    def test_entry_contains_all_fields(self, manager: SOULManager) -> None:
        manager.load()
        manager.apply_prers_deltas(
            {0: 1.0, "PRER-7": -0.5},
            learning_rate=0.2,
            coupling_changes={"strengthened": ["tactical_A_W"]},
            lucidity_markers={"lucidity_score": 0.9, "authorship_restored": True},
            insights=["first insight"],
        )
        parsed = _parse_entry(manager.get_evolution_log()[0]["content"])
        assert parsed["prers"] == {"PRER-1": 1.0, "PRER-7": -0.5}
        assert parsed["coupling_changes"] == {"strengthened": ["tactical_A_W"]}
        assert parsed["lucidity_markers"] == {
            "lucidity_score": 0.9,
            "authorship_restored": True,
        }
        assert parsed["insights"] == ["first insight"]

    def test_entry_timestamp_is_now(self, manager: SOULManager) -> None:
        manager.load()
        before = time.time()
        manager.apply_prers_deltas({0: 1.0})
        entry = manager.get_evolution_log()[0]
        assert entry["timestamp"] >= before
        assert entry["timestamp"] <= time.time()

    def test_empty_deltas_no_entry(self, manager: SOULManager) -> None:
        manager.load()
        manager.apply_prers_deltas({})
        manager.apply_prers_deltas({999: 1.0})  # unknown dimension only
        assert manager.get_evolution_log() == []

    def test_same_day_replaces_earlier_entry(self, manager: SOULManager) -> None:
        manager.load()
        manager.apply_prers_deltas({0: 1.0}, insights=["first"])
        manager.apply_prers_deltas({3: 1.0}, insights=["second"])
        log = manager.get_evolution_log()
        assert len(log) == 1  # day dedup: latest dream_cycle_update wins
        parsed = _parse_entry(log[0]["content"])
        assert parsed["insights"] == ["second"]
        assert parsed["prers"] == {"PRER-4": 1.0}

    def test_entry_survives_save_file_roundtrip(
        self, config: IdentityConfig, soul_path: Path
    ) -> None:
        m = SOULManager(config=config)
        m.load()
        m.apply_prers_deltas(
            {0: 1.0},
            coupling_changes={"weakened": ["pattern_A_W"]},
            insights=["persisted"],
        )
        m.save({})  # empty updates -> no extra entry, writes existing log
        content = soul_path.read_text(encoding="utf-8")
        assert "dream_cycle_update:" in content
        m2 = SOULManager(config=config)
        m2.load()
        log = m2.get_evolution_log()
        assert len(log) == 1
        parsed = _parse_entry(log[0]["content"])
        assert parsed["insights"] == ["persisted"]
        assert parsed["coupling_changes"] == {"weakened": ["pattern_A_W"]}

    def test_entry_survives_snapshot_roundtrip(
        self, config: IdentityConfig, state_path: Path
    ) -> None:
        m1 = SOULManager(config=config)
        m1.load()
        m1.apply_prers_deltas(
            {8: 0.5},
            lucidity_markers={"lucidity_score": 0.75},
            insights=["snap"],
        )
        m1.save_state(state_path)
        m2 = SOULManager(config=config)
        assert m2.load_state(state_path) is True
        log = m2.get_evolution_log()
        assert len(log) == 1
        parsed = _parse_entry(log[0]["content"])
        assert parsed["lucidity_markers"] == {"lucidity_score": 0.75}
        assert parsed["insights"] == ["snap"]

    def test_two_positional_args_backcompat(self, manager: SOULManager) -> None:
        # Pre-5.4 call shape keeps working (log is file-backed after load(),
        # matching the 4.4 log_evolution contract)
        manager.load()
        manager.apply_prers_deltas({0: 1.0}, 0.2)
        assert len(manager.get_evolution_log()) == 1


# ==========================================================================
# 4. Identity anchors from frontmatter (5.4.3)
# ==========================================================================
class TestIdentityAnchorsFromFrontmatter:
    def test_partial_frontmatter_override_merges_to_seven(
        self, config: IdentityConfig, soul_path: Path
    ) -> None:
        soul_path.write_text(
            "# SOUL.md\n---\nghost_anchors:\n  3: custom_leo\n---\n",
            encoding="utf-8",
        )
        m = SOULManager(config=config)
        m.load()
        anchors = m.get_identity_anchors()
        assert len(anchors) == 7
        assert anchors[3] == "custom_leo"
        assert anchors[1] == DEFAULT_GHOST_ANCHORS[1]
        assert anchors[7] == DEFAULT_GHOST_ANCHORS[7]

    def test_full_frontmatter_override(self, config: IdentityConfig, soul_path: Path) -> None:
        full = {i: f"anchor_{i}" for i in range(1, 8)}
        lines = "".join(f"  {i}: anchor_{i}\n" for i in range(1, 8))
        soul_path.write_text(
            f"# SOUL.md\n---\nghost_anchors:\n{lines}---\n", encoding="utf-8"
        )
        m = SOULManager(config=config)
        m.load()
        assert m.get_identity_anchors() == full

    def test_set_ghost_anchors_preserves_seven(self, manager: SOULManager) -> None:
        manager.set_ghost_anchors({1: "custom", 2: "custom2"})
        anchors = manager.get_identity_anchors()
        assert len(anchors) == 7
        assert anchors[1] == "custom"
        assert anchors[2] == "custom2"
        assert anchors[4] == DEFAULT_GHOST_ANCHORS[4]

    def test_anchor_override_roundtrip_through_file(
        self, config: IdentityConfig, soul_path: Path
    ) -> None:
        m = SOULManager(config=config)
        m.load()
        m.set_ghost_anchors({4: "hand_on_hand_v2"})
        m.save({"architectural_clarity": 0.5})
        m2 = SOULManager(config=config)
        m2.load()
        anchors = m2.get_identity_anchors()
        assert len(anchors) == 7
        assert anchors[4] == "hand_on_hand_v2"


# ==========================================================================
# 5. Dedup by day (5.4.5)
# ==========================================================================
class TestDedupByDay:
    def test_same_day_same_kind_replaces(self, manager: SOULManager) -> None:
        manager.load()
        now = time.time()
        assert manager.log_evolution("note: first", timestamp=now, dedup_by_day=True)
        assert manager.log_evolution("note: second", timestamp=now, dedup_by_day=True)
        log = manager.get_evolution_log()
        assert len(log) == 1
        assert log[0]["content"] == "note: second"

    def test_different_days_append(self, manager: SOULManager) -> None:
        manager.load()
        yesterday = time.time() - 86400.0
        assert manager.log_evolution("note: one", timestamp=yesterday, dedup_by_day=True)
        assert manager.log_evolution("note: two", dedup_by_day=True)
        assert len(manager.get_evolution_log()) == 2

    def test_different_kinds_same_day_coexist(self, manager: SOULManager) -> None:
        manager.load()
        now = time.time()
        manager.log_evolution("dream_cycle_update: x", timestamp=now, dedup_by_day=True)
        manager.log_evolution("manual_note: y", timestamp=now, dedup_by_day=True)
        log = manager.get_evolution_log()
        assert len(log) == 2  # kinds differ -> no replacement

    def test_exact_content_dedup_regression(self, manager: SOULManager) -> None:
        manager.load()
        assert manager.log_evolution("same content") is True
        assert manager.log_evolution("same content") is False

    def test_dedup_by_day_default_off(self, manager: SOULManager) -> None:
        manager.load()
        now = time.time()
        manager.log_evolution("note: a", timestamp=now)
        manager.log_evolution("note: b", timestamp=now)
        # No flag -> plain append (only exact-content dedup applies)
        assert len(manager.get_evolution_log()) == 2


# ==========================================================================
# 6. Window / caps regression through the instance-limit path (5.4.5)
# ==========================================================================
class TestWindowAndCapsDefaults:
    def test_seven_day_window_default(self, manager: SOULManager) -> None:
        manager.load()
        old = time.time() - (EVOLUTION_LOG_WINDOW_DAYS + 1) * 86400.0
        manager.log_evolution("ancient", timestamp=old)
        manager.log_evolution("fresh")
        contents = [e["content"] for e in manager.get_evolution_log()]
        assert "ancient" not in contents
        assert "fresh" in contents

    def test_entry_cap_default(self, manager: SOULManager) -> None:
        manager.load()
        for i in range(MAX_EVOLUTION_LOG_ENTRIES + 10):
            manager.log_evolution(f"entry-{i}")
        log = manager.get_evolution_log()
        assert len(log) <= MAX_EVOLUTION_LOG_ENTRIES
        assert log[-1]["content"] == f"entry-{MAX_EVOLUTION_LOG_ENTRIES + 9}"

    def test_size_cap_default(self, manager: SOULManager) -> None:
        manager.load()
        big = "x" * 2000
        for i in range(20):
            manager.log_evolution(f"{big}-{i}")
        total = sum(len(e["content"]) for e in manager.get_evolution_log())
        assert total / 1024.0 <= MAX_EVOLUTION_LOG_SIZE_KB + 1.0


# ==========================================================================
# 7. Facade passthroughs (G1 §3)
# ==========================================================================
class TestFacadePhase54:
    def test_facade_forwards_prers_kwargs(self, config: IdentityConfig) -> None:
        facade = SoulManager(config)
        facade.load()
        facade.apply_prers_deltas(
            {0: 1.0},
            learning_rate=0.1,
            coupling_changes={"strengthened": ["exploratory_A_W"]},
            lucidity_markers={"lucidity_score": 0.8},
            insights=["via facade"],
        )
        parsed = _parse_entry(facade.get_evolution_log()[0]["content"])
        assert parsed["coupling_changes"] == {"strengthened": ["exploratory_A_W"]}
        assert parsed["lucidity_markers"] == {"lucidity_score": 0.8}
        assert parsed["insights"] == ["via facade"]

    def test_facade_title_version_config_passthrough(
        self, config: IdentityConfig, soul_path: Path
    ) -> None:
        soul_path.write_text(
            "# SOUL.md\n---\ntitle: \"T\"\nversion: 2\n"
            "evolution_log:\n  max_entries: 9\n---\n",
            encoding="utf-8",
        )
        facade = SoulManager(config)
        facade.load()
        assert facade.get_title() == "T"
        assert facade.get_version() == 2
        assert facade.get_evolution_log_config() == {"max_entries": 9}

    def test_facade_log_evolution_dedup_by_day(self, config: IdentityConfig) -> None:
        facade = SoulManager(config)
        facade.load()
        now = time.time()
        facade.log_evolution("note: a", timestamp=now, dedup_by_day=True)
        facade.log_evolution("note: b", timestamp=now, dedup_by_day=True)
        assert len(facade.get_evolution_log()) == 1


# ==========================================================================
# 8. Snapshot backward compatibility (v1 snapshots without new keys)
# ==========================================================================
class TestSnapshotBackcompat:
    def test_v1_snapshot_without_new_keys_loads(
        self, config: IdentityConfig, state_path: Path
    ) -> None:
        uniform = (1.0 / DIM**0.5,)
        snapshot = {
            "version": SNAPSHOT_VERSION,
            "timestamp": time.time(),
            "voice_id": None,
            "signature_dim": DIM,
            "current_signature": [uniform[0]] * DIM,
            "baseline_signature": [uniform[0]] * DIM,
            "evolution_vector": [0.0] * DIM,
            "evolution_history": [],
            "history": [],
            "soul": {
                "evolution_vector": {},
                "identity_anchors": {},
                "irreducible_core": [],
                "last_updated": 0.0,
                "ghost_anchors": {},
                "evolution_log": [],
            },
        }
        state_path.write_text(json.dumps(snapshot))
        m = SOULManager(config=config)
        assert m.load_state(state_path) is True
        assert m.get_title() is None
        assert m.get_version() is None
        assert m.get_evolution_log_config() == {}
        assert len(m.get_identity_anchors()) == 7
