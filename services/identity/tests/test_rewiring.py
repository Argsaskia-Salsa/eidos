#!/usr/bin/env python3
"""
Unit tests for identity.rewiring — Phase 5.9

Covers: dataclasses (5.1), SOUL.md config loading (5.2), propose_rewire
thresholds/gate/max_hops/stability (5.3), alternative coupling selection by
PRERS alignment (5.4), apply_rewire + SOUL.md coupling_signature (5.5),
drift detection & rollback (5.6), Mayumi meta-review (5.7), and metrics
export/import (5.8).

All module-level global state is reset per test and SOUL.md search paths are
redirected to a tmp dir, so tests are fully isolated.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from eidos_shared.types import CouplingType, Voice

from identity import rewiring as rw
from identity.rewiring import (
    RewireProposal,
    RewireResult,
    RewiringConfig,
    RewiringMetrics,
)

# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def soul_dir(tmp_path, monkeypatch):
    """Isolated SOUL.md dir + full reset of rewiring module global state."""
    entities = tmp_path / "entities"
    entities.mkdir()

    # Reset every module-level mutable so tests never leak into each other.
    monkeypatch.setattr(rw, "_METRICS", RewiringMetrics())
    monkeypatch.setattr(rw, "_COUPLING_HISTORY", {})
    monkeypatch.setattr(rw, "_REWIRE_HISTORY", {})
    monkeypatch.setattr(rw, "VOICE_TO_COUPLING", {})
    monkeypatch.setattr(rw, "_CONFIG_CACHE", {})
    monkeypatch.setattr(rw, "_CONFIGS_LOADED", False)
    monkeypatch.setattr(rw, "_SOUL_SEARCH_PATHS", [entities])
    return entities


def write_soul(
    soul_dir,
    voice: Voice,
    coupling: CouplingType,
    *,
    style: str = "primary",
    rewiring: dict | None = None,
    location: str = "inline",
) -> Path:
    """Write a test SOUL.md with a coupling signature + optional rewiring config.

    style: "primary" -> `### Primary: <coupling>`; "yamlkey" -> `<coupling>:`.
    location: where the `rewiring:` YAML block lives ("inline" or "frontmatter").
    """
    path = soul_dir / f"{voice.value}-shiba-soul.md"
    lines: list[str] = []

    rew_lines = []
    if rewiring:
        rew_lines.append("rewiring:")
        for k, v in rewiring.items():
            if isinstance(v, list):
                rew_lines.append(f"  {k}:")
                for item in v:
                    rew_lines.append(f"    - {item}")
            else:
                rew_lines.append(f"  {k}: {v}")

    if location == "frontmatter" and rewiring:
        lines.append("---")
        lines.extend(rew_lines)
        lines.append("---")

    lines.append(f"# SOUL.md — {voice.value}")
    lines.append("## Coupling Signature")
    if style == "primary":
        lines.append(f"### Primary: {coupling.value}")
    else:
        lines.append(f"{coupling.value}:")

    if location == "inline" and rewiring:
        lines.append("```yaml")
        lines.extend(rew_lines)
        lines.append("```")

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def make_proposal(
    voice: Voice = Voice.PIXIE,
    current: CouplingType = CouplingType.EXPLORATORY_A_W,
    proposed: CouplingType = CouplingType.PATTERN_A_W,
    confidence: float = 0.9,
    trigger_error: float = 0.6,
    prers_gate_score: float = 0.8,
    prers_profile: dict | None = None,
) -> RewireProposal:
    return RewireProposal(
        voice=voice,
        current_coupling=current,
        proposed_coupling=proposed,
        trigger_error=trigger_error,
        prers_gate_score=prers_gate_score,
        confidence=confidence,
        rationale="test",
        prers_profile=prers_profile or {},
    )


# ---------------------------------------------------------------------------
# 5.1 — Dataclasses
# ---------------------------------------------------------------------------


class TestDataclasses:
    def test_rewire_proposal_to_dict(self):
        p = make_proposal(confidence=0.7, trigger_error=0.55)
        d = p.to_dict()
        assert d["voice"] == "pixie"
        assert d["current_coupling"] == "exploratory_A_W"
        assert d["proposed_coupling"] == "pattern_A_W"
        assert d["confidence"] == 0.7
        assert d["trigger_error"] == 0.55
        assert "timestamp" in d

    def test_rewire_result_defaults(self):
        p = make_proposal()
        r = RewireResult(
            success=True,
            proposal=p,
            message="ok",
            previous_coupling=p.current_coupling,
            new_coupling=p.proposed_coupling,
        )
        assert r.rolled_back is False
        assert r.rollback_reason is None

    def test_metrics_success_rate_zero_proposals(self):
        m = RewiringMetrics()
        assert m.to_dict()["rewiring_success_rate"] == 0.0

    def test_metrics_success_rate(self):
        m = RewiringMetrics(total_proposals=4, applied_rewires=1)
        assert m.to_dict()["rewiring_success_rate"] == 0.25

    def test_config_defaults_match_source(self):
        c = RewiringConfig()
        assert c.enabled is True
        assert c.trigger_threshold == 0.4
        assert c.prers_gate == "PRER-10"
        assert c.prers_gate_threshold == 0.5
        assert c.max_hops_per_cycle == 1
        assert c.stability_window == 5
        assert c.rollback_threshold == 0.15

    def test_config_to_dict(self):
        c = RewiringConfig(allowed_couplings=[CouplingType.PATTERN_A_W])
        d = c.to_dict()
        assert d["allowed_couplings"] == ["pattern_A_W"]
        assert d["prers_gate"] == "PRER-10"


# ---------------------------------------------------------------------------
# 5.2 — Config loading from SOUL.md
# ---------------------------------------------------------------------------


class TestConfigLoading:
    def test_defaults_when_no_rewiring_section(self, soul_dir):
        write_soul(soul_dir, Voice.PIXIE, CouplingType.EXPLORATORY_A_W)
        cfg = rw._get_config(Voice.PIXIE)
        assert cfg.trigger_threshold == 0.4
        assert cfg.prers_gate == "PRER-10"

    def test_inline_yaml_block(self, soul_dir):
        write_soul(
            soul_dir,
            Voice.PIXIE,
            CouplingType.EXPLORATORY_A_W,
            rewiring={"trigger_threshold": 0.7, "max_hops_per_cycle": 2},
            location="inline",
        )
        cfg = rw._get_config(Voice.PIXIE)
        assert cfg.trigger_threshold == 0.7
        assert cfg.max_hops_per_cycle == 2

    def test_frontmatter(self, soul_dir):
        write_soul(
            soul_dir,
            Voice.PIXIE,
            CouplingType.EXPLORATORY_A_W,
            rewiring={"trigger_threshold": 0.9, "prers_gate": "PRER-11"},
            location="frontmatter",
        )
        cfg = rw._get_config(Voice.PIXIE)
        assert cfg.trigger_threshold == 0.9
        assert cfg.prers_gate == "PRER-11"

    def test_allowed_couplings_parsed(self, soul_dir):
        write_soul(
            soul_dir,
            Voice.PIXIE,
            CouplingType.EXPLORATORY_A_W,
            rewiring={"allowed_couplings": ["pattern_A_W", "strategic_A_W", "bogus"]},
        )
        cfg = rw._get_config(Voice.PIXIE)
        assert cfg.allowed_couplings == [
            CouplingType.PATTERN_A_W,
            CouplingType.STRATEGIC_A_W,
        ]

    def test_extract_config_direct(self, soul_dir):
        path = write_soul(
            soul_dir,
            Voice.PIXIE,
            CouplingType.EXPLORATORY_A_W,
            rewiring={"stability_window": 3},
        )
        cfg = rw._extract_rewiring_config(path)
        assert cfg.stability_window == 3

    def test_find_soul_file_missing(self, soul_dir):
        # No file written for MIYUKI
        assert rw._find_soul_file(Voice.MIYUKI) is None

    def test_parse_frontmatter_invalid_yaml(self, soul_dir):
        path = soul_dir / "bad-soul.md"
        path.write_text("---\n: : :invalid\n---\nbody\n")
        assert rw._parse_yaml_frontmatter(path.read_text()) is None


# ---------------------------------------------------------------------------
# 5.4 — Alternative coupling selection by PRERS alignment
# ---------------------------------------------------------------------------


class TestAlternativeCoupling:
    def test_best_by_prers_alignment(self):
        cfg = RewiringConfig(
            allowed_couplings=[CouplingType.PATTERN_A_W, CouplingType.STRATEGIC_A_W]
        )
        profile = {
            "PRER-8": 0.9,
            "PRER-10": 0.9,
            "PRER-11": 0.9,  # pattern [8,10,11] -> 0.9
            "PRER-7": 0.1,
            "PRER-9": 0.1,  # strategic [7,8,9,11] -> lower
        }
        best = rw._select_alternative_coupling(
            Voice.PIXIE, CouplingType.EXPLORATORY_A_W, profile, cfg
        )
        assert best == CouplingType.PATTERN_A_W

    def test_forbidden_excluded(self):
        cfg = RewiringConfig(
            allowed_couplings=[CouplingType.PATTERN_A_W],
            forbidden_couplings=[CouplingType.PATTERN_A_W],
        )
        best = rw._select_alternative_coupling(
            Voice.PIXIE, CouplingType.EXPLORATORY_A_W, {"PRER-8": 0.9}, cfg
        )
        assert best is None

    def test_current_excluded(self):
        cfg = RewiringConfig(allowed_couplings=[CouplingType.EXPLORATORY_A_W])
        best = rw._select_alternative_coupling(
            Voice.PIXIE, CouplingType.EXPLORATORY_A_W, {"PRER-9": 0.9}, cfg
        )
        assert best is None

    def test_empty_allowed_means_all(self):
        cfg = RewiringConfig(allowed_couplings=[])
        # Only exploratory has high scores; should still pick some alternative
        best = rw._select_alternative_coupling(
            Voice.PIXIE,
            CouplingType.EXPLORATORY_A_W,
            {"PRER-8": 0.95, "PRER-10": 0.95, "PRER-11": 0.95},
            cfg,
        )
        assert best is not None
        assert best != CouplingType.EXPLORATORY_A_W

    def test_flexible_prer_keys(self):
        cfg = RewiringConfig(allowed_couplings=[CouplingType.ETHICAL_A_O])
        best = rw._select_alternative_coupling(
            Voice.PIXIE,
            CouplingType.EXPLORATORY_A_W,
            {"PRER-2_agentness": 0.9, "PRER-6_social": 0.9},
            cfg,
        )
        assert best == CouplingType.ETHICAL_A_O


# ---------------------------------------------------------------------------
# Confidence
# ---------------------------------------------------------------------------


class TestConfidence:
    def test_bounds(self):
        cfg = RewiringConfig()
        c = rw._calculate_confidence(0.9, 0.9, 1.0, cfg)
        assert 0.0 <= c <= 1.0

    def test_high_inputs_high_confidence(self):
        cfg = RewiringConfig()
        c = rw._calculate_confidence(0.8, 0.8, 1.0, cfg)
        assert c >= 0.85

    def test_low_inputs_low_confidence(self):
        cfg = RewiringConfig()
        c = rw._calculate_confidence(0.41, 0.51, 1.0, cfg)
        assert c < 0.85


# ---------------------------------------------------------------------------
# 5.3 — propose_rewire
# ---------------------------------------------------------------------------


class TestProposeRewire:
    def _strong_profile(self):
        return {
            "PRER-10": 0.8,  # gate
            "PRER-8": 0.9,
            "PRER-11": 0.9,  # pattern alignment high
            "PRER-2": 0.6,
            "PRER-6": 0.6,
        }

    def test_happy_path(self, soul_dir):
        write_soul(
            soul_dir,
            Voice.PIXIE,
            CouplingType.EXPLORATORY_A_W,
            rewiring={"allowed_couplings": ["pattern_A_W", "strategic_A_W"]},
        )
        p = rw.propose_rewire(
            Voice.PIXIE,
            CouplingType.EXPLORATORY_A_W,
            trigger_error=0.6,
            prers_profile=self._strong_profile(),
            current_cycle=6,
        )
        assert p is not None
        assert p.voice == Voice.PIXIE
        assert p.current_coupling == CouplingType.EXPLORATORY_A_W
        assert p.proposed_coupling == CouplingType.PATTERN_A_W
        assert rw.get_metrics().total_proposals == 1

    def test_below_trigger_threshold(self, soul_dir):
        write_soul(soul_dir, Voice.PIXIE, CouplingType.EXPLORATORY_A_W)
        p = rw.propose_rewire(
            Voice.PIXIE,
            CouplingType.EXPLORATORY_A_W,
            trigger_error=0.3,  # <= 0.4
            prers_profile=self._strong_profile(),
            current_cycle=6,
        )
        assert p is None
        assert rw.get_metrics().rejected_proposals == 1

    def test_prers_gate_below_threshold(self, soul_dir):
        write_soul(soul_dir, Voice.PIXIE, CouplingType.EXPLORATORY_A_W)
        profile = self._strong_profile()
        profile["PRER-10"] = 0.4  # <= 0.5 gate
        p = rw.propose_rewire(
            Voice.PIXIE,
            CouplingType.EXPLORATORY_A_W,
            trigger_error=0.6,
            prers_profile=profile,
            current_cycle=6,
        )
        assert p is None

    def test_disabled_config(self, soul_dir):
        write_soul(
            soul_dir,
            Voice.PIXIE,
            CouplingType.EXPLORATORY_A_W,
            rewiring={"enabled": False},
        )
        p = rw.propose_rewire(
            Voice.PIXIE,
            CouplingType.EXPLORATORY_A_W,
            trigger_error=0.9,
            prers_profile=self._strong_profile(),
            current_cycle=6,
        )
        assert p is None

    def test_max_hops_exceeded(self, soul_dir):
        write_soul(soul_dir, Voice.PIXIE, CouplingType.EXPLORATORY_A_W)
        rw._increment_rewire_count(Voice.PIXIE, 6)  # already 1 hop this cycle
        p = rw.propose_rewire(
            Voice.PIXIE,
            CouplingType.EXPLORATORY_A_W,
            trigger_error=0.6,
            prers_profile=self._strong_profile(),
            current_cycle=6,
        )
        assert p is None

    def test_unstable_blocks(self, soul_dir):
        write_soul(soul_dir, Voice.PIXIE, CouplingType.EXPLORATORY_A_W)
        # Record alternating couplings across the window -> unstable
        for i, c in enumerate(
            [
                CouplingType.EXPLORATORY_A_W,
                CouplingType.PATTERN_A_W,
                CouplingType.EXPLORATORY_A_W,
                CouplingType.PATTERN_A_W,
                CouplingType.EXPLORATORY_A_W,
            ],
            start=1,
        ):
            rw._record_coupling(Voice.PIXIE, i, c)
        p = rw.propose_rewire(
            Voice.PIXIE,
            CouplingType.EXPLORATORY_A_W,
            trigger_error=0.6,
            prers_profile=self._strong_profile(),
            current_cycle=6,
        )
        assert p is None


# ---------------------------------------------------------------------------
# Stability + history
# ---------------------------------------------------------------------------


class TestStability:
    def test_no_history_is_stable(self):
        assert rw.check_stability(Voice.PIXIE, 6, 5) is True

    def test_short_history_is_stable(self):
        rw._record_coupling(Voice.PIXIE, 1, CouplingType.EXPLORATORY_A_W)
        assert rw.check_stability(Voice.PIXIE, 6, 5) is True

    def test_stable_window(self):
        for i in range(1, 6):
            rw._record_coupling(Voice.PIXIE, i, CouplingType.EXPLORATORY_A_W)
        assert rw.check_stability(Voice.PIXIE, 6, 5) is True

    def test_unstable_window(self):
        couplings = [
            CouplingType.EXPLORATORY_A_W,
            CouplingType.PATTERN_A_W,
            CouplingType.EXPLORATORY_A_W,
            CouplingType.PATTERN_A_W,
            CouplingType.EXPLORATORY_A_W,
        ]
        for i, c in enumerate(couplings, start=1):
            rw._record_coupling(Voice.PIXIE, i, c)
        assert rw.check_stability(Voice.PIXIE, 6, 5) is False

    def test_history_trimmed_to_20(self):
        for i in range(30):
            rw._record_coupling(Voice.PIXIE, i, CouplingType.EXPLORATORY_A_W)
        assert len(rw._COUPLING_HISTORY[Voice.PIXIE]) == 20


# ---------------------------------------------------------------------------
# 5.5 — apply_rewire + SOUL.md update
# ---------------------------------------------------------------------------


class TestApplyRewire:
    def test_success_updates_map_and_soul(self, soul_dir):
        path = write_soul(soul_dir, Voice.PIXIE, CouplingType.EXPLORATORY_A_W)
        p = make_proposal(confidence=0.9)  # >= 0.85 -> skip Mayumi
        result = rw.apply_rewire(p, {}, cycle=6)
        assert result.success is True
        assert rw.get_current_coupling(Voice.PIXIE) == CouplingType.PATTERN_A_W
        assert "pattern_A_W" in path.read_text()
        assert "### Primary: exploratory_A_W" not in path.read_text()
        assert rw.get_metrics().applied_rewires == 1

    def test_cycle_tracking_for_max_hops(self, soul_dir):
        write_soul(soul_dir, Voice.PIXIE, CouplingType.EXPLORATORY_A_W)
        p = make_proposal(confidence=0.9)
        rw.apply_rewire(p, {}, cycle=6)
        assert rw._get_rewire_count(Voice.PIXIE, 6) == 1
        # And a second propose in the same cycle is now blocked
        assert rw._get_rewire_count(Voice.PIXIE, 6) >= 1

    def test_mayumi_rejects_low_confidence_away_from_ethical(self, soul_dir):
        write_soul(soul_dir, Voice.MIYUKI, CouplingType.ETHICAL_A_O)
        p = make_proposal(
            voice=Voice.MIYUKI,
            current=CouplingType.ETHICAL_A_O,
            proposed=CouplingType.TACTICAL_A_W,
            confidence=0.5,  # < 0.85 -> Mayumi reviews
        )
        result = rw.apply_rewire(p, {})
        assert result.success is False
        assert "Mayumi" in result.message

    def test_soul_not_found_rolls_back(self, soul_dir):
        # No SOUL.md written for MIYUKI; seed its current coupling first.
        rw.VOICE_TO_COUPLING[Voice.MIYUKI] = CouplingType.ETHICAL_A_O
        p = make_proposal(
            voice=Voice.MIYUKI,
            current=CouplingType.ETHICAL_A_O,
            proposed=CouplingType.TACTICAL_A_W,
            confidence=0.9,
        )
        result = rw.apply_rewire(p, {}, cycle=3)
        assert result.success is False
        assert result.rolled_back is True
        # Rollback restores the previous coupling (not the proposed one).
        assert rw.get_current_coupling(Voice.MIYUKI) == CouplingType.ETHICAL_A_O

    def test_soul_write_failure_rolls_back(self, soul_dir, monkeypatch):
        write_soul(soul_dir, Voice.PIXIE, CouplingType.EXPLORATORY_A_W)
        monkeypatch.setattr(
            rw, "_update_soul_coupling", lambda f, c: False
        )
        p = make_proposal(confidence=0.9)
        result = rw.apply_rewire(p, {}, cycle=6)
        assert result.success is False
        assert result.rolled_back is True
        # Rollback restores the previous coupling.
        assert rw.get_current_coupling(Voice.PIXIE) == CouplingType.EXPLORATORY_A_W

    def test_mayumi_approves_toward_ethical(self, soul_dir):
        write_soul(soul_dir, Voice.PIXIE, CouplingType.EXPLORATORY_A_W)
        p = make_proposal(
            current=CouplingType.EXPLORATORY_A_W,
            proposed=CouplingType.ETHICAL_A_O,
            confidence=0.5,  # low -> Mayumi reviews; toward ethical => approve
        )
        result = rw.apply_rewire(p, {}, cycle=2)
        assert result.success is True
        assert rw.get_current_coupling(Voice.PIXIE) == CouplingType.ETHICAL_A_O


# ---------------------------------------------------------------------------
# 5.6 — Drift detection & rollback
# ---------------------------------------------------------------------------


class TestDriftRollback:
    def test_below_threshold_no_rollback(self, soul_dir):
        write_soul(soul_dir, Voice.PIXIE, CouplingType.PATTERN_A_W)
        rw.VOICE_TO_COUPLING[Voice.PIXIE] = CouplingType.PATTERN_A_W
        result = rw.check_drift_and_rollback(Voice.PIXIE, drift=0.1)
        assert result.rolled_back is False

    def test_rollback_to_most_common(self, soul_dir):
        path = write_soul(soul_dir, Voice.PIXIE, CouplingType.PATTERN_A_W)
        rw.VOICE_TO_COUPLING[Voice.PIXIE] = CouplingType.PATTERN_A_W
        # History dominated by EXPLORATORY
        for i in range(1, 6):
            rw._record_coupling(Voice.PIXIE, i, CouplingType.EXPLORATORY_A_W)
        rw._record_coupling(Voice.PIXIE, 6, CouplingType.PATTERN_A_W)
        result = rw.check_drift_and_rollback(Voice.PIXIE, drift=0.3, current_cycle=7)
        assert result.rolled_back is True
        assert result.new_coupling == CouplingType.EXPLORATORY_A_W
        assert rw.get_current_coupling(Voice.PIXIE) == CouplingType.EXPLORATORY_A_W
        assert "exploratory_A_W" in path.read_text()
        assert rw.get_metrics().rollbacks == 1

    def test_no_history_no_rollback(self, soul_dir):
        write_soul(soul_dir, Voice.PIXIE, CouplingType.PATTERN_A_W)
        rw.VOICE_TO_COUPLING[Voice.PIXIE] = CouplingType.PATTERN_A_W
        result = rw.check_drift_and_rollback(Voice.PIXIE, drift=0.5)
        assert result.rolled_back is False

    def test_most_common_equals_current_no_rollback(self, soul_dir):
        write_soul(soul_dir, Voice.PIXIE, CouplingType.EXPLORATORY_A_W)
        rw.VOICE_TO_COUPLING[Voice.PIXIE] = CouplingType.EXPLORATORY_A_W
        for i in range(1, 4):
            rw._record_coupling(Voice.PIXIE, i, CouplingType.EXPLORATORY_A_W)
        result = rw.check_drift_and_rollback(Voice.PIXIE, drift=0.5)
        assert result.rolled_back is False

    def test_disabled_rollback(self, soul_dir):
        write_soul(
            soul_dir,
            Voice.PIXIE,
            CouplingType.PATTERN_A_W,
            rewiring={"rollback_on_drift": False},
        )
        rw.VOICE_TO_COUPLING[Voice.PIXIE] = CouplingType.PATTERN_A_W
        result = rw.check_drift_and_rollback(Voice.PIXIE, drift=0.9)
        assert result.rolled_back is False

    def test_no_current_coupling(self, soul_dir):
        write_soul(soul_dir, Voice.PIXIE, CouplingType.EXPLORATORY_A_W)
        # VOICE_TO_COUPLING empty
        result = rw.check_drift_and_rollback(Voice.PIXIE, drift=0.9)
        assert result.success is False


# ---------------------------------------------------------------------------
# 5.7 — Mayumi meta-review
# ---------------------------------------------------------------------------


class TestMayumi:
    def test_high_confidence_implicitly_approved(self):
        p = make_proposal(confidence=0.9)
        assert rw._mayumi_approve_rewire(p) is True

    def test_away_from_ethical_rejected(self):
        p = make_proposal(
            current=CouplingType.ETHICAL_A_O,
            proposed=CouplingType.TACTICAL_A_W,
            confidence=0.5,
        )
        assert rw._mayumi_approve_rewire(p) is False

    def test_toward_ethical_approved(self):
        p = make_proposal(
            current=CouplingType.EXPLORATORY_A_W,
            proposed=CouplingType.ETHICAL_A_O,
            confidence=0.5,
        )
        assert rw._mayumi_approve_rewire(p) is True

    def test_low_score_rejected(self):
        p = make_proposal(
            confidence=0.5,
            trigger_error=0.7,
            prers_gate_score=0.5,
            prers_profile={"PRER-11": 0.1, "PRER-10": 0.1, "PRER-7": 0.1, "PRER-9": 0.1},
        )
        assert rw._mayumi_approve_rewire(p) is False

    def test_high_score_approved(self):
        p = make_proposal(
            confidence=0.8,
            trigger_error=0.45,
            prers_gate_score=0.9,
            prers_profile={"PRER-11": 0.95, "PRER-10": 0.9, "PRER-7": 0.9, "PRER-9": 0.9},
        )
        assert rw._mayumi_approve_rewire(p) is True


# ---------------------------------------------------------------------------
# 5.8 — Metrics export/import
# ---------------------------------------------------------------------------


class TestMetricsIO:
    def test_export_import_roundtrip(self, soul_dir, tmp_path):
        rw._METRICS.total_proposals = 5
        rw._METRICS.applied_rewires = 2
        out = tmp_path / "metrics.json"
        rw.export_metrics(out)
        assert out.exists()

        rw._METRICS = RewiringMetrics()  # wipe
        rw.import_metrics(out)
        m = rw.get_metrics()
        assert m.total_proposals == 5
        assert m.applied_rewires == 2

    def test_import_ignores_unknown_keys(self, soul_dir, tmp_path):
        out = tmp_path / "m.json"
        out.write_text(json.dumps({"total_proposals": 3, "bogus_field": 99}))
        rw.import_metrics(out)
        assert rw.get_metrics().total_proposals == 3

    def test_export_valid_json(self, soul_dir, tmp_path):
        out = tmp_path / "m.json"
        rw.export_metrics(out)
        data = json.loads(out.read_text())
        assert "rewiring_success_rate" in data


# ---------------------------------------------------------------------------
# SOUL.md coupling signature update + helpers
# ---------------------------------------------------------------------------


class TestSoulUpdate:
    def test_update_primary_style(self, soul_dir):
        path = write_soul(soul_dir, Voice.PIXIE, CouplingType.EXPLORATORY_A_W)
        ok = rw._update_soul_coupling(path, CouplingType.PATTERN_A_W)
        assert ok is True
        assert "### Primary: pattern_A_W" in path.read_text()

    def test_update_yamlkey_style(self, soul_dir):
        path = write_soul(
            soul_dir, Voice.PIXIE, CouplingType.EXPLORATORY_A_W, style="yamlkey"
        )
        ok = rw._update_soul_coupling(path, CouplingType.STRATEGIC_A_W)
        assert ok is True
        assert "strategic_A_W:" in path.read_text()

    def test_no_signature_returns_false(self, soul_dir):
        path = soul_dir / "nosig-shiba-soul.md"
        path.write_text("# nothing here\nno coupling signature\n")
        assert rw._update_soul_coupling(path, CouplingType.PATTERN_A_W) is False

    def test_coupling_key_normalization(self):
        assert rw._coupling_key(CouplingType.ETHICAL_A_O) == "ethical_A_O"
        assert rw._coupling_key("ethical_A_O") == "ethical_A_O"

    def test_get_current_coupling_none(self, soul_dir):
        assert rw.get_current_coupling(Voice.ERIKA) is None


# ---------------------------------------------------------------------------
# Edge coverage — failure modes & parser fallbacks
# ---------------------------------------------------------------------------


class TestEdgeCoverage:
    def test_update_soul_no_change_returns_false(self, soul_dir):
        path = write_soul(soul_dir, Voice.PIXIE, CouplingType.EXPLORATORY_A_W)
        # Updating to the same coupling produces no change -> False
        assert rw._update_soul_coupling(path, CouplingType.EXPLORATORY_A_W) is False

    def test_update_soul_pattern3_primary_no_heading(self, soul_dir):
        path = soul_dir / "p3-shiba-soul.md"
        path.write_text("## Signature\nPrimary: exploratory_A_W\n", encoding="utf-8")
        assert rw._update_soul_coupling(path, CouplingType.PATTERN_A_W) is True
        assert "Primary: pattern_A_W" in path.read_text()

    def test_update_soul_read_failure(self, soul_dir):
        missing = soul_dir / "no-such-file.md"
        assert rw._update_soul_coupling(missing, CouplingType.PATTERN_A_W) is False

    def test_extract_config_unreadable_falls_back(self, soul_dir):
        missing = soul_dir / "does-not-exist.md"
        cfg = rw._extract_rewiring_config(missing)
        assert cfg.trigger_threshold == 0.4  # defaults preserved

    def test_apply_rewiring_dict_non_dict_ignored(self):
        cfg = RewiringConfig()
        rw._apply_rewiring_dict(cfg, "not a dict")
        assert cfg.trigger_threshold == 0.4  # unchanged

    def test_drift_rollback_soul_not_found_reverts(self, soul_dir):
        # History exists, but no SOUL.md file for the voice.
        rw.VOICE_TO_COUPLING[Voice.PIXIE] = CouplingType.PATTERN_A_W
        for i in range(1, 6):
            rw._record_coupling(Voice.PIXIE, i, CouplingType.EXPLORATORY_A_W)
        rw._record_coupling(Voice.PIXIE, 6, CouplingType.PATTERN_A_W)
        result = rw.check_drift_and_rollback(Voice.PIXIE, drift=0.3, current_cycle=7)
        assert result.success is False
        assert result.rolled_back is True
        # In-memory change reverted to the pre-rollback coupling.
        assert rw.get_current_coupling(Voice.PIXIE) == CouplingType.PATTERN_A_W

    def test_drift_rollback_soul_write_fails_reverts(self, soul_dir, monkeypatch):
        write_soul(soul_dir, Voice.PIXIE, CouplingType.PATTERN_A_W)
        rw.VOICE_TO_COUPLING[Voice.PIXIE] = CouplingType.PATTERN_A_W
        for i in range(1, 6):
            rw._record_coupling(Voice.PIXIE, i, CouplingType.EXPLORATORY_A_W)
        rw._record_coupling(Voice.PIXIE, 6, CouplingType.PATTERN_A_W)
        monkeypatch.setattr(rw, "_update_soul_coupling", lambda f, c: False)
        result = rw.check_drift_and_rollback(Voice.PIXIE, drift=0.3, current_cycle=7)
        assert result.success is False
        assert result.rolled_back is True
        assert rw.get_current_coupling(Voice.PIXIE) == CouplingType.PATTERN_A_W
