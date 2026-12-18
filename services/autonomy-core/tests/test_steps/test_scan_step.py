"""Unit tests for ScanStep (Epic 7.2.1) — mocked dependencies."""

from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
from eidos_shared.types import CouplingType, StressSignal, StressSource

from autonomy_core.steps import ScanResult, ScanStep


def make_stress(level: float = 0.5, couplings=None) -> StressSignal:
    return StressSignal(
        level=level,
        source=StressSource.A_W,
        coupling_type=CouplingType.STRATEGIC_A_W,
        timestamp=datetime.now(UTC),
    )


class TestScanStepConstruction:
    def test_requires_detector_or_monitor(self):
        with pytest.raises(ValueError, match="stress_detector"):
            ScanStep()

    def test_accepts_explicit_stress_detector(self):
        detector = MagicMock()
        step = ScanStep(stress_detector=detector)
        assert step.stress_detector is detector

    def test_resolves_detector_from_coupling_monitor(self):
        """Source pattern: CouplingMonitor.stress_detector (acceptance 7.2.1)."""
        monitor = MagicMock()
        detector = MagicMock(name="stress_detector")
        monitor.stress_detector = detector
        step = ScanStep(coupling_monitor=monitor)
        assert step.stress_detector is detector


class TestScanStepExecution:
    def test_detect_stress_via_injected_detector(self):
        detector = MagicMock()
        stress = make_stress(0.7)
        detector.detect.return_value = stress
        step = ScanStep(stress_detector=detector)

        result = step.execute(system_state={"state": True})

        assert isinstance(result, ScanResult)
        assert result.stress is stress
        detector.detect.assert_called_once_with({"state": True})

    def test_build_context_fn_used_when_injected(self):
        detector = MagicMock()
        detector.detect.return_value = make_stress()
        context = MagicMock(name="built_context")
        step = ScanStep(stress_detector=detector, build_context_fn=lambda: context)

        result = step.execute(system_state="ignored")

        assert result.context is context

    def test_system_state_passthrough_without_builder(self):
        detector = MagicMock()
        detector.detect.return_value = make_stress()
        step = ScanStep(stress_detector=detector)
        state = object()

        result = step.execute(system_state=state)

        assert result.context is state


class TestScanStepContractSeam:
    """Honoka design note: ContractValidator (7.10) fail-open stub."""

    def test_no_validator_records_fail_open_stub(self):
        detector = MagicMock()
        detector.detect.return_value = make_stress()
        step = ScanStep(stress_detector=detector)

        result = step.execute()

        assert result.contract_check["checked"] is False
        assert "fail-open" in result.contract_check["note"]

    def test_validator_pass_does_not_block(self):
        detector = MagicMock()
        detector.detect.return_value = make_stress()
        validator = MagicMock()
        validator.validate_stress.return_value = True
        step = ScanStep(stress_detector=detector, contract_validator=validator)

        result = step.execute()

        assert result.contract_check["checked"] is True
        assert result.contract_check["passed"] is True
        validator.validate_stress.assert_called_once()

    def test_validator_failure_is_fail_open_with_warning(self):
        detector = MagicMock()
        stress = make_stress(0.9)
        detector.detect.return_value = stress
        validator = MagicMock()
        validator.validate_stress.return_value = False
        step = ScanStep(stress_detector=detector, contract_validator=validator)

        result = step.execute()

        # Stress is still returned — the check never blocks (fail-open at 7.2)
        assert result.stress is stress
        assert result.contract_check["passed"] is False
        assert "FAILED" in result.contract_check["note"]

    def test_validator_exception_is_fail_open(self):
        detector = MagicMock()
        detector.detect.return_value = make_stress()
        validator = MagicMock()
        validator.validate_stress.side_effect = RuntimeError("7.10 not wired yet")
        step = ScanStep(stress_detector=detector, contract_validator=validator)

        result = step.execute()

        assert result.contract_check["checked"] is True
        assert result.contract_check["passed"] is None
        assert "fail-open" in result.contract_check["note"]

    def test_validator_without_interface_records_warning(self):
        detector = MagicMock()
        detector.detect.return_value = make_stress()
        step = ScanStep(stress_detector=detector, contract_validator=object())

        result = step.execute()

        assert result.contract_check["checked"] is False
        assert "validate_stress" in result.contract_check["note"]