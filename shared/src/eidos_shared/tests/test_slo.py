"""
Tests for eidos_shared.slo — Phase 8C-6 SLO/SLI.

Tests SLO definition, SLI evaluation, error budget calculation,
and overall status aggregation.
"""

from __future__ import annotations

import pytest

from eidos_shared.slo import (
    SLI,
    SLOTarget,
    SLODefinition,
    SLO_TARGETS,
    check_slo,
    slo_status,
)


class TestSLOTarget:
    """SLOTarget enum tests."""

    def test_values(self):
        assert SLOTarget.THREE_NINES.value == 99.9
        assert SLOTarget.FOUR_NINES.value == 99.99
        assert SLOTarget.FIVE_NINES.value == 99.999


class TestSLI:
    """SLI (Service Level Indicator) tests."""

    def test_current_ratio_no_events(self):
        sli = SLI(
            name="test",
            metric="test_metric",
            window_seconds=3600,
            target=SLOTarget.THREE_NINES,
        )
        assert sli.current_ratio == 1.0
        assert sli.current_percentage == 100.0
        assert sli.meeting_target is True

    def test_current_ratio_with_events(self):
        sli = SLI(
            name="test",
            metric="test_metric",
            window_seconds=3600,
            target=SLOTarget.THREE_NINES,
            good_events=99,
            total_events=100,
        )
        assert sli.current_ratio == 0.99
        assert sli.current_percentage == 99.0
        assert sli.meeting_target is False  # 99.0% < 99.9% target

    def test_meeting_target_below_threshold(self):
        sli = SLI(
            name="test",
            metric="test_metric",
            window_seconds=3600,
            target=SLOTarget.THREE_NINES,  # 99.9%
            good_events=99,
            total_events=100,  # 99.0% < 99.9%
        )
        assert sli.meeting_target is False

    def test_meeting_target_above_threshold(self):
        sli = SLI(
            name="test",
            metric="test_metric",
            window_seconds=3600,
            target=SLOTarget.THREE_NINES,
            good_events=999,
            total_events=1000,  # 99.9% >= 99.9%
        )
        assert sli.meeting_target is True

    def test_error_budget_remaining(self):
        sli = SLI(
            name="test",
            metric="test_metric",
            window_seconds=3600,
            target=SLOTarget.THREE_NINES,  # 99.9% -> 0.1% error budget
            good_events=999,
            total_events=1000,  # 1 error, allowed 1 error -> 0 remaining
        )
        assert sli.error_budget_remaining == 0.0

    def test_error_budget_remaining_half(self):
        sli = SLI(
            name="test",
            metric="test_metric",
            window_seconds=3600,
            target=SLOTarget.FOUR_NINES,  # 99.99% -> 0.01% error budget
            good_events=9999,
            total_events=10000,  # 1 error, allowed 1 error -> 0 remaining
        )
        assert sli.error_budget_remaining == pytest.approx(0.0, abs=1e-9)

    def test_error_budget_remaining_partial(self):
        sli = SLI(
            name="test",
            metric="test_metric",
            window_seconds=3600,
            target=SLOTarget.FOUR_NINES,
            good_events=9998,
            total_events=10000,  # 2 errors, allowed 1 error -> over budget -> 0
        )
        assert sli.error_budget_remaining == 0.0

    def test_error_budget_remaining_full(self):
        sli = SLI(
            name="test",
            metric="test_metric",
            window_seconds=3600,
            target=SLOTarget.FOUR_NINES,
            good_events=10000,
            total_events=10000,  # 0 errors -> full budget
        )
        assert sli.error_budget_remaining == 1.0


class TestSLODefinition:
    """SLODefinition tests."""

    def test_meeting_slo(self):
        sli = SLI(
            name="test",
            metric="test_metric",
            window_seconds=3600,
            target=SLOTarget.THREE_NINES,
            good_events=999,
            total_events=1000,
        )
        slo = SLODefinition(
            name="test_slo",
            description="Test SLO",
            sli=sli,
            target=SLOTarget.THREE_NINES,
        )
        assert slo.meeting_slo is True

    def test_not_meeting_slo(self):
        sli = SLI(
            name="test",
            metric="test_metric",
            window_seconds=3600,
            target=SLOTarget.THREE_NINES,
            good_events=99,
            total_events=100,
        )
        slo = SLODefinition(
            name="test_slo",
            description="Test SLO",
            sli=sli,
            target=SLOTarget.THREE_NINES,
        )
        assert slo.meeting_slo is False


class TestSLO_TARGETS:
    """SLO_TARGETS registry tests."""

    def test_has_expected_slos(self):
        expected = {
            "autonomy_core_tick_success",
            "llm_gateway_success",
            "dream_cycle_success",
            "prers_baseline_success",
            "approval_flow_success",
        }
        assert set(SLO_TARGETS.keys()) == expected

    def test_all_have_valid_targets(self):
        for name, slo in SLO_TARGETS.items():
            assert slo.target in (SLOTarget.THREE_NINES, SLOTarget.FOUR_NINES, SLOTarget.FIVE_NINES)
            assert 0 < slo.warning_threshold <= 100
            assert 0 < slo.critical_threshold <= slo.warning_threshold


class TestCheckSLO:
    """check_slo() function tests."""

    def test_check_slo_passing(self):
        sli = SLI(
            name="test",
            metric="test_metric",
            window_seconds=3600,
            target=SLOTarget.THREE_NINES,
            good_events=999,
            total_events=1000,
        )
        slo = SLODefinition(
            name="test_slo",
            description="Test",
            sli=sli,
            target=SLOTarget.THREE_NINES,
        )
        result = check_slo(slo)
        assert result["name"] == "test_slo"
        assert result["meeting_slo"] is True
        assert result["current_percentage"] == 99.9
        assert result["target_percentage"] == 99.9
        assert result["status"] == "passing"

    def test_check_slo_warning(self):
        sli = SLI(
            name="test",
            metric="test_metric",
            window_seconds=3600,
            target=SLOTarget.THREE_NINES,
            good_events=98,
            total_events=100,  # 98.0% < 99.0% warning threshold
        )
        slo = SLODefinition(
            name="test_slo",
            description="Test",
            sli=sli,
            target=SLOTarget.THREE_NINES,
            warning_threshold=99.0,
            critical_threshold=95.0,
        )
        result = check_slo(slo)
        assert result["status"] == "warning"

    def test_check_slo_critical(self):
        sli = SLI(
            name="test",
            metric="test_metric",
            window_seconds=3600,
            target=SLOTarget.THREE_NINES,
            good_events=90,
            total_events=100,  # 90.0% -> critical (< 95%)
        )
        slo = SLODefinition(
            name="test_slo",
            description="Test",
            sli=sli,
            target=SLOTarget.THREE_NINES,
            warning_threshold=99.0,
            critical_threshold=95.0,
        )
        result = check_slo(slo)
        assert result["status"] == "critical"


class TestSLOStatus:
    """slo_status() function tests."""

    def test_slo_status_structure(self):
        status = slo_status()
        assert "overall_status" in status
        assert status["overall_status"] in ("passing", "warning", "critical")
        assert "slo_count" in status
        assert "passing_count" in status
        assert "warning_count" in status
        assert "critical_count" in status
        assert "slos" in status
        assert status["slo_count"] == len(SLO_TARGETS)
        assert len(status["slos"]) == status["slo_count"]

    def test_slo_status_all_slos_have_required_fields(self):
        status = slo_status()
        for slo_entry in status["slos"]:
            assert "name" in slo_entry
            assert "meeting_slo" in slo_entry
            assert "current_percentage" in slo_entry
            assert "target_percentage" in slo_entry
            assert "error_budget_remaining" in slo_entry
            assert "status" in slo_entry
            assert slo_entry["status"] in ("passing", "warning", "critical")