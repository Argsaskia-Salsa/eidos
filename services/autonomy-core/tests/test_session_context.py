"""Phase 5.8.6.1 — SessionContextLoader (autonomy_core/session_context.py).

Covers: identity.md hydration into ``StateVector.session_identity`` at tick
startup, tick-end save when SOUL.md's mtime changed, fail-soft degradation
(missing files, missing identity service), the hindsight_retain payload
hand-off, StateVector persistence round-trip of the new field, and the
Phase4TickLoop wiring (hydrate at tick start / save at tick end).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from autonomy_core.session_context import (
    IDENTITY_FILENAME,
    SessionContextLoader,
    load_session_context,
    save_session_context,
)
from autonomy_core.state import StateVector

# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


# Single-line evolution log entry (must stay one physical line — the parser
# matches soul_manager's ``- <iso> | <content>`` line format).
_LOG_LINE = (
    '- 2026-12-15T05:00:00+00:00 | dream_cycle_update: drift=0.4200; '
    'prers={"PRER-1": 0.5}; '
    'coupling_changes={"strengthened": ["exploratory_A_W"]}; '
    'lucidity_markers={"lucidity_score": 0.8}; '
    'insights=["PRER-1 baseline raised"]'
)

SOUL_CONTENT = f"""# SOUL.md
---
title: "Pixie"
version: 1
identity_anchors:
  name: "Pixie"
  role: "Exploratory_A_W"
  core: "Curiosity first."
last_updated: 0
---

## Evolution Log

{_LOG_LINE}
"""


@pytest.fixture
def soul_path(tmp_path: Path) -> Path:
    soul = tmp_path / "SOUL.md"
    soul.write_text(SOUL_CONTENT, encoding="utf-8")
    return soul


@pytest.fixture
def context_dir(tmp_path: Path) -> Path:
    return tmp_path / "session_context"


@pytest.fixture
def loader(context_dir: Path, soul_path: Path) -> SessionContextLoader:
    return SessionContextLoader(context_dir, soul_path)


def make_sv() -> StateVector:
    return StateVector()


# ---------------------------------------------------------------------------
# Hydration (tick startup)
# ---------------------------------------------------------------------------


class TestHydration:
    def test_hydrates_session_identity_from_identity_md(self, loader, soul_path):
        # First load regenerates the snapshot from SOUL.md
        loader.identity_path.parent.mkdir(parents=True, exist_ok=True)
        from identity.session_inject import summarize_evolution_log

        summarize_evolution_log(soul_path, soul_path, loader.identity_path)

        sv = make_sv()
        context = loader.hydrate_state_vector(sv)
        assert sv.session_identity
        assert sv.session_identity["content"] is not None
        assert "## SIGNATURE DRIFT TRAJECTORY" in sv.session_identity["content"]
        assert sv.session_identity["identity_path"] == str(loader.identity_path)
        assert sv.session_identity["soul_path"] == str(soul_path)
        assert context["regenerated"] is False  # snapshot was current

    def test_hydration_regenerates_stale_snapshot(self, loader, soul_path):
        # Write a stale snapshot, then touch SOUL.md newer
        loader.identity_path.parent.mkdir(parents=True, exist_ok=True)
        loader.identity_path.write_text("# stale\n", encoding="utf-8")
        future = time.time() + 10
        import os

        os.utime(soul_path, (future, future))

        sv = make_sv()
        loader.hydrate_state_vector(sv)
        content = sv.session_identity["content"]
        assert content is not None
        assert "# stale" not in content
        assert "## IDENTITY ANCHORS" in content
        assert sv.session_identity["regenerated"] is True

    def test_missing_identity_and_soul_fail_soft(self, tmp_path):
        loader = SessionContextLoader(
            tmp_path / "ctx", tmp_path / "missing_soul.md"
        )
        sv = make_sv()
        context = loader.hydrate_state_vector(sv)
        assert context["identity"] is None
        assert sv.session_identity["content"] is None
        assert sv.session_identity["identity_path"] == str(loader.identity_path)

    def test_missing_identity_file_no_soul_no_crash(self, context_dir, soul_path):
        loader = SessionContextLoader(context_dir, soul_path)
        context = loader.load_session_context()
        # soul exists but regeneration writes into a dir that must be created
        assert context["identity"] is not None
        assert loader.identity_path.exists()

    def test_hydrate_never_raises_on_broken_state_vector(self, loader):
        class Broken:
            @property
            def session_identity(self):
                raise RuntimeError("boom")

            @session_identity.setter
            def session_identity(self, value):
                raise RuntimeError("boom")

        context = loader.hydrate_state_vector(Broken())  # must not raise
        assert isinstance(context, dict)
        assert context["identity"] is None  # fail-soft path

    def test_default_paths(self, monkeypatch, tmp_path):
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        loader = SessionContextLoader()
        assert loader.session_context_dir == tmp_path / ".hermes" / "session_context"
        assert loader.soul_path == tmp_path / ".config" / "eidos" / "identity" / "SOUL.md"


# ---------------------------------------------------------------------------
# Tick-end save (SOUL.md mtime change)
# ---------------------------------------------------------------------------


class TestTickEndSave:
    def test_soul_mtime_change_triggers_regeneration(self, loader, soul_path):
        loader.hydrate_state_vector(make_sv())
        assert loader.identity_path.exists()
        first = loader.identity_path.read_text(encoding="utf-8")

        # Simulate the dream cycle writing new evolution entries
        soul_path.write_text(
            SOUL_CONTENT
            + "\n- 2026-12-16T05:00:00+00:00 | dream_cycle_update: drift=0.9000;"
            ' prers={"PRER-6": 0.6}; coupling_changes={}; lucidity_markers={};'
            ' insights=["social delta"]\n',
            encoding="utf-8",
        )
        future = time.time() + 20
        import os

        os.utime(soul_path, (future, future))

        sv = make_sv()
        sv.session_identity = {"content": first}
        report = loader.on_tick_end(sv)
        assert report["soul_changed"] is True
        assert report["regenerated"] is True
        second = loader.identity_path.read_text(encoding="utf-8")
        assert second != first
        assert "Social" in second
        assert sv.session_identity["content"] == second

    def test_no_soul_change_no_write(self, loader):
        loader.hydrate_state_vector(make_sv())
        mtime = loader.identity_path.stat().st_mtime
        report = loader.on_tick_end(make_sv())
        assert report["soul_changed"] is False
        assert report["regenerated"] is False
        assert loader.identity_path.stat().st_mtime == mtime

    def test_tick_end_without_state_vector(self, loader, soul_path):
        loader.hydrate_state_vector(make_sv())
        # Simulate a real dream-cycle write: new content AND newer mtime
        soul_path.write_text(
            SOUL_CONTENT
            + "\n- 2026-12-16T05:00:00+00:00 | dream_cycle_update: drift=0.7;"
            ' prers={"PRER-2": 0.3}; coupling_changes={}; lucidity_markers={};'
            " insights=[]\n",
            encoding="utf-8",
        )
        future = time.time() + 20
        import os

        os.utime(soul_path, (future, future))
        report = loader.on_tick_end(None)
        assert report["soul_changed"] is True
        assert report["regenerated"] is True

    def test_tick_end_missing_soul_keeps_snapshot(self, loader, soul_path, tmp_path):
        loader.hydrate_state_vector(make_sv())
        soul_path.unlink()
        report = loader.on_tick_end(make_sv())
        # snapshot still there, no crash
        assert report["identity_path"] == str(loader.identity_path)
        assert loader.identity_path.exists()


# ---------------------------------------------------------------------------
# Fail-soft: identity service unavailable
# ---------------------------------------------------------------------------


class TestIdentityServiceUnavailable:
    def test_regeneration_fail_soft_when_import_missing(
        self, loader, soul_path, monkeypatch
    ):
        import builtins

        real_import = builtins.__import__

        def blocked_import(name, *args, **kwargs):
            if name.startswith("identity.session_inject"):
                raise ImportError("identity service not installed")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", blocked_import)

        # No snapshot exists; loader must degrade to identity=None, no raise
        loader2 = SessionContextLoader(loader.session_context_dir, soul_path)
        context = loader2.load_session_context()
        assert context["identity"] is None
        assert context["regenerated"] is False

    def test_corrupt_snapshot_read_fail_soft(self, loader, tmp_path):
        loader.identity_path.parent.mkdir(parents=True, exist_ok=True)
        loader.identity_path.mkdir()  # a DIRECTORY named identity.md -> read fails
        context = loader.load_session_context()
        assert context["identity"] is None


# ---------------------------------------------------------------------------
# Hindsight hand-off
# ---------------------------------------------------------------------------


class TestHindsightPayload:
    def test_payload_prepared_after_load(self, loader):
        loader.load_session_context()
        payload = loader.prepare_hindsight_payload()
        assert payload is not None
        assert "identity_snapshot" in payload["tags"]
        assert payload["context"] == "session_identity"
        assert payload["content"]

    def test_payload_none_without_identity(self, tmp_path):
        loader = SessionContextLoader(tmp_path / "ctx", tmp_path / "no_soul.md")
        loader.load_session_context()
        assert loader.prepare_hindsight_payload() is None

    def test_payload_shape_is_retain_compatible(self, loader):
        loader.load_session_context()
        payload = loader.prepare_hindsight_payload()
        assert set(payload.keys()) == {"content", "tags", "context"}
        assert isinstance(payload["tags"], list)


# ---------------------------------------------------------------------------
# get_identity cache + convenience functions
# ---------------------------------------------------------------------------


class TestConvenience:
    def test_get_identity_caches(self, loader):
        first = loader.get_identity()
        second = loader.get_identity()
        assert first == second
        assert first is not None

    def test_module_level_load(self, soul_path, context_dir):
        context = load_session_context(context_dir, soul_path)
        assert context["identity"] is not None
        assert (context_dir / IDENTITY_FILENAME).exists()

    def test_module_level_save(self, soul_path, context_dir):
        load_session_context(context_dir, soul_path)
        report = save_session_context(context_dir, soul_path)
        assert report["identity_path"] == str(context_dir / IDENTITY_FILENAME)


# ---------------------------------------------------------------------------
# StateVector persistence round-trip (session_identity field)
# ---------------------------------------------------------------------------


class TestStateVectorField:
    def test_default_empty(self):
        sv = StateVector()
        assert sv.session_identity == {}

    def test_to_dict_from_dict_roundtrip(self):
        sv = make_sv()
        sv.session_identity = {
            "content": "# Identity Snapshot — 2026-12-16\n",
            "identity_path": "/tmp/x/identity.md",
            "soul_path": "/tmp/x/SOUL.md",
            "soul_mtime": 1234.5,
            "loaded_at": "2026-12-16T05:00:00+00:00",
            "regenerated": True,
        }
        data = sv.to_dict()
        assert data["session_identity"]["content"].startswith("# Identity Snapshot")
        restored = StateVector.from_dict(data)
        assert restored.session_identity == sv.session_identity

    def test_from_dict_ignores_legacy_missing_field(self):
        data = make_sv().to_dict()
        del data["session_identity"]  # simulate a pre-5.8 state file
        restored = StateVector.from_dict(data)
        assert restored.session_identity == {}

    def test_json_safe(self):
        sv = make_sv()
        sv.session_identity = {"content": None, "regenerated": False}
        json.dumps(sv.to_dict())  # must not raise


# ---------------------------------------------------------------------------
# Phase4TickLoop wiring (hydrate at tick start, save at tick end)
# ---------------------------------------------------------------------------


class StubSessionContext:
    """Recording double for the SessionContextLoader duck-type surface."""

    def __init__(self):
        self.hydrate_calls: list[Any] = []
        self.tick_end_calls: list[Any] = []

    def hydrate_state_vector(self, sv):
        self.hydrate_calls.append(sv)
        sv.session_identity = {"content": "# stub", "regenerated": False}
        return {"identity": "# stub", "regenerated": False}

    def on_tick_end(self, sv=None):
        self.tick_end_calls.append(sv)
        return {"soul_changed": False, "regenerated": False, "identity_path": "/x"}


class StubCuriosityClient:
    async def get_drive(self):
        return {
            "drive_value": 0.5,
            "baseline": 0.3,
            "safety_gate_open": True,
            "timestamp": "2026-12-16T00:00:00+00:00",
        }


def _make_loop(tmp_path: Path, session_context=None):
    from autonomy_core.config import AutonomyConfig
    from autonomy_core.goal import AutonomousGoalGenerator
    from autonomy_core.goal_monitor import GoalPursuitMonitor
    from autonomy_core.meaning import MeaningGenerationEngine
    from autonomy_core.motive import MotiveHierarchy
    from autonomy_core.phase4_tick import Phase4TickLoop
    from autonomy_core.state import StateVectorPersistence
    from autonomy_core.teleological_persistence import create_teleological_persistence

    config = AutonomyConfig(state_vector_path=tmp_path / "state_vector.json")
    persistence = StateVectorPersistence(config)
    teleological = create_teleological_persistence(
        storage_path=tmp_path / "teleological.json",
        motive_hierarchy=MotiveHierarchy(),
        goal_generator=AutonomousGoalGenerator(),
        goal_monitor=GoalPursuitMonitor(),
        meaning_engine=MeaningGenerationEngine(),
    )
    loop = Phase4TickLoop(
        config=config,
        state_vector=StateVector(),
        state_persistence=persistence,
        teleological_persistence=teleological,
        curiosity_client=StubCuriosityClient(),
        session_context=session_context,
    )
    return loop, persistence


class TestPhase4TickWiring:
    def test_loop_stores_session_context(self, tmp_path):
        stub = StubSessionContext()
        loop, _ = _make_loop(tmp_path, session_context=stub)
        assert loop.session_context is stub

    def test_loop_default_session_context_none(self, tmp_path):
        loop, _ = _make_loop(tmp_path)
        assert loop.session_context is None

    @pytest.mark.asyncio
    async def test_tick_hydrates_and_saves(self, tmp_path):
        stub = StubSessionContext()
        loop, persistence = _make_loop(tmp_path, session_context=stub)
        result = await loop.run_tick()
        assert result.error is None
        # Hydration happened exactly once at tick start
        assert len(stub.hydrate_calls) == 1
        hydrated_sv = stub.hydrate_calls[0]
        assert hydrated_sv.session_identity["content"] == "# stub"
        # Tick-end save happened before SYNC-OUT
        assert len(stub.tick_end_calls) == 1
        # The hydrated session_identity persisted with the tick's SYNC-OUT
        reloaded = persistence.load()
        assert reloaded.session_identity["content"] == "# stub"

    @pytest.mark.asyncio
    async def test_tick_without_session_context_unaffected(self, tmp_path):
        loop, persistence = _make_loop(tmp_path)
        result = await loop.run_tick()
        assert result.error is None
        reloaded = persistence.load()
        assert reloaded.session_identity == {}

    @pytest.mark.asyncio
    async def test_hydration_failure_does_not_break_tick(self, tmp_path):
        class ExplodingLoader:
            def hydrate_state_vector(self, sv):
                raise RuntimeError("hydration boom")

            def on_tick_end(self, sv=None):
                return {"soul_changed": False, "regenerated": False, "identity_path": "/x"}

        loop, _ = _make_loop(tmp_path, session_context=ExplodingLoader())
        result = await loop.run_tick()
        # The tick's own try/except around hydration absorbs the failure
        assert result.error is None or "hydration" not in str(result.error)
