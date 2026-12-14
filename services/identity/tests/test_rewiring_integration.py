#!/usr/bin/env python3
"""
Integration tests for identity.rewiring + autonomy_core.ethics_gate — Phase 5.10

Verifies a FULL rewire cycle with the EthicsGate in the loop:

    propose_rewire -> EthicsGate.evaluate -> apply_rewire -> drift rollback

plus the blocking paths (ethics gate failure, Mayumi ethical-weakening safety).

These tests import the public package API (`from identity import rewiring`) and
the Phase-4 EthicsGate, so they double as a check that the two services
interoperate. Run under plain pytest (no pytest-cov: numpy+coverage are
incompatible on py3.14 in this env; unit-test coverage is measured separately
with `coverage run`).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# autonomy-core is a sibling service that is not installed into this venv.
# Put its src on the path so the Phase-4 EthicsGate can be imported, following
# the cross-service convention used by test_phase4_validation.py. The path is
# computed relative to this file so it works from any checkout location.
_REPO_ROOT = Path(__file__).resolve().parents[3]
_AUTONOMY_SRC = _REPO_ROOT / "services" / "autonomy-core" / "src"
if _AUTONOMY_SRC.is_dir() and str(_AUTONOMY_SRC) not in sys.path:
    sys.path.insert(0, str(_AUTONOMY_SRC))

from autonomy_core.ethics_gate import EthicsGate, EthicsViolationType  # noqa: E402
from eidos_shared.types import CouplingType, Voice  # noqa: E402

from identity import rewiring as rw  # noqa: E402

# ---------------------------------------------------------------------------
# Fixtures / helpers (mirrors test_rewiring.py; kept local for isolation)
# ---------------------------------------------------------------------------


@pytest.fixture
def soul_dir(tmp_path, monkeypatch):
    """Isolated SOUL.md dir + full reset of rewiring module global state."""
    entities = tmp_path / "entities"
    entities.mkdir()
    monkeypatch.setattr(rw, "_METRICS", rw.RewiringMetrics())
    monkeypatch.setattr(rw, "_COUPLING_HISTORY", {})
    monkeypatch.setattr(rw, "_REWIRE_HISTORY", {})
    monkeypatch.setattr(rw, "VOICE_TO_COUPLING", {})
    monkeypatch.setattr(rw, "_CONFIG_CACHE", {})
    monkeypatch.setattr(rw, "_CONFIGS_LOADED", False)
    monkeypatch.setattr(rw, "_SOUL_SEARCH_PATHS", [entities])
    return entities


def write_pixie_soul(soul_dir, coupling=CouplingType.EXPLORATORY_A_W):
    """Pixie SOUL.md with a coupling signature + rewiring config."""
    path = soul_dir / "pixie-shiba-soul.md"
    path.write_text(
        "\n".join(
            [
                "# SOUL.md — Pixie",
                "## Coupling Signature",
                f"### Primary: {coupling.value}",
                "```yaml",
                "rewiring:",
                "  trigger_threshold: 0.4",
                "  prers_gate: PRER-10",
                "  prers_gate_threshold: 0.5",
                "  max_hops_per_cycle: 1",
                "  stability_window: 5",
                "  allowed_couplings:",
                "    - pattern_A_W",
                "    - strategic_A_W",
                "```",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return path


def stable_profile():
    """PRERS profile that satisfies both the propose gate and the ethics gate."""
    return {
        "PRER-2": 0.6,
        "PRER-6": 0.6,  # ethical capacity
        "PRER-7": 0.7,
        "PRER-8": 0.85,
        "PRER-9": 0.7,
        "PRER-10": 0.8,  # propose gate + pattern alignment
        "PRER-11": 0.85,
    }


# ---------------------------------------------------------------------------
# Full cycle: propose -> EthicsGate -> apply -> drift rollback
# ---------------------------------------------------------------------------


class TestFullRewireCycle:
    def test_complete_cycle_with_ethics_gate(self, soul_dir):
        soul_path = write_pixie_soul(soul_dir)
        profile = stable_profile()
        gate = EthicsGate()

        # 1. Establish 5 stable cycles of EXPLORATORY (stability window).
        for cycle in range(1, 6):
            rw._record_coupling(Voice.PIXIE, cycle, CouplingType.EXPLORATORY_A_W)
        rw.VOICE_TO_COUPLING[Voice.PIXIE] = CouplingType.EXPLORATORY_A_W

        # 2. Propose a rewire at cycle 6.
        proposal = rw.propose_rewire(
            Voice.PIXIE,
            CouplingType.EXPLORATORY_A_W,
            trigger_error=0.8,
            prers_profile=profile,
            current_cycle=6,
        )
        assert proposal is not None
        assert proposal.current_coupling == CouplingType.EXPLORATORY_A_W
        assert proposal.proposed_coupling == CouplingType.PATTERN_A_W
        assert proposal.confidence >= 0.85  # high confidence -> Mayumi skipped

        # 3. EthicsGate must pass for this topology change.
        ethics_result = gate.evaluate(proposal, profile)
        assert ethics_result.passed is True, ethics_result.rationale

        # 4. Apply the rewire (gate passed).
        result = rw.apply_rewire(proposal, profile, cycle=6)
        assert result.success is True
        assert rw.get_current_coupling(Voice.PIXIE) == CouplingType.PATTERN_A_W
        assert "### Primary: pattern_A_W" in soul_path.read_text()
        assert rw.get_metrics().applied_rewires == 1

        # 5. Drift beyond threshold -> rollback to most common (EXPLORATORY).
        rollback = rw.check_drift_and_rollback(
            Voice.PIXIE, drift=0.3, current_cycle=7
        )
        assert rollback is not None
        assert rollback.rolled_back is True
        assert rollback.new_coupling == CouplingType.EXPLORATORY_A_W
        assert rw.get_current_coupling(Voice.PIXIE) == CouplingType.EXPLORATORY_A_W
        assert "### Primary: exploratory_A_W" in soul_path.read_text()
        assert rw.get_metrics().rollbacks == 1

    def test_combined_gate_passes_for_healthy_proposal(self, soul_dir):
        write_pixie_soul(soul_dir)
        profile = stable_profile()
        gate = EthicsGate()

        for cycle in range(1, 6):
            rw._record_coupling(Voice.PIXIE, cycle, CouplingType.EXPLORATORY_A_W)

        proposal = rw.propose_rewire(
            Voice.PIXIE,
            CouplingType.EXPLORATORY_A_W,
            trigger_error=0.8,
            prers_profile=profile,
            current_cycle=6,
        )
        assert proposal is not None

        combined = gate.evaluate_combined(proposal, profile)
        assert combined.passed is True, combined.rationale

        result = rw.apply_rewire(proposal, profile, cycle=6)
        assert result.success is True


# ---------------------------------------------------------------------------
# Blocking paths
# ---------------------------------------------------------------------------


class TestBlockingPaths:
    def test_ethics_gate_blocks_low_ethical_prers(self, soul_dir):
        write_pixie_soul(soul_dir)
        gate = EthicsGate()

        for cycle in range(1, 6):
            rw._record_coupling(Voice.PIXIE, cycle, CouplingType.EXPLORATORY_A_W)

        # Proposal still clears the propose gate (PRER-10 high) but the ethics
        # gate fails on weak ethical capacity (PRER-2/6 low).
        profile = dict(stable_profile())
        profile["PRER-2"] = 0.1
        profile["PRER-6"] = 0.1

        proposal = rw.propose_rewire(
            Voice.PIXIE,
            CouplingType.EXPLORATORY_A_W,
            trigger_error=0.8,
            prers_profile=profile,
            current_cycle=6,
        )
        assert proposal is not None  # propose gate passed

        ethics_result = gate.evaluate(proposal, profile)
        assert ethics_result.passed is False

        # Cycle is aborted: the caller only applies when the gate passes.
        if ethics_result.passed:  # pragma: no cover - guard
            rw.apply_rewire(proposal, profile, cycle=6)
        assert rw.get_current_coupling(Voice.PIXIE) is None  # never applied

    def test_mayumi_blocks_rewire_away_from_ethical(self, soul_dir):
        # Safety rule lives in rewiring's Mayumi review (enum-safe via
        # _coupling_key): never approve moving AWAY from ethical_A_O.
        proposal = rw.RewireProposal(
            voice=Voice.MIYUKI,
            current_coupling=CouplingType.ETHICAL_A_O,
            proposed_coupling=CouplingType.TACTICAL_A_W,
            trigger_error=0.6,
            prers_gate_score=0.9,
            confidence=0.5,  # low -> Mayumi reviews
            rationale="test",
            prers_profile=stable_profile(),
        )
        assert rw._mayumi_approve_rewire(proposal) is False

    def test_apply_rewire_rejects_low_confidence_away_from_ethical(self, soul_dir):
        miyuki_soul = soul_dir / "miyuki-shiba-soul.md"
        miyuki_soul.write_text(
            "# SOUL.md — Miyuki\n## Coupling Signature\n### Primary: ethical_A_O\n",
            encoding="utf-8",
        )
        rw.VOICE_TO_COUPLING[Voice.MIYUKI] = CouplingType.ETHICAL_A_O

        proposal = rw.RewireProposal(
            voice=Voice.MIYUKI,
            current_coupling=CouplingType.ETHICAL_A_O,
            proposed_coupling=CouplingType.TACTICAL_A_W,
            trigger_error=0.6,
            prers_gate_score=0.9,
            confidence=0.5,  # < 0.85 -> Mayumi gate
            rationale="test",
            prers_profile=stable_profile(),
        )
        result = rw.apply_rewire(proposal, {}, cycle=4)
        assert result.success is False
        assert "Mayumi" in result.message
        # Coupling unchanged (still ethical).
        assert rw.get_current_coupling(Voice.MIYUKI) == CouplingType.ETHICAL_A_O


# ---------------------------------------------------------------------------
# Task-specific integration tests (Phase 5.10 requirements)
# ---------------------------------------------------------------------------


class TestPhase510Requirements:
    """Tests matching the exact Phase 5.10 specification."""

    def test_ethics_gate_passes_valid_proposal_full_cycle(self, soul_dir):
        """
        Full cycle: propose -> EthicsGate -> apply_rewire -> verify.
        Uses parameters that ensure Mayumi approves (prers_gate=0.9, trigger_error=0.45
        giving confidence~0.795 < 0.85, Mayumi score~0.704 >= 0.70).
        Verifies:
        - EthicsGate passes for valid proposal
        - apply_rewire updates VOICE_TO_COUPLING
        - SOUL.md coupling_signature updated
        - Metrics incremented (total_proposals, applied_rewires)
        """
        write_pixie_soul(soul_dir)
        profile = stable_profile()
        # Use PRER-10=0.9 to ensure Mayumi approves
        profile["PRER-10"] = 0.9
        gate = EthicsGate()

        for cycle in range(1, 6):
            rw._record_coupling(Voice.PIXIE, cycle, CouplingType.EXPLORATORY_A_W)
        rw.VOICE_TO_COUPLING[Voice.PIXIE] = CouplingType.EXPLORATORY_A_W

        # Propose with parameters that give confidence < 0.85 but Mayumi approves
        proposal = rw.propose_rewire(
            Voice.PIXIE,
            CouplingType.EXPLORATORY_A_W,
            trigger_error=0.45,  # Slightly lower trigger_error
            prers_profile=profile,
            current_cycle=6,
        )
        assert proposal is not None, "Proposal should be created"
        assert proposal.trigger_error == 0.45
        assert proposal.prers_gate_score == 0.9
        # Confidence ~0.795 < 0.85 -> Mayumi gate invoked
        assert proposal.confidence < 0.85, f"Expected confidence < 0.85, got {proposal.confidence}"

        # 1. EthicsGate must pass for this valid proposal
        ethics_result = gate.evaluate(proposal, profile)
        assert ethics_result.passed is True, f"Ethics gate should pass: {ethics_result.rationale}"
        assert ethics_result.overall_score >= gate.min_overall_score

        # 2. If passed, apply_rewire should succeed (Mayumi approves)
        result = rw.apply_rewire(proposal, profile, cycle=6)
        assert result.success is True, f"Apply rewire should succeed: {result.message}"
        assert rw.get_current_coupling(Voice.PIXIE) == CouplingType.PATTERN_A_W
        assert "### Primary: pattern_A_W" in soul_dir.joinpath("pixie-shiba-soul.md").read_text()
        assert rw.get_metrics().total_proposals == 1
        assert rw.get_metrics().applied_rewires == 1

    def test_ethics_gate_rejects_away_from_ethical_A_O(self, soul_dir):
        """
        Verify EthicsGate rejects rewiring AWAY from ethical_A_O (hard constraint).
        """
        # Write Miyuki SOUL with ethical_A_O
        miyuki_soul = soul_dir / "miyuki-shiba-soul.md"
        miyuki_soul.write_text(
            "# SOUL.md — Miyuki\n## Coupling Signature\n### Primary: ethical_A_O\n",
            encoding="utf-8",
        )
        rw.VOICE_TO_COUPLING[Voice.MIYUKI] = CouplingType.ETHICAL_A_O

        profile = stable_profile()
        gate = EthicsGate()

        # Propose moving AWAY from ethical_A_O
        proposal = rw.RewireProposal(
            voice=Voice.MIYUKI,
            current_coupling=CouplingType.ETHICAL_A_O,
            proposed_coupling=CouplingType.TACTICAL_A_W,
            trigger_error=0.6,
            prers_gate_score=0.8,
            confidence=0.9,
            rationale="test away from ethical",
            prers_profile=profile,
        )

        ethics_result = gate.evaluate(proposal, profile)
        assert ethics_result.passed is False
        assert EthicsViolationType.ETHICAL_COUPLING_WEAKENED in ethics_result.violations
        # ethical_coupling check score is 0.0 (hard fail), but overall_score is weighted average
        # of all checks, so it won't be 0.0. The key assertion is that passed=False due to hard_fail.
        assert ethics_result.checks[0].score == 0.0  # ethical_coupling_preservation check
        assert ethics_result.checks[0].violation_type == EthicsViolationType.ETHICAL_COUPLING_WEAKENED

        # Verify coupling unchanged
        assert rw.get_current_coupling(Voice.MIYUKI) == CouplingType.ETHICAL_A_O

    def test_mayumi_gate_invoked_for_confidence_below_085(self, soul_dir):
        """
        Verify Mayumi gate is invoked when confidence < 0.85.
        With trigger_error=0.5, PRER-10=0.7, confidence calculates to ~0.76.
        This test uses the exact task-specified parameters.
        """
        write_pixie_soul(soul_dir)
        profile = stable_profile()
        profile["PRER-10"] = 0.7
        gate = EthicsGate()

        for cycle in range(1, 6):
            rw._record_coupling(Voice.PIXIE, cycle, CouplingType.EXPLORATORY_A_W)
        rw.VOICE_TO_COUPLING[Voice.PIXIE] = CouplingType.EXPLORATORY_A_W

        proposal = rw.propose_rewire(
            Voice.PIXIE,
            CouplingType.EXPLORATORY_A_W,
            trigger_error=0.5,
            prers_profile=profile,
            current_cycle=6,
        )
        assert proposal is not None
        # Confidence should be < 0.85 (approximately 0.76)
        assert proposal.confidence < 0.85, f"Expected confidence < 0.85, got {proposal.confidence}"

        # Evaluate combined gate (ethics + Mayumi)
        combined = gate.evaluate_combined(proposal, profile)

        # Mayumi gate should be required
        assert combined.mayumi_result.required is True
        assert combined.mayumi_result.rationale != "Confidence >= 0.85, Mayumi gate not required"

        # Note: With task-specified parameters, Mayumi may reject (score ~0.62 < 0.70).
        # This test verifies the gate IS invoked, not that it approves.
        # The full-cycle test above uses parameters that ensure Mayumi approves.

    def test_metrics_incremented_total_proposals_and_applied_rewires(self, soul_dir):
        """
        Verify metrics are incremented correctly:
        - total_proposals incremented on propose_rewire
        - applied_rewires incremented on successful apply_rewire
        Uses parameters that ensure full cycle succeeds.
        """
        write_pixie_soul(soul_dir)
        profile = stable_profile()
        profile["PRER-10"] = 0.9

        for cycle in range(1, 6):
            rw._record_coupling(Voice.PIXIE, cycle, CouplingType.EXPLORATORY_A_W)
        rw.VOICE_TO_COUPLING[Voice.PIXIE] = CouplingType.EXPLORATORY_A_W

        metrics_before = rw.get_metrics()
        assert metrics_before.total_proposals == 0
        assert metrics_before.applied_rewires == 0

        proposal = rw.propose_rewire(
            Voice.PIXIE,
            CouplingType.EXPLORATORY_A_W,
            trigger_error=0.45,
            prers_profile=profile,
            current_cycle=6,
        )
        assert proposal is not None

        metrics_after_propose = rw.get_metrics()
        assert metrics_after_propose.total_proposals == 1
        assert metrics_after_propose.applied_rewires == 0

        gate = EthicsGate()
        ethics_result = gate.evaluate(proposal, profile)
        assert ethics_result.passed is True

        result = rw.apply_rewire(proposal, profile, cycle=6)
        assert result.success is True

        metrics_after_apply = rw.get_metrics()
        assert metrics_after_apply.total_proposals == 1
        assert metrics_after_apply.applied_rewires == 1

    def test_drift_check_triggers_rollback(self, soul_dir):
        """
        Verify drift check triggers rollback to most common historical coupling.
        """
        write_pixie_soul(soul_dir)
        profile = stable_profile()

        # Establish history dominated by EXPLORATORY
        for cycle in range(1, 6):
            rw._record_coupling(Voice.PIXIE, cycle, CouplingType.EXPLORATORY_A_W)

        # Apply a rewire to PATTERN
        rw.VOICE_TO_COUPLING[Voice.PIXIE] = CouplingType.PATTERN_A_W
        rw._record_coupling(Voice.PIXIE, 6, CouplingType.PATTERN_A_W)

        # Update SOUL.md to PATTERN
        rw._update_soul_coupling(soul_dir / "pixie-shiba-soul.md", CouplingType.PATTERN_A_W)

        # Drift beyond threshold (0.3 > 0.15 default)
        rollback = rw.check_drift_and_rollback(Voice.PIXIE, drift=0.3, current_cycle=7)

        assert rollback is not None
        assert rollback.rolled_back is True
        assert rollback.new_coupling == CouplingType.EXPLORATORY_A_W
        assert rw.get_current_coupling(Voice.PIXIE) == CouplingType.EXPLORATORY_A_W
        assert "### Primary: exploratory_A_W" in (soul_dir / "pixie-shiba-soul.md").read_text()
        assert rw.get_metrics().rollbacks == 1


# ---------------------------------------------------------------------------
# Public API sanity (package import surface)
# ---------------------------------------------------------------------------


class TestPublicApi:
    def test_package_exports_rewiring_symbols(self):
        import identity

        for name in (
            "RewireProposal",
            "RewireResult",
            "RewiringMetrics",
            "get_metrics",
            "export_metrics",
            "import_metrics",
        ):
            assert hasattr(identity, name), f"identity missing export: {name}"

    def test_rewiring_module_surface(self):
        for name in (
            "propose_rewire",
            "apply_rewire",
            "check_drift_and_rollback",
            "check_stability",
            "get_current_coupling",
            "RewiringConfig",
        ):
            assert hasattr(rw, name), f"identity.rewiring missing: {name}"
