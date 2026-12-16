"""Phase 5.9.6 — Identity snapshot injection E2E (G5 gate).

Evolution log → ``identity.md`` (≤8KB hard cap) → injected into the next
session context via ``SessionContextLoader`` hydration of
``StateVector.session_identity`` (the Hermes session-context injection path).

Run under plain pytest.
"""

from __future__ import annotations

import json
import os
import time

from autonomy_core.session_context import SessionContextLoader
from autonomy_core.state import StateVector
from identity.session_inject import build_identity_snapshot, summarize_evolution_log
from identity.soul_manager import SOULManager

DAY = 86400.0
MAX_BYTES = 8 * 1024


def _heavy_evolution_content(now: float) -> str:
    """Oversized evolution log content (forces the 8KB trim path)."""
    lines = ["# SOUL.md", "", "## Evolution Log", ""]
    for day in range(120):  # far beyond the 7-day manager window — parser level
        ts = now - day * DAY
        insights = json.dumps(
            [f"insight {day} " + ("x" * 200), f"secondary observation {day}"]
        )
        lines.append(
            f"- {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(ts))} "
            f"dream_cycle_update: drift=0.0{day % 9}1; prers={{}}; "
            f"coupling_changes={{}}; lucidity_markers={{}}; insights={insights}"
        )
    return "\n".join(lines)


class TestSnapshotInjectionE2E:
    def test_evolution_log_to_identity_md_within_cap(self, tmp_path):
        """summarize_evolution_log produces identity.md ≤ 8KB from a heavy log."""
        soul_path = tmp_path / "SOUL.md"
        soul_path.write_text(_heavy_evolution_content(time.time()), encoding="utf-8")
        identity_path = tmp_path / "session_context" / "identity.md"

        written = summarize_evolution_log(soul_path, soul_path, identity_path)
        assert written is True
        assert identity_path.exists()
        size = identity_path.stat().st_size
        assert size <= MAX_BYTES, f"identity.md exceeds 8KB cap: {size} bytes"
        content = identity_path.read_text(encoding="utf-8")
        assert content.startswith("# Identity Snapshot")
        # Idempotent: second summarize sees identical content → no rewrite
        assert summarize_evolution_log(soul_path, soul_path, identity_path) is False

    def test_snapshot_build_respects_trim_priority(self, tmp_path):
        """build_identity_snapshot trims oldest drift first, stays under cap."""
        soul_path = tmp_path / "SOUL.md"
        soul_path.write_text("# SOUL.md\n", encoding="utf-8")
        content = _heavy_evolution_content(time.time())
        snapshot = build_identity_snapshot(content, soul_path, max_size_kb=8)
        assert len(snapshot.encode("utf-8")) <= MAX_BYTES
        assert snapshot.startswith("# Identity Snapshot")

    def test_loader_hydrates_state_vector_from_identity_md(self, tmp_path):
        """SessionContextLoader injects the snapshot into StateVector.session_identity."""
        soul_path = tmp_path / "SOUL.md"
        soul = SOULManager(soul_path=soul_path, state_path=tmp_path / "soul_state.json")
        soul.load()
        soul.apply_prers_deltas(
            {"PRER-1": 0.08},
            insights=["loader hydration chain"],
        )
        soul.save({})

        ctx_dir = tmp_path / "session_context"
        identity_path = ctx_dir / "identity.md"
        assert summarize_evolution_log(soul_path, soul_path, identity_path) is True

        loader = SessionContextLoader(
            session_context_dir=ctx_dir, soul_path=soul_path
        )
        sv = StateVector()
        report = loader.hydrate_state_vector(sv)
        assert report["identity"], "snapshot content not loaded"
        assert sv.session_identity, "session_identity not hydrated"
        assert "loader hydration chain" in sv.session_identity.get("content", "")
        # Provenance recorded (identity path, soul path, mtime, load time)
        assert sv.session_identity["identity_path"] == str(identity_path)
        assert sv.session_identity["soul_path"] == str(soul_path)
        assert sv.session_identity["soul_mtime"] is not None
        assert sv.session_identity["loaded_at"]

        # StateVector persistence round-trip keeps the identity field
        roundtripped = StateVector.from_dict(sv.to_dict())
        assert roundtripped.session_identity.get("content") == sv.session_identity.get("content")

    def test_tick_end_regenerates_on_soul_change(self, tmp_path):
        """on_tick_end rewrites identity.md when SOUL.md changed since tick start."""
        soul_path = tmp_path / "SOUL.md"
        soul = SOULManager(soul_path=soul_path, state_path=tmp_path / "soul_state.json")
        soul.load()
        soul.log_evolution("manual_inspection: baseline entry")
        soul.save({})

        ctx_dir = tmp_path / "session_context"
        identity_path = ctx_dir / "identity.md"
        summarize_evolution_log(soul_path, soul_path, identity_path)
        first_content = identity_path.read_text(encoding="utf-8")

        loader = SessionContextLoader(session_context_dir=ctx_dir, soul_path=soul_path)
        sv = StateVector()
        loader.hydrate_state_vector(sv)  # records tick-start SOUL mtime

        # Dream cycle writes new evolution content between ticks
        time.sleep(0.01)
        soul.log_evolution("dream_cycle_update: drift=0.0500; prers={}; "
                            "coupling_changes={}; lucidity_markers={}; "
                            'insights=["new tick content"]')
        soul.save({})
        os.utime(soul_path, (time.time() + 1, time.time() + 1))  # force mtime change

        result = loader.on_tick_end(sv)
        assert isinstance(result, dict)
        assert result["soul_changed"] is True, "mtime change not detected"
        assert result["regenerated"] is True, "changed SOUL.md did not regenerate snapshot"
        second_content = identity_path.read_text(encoding="utf-8")
        assert second_content != first_content
        assert "new tick content" in second_content
        assert len(second_content.encode("utf-8")) <= MAX_BYTES

    def test_hindsight_payload_prepared_for_retention(self, tmp_path):
        """Loader prepares the hindsight_retain payload after hydration."""
        soul_path = tmp_path / "SOUL.md"
        soul_path.write_text("# SOUL.md\n", encoding="utf-8")
        ctx_dir = tmp_path / "session_context"
        identity_path = ctx_dir / "identity.md"
        identity_path.parent.mkdir(parents=True)
        identity_path.write_text("# Identity Snapshot — test\n", encoding="utf-8")

        loader = SessionContextLoader(session_context_dir=ctx_dir, soul_path=soul_path)
        loader.hydrate_state_vector(StateVector())
        payload = loader.prepare_hindsight_payload()
        assert isinstance(payload, dict)
        assert payload  # non-empty structured content for Hermes-side retention