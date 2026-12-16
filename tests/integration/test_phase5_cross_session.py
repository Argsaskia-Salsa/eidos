"""Phase 5.9.3 — VoiceIdentityStore cross-session continuity E2E (G5 gate).

The store must survive a real process kill:

1. A child process opens voice identity sessions, records drift/lucidity
   history, flushes to disk — then is SIGKILLed by the parent (unclean
   termination, no cleanup handlers run).
2. The state file on disk must be valid and complete.
3. A fresh reader process (restart simulation) must see the previous
   sessions in its continuity report, and must be able to acquire the
   portalocker lock (released by the OS when the killed process died —
   no stale-lock deadlock).

Run under plain pytest.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading

from identity.voice_identity import VoiceIdentityStore

STATE_FILENAME = "voice_identity_state.json"
LOCK_SUFFIX = ".lock"


WRITER_SCRIPT = """
# Pin logging to stderr BEFORE the library import: identity's import chain
# installs a stdout StreamHandler otherwise, which would pollute the
# READY/JSON protocol on stdout.
import logging, sys, time
logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
from eidos_shared.types import Voice
from identity.voice_identity import VoiceIdentityStore

store = VoiceIdentityStore(identity_dir=sys.argv[1])
store.start_session(Voice.ERIKA)
store.start_session(Voice.PIXIE)
store.record_drift(Voice.ERIKA, 0.12)
store.record_drift(Voice.PIXIE, 0.07)
store.record_lucidity(Voice.ERIKA, 0.91)
store.record_lucidity(Voice.PIXIE, 0.85)
store.end_session(Voice.ERIKA, 1.5, 2)
store.end_session(Voice.PIXIE, 0.5, 0)
store.flush()
print("READY", flush=True)
# Hold the process alive so the parent can SIGKILL it mid-lifetime.
time.sleep(60)
"""

READER_SCRIPT = """
import json, logging, sys
logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
import portalocker
from identity.voice_identity import VoiceIdentityStore

identity_dir = sys.argv[1]
store = VoiceIdentityStore(identity_dir=identity_dir)
report = store.get_continuity_report()
state = store.load_state()

# The killed process died without releasing its lock file; the OS releases
# the lock — acquiring it here proves there is no stale-lock deadlock.
lock = portalocker.Lock(str(store.identity_dir / ("voice_identity_state.json" + ".lock")), "w", timeout=5)
lock.acquire()
lock.release()

print(json.dumps({
    "report": report,
    "global_session_count": state.global_session_count,
    "erika_sessions": state.voices["erika"].total_sessions,
    "pixie_sessions": state.voices["pixie"].total_sessions,
    "erika_drift_entries": len(state.voices["erika"].drift_history),
    "pixie_lucidity_entries": len(state.voices["pixie"].lucidity_history),
    "lock_acquired": True,
}))
"""


class TestCrossSessionContinuity:
    def test_state_survives_sigkill_and_restart_shows_previous_sessions(
        self, tmp_path
    ):
        """save → SIGKILL → restart → continuity report shows previous sessions."""
        identity_dir = tmp_path / "identity"
        script_path = tmp_path / "writer.py"
        script_path.write_text(WRITER_SCRIPT, encoding="utf-8")

        proc = subprocess.Popen(
            [sys.executable, str(script_path), str(identity_dir)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

        # Wait for the child to finish writing + flushing (READY marker).
        ready_lines: list[str] = []

        def _read_until_ready() -> None:
            if proc.stdout is not None:
                ready_lines.append(proc.stdout.readline())

        reader = threading.Thread(target=_read_until_ready, daemon=True)
        reader.start()
        reader.join(timeout=60)
        assert not reader.is_alive(), "writer child never signalled READY"
        assert ready_lines and ready_lines[0].strip() == "READY"

        # Unclean termination: SIGKILL — no cleanup handlers, no atexit.
        proc.kill()
        proc.wait(timeout=15)

        # (1) State file on disk: valid JSON, complete.
        state_file = identity_dir / STATE_FILENAME
        assert state_file.exists(), "state file missing after SIGKILL"
        data = json.loads(state_file.read_text(encoding="utf-8"))
        assert data["global_session_count"] == 2

        # (2) Fresh reader process (restart): continuity report shows history.
        reader_path = tmp_path / "reader.py"
        reader_path.write_text(READER_SCRIPT, encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(reader_path), str(identity_dir)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        payload = json.loads(result.stdout)
        assert payload["lock_acquired"] is True
        assert payload["global_session_count"] == 2
        assert payload["erika_sessions"] == 1
        assert payload["pixie_sessions"] == 1
        assert payload["erika_drift_entries"] >= 1
        assert payload["pixie_lucidity_entries"] >= 1
        report = payload["report"]
        assert report.startswith("=== CROSS-SESSION VOICE IDENTITY REPORT ===")
        assert "Global Sessions: 2" in report
        # Report lists every voice (upper-cased) with its continuity metrics
        assert "ERIKA:" in report and "PIXIE:" in report
        assert "Current Drift: 0.1200" in report
        assert "Current Lucidity: 0.91" in report

    def test_fresh_reader_in_process_sees_flushed_history(self, tmp_path):
        """In-process restart simulation: new instance over the same state file."""
        identity_dir = tmp_path / "identity"
        writer = VoiceIdentityStore(identity_dir=identity_dir)
        from eidos_shared.types import Voice

        writer.start_session(Voice.MIYUKI)
        writer.record_drift(Voice.MIYUKI, 0.2)
        writer.flush()
        del writer  # drop the in-memory state

        reader = VoiceIdentityStore(identity_dir=identity_dir)
        report = reader.get_continuity_report()
        assert "Global Sessions: 1" in report
        state = reader.load_state()
        assert state.voices["miyuki"].total_sessions == 1
        assert len(state.voices["miyuki"].drift_history) >= 1

    def test_killed_process_leaves_no_deadlock(self, tmp_path):
        """After SIGKILL the portalocker lock is free — G1 demo (no deadlock)."""
        identity_dir = tmp_path / "identity"
        script = """
import logging, sys, time
logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
from eidos_shared.types import Voice
from identity.voice_identity import VoiceIdentityStore
store = VoiceIdentityStore(identity_dir=sys.argv[1])
store.start_session(Voice.PIXIE)
store.flush()
print("READY", flush=True)
time.sleep(60)
"""
        script_path = tmp_path / "holder.py"
        script_path.write_text(script, encoding="utf-8")
        proc = subprocess.Popen(
            [sys.executable, str(script_path), str(identity_dir)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        line = proc.stdout.readline() if proc.stdout else ""
        assert line.strip() == "READY"
        proc.kill()
        proc.wait(timeout=15)

        # Lock file may exist on disk, but the OS released the lock with the
        # process — acquisition must succeed immediately, no deadlock.
        import portalocker

        lock_file = identity_dir / (STATE_FILENAME + LOCK_SUFFIX)
        if lock_file.exists():
            with portalocker.Lock(str(lock_file), "w", timeout=5) as held:
                assert held is not None
        # And a full store round-trip works on the same directory.
        store = VoiceIdentityStore(identity_dir=identity_dir)
        store.flush()