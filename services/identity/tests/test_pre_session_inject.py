"""Phase 8B — Pre-session merged identity injection (scripts/pre_session_inject.py).

Port of coupling-architecture ``scripts/pre_session_inject.py``: merges the
Evolution Logs of all voice SOUL.md files into one
``~/.hermes/session_context/identity.md`` snapshot for Hermes session-context
injection. Complements ``identity.session_inject`` (per-voice Phase 5.8
summarization) by merging ACROSS voices.

Covers: per-voice load + day-window filter, merged snapshot sections
(system anchors, per-voice drift/PRERS/coupling/lucidity, cross-voice
synthesis), deterministic header (same-input → same-output idempotency
invariant established by session_inject), size cap, idempotent write, CLI.
"""

from __future__ import annotations

import importlib.util
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = SERVICE_ROOT / "scripts" / "pre_session_inject.py"

NOW = datetime(2026, 12, 19, 12, 0, 0, tzinfo=UTC)


@pytest.fixture()
def script():
    """Import scripts/pre_session_inject.py as a module (scripts/ is not a package)."""
    assert SCRIPT_PATH.exists(), f"pre_session_inject.py missing at {SCRIPT_PATH}"
    spec = importlib.util.spec_from_file_location("pre_session_inject", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def eidos_line(
    ts: str,
    drift: float = 0.1,
    prers: dict[str, float] | None = None,
    coupling: dict[str, Any] | None = None,
    lucidity: dict[str, Any] | None = None,
    insights: list[str] | None = None,
) -> str:
    """Build one eidos ``dream_cycle_update`` log line (soul_manager 5.4.2 format)."""
    return (
        f"- {ts} | dream_cycle_update: "
        f"drift={drift:.4f}; "
        f"prers={json.dumps(prers or {}, sort_keys=True)}; "
        f"coupling_changes={json.dumps(coupling or {}, sort_keys=True)}; "
        f"lucidity_markers={json.dumps(lucidity or {}, sort_keys=True)}; "
        f"insights={json.dumps(insights or [])}"
    )


def write_soul(path: Path, lines: list[str], frontmatter: str | None = None) -> Path:
    parts: list[str] = []
    if frontmatter is not None:
        parts.append(frontmatter)
    parts.append("# Voice SOUL")
    parts.append("")
    parts.append("## Evolution Log")
    parts.append("")
    parts.extend(lines)
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")
    return path


@pytest.fixture()
def wiki(tmp_path: Path) -> Path:
    """Wiki entities dir with two voices' SOUL.md files."""
    wiki_dir = tmp_path / "entities"
    wiki_dir.mkdir()
    recent = (NOW - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    old = (NOW - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%S+00:00")

    write_soul(
        wiki_dir / "pixie-shiba-soul.md",
        [
            eidos_line(
                old,
                drift=0.02,
                prers={"PRER-5": 0.01},
            ),
            eidos_line(
                recent,
                drift=0.12,
                prers={"PRER-5": 0.05, "PRER-2": -0.03},
                coupling={"strengthened": ["pixie:tatsuya"], "weakened": ["pixie:mikihiko"]},
                lucidity={"lucidity_score": 0.8},
                insights=["exploration paid off"],
            ),
        ],
    )
    write_soul(
        wiki_dir / "erika-shiba-soul.md",
        [
            eidos_line(
                recent,
                drift=0.07,
                prers={"PRER-10": 0.04},
            ),
        ],
    )
    return wiki_dir


# ---------------------------------------------------------------------------
# load_voice_evolution
# ---------------------------------------------------------------------------


def test_load_voice_evolution_filters_by_window(script, wiki):
    entries = script.load_voice_evolution("pixie", wiki, since_days=7, now=NOW)
    assert len(entries) == 1, "30-day-old entry must be outside the 7-day window"
    assert entries[0].drift == pytest.approx(0.12)


def test_load_voice_evolution_window_includes_old(script, wiki):
    entries = script.load_voice_evolution("pixie", wiki, since_days=60, now=NOW)
    assert len(entries) == 2


def test_load_voice_evolution_unknown_voice(script, wiki):
    assert script.load_voice_evolution("nonexistent", wiki, now=NOW) == []


def test_load_voice_evolution_missing_file(script, tmp_path):
    assert script.load_voice_evolution("mayumi", tmp_path, now=NOW) == []


# ---------------------------------------------------------------------------
# build_merged_identity
# ---------------------------------------------------------------------------


def test_build_merged_identity_sections(script, wiki, tmp_path):
    all_entries = {
        voice: script.load_voice_evolution(voice, wiki, now=NOW)
        for voice in ("pixie", "erika")
    }
    system_soul = tmp_path / "SOUL.md"
    system_soul.write_text(
        "---\ntitle: Eidos System\nrole: coordinator\n---\n# System SOUL\n",
        encoding="utf-8",
    )
    out = script.build_merged_identity(all_entries, system_soul, now=NOW)

    assert out.startswith("# Merged Identity Snapshot")
    # System anchors from frontmatter
    assert "IDENTITY ANCHORS" in out
    assert "title: Eidos System" in out
    # Per-voice sections with display names
    assert "Pixie" in out and "Erika" in out
    assert "Current drift: 0.1200" in out
    assert "PRER-5: +0.05" in out
    assert "Strengthened" in out and "pixie:tatsuya" in out
    assert "Weakened" in out and "pixie:mikihiko" in out
    assert "Lucidity: 0.80" in out
    # Cross-voice synthesis
    assert "CROSS-VOICE SYNTHESIS" in out
    assert "Average signature drift" in out
    assert "Maximum signature drift" in out


def test_build_merged_identity_deterministic(script, wiki, tmp_path):
    all_entries = {"pixie": script.load_voice_evolution("pixie", wiki, now=NOW)}
    system_soul = tmp_path / "SOUL.md"
    system_soul.write_text("---\ntitle: T\n---\n", encoding="utf-8")
    first = script.build_merged_identity(all_entries, system_soul, now=NOW)
    # Same inputs, different wall-clock "now" for the header → identical output
    # (header derives from the newest entry, not datetime.now()).
    later = NOW + timedelta(hours=5)
    second = script.build_merged_identity(all_entries, system_soul, now=later)
    assert first == second


def test_build_merged_identity_threshold_warning(script, wiki, tmp_path):
    all_entries = {"pixie": script.load_voice_evolution("pixie", wiki, now=NOW)}
    system_soul = tmp_path / "SOUL.md"
    system_soul.write_text("", encoding="utf-8")
    out = script.build_merged_identity(all_entries, system_soul, now=NOW)
    assert "exceed convergence threshold" in out  # drift 0.12 > 0.05


def test_build_merged_identity_size_cap(script, wiki, tmp_path):
    # Coupling change lists render uncapped in the merged view — use them to
    # generate genuine overflow past the size cap.
    many_couplings = {
        "strengthened": [f"pixie:voice_{i:03d}" for i in range(150)],
        "weakened": [],
    }
    lines = [eidos_line(
        (NOW - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S+00:00"),
        drift=0.1, coupling=many_couplings,
    )]
    soul = write_soul(tmp_path / "big-shiba-soul.md", lines)
    content = soul.read_text(encoding="utf-8")
    from identity.session_inject import parse_evolution_entries

    entries = parse_evolution_entries(content)
    out = script.build_merged_identity(
        {"pixie": entries}, tmp_path / "missing-soul.md", max_size_kb=1, now=NOW
    )
    assert len(out.encode("utf-8")) <= 1024
    assert "TRUNCATED" in out


# ---------------------------------------------------------------------------
# write_merged_identity (idempotency)
# ---------------------------------------------------------------------------


def test_write_merged_identity_idempotent(script, wiki, tmp_path):
    all_entries = {"pixie": script.load_voice_evolution("pixie", wiki, now=NOW)}
    system_soul = tmp_path / "SOUL.md"
    system_soul.write_text("", encoding="utf-8")
    output = tmp_path / "session_context" / "identity.md"

    assert script.write_merged_identity(all_entries, system_soul, output, now=NOW) is True
    first = output.read_text(encoding="utf-8")
    assert script.write_merged_identity(all_entries, system_soul, output, now=NOW) is False
    assert output.read_text(encoding="utf-8") == first


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_main_dry_run_writes_nothing(script, wiki, tmp_path, capsys):
    output = tmp_path / "identity.md"
    rc = script.main(
        [
            "--dry-run",
            "--wiki-dir", str(wiki),
            "--system-soul", str(tmp_path / "SOUL.md"),
            "--output", str(output),
        ]
    )
    assert rc == 0
    assert not output.exists()
    assert "Merged Identity Snapshot" in capsys.readouterr().out


def test_main_writes_output(script, wiki, tmp_path):
    (tmp_path / "SOUL.md").write_text("---\ntitle: T\n---\n", encoding="utf-8")
    output = tmp_path / "identity.md"
    rc = script.main(
        [
            "--wiki-dir", str(wiki),
            "--system-soul", str(tmp_path / "SOUL.md"),
            "--output", str(output),
            "--days", "7",
        ]
    )
    assert rc == 0
    assert output.exists()
    assert "Merged Identity Snapshot" in output.read_text(encoding="utf-8")


def test_main_voice_filter(script, wiki, tmp_path):
    (tmp_path / "SOUL.md").write_text("", encoding="utf-8")
    output = tmp_path / "identity.md"
    rc = script.main(
        [
            "--wiki-dir", str(wiki),
            "--system-soul", str(tmp_path / "SOUL.md"),
            "--output", str(output),
            "--voices", "pixie",
        ]
    )
    assert rc == 0
    content = output.read_text(encoding="utf-8")
    assert "Pixie" in content
    assert "## Erika (Tactical_A_W)" not in content


def test_main_missing_wiki_dir(script, tmp_path, capsys):
    rc = script.main(
        [
            "--wiki-dir", str(tmp_path / "does-not-exist"),
            "--system-soul", str(tmp_path / "SOUL.md"),
            "--output", str(tmp_path / "identity.md"),
        ]
    )
    assert rc == 2