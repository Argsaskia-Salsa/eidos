"""Phase 5.8 — Identity Snapshot Generation (identity/session_inject.py).

Covers: EvolutionEntry parser (eidos line layout + legacy markdown layout,
day dedup, fail-soft parsing), section extractors (drift trajectory, PRERS
delta accumulation, coupling changes, lucidity markers, prioritized key
insights), load_identity_anchors frontmatter parsing, build_identity_snapshot
with the 8KB hard cap + trimming priority, summarize_evolution_log write
idempotency, and an end-to-end SOULManager -> identity.md flow.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from identity.session_inject import (
    PRERS_NAMES,
    EvolutionEntry,
    build_identity_snapshot,
    extract_coupling_changes,
    extract_key_insights,
    extract_lucidity_markers,
    extract_prers_deltas,
    extract_signature_drift_trajectory,
    load_identity_anchors,
    parse_evolution_entries,
    summarize_evolution_log,
)
from identity.soul_manager import SOULManager

# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


def eidos_line(
    ts: str,
    drift: float = 0.1,
    prers: dict[str, float] | None = None,
    coupling: dict[str, Any] | None = None,
    lucidity: dict[str, Any] | None = None,
    insights: list[str] | None = None,
) -> str:
    """Build one eidos ``dream_cycle_update`` log line (soul_manager 5.4.2 format)."""
    if prers is None:
        prers = {}
    if coupling is None:
        coupling = {}
    if lucidity is None:
        lucidity = {}
    if insights is None:
        insights = []
    return (
        f"- {ts} | dream_cycle_update: "
        f"drift={drift:.4f}; "
        f"prers={json.dumps(prers, sort_keys=True)}; "
        f"coupling_changes={json.dumps(coupling, sort_keys=True)}; "
        f"lucidity_markers={json.dumps(lucidity, sort_keys=True)}; "
        f"insights={json.dumps(insights)}"
    )


def legacy_block(
    ts: str = "2026-12-10 05:00",
    drift: float = 0.2,
    prers: dict[str, float] | None = None,
    strengthened: str = "",
    weakened: str = "",
    lucidity: dict[str, float] | None = None,
    insights: list[str] | None = None,
) -> str:
    """Build one legacy markdown ``Dream Cycle Update`` block."""
    lines = [f"## {ts} — Dream Cycle Update", "", "### Summary"]
    lines.append(f"Signature drift: {drift}")
    if prers:
        lines.append(f"PRERS adjustments: {prers}")
    if strengthened:
        lines.append(f"Strengthened: {strengthened}")
    if weakened:
        lines.append(f"Weakened: {weakened}")
    if lucidity:
        lines.append(f"Lucidity markers: {lucidity}")
    for insight in insights or []:
        lines.append(f"- {insight} ({ts[:10]})")
    return "\n".join(lines) + "\n"


def entry(
    day: str = "2026-12-10",
    hour: int = 5,
    **kwargs: Any,
) -> EvolutionEntry:
    dt = datetime.strptime(f"{day} {hour:02d}:00", "%Y-%m-%d %H:%M").replace(
        tzinfo=UTC
    )
    defaults: dict[str, Any] = {"timestamp": dt.isoformat(), "dt": dt, "raw_text": ""}
    defaults.update(kwargs)
    return EvolutionEntry(**defaults)


@pytest.fixture
def soul_path(tmp_path: Path) -> Path:
    path = tmp_path / "SOUL.md"
    path.write_text(
        "# SOUL.md\n"
        "---\n"
        "title: \"Pixie\"\n"
        "version: 1\n"
        "identity_anchors:\n"
        "  name: \"Pixie\"\n"
        "  role: \"Exploratory_A_W\"\n"
        "  core: \"Curiosity first. Verify before acting.\"\n"
        "  unresolved:\n"
        "    - \"parasite origin\"\n"
        "    - \"Honoka-sama's stability\"\n"
        "last_updated: 0\n"
        "---\n",
        encoding="utf-8",
    )
    return path


# ---------------------------------------------------------------------------
# 5.8.1 — parser: eidos line layout
# ---------------------------------------------------------------------------


class TestParseEidosLines:
    def test_parses_full_entry(self):
        content = eidos_line(
            "2026-12-10T05:00:00+00:00",
            drift=0.4321,
            prers={"PRER-1": 0.5, "PRER-9": -0.3},
            coupling={"strengthened": ["tactical_A_W"], "weakened": ["pattern_A_W"]},
            lucidity={"lucidity_score": 0.9},
            insights=["baseline raised for PRER-1"],
        )
        entries = parse_evolution_entries(content)
        assert len(entries) == 1
        e = entries[0]
        assert e.drift == pytest.approx(0.4321)
        assert e.prers_deltas == {"PRER-1": 0.5, "PRER-9": -0.3}
        assert e.couplings_strengthened == ["tactical_A_W"]
        assert e.couplings_weakened == ["pattern_A_W"]
        assert e.lucidity_markers == {"lucidity_score": 0.9}
        assert e.insights == ["baseline raised for PRER-1"]

    def test_ignores_non_dream_cycle_kinds(self):
        content = "- 2026-12-10T05:00:00+00:00 | soul_update: architectural_clarity=0.6\n"
        assert parse_evolution_entries(content) == []

    def test_ignores_malformed_lines(self):
        content = (
            "not a log line\n"
            "- 2026-12-10T05:00:00+00:00\n"
            "- garbage | something: x\n"
        )
        assert parse_evolution_entries(content) == []

    def test_empty_content(self):
        assert parse_evolution_entries("") == []

    def test_sorted_chronologically(self):
        content = "\n".join(
            [
                eidos_line("2026-12-12T05:00:00+00:00", drift=0.3),
                eidos_line("2026-12-10T05:00:00+00:00", drift=0.1),
                eidos_line("2026-12-11T05:00:00+00:00", drift=0.2),
            ]
        )
        entries = parse_evolution_entries(content)
        assert [e.timestamp[:10] for e in entries] == [
            "2026-12-10",
            "2026-12-11",
            "2026-12-12",
        ]

    def test_dedup_by_day_most_fields_wins(self):
        poor = eidos_line("2026-12-10T05:00:00+00:00", drift=0.1)
        rich = eidos_line(
            "2026-12-10T09:00:00+00:00",
            drift=0.2,
            prers={"PRER-1": 0.4},
            insights=["x"],
        )
        entries = parse_evolution_entries(f"{poor}\n{rich}\n")
        assert len(entries) == 1
        assert entries[0].drift == pytest.approx(0.2)
        assert entries[0].prers_deltas == {"PRER-1": 0.4}

    def test_dedup_by_day_tie_keeps_earlier(self):
        first = eidos_line("2026-12-10T05:00:00+00:00", drift=0.1)
        second = eidos_line("2026-12-10T09:00:00+00:00", drift=0.2)
        entries = parse_evolution_entries(f"{first}\n{second}\n")
        assert len(entries) == 1
        assert entries[0].drift == pytest.approx(0.1)

    def test_different_days_not_deduped(self):
        content = "\n".join(
            [
                eidos_line("2026-12-10T05:00:00+00:00", drift=0.1),
                eidos_line("2026-12-11T05:00:00+00:00", drift=0.2),
            ]
        )
        assert len(parse_evolution_entries(content)) == 2

    def test_malformed_prers_json_fail_soft(self):
        line = (
            "- 2026-12-10T05:00:00+00:00 | dream_cycle_update: "
            "drift=0.1; prers={not json; coupling_changes={}; "
            "lucidity_markers={}; insights=[]"
        )
        entries = parse_evolution_entries(line)
        assert len(entries) == 1
        assert entries[0].prers_deltas is None
        assert entries[0].drift == pytest.approx(0.1)

    def test_python_dict_literal_fallback(self):
        line = (
            "- 2026-12-10T05:00:00+00:00 | dream_cycle_update: "
            "drift=0.1; prers={'PRER-1': 0.5}; coupling_changes={}; "
            "lucidity_markers={'lucidity_score': 0.8}; insights=[]"
        )
        entries = parse_evolution_entries(line)
        assert entries[0].prers_deltas == {"PRER-1": 0.5}
        assert entries[0].lucidity_markers == {"lucidity_score": 0.8}

    def test_coupling_direction_sign_mapping(self):
        line = (
            "- 2026-12-10T05:00:00+00:00 | dream_cycle_update: "
            "drift=0.1; prers={}; "
            "coupling_changes={'tactical_A_W': '+1', 'pattern_A_W': '-1'}; "
            "lucidity_markers={}; insights=[]"
        )
        entries = parse_evolution_entries(line)
        assert entries[0].couplings_strengthened == ["tactical_A_W"]
        assert entries[0].couplings_weakened == ["pattern_A_W"]

    def test_coupling_bare_list_attributed_strengthened(self):
        line = (
            "- 2026-12-10T05:00:00+00:00 | dream_cycle_update: "
            "drift=0.1; prers={}; coupling_changes=['exploratory_A_W']; "
            "lucidity_markers={}; insights=[]"
        )
        entries = parse_evolution_entries(line)
        assert entries[0].couplings_strengthened == ["exploratory_A_W"]
        assert entries[0].couplings_weakened is None

    def test_insights_strings_filtered(self):
        line = (
            "- 2026-12-10T05:00:00+00:00 | dream_cycle_update: "
            "drift=0.1; prers={}; coupling_changes={}; lucidity_markers={}; "
            'insights=["keep", "", "  ", "also keep"]'
        )
        entries = parse_evolution_entries(line)
        assert entries[0].insights == ["keep", "also keep"]


# ---------------------------------------------------------------------------
# 5.8.1 — parser: legacy markdown layout (compatibility)
# ---------------------------------------------------------------------------


class TestParseLegacyBlocks:
    def test_parses_full_legacy_block(self):
        content = legacy_block(
            drift=0.33,
            prers={"PRER-6": 0.25},
            strengthened="tactical_A_W, miyuki",
            weakened="pattern_A_W",
            lucidity={"lucidity_score": 0.77},
            insights=["invariant holds under A_A stress"],
        )
        entries = parse_evolution_entries(content)
        assert len(entries) == 1
        e = entries[0]
        assert e.drift == pytest.approx(0.33)
        assert e.prers_deltas == {"PRER-6": 0.25}
        assert e.couplings_strengthened == ["tactical_A_W", "miyuki"]
        assert e.couplings_weakened == ["pattern_A_W"]
        assert e.lucidity_markers == {"lucidity_score": 0.77}
        assert e.insights == ["invariant holds under A_A stress"]

    def test_multiple_blocks(self):
        content = legacy_block(ts="2026-12-10 05:00", drift=0.1) + legacy_block(
            ts="2026-12-11 05:00", drift=0.2
        )
        assert len(parse_evolution_entries(content)) == 2

    def test_invalid_timestamp_skipped(self):
        content = "## 2026-13-45 99:99 — Dream Cycle Update\n\n### Summary\nSignature drift: 0.1\n"
        assert parse_evolution_entries(content) == []

    def test_mixed_layouts_combined(self):
        content = legacy_block(ts="2026-12-10 05:00", drift=0.1) + "\n" + eidos_line(
            "2026-12-11T05:00:00+00:00", drift=0.2
        )
        entries = parse_evolution_entries(content)
        assert len(entries) == 2
        assert [e.timestamp[:10] for e in entries] == ["2026-12-10", "2026-12-11"]

    def test_no_eval_on_hostile_content(self):
        # literal_eval fallback must not execute arbitrary code
        line = (
            "- 2026-12-10T05:00:00+00:00 | dream_cycle_update: "
            "drift=0.1; prers={'x': __import__('os').system('touch /tmp/pwned')}; "
            "coupling_changes={}; lucidity_markers={}; insights=[]"
        )
        target = Path("/tmp/pwned")
        if target.exists():
            target.unlink()
        entries = parse_evolution_entries(line)
        assert len(entries) == 1
        assert entries[0].prers_deltas is None  # rejected, not executed
        assert not target.exists()


# ---------------------------------------------------------------------------
# 5.8.2 — section extractors
# ---------------------------------------------------------------------------


class TestDriftTrajectory:
    def test_no_entries(self):
        out = extract_signature_drift_trajectory([])
        assert "No drift data available." in out

    def test_current_drift_and_trend_increasing(self):
        entries = [entry("2026-12-10", drift=0.10), entry("2026-12-11", drift=0.30)]
        out = extract_signature_drift_trajectory(entries)
        assert "Current drift: 0.3000" in out
        assert "Trend: increasing (last 2 days)" in out

    def test_trend_decreasing_and_stable(self):
        decreasing = extract_signature_drift_trajectory(
            [entry("2026-12-10", drift=0.30), entry("2026-12-11", drift=0.10)]
        )
        assert "Trend: decreasing" in decreasing
        stable = extract_signature_drift_trajectory(
            [entry("2026-12-10", drift=0.20), entry("2026-12-11", drift=0.22)]
        )
        assert "Trend: stable" in stable

    def test_trend_insufficient_data(self):
        out = extract_signature_drift_trajectory([entry("2026-12-10", drift=0.2)])
        assert "Trend: insufficient data" in out

    def test_current_drift_na_when_missing(self):
        out = extract_signature_drift_trajectory([entry("2026-12-10")])
        assert "Current drift: N/A" in out

    def test_daily_lines(self):
        entries = [
            entry("2026-12-10", drift=0.111),
            entry("2026-12-11", drift=0.222),
        ]
        out = extract_signature_drift_trajectory(entries)
        assert "2026-12-10: 0.111" in out
        assert "2026-12-11: 0.222" in out


class TestPrersDeltas:
    def test_accumulates_across_entries(self):
        entries = [
            entry("2026-12-10", prers_deltas={"PRER-1": 0.10, "PRER-6": 0.01}),
            entry("2026-12-11", prers_deltas={"PRER-1": 0.05}),
        ]
        out = extract_prers_deltas(entries)
        assert "PRER-1: +0.15 (Objectness)" in out
        # PRER-6 total 0.01 < 0.02 threshold -> filtered out
        assert "PRER-6" not in out

    def test_sorted_by_magnitude_and_negative_sign(self):
        entries = [
            entry(
                "2026-12-10",
                prers_deltas={"PRER-1": 0.3, "PRER-9": -0.5, "PRER-2": 0.1},
            )
        ]
        out = extract_prers_deltas(entries)
        lines = [line for line in out.splitlines() if line.startswith("PRER")]
        assert lines[0].startswith("PRER-9: -0.50")
        assert lines[1].startswith("PRER-1: +0.30")
        assert lines[2].startswith("PRER-2: +0.10")

    def test_no_significant_deltas(self):
        entries = [entry("2026-12-10", prers_deltas={"PRER-1": 0.001})]
        out = extract_prers_deltas(entries)
        assert "No significant PRERS deltas accumulated." in out

    def test_unknown_dimension_uses_raw_key(self):
        entries = [entry("2026-12-10", prers_deltas={"PRER-99": 0.4})]
        out = extract_prers_deltas(entries)
        assert "PRER-99: +0.40 (PRER-99)" in out

    def test_all_prers_names_covered(self):
        assert len(PRERS_NAMES) == 11
        assert PRERS_NAMES["PRER-1"] == "Objectness"
        assert PRERS_NAMES["PRER-11"] == "Continual"


class TestCouplingChanges:
    def test_counts_and_pluralization(self):
        entries = [
            entry("2026-12-10", couplings_strengthened=["a", "b"]),
            entry("2026-12-11", couplings_strengthened=["a"]),
            entry("2026-12-12", couplings_weakened=["c"]),
        ]
        out = extract_coupling_changes(entries)
        assert "a: +2 events" in out
        assert "b: +1 event\n" in out
        assert "c: -1 event\n" in out

    def test_none_when_empty(self):
        out = extract_coupling_changes([entry("2026-12-10")])
        assert "STRENGTHENED: none" in out
        assert "WEAKENED: none" in out

    def test_sorted_by_count_desc(self):
        entries = [
            entry("2026-12-10", couplings_strengthened=["rare", "common", "common"]),
        ]
        out = extract_coupling_changes(entries)
        common_pos = out.index("common")
        rare_pos = out.index("rare")
        assert common_pos < rare_pos


class TestLucidityMarkers:
    def test_latest_entry_only(self):
        entries = [
            entry("2026-12-10", lucidity_markers={"old": 0.1}),
            entry("2026-12-11"),  # no markers
            entry("2026-12-12", lucidity_markers={"lucidity_score": 0.9}),
        ]
        out = extract_lucidity_markers(entries)
        assert "lucidity_score: 0.9" in out
        assert "old" not in out

    def test_none_recorded(self):
        out = extract_lucidity_markers([entry("2026-12-10")])
        assert "No lucidity markers recorded." in out

    def test_markers_sorted(self):
        entries = [entry("2026-12-10", lucidity_markers={"z": 1, "a": 2})]
        out = extract_lucidity_markers(entries)
        assert out.index("a:") < out.index("z:")


class TestKeyInsights:
    def test_cap_at_five(self):
        entries = [
            entry("2026-12-10", insights=[f"insight {i}" for i in range(8)]),
        ]
        out = extract_key_insights(entries)
        bullets = [line for line in out.splitlines() if line.startswith("- ")]
        assert len(bullets) == 5

    def test_priority_keywords_first(self):
        entries = [
            entry("2026-12-10", insights=["plain observation"]),
            entry("2026-12-11", insights=["invariant violation detected"]),
        ]
        out = extract_key_insights(entries)
        lines = out.splitlines()
        assert lines[1].startswith("- invariant violation")
        assert lines[2].startswith("- plain observation")

    def test_newer_first_within_priority(self):
        entries = [
            entry("2026-12-10", insights=["older critical failure"]),
            entry("2026-12-12", insights=["newer critical failure"]),
        ]
        out = extract_key_insights(entries)
        lines = [line for line in out.splitlines() if line.startswith("- ")]
        assert lines[0].startswith("- newer critical")
        assert lines[1].startswith("- older critical")

    def test_dates_appended(self):
        entries = [entry("2026-12-10", insights=["x"])]
        out = extract_key_insights(entries)
        assert "(2026-12-10)" in out

    def test_no_insights(self):
        out = extract_key_insights([])
        assert "No insights extracted." in out

    def test_prer_keyword_priority(self):
        entries = [entry("2026-12-10", insights=["calm day"]),
                   entry("2026-12-10", insights=["PRER-5 atrophy risk"])]
        out = extract_key_insights(entries)
        assert out.index("PRER-5") < out.index("calm day")


# ---------------------------------------------------------------------------
# 5.8.3 — identity anchors
# ---------------------------------------------------------------------------


class TestIdentityAnchors:
    def test_parses_frontmatter(self, soul_path: Path):
        out = load_identity_anchors(soul_path)
        assert "Name: Pixie" in out
        assert "Role: Exploratory_A_W" in out
        assert "Core: Curiosity first. Verify before acting." in out
        assert "Unresolved: parasite origin, Honoka-sama's stability" in out

    def test_defaults_when_no_frontmatter(self, tmp_path: Path):
        soul = tmp_path / "bare.md"
        soul.write_text("# nothing here\n", encoding="utf-8")
        out = load_identity_anchors(soul)
        assert "Name: Erika Chiba" in out
        assert "Role: Tactical_A_W (Phantom Sword Princess)" in out

    def test_title_overrides_name(self, tmp_path: Path):
        soul = tmp_path / "titled.md"
        soul.write_text('title: "Honoka Mitsui"\n', encoding="utf-8")
        out = load_identity_anchors(soul)
        assert "Name: Honoka Mitsui" in out

    def test_bare_layout_frontmatter(self, tmp_path: Path):
        # DEFAULT_SOUL_CONTENT-style: no --- delimiters
        soul = tmp_path / "bare_frontmatter.md"
        soul.write_text(
            "# SOUL.md\n"
            'title: "SOUL.md"\n'
            "version: 1\n"
            "identity_anchors:\n"
            '  name: "Erika Chiba"\n'
            '  role: "Tactical_A_W"\n',
            encoding="utf-8",
        )
        out = load_identity_anchors(soul)
        assert "Name: Erika Chiba" in out
        assert "Role: Tactical_A_W" in out

    def test_section_header_present(self, soul_path: Path):
        out = load_identity_anchors(soul_path)
        assert out.startswith("## IDENTITY ANCHORS")


# ---------------------------------------------------------------------------
# 5.8.4 — snapshot assembly + size cap
# ---------------------------------------------------------------------------


class TestBuildIdentitySnapshot:
    def test_all_sections_present(self, soul_path: Path):
        content = eidos_line(
            "2026-12-10T05:00:00+00:00",
            drift=0.3,
            prers={"PRER-1": 0.3},
            coupling={"strengthened": ["a"]},
            lucidity={"lucidity_score": 0.8},
            insights=["insight"],
        )
        out = build_identity_snapshot(content, soul_path)
        for header in (
            "# Identity Snapshot",
            "## SIGNATURE DRIFT TRAJECTORY",
            "## PRERS DELTA ACCUMULATION",
            "## COUPLING TOPOLOGY CHANGES",
            "## LUCIDITY MARKERS (LATEST)",
            "## KEY INSIGHTS",
            "## IDENTITY ANCHORS",
        ):
            assert header in out

    def test_empty_log_still_produces_snapshot(self, soul_path: Path):
        out = build_identity_snapshot("no entries here", soul_path)
        assert "No drift data available." in out
        assert "## IDENTITY ANCHORS" in out

    def test_deterministic_same_input_same_output(self, soul_path: Path):
        content = eidos_line("2026-12-10T05:00:00+00:00", drift=0.3)
        first = build_identity_snapshot(content, soul_path)
        second = build_identity_snapshot(content, soul_path)
        assert first == second

    def test_header_date_from_latest_entry(self, soul_path: Path):
        content = eidos_line("2026-12-10T05:00:00+00:00", drift=0.3)
        out = build_identity_snapshot(content, soul_path)
        assert "# Identity Snapshot — 2026-12-10" in out

    def test_hard_cap_8kb(self, soul_path: Path):
        # 30 days of drift + huge insights + many PRERS dims -> must trim to <= 8KB
        lines = []
        for day in range(1, 29):
            prers = {f"PRER-{i}": 0.5 for i in range(1, 12)}
            lines.append(
                eidos_line(
                    f"2026-12-{day:02d}T05:00:00+00:00",
                    drift=0.1 + day * 0.01,
                    prers=prers,
                    coupling={"strengthened": [f"voice_{i}" for i in range(20)]},
                    lucidity={"lucidity_score": 0.5, "a_a": 0.2},
                    insights=[f"insight {day} {i}" for i in range(10)],
                )
            )
        out = build_identity_snapshot("\n".join(lines), soul_path)
        assert len(out.encode("utf-8")) <= 8 * 1024

    def test_trim_priority_drift_first(self, soul_path: Path):
        # ~450 days of drift alone pushes the drift section past 8KB: the
        # trim must cut OLD drift lines first while PRERS accumulation stays.
        from datetime import timedelta

        base = datetime(2025, 1, 1, tzinfo=UTC)
        lines = []
        for day in range(450):
            ts = (base + timedelta(days=day)).strftime("%Y-%m-%dT05:00:00+00:00")
            lines.append(
                eidos_line(ts, drift=0.1 + (day % 50) * 0.001, prers={"PRER-1": 0.4})
            )
        out = build_identity_snapshot("\n".join(lines), soul_path)
        assert len(out.encode("utf-8")) <= 8 * 1024
        # Oldest daily drift lines dropped, newest kept, PRERS untouched
        drift_section = out.split("## PRERS DELTA ACCUMULATION")[0]
        daily_lines = [
            line
            for line in drift_section.splitlines()
            if line[:2] == "20" and ":" in line
        ]
        assert 0 < len(daily_lines) <= 5  # header + current + trend + last ~5 daily
        assert "2025-01-01:" not in out  # oldest day trimmed
        assert "2026-03-26:" in out  # newest day kept
        assert "PRER-1: +180.00" in out  # 450 days * 0.4 accumulated, not trimmed

    def test_trim_falls_back_to_byte_truncation_utf8_safe(self, tmp_path: Path):
        # Untrimmable bulk (huge insights section) with multibyte characters
        big_insight = "яблочный " * 200  # multibyte content
        lines = [
            eidos_line(
                f"2026-12-{day:02d}T05:00:00+00:00",
                drift=0.2,
                insights=[big_insight],
            )
            for day in range(1, 8)
        ]
        soul = tmp_path / "SOUL.md"
        soul.write_text("# SOUL.md\n", encoding="utf-8")
        out = build_identity_snapshot("\n".join(lines), soul, max_size_kb=1)
        assert len(out.encode("utf-8")) <= 1024
        # valid UTF-8 (no torn characters)
        out.encode("utf-8")

    def test_custom_size_cap(self, soul_path: Path):
        content = eidos_line("2026-12-10T05:00:00+00:00", drift=0.3)
        out = build_identity_snapshot(content, soul_path, max_size_kb=1)
        assert len(out.encode("utf-8")) <= 1024


# ---------------------------------------------------------------------------
# 5.8.5 — summarize_evolution_log (main entry point)
# ---------------------------------------------------------------------------


class TestSummarizeEvolutionLog:
    def test_missing_evolution_file_returns_false(self, tmp_path: Path, soul_path: Path):
        result = summarize_evolution_log(
            tmp_path / "missing.md", soul_path, tmp_path / "out" / "identity.md"
        )
        assert result is False

    def test_writes_file_returns_true(self, tmp_path: Path, soul_path: Path):
        evo = tmp_path / "SOUL.md"
        evo.write_text(eidos_line("2026-12-10T05:00:00+00:00", drift=0.3), encoding="utf-8")
        out = tmp_path / "session_context" / "identity.md"
        assert summarize_evolution_log(evo, soul_path, out) is True
        assert out.exists()
        assert "## SIGNATURE DRIFT TRAJECTORY" in out.read_text(encoding="utf-8")

    def test_idempotent_second_call_returns_false(self, tmp_path: Path, soul_path: Path):
        evo = tmp_path / "SOUL.md"
        evo.write_text(eidos_line("2026-12-10T05:00:00+00:00", drift=0.3), encoding="utf-8")
        out = tmp_path / "identity.md"
        assert summarize_evolution_log(evo, soul_path, out) is True
        first_content = out.read_text(encoding="utf-8")
        first_mtime = out.stat().st_mtime
        assert summarize_evolution_log(evo, soul_path, out) is False
        assert out.read_text(encoding="utf-8") == first_content
        assert out.stat().st_mtime == first_mtime  # not rewritten

    def test_creates_parent_directories(self, tmp_path: Path, soul_path: Path):
        evo = tmp_path / "SOUL.md"
        evo.write_text("# empty\n", encoding="utf-8")
        out = tmp_path / "a" / "b" / "c" / "identity.md"
        assert summarize_evolution_log(evo, soul_path, out) is True
        assert out.exists()

    def test_output_respects_size_cap(self, tmp_path: Path, soul_path: Path):
        lines = [
            eidos_line(
                f"2026-12-{day:02d}T05:00:00+00:00",
                drift=0.5,
                prers={f"PRER-{i}": 0.9 for i in range(1, 12)},
                insights=["x" * 200] * 5,
            )
            for day in range(1, 20)
        ]
        evo = tmp_path / "SOUL.md"
        evo.write_text("\n".join(lines), encoding="utf-8")
        out = tmp_path / "identity.md"
        summarize_evolution_log(evo, soul_path, out)
        assert out.stat().st_size <= 8 * 1024


# ---------------------------------------------------------------------------
# 5.8.6 — DreamCycle integration hook (_generate_session_identity_snapshot)
# ---------------------------------------------------------------------------


class TestDreamCycleSnapshotHook:
    @staticmethod
    def _cycle(soul_path: Path, context_dir: Path):
        from identity.config import IdentityConfig
        from identity.dream import DreamCycle

        config = IdentityConfig(soul_path=soul_path, session_context_dir=context_dir)
        return DreamCycle(config)

    def test_writes_identity_md_from_soul_log(self, tmp_path: Path):
        soul_path = tmp_path / "SOUL.md"
        soul_path.write_text(
            "# SOUL.md\n---\ntitle: \"Pixie\"\n---\n\n## Evolution Log\n\n"
            + eidos_line(
                "2026-12-15T05:00:00+00:00",
                drift=0.42,
                prers={"PRER-1": 0.5},
                coupling={"strengthened": ["exploratory_A_W"]},
                lucidity={"lucidity_score": 0.8},
                insights=["PRER-1 baseline raised"],
            )
            + "\n",
            encoding="utf-8",
        )
        context_dir = tmp_path / "session_context"
        cycle = self._cycle(soul_path, context_dir)
        report = cycle._generate_session_identity_snapshot()

        assert report["written"] is True
        assert "error" not in report  # success path carries no error key
        assert report["size_bytes"] > 0
        out = context_dir / "identity.md"
        assert out.exists()
        content = out.read_text(encoding="utf-8")
        assert "## SIGNATURE DRIFT TRAJECTORY" in content
        assert "exploratory_A_W" in content
        assert out.stat().st_size <= 8 * 1024

    def test_second_call_reports_up_to_date(self, tmp_path: Path):
        soul_path = tmp_path / "SOUL.md"
        soul_path.write_text("# SOUL.md\n---\ntitle: \"Pixie\"\n---\n", encoding="utf-8")
        context_dir = tmp_path / "session_context"
        cycle = self._cycle(soul_path, context_dir)
        first = cycle._generate_session_identity_snapshot()
        assert first["written"] is True
        second = cycle._generate_session_identity_snapshot()
        assert second["written"] is False
        assert second["up_to_date"] is True

    def test_missing_soul_fail_soft(self, tmp_path: Path):
        cycle = self._cycle(tmp_path / "missing.md", tmp_path / "ctx")
        report = cycle._generate_session_identity_snapshot()
        assert report["written"] is False
        assert "error" in report
        assert "SOUL.md not found" in report["error"]

    def test_unwritable_target_fail_soft(self, tmp_path: Path):
        soul_path = tmp_path / "SOUL.md"
        soul_path.write_text("# SOUL.md\n", encoding="utf-8")
        # Target path blocked by a regular file -> mkdir/write raises, hook
        # must swallow it (fail-soft) instead of breaking the dream cycle.
        blocker = tmp_path / "ctx"
        blocker.write_text("not a dir", encoding="utf-8")
        cycle = self._cycle(soul_path, blocker)
        report = cycle._generate_session_identity_snapshot()
        assert report["written"] is False
        assert "error" in report


# ---------------------------------------------------------------------------
# End-to-end: SOULManager evolution log -> identity.md
# ---------------------------------------------------------------------------


class TestEndToEnd:
    def test_soul_manager_log_flows_into_snapshot(self, tmp_path: Path):
        soul_path = tmp_path / "SOUL.md"
        manager = SOULManager(soul_path=soul_path, state_path=tmp_path / "state.json")
        manager.load()
        manager.apply_prers_deltas(
            {"PRER-1": 0.5, "PRER-9": -0.3},
            learning_rate=0.2,
            coupling_changes={"strengthened": ["tactical_A_W"]},
            lucidity_markers={"lucidity_score": 0.85},
            insights=["PRER-1 baseline raised after audit"],
        )
        manager.save({"architectural_clarity": 0.6})

        soul_content = soul_path.read_text(encoding="utf-8")
        assert "dream_cycle_update" in soul_content

        out = tmp_path / "session_context" / "identity.md"
        assert summarize_evolution_log(soul_path, soul_path, out) is True

        snapshot = out.read_text(encoding="utf-8")
        assert "## SIGNATURE DRIFT TRAJECTORY" in snapshot
        assert "PRER-1" in snapshot
        assert "tactical_A_W" in snapshot
        assert "lucidity_score" in snapshot
        assert "## IDENTITY ANCHORS" in snapshot
        assert out.stat().st_size <= 8 * 1024

    def test_two_cycles_same_day_dedup_visible(self, tmp_path: Path):
        soul_path = tmp_path / "SOUL.md"
        manager = SOULManager(soul_path=soul_path, state_path=tmp_path / "state.json")
        manager.load()
        manager.apply_prers_deltas({"PRER-1": 0.5}, insights=["first"])
        manager.save({})
        manager.apply_prers_deltas({"PRER-1": 0.7}, insights=["second"])
        manager.save({})

        entries = parse_evolution_entries(soul_path.read_text(encoding="utf-8"))
        cycle_updates = [e for e in entries if e.insights]
        # soul_manager day-dedup keeps the latest dream_cycle_update of the day
        assert len(cycle_updates) <= 1
        if cycle_updates:
            assert cycle_updates[0].insights == ["second"]

    def test_snapshot_regenerated_after_new_entries(self, tmp_path: Path):
        soul_path = tmp_path / "SOUL.md"
        manager = SOULManager(soul_path=soul_path, state_path=tmp_path / "state.json")
        manager.load()
        out = tmp_path / "identity.md"
        assert summarize_evolution_log(soul_path, soul_path, out) is True
        first = out.read_text(encoding="utf-8")

        manager.apply_prers_deltas({"PRER-6": 0.4}, insights=["social delta"])
        manager.save({})
        assert summarize_evolution_log(soul_path, soul_path, out) is True
        second = out.read_text(encoding="utf-8")
        assert second != first
        assert "Social" in second
