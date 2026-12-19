"""Phase 8B — SOUL.md nightly refresh CLI (scripts/update_soul_md.py).

Port of coupling-architecture ``scripts/update_soul_md.py`` (SOULUpdater).
In eidos the dream cycle already applies evolution updates via
``SoulManager.save()`` (identity/dream.py); this CLI provides the standalone
operational refresh path (runbook: SOUL.md recovery / manual nightly
refresh): load each voice's SOULManager, record a dated refresh entry in the
evolution log (dedup-by-day, latest wins), re-record signature drift
fail-soft, and persist atomically.

Covers: entry append + persistence, day dedup, dry-run read-only guarantee,
custom note, multi-voice refresh, unknown-voice rejection, CLI exit codes.
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, datetime
from pathlib import Path

import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = SERVICE_ROOT / "scripts" / "update_soul_md.py"

TS = datetime(2026, 12, 19, 3, 0, 0, tzinfo=UTC).timestamp()


@pytest.fixture()
def script():
    """Import scripts/update_soul_md.py as a module (scripts/ is not a package)."""
    assert SCRIPT_PATH.exists(), f"update_soul_md.py missing at {SCRIPT_PATH}"
    spec = importlib.util.spec_from_file_location("update_soul_md", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# refresh_voice
# ---------------------------------------------------------------------------


def test_refresh_voice_appends_and_persists(script, tmp_path):
    soul = tmp_path / "SOUL.md"  # missing on purpose: load() creates the default
    result = script.refresh_voice("pixie", soul_path=soul, timestamp=TS)
    assert result["status"] == "refreshed"
    assert result["appended"] is True
    assert soul.exists(), "refresh must persist the SOUL file"

    from identity.soul_manager import SOULManager

    mgr = SOULManager(voice_id="pixie", soul_path=soul)
    log = mgr.get_evolution_log()
    refresh_entries = [e for e in log if e["content"].startswith("soul_refresh:")]
    assert len(refresh_entries) == 1
    assert "voice=pixie" in refresh_entries[0]["content"]


def test_refresh_voice_day_dedup(script, tmp_path):
    soul = tmp_path / "SOUL.md"
    first = script.refresh_voice("pixie", soul_path=soul, timestamp=TS)
    assert first["appended"] is True
    second = script.refresh_voice("pixie", soul_path=soul, timestamp=TS)
    assert second["appended"] is False, "same-day refresh must dedup (latest wins)"

    from identity.soul_manager import SOULManager

    mgr = SOULManager(voice_id="pixie", soul_path=soul)
    refresh_entries = [
        e for e in mgr.get_evolution_log() if e["content"].startswith("soul_refresh:")
    ]
    assert len(refresh_entries) == 1


def test_refresh_voice_dry_run_is_read_only(script, tmp_path):
    soul = tmp_path / "SOUL.md"
    result = script.refresh_voice("pixie", soul_path=soul, dry_run=True, timestamp=TS)
    assert result["status"] == "dry_run"
    assert not soul.exists(), "dry-run must not create or write the SOUL file"


def test_refresh_voice_missing_file_real_run_creates(script, tmp_path):
    soul = tmp_path / "nested" / "SOUL.md"
    result = script.refresh_voice("erika", soul_path=soul, timestamp=TS)
    assert result["status"] == "refreshed"
    assert soul.exists()


def test_refresh_voice_custom_note(script, tmp_path):
    soul = tmp_path / "SOUL.md"
    result = script.refresh_voice(
        "pixie", soul_path=soul, note="manual recovery after corruption", timestamp=TS
    )
    assert result["appended"] is True
    from identity.soul_manager import SOULManager

    mgr = SOULManager(voice_id="pixie", soul_path=soul)
    contents = [e["content"] for e in mgr.get_evolution_log()]
    assert any("manual recovery after corruption" in c for c in contents)


def test_refresh_voice_unknown_voice(script, tmp_path):
    result = script.refresh_voice("not-a-voice", soul_path=tmp_path / "SOUL.md", timestamp=TS)
    assert result["status"] == "error"
    assert "not-a-voice" in result.get("error", "")


# ---------------------------------------------------------------------------
# refresh_all
# ---------------------------------------------------------------------------


def test_refresh_all_voices(script, tmp_path):
    results = script.refresh_all(
        ["pixie", "erika"],
        soul_dir=tmp_path,
        timestamp=TS,
    )
    assert set(results) == {"pixie", "erika"}
    assert all(r["status"] == "refreshed" for r in results.values())
    assert (tmp_path / "pixie-shiba-soul.md").exists()
    assert (tmp_path / "erika-shiba-soul.md").exists()


def test_refresh_all_invalid_voice_rejected(script, tmp_path):
    results = script.refresh_all(["pixie", "bogus"], soul_dir=tmp_path, timestamp=TS)
    assert results["bogus"]["status"] == "error"
    assert results["pixie"]["status"] == "refreshed"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_main_single_voice(script, tmp_path):
    rc = script.main(
        ["--voice", "pixie", "--soul-dir", str(tmp_path), "--timestamp", str(TS)]
    )
    assert rc == 0
    assert (tmp_path / "pixie-shiba-soul.md").exists()


def test_main_dry_run(script, tmp_path, capsys):
    rc = script.main(
        ["--voice", "pixie", "--soul-dir", str(tmp_path), "--dry-run",
         "--timestamp", str(TS)]
    )
    assert rc == 0
    assert not (tmp_path / "pixie-shiba-soul.md").exists()


def test_main_invalid_voice_exit_2(script, tmp_path):
    rc = script.main(["--voice", "bogus", "--soul-dir", str(tmp_path)])
    assert rc == 2


def test_main_all_voices(script, tmp_path):
    rc = script.main(["--all", "--soul-dir", str(tmp_path), "--timestamp", str(TS)])
    assert rc == 0
    # All six eidos voices refreshed
    for voice in ("tatsuya", "miyuki", "erika", "mikihiko", "pixie", "mayumi"):
        assert (tmp_path / f"{voice}-shiba-soul.md").exists()