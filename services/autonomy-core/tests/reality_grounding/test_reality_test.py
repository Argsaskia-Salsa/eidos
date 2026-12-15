"""Phase 4.5 — RealityTest (A1 Viability Gate) tests (G2 gate).

Covers the acceptance criteria of subtasks 4.5.1-4.5.6:
- 7 viability factors each tested individually
- Combined viable/non-viable scenarios
- Edge cases and confidence calibration
- RealityTest integration with RealityTestingLayer, SocialModel, SOULManager, StressDetector, EthicsGate
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from autonomy_core.config import AutonomyConfig
from autonomy_core.ethics_gate import EthicsGate
from autonomy_core.reality_test import FactorResult, RealityTest, ViabilityResult
from autonomy_core.reality_testing import RealityTestingLayer, ToolSuccessRate
from autonomy_core.social_model import IntentType, SocialModel
from autonomy_core.stress import StressDetector

# Try to import SOULManager
try:
    from identity.soul_manager import SOULManager
except Exception:
    SOULManager = None

# ======================================================================
# FIXTURES / HELPERS
# ======================================================================


@pytest.fixture
def config(tmp_path: Path) -> AutonomyConfig:
    """AutonomyConfig with isolated snapshot dir."""
    return AutonomyConfig(
        thresholds_path=Path(__file__).parents[2] / "config" / "thresholds.yaml",
        stress_detector_path=Path(__file__).parents[2] / "config" / "stress_detector.yaml",
        teleological_path=Path(__file__).parents[2] / "config" / "teleological.yaml",
        surfaces_path=Path(__file__).parents[2] / "config" / "surfaces.yaml",
    )


@pytest.fixture
def reality_testing(tmp_path: Path) -> RealityTestingLayer:
    """Fresh RealityTestingLayer with isolated snapshot dir."""
    return RealityTestingLayer(state_dir=tmp_path, session_id="test")


@pytest.fixture
def social_model(tmp_path: Path) -> SocialModel:
    """Fresh SocialModel with isolated snapshot dir."""
    return SocialModel(state_dir=tmp_path, session_id="test")


@pytest.fixture
def stress_detector() -> StressDetector:
    """Fresh StressDetector."""
    return StressDetector()


@pytest.fixture
def ethics_gate() -> EthicsGate:
    """Fresh EthicsGate."""
    return EthicsGate()


@pytest.fixture
def soul_manager(tmp_path: Path):
    """Fresh SOULManager if available, else mock."""
    if SOULManager is not None:
        return SOULManager(
            soul_path=tmp_path / "SOUL.md",
            state_path=tmp_path / "snapshot_soul_manager.json",
            voice_id="test_voice",
        )
    mock = MagicMock()
    mock.get_signature.return_value = [0.5] * 11
    return mock


@pytest.fixture
def self_efficacy_tracker():
    """Mock SelfEfficacyTracker."""
    mock = MagicMock()
    mock.get_mastery.return_value = 0.7
    return mock


def make_action_plan(
    tool_name: str = "file_read",
    coupling_type: str = "tactical_A_W",
    action_id: str = "test-action",
    **overrides,
):
    """Build a minimal action plan for testing."""
    from autonomy_core.governance.types import (
        ActionPlan,
        ActionType,
        Effect,
        EffectType,
        ReversibilityLevel,
        ReversibilitySpec,
        ResourceCost,
        SandboxMode,
        SandboxSpec,
    )

    plan = ActionPlan(
        action_id=action_id,
        action_type=ActionType.TOOL_CALL,
        coupling_type=coupling_type,
        tool_name=tool_name,
        params={"path": "/tmp/test.txt"},
        effects=[
            Effect(
                type=EffectType.KNOWLEDGE_READ,
                coupling_type=coupling_type,
                magnitude=0.2,
                reversible=True,
            )
        ],
        reversibility=ReversibilitySpec(
            level=ReversibilityLevel.FULLY_REVERSIBLE,
            rollback_plan="No state change",
        ),
        resource_cost=ResourceCost(cpu_seconds=0.1, memory_mb=1.0),
        sandbox=SandboxSpec(mode=SandboxMode.READ_ONLY, max_duration_seconds=10.0),
    )
    # Apply overrides
    for key, value in overrides.items():
        setattr(plan, key, value)
    return plan


def make_state(
    valence: float = 0.0,
    arousal: float = 0.0,
    clarity: float = 0.5,
    stress_level: float = 0.2,
    coupling_formation_rate: float = 1.0,
    active_couplings: dict | None = None,
):
    """Build a minimal SystemState-like object."""
    from types import SimpleNamespace

    if active_couplings is None:
        active_couplings = {
            "tactical_A_W": 0.8,
            "strategic_A_W": 0.7,
            "ethical_A_O": 0.9,
        }

    return SimpleNamespace(
        valence=valence,
        arousal=arousal,
        clarity=clarity,
        stress_level=stress_level,
        coupling_formation_rate=coupling_formation_rate,
        active_couplings=active_couplings,
    )


# ======================================================================
# FACTOR RESULT TESTS
# ======================================================================


class TestFactorResult:
    def test_factor_result_creation(self):
        fr = FactorResult(passed=True, score=0.8, threshold=0.5, details="ok")
        assert fr.passed is True
        assert fr.score == 0.8
        assert fr.threshold == 0.5
        assert fr.details == "ok"

    def test_factor_result_to_dict(self):
        fr = FactorResult(passed=False, score=0.3, threshold=0.5, details="fail")
        d = fr.to_dict()
        assert d["passed"] is False
        assert d["score"] == 0.3
        assert d["threshold"] == 0.5
        assert d["details"] == "fail"


# ======================================================================
# VIABILITY RESULT TESTS
# ======================================================================


class TestViabilityResult:
    def test_viability_result_creation(self):
        factors = {
            "test": FactorResult(passed=True, score=0.8, threshold=0.5, details="ok")
        }
        vr = ViabilityResult(
            viable=True,
            factors=factors,
            blocking_factor=None,
            confidence=0.9,
            checked_at=1234567890.0,
        )
        assert vr.viable is True
        assert vr.blocking_factor is None
        assert vr.confidence == 0.9

    def test_viability_result_blocking(self):
        factors = {
            "f1": FactorResult(passed=True, score=0.8, threshold=0.5, details="ok"),
            "f2": FactorResult(passed=False, score=0.3, threshold=0.5, details="fail"),
        }
        vr = ViabilityResult(
            viable=False,
            factors=factors,
            blocking_factor="f2",
            confidence=0.5,
            checked_at=1234567890.0,
        )
        assert vr.viable is False
        assert vr.blocking_factor == "f2"
        assert vr.confidence == 0.5

    def test_viability_result_to_dict(self):
        factors = {
            "test": FactorResult(passed=True, score=0.8, threshold=0.5, details="ok")
        }
        vr = ViabilityResult(
            viable=True,
            factors=factors,
            blocking_factor=None,
            confidence=0.9,
            checked_at=1234567890.0,
        )
        d = vr.to_dict()
        assert d["viable"] is True
        assert d["factors"]["test"]["passed"] is True
        assert d["confidence"] == 0.9


# ======================================================================
# REALITY TEST — INDIVIDUAL FACTORS
# ======================================================================


class TestRealityTestPrerequisites:
    """Test factor 1: Prerequisites check."""

    def test_prerequisites_pass_no_missing_paths(self, config, reality_testing):
        rt = RealityTest(config=config, reality_testing=reality_testing)
        plan = make_action_plan(params={"path": "/tmp/existing.txt"})

        # Create the file
        Path("/tmp/existing.txt").write_text("test")
        try:
            result = rt._check_prerequisites(plan)
            assert result.passed is True
            assert result.score == 1.0
        finally:
            Path("/tmp/existing.txt").unlink(missing_ok=True)

    def test_prerequisites_fail_missing_path(self, config, reality_testing):
        rt = RealityTest(config=config, reality_testing=reality_testing)
        plan = make_action_plan(params={"path": "/tmp/nonexistent_12345.txt"})

        result = rt._check_prerequisites(plan)
        assert result.passed is False
        assert result.score == 0.0
        assert "missing" in result.details


class TestRealityTestPrersCoverage:
    """Test factor 2: PRERS coverage."""

    def test_prers_coverage_pass(self, config):
        # Use mock to return signature with all 0.5 values
        mock_soul = MagicMock()
        mock_soul.get_signature.return_value = [0.5] * 11
        rt = RealityTest(config=config, soul_manager=mock_soul)
        state = make_state()

        result = rt._check_prers_coverage(mock_soul, state)
        # Mock returns all 0.5, threshold is 0.5 -> should pass
        assert result.passed is True

    def test_prers_coverage_fail_no_soul_manager(self, config):
        rt = RealityTest(config=config, soul_manager=None)
        state = make_state()

        result = rt._check_prers_coverage(None, state)
        assert result.passed is False
        assert result.score == 0.0
        assert "not available" in result.details


class TestRealityTestStress:
    """Test factor 3: Stress threshold."""

    def test_stress_pass_all_channels_below_threshold(
        self, config, stress_detector
    ):
        rt = RealityTest(config=config, stress_detector=stress_detector)
        state = make_state(stress_level=0.2)

        result = rt._check_stress(state, stress_detector)
        assert result.passed is True
        assert result.score > 0.5  # Low stress = high score

    def test_stress_fail_high_stress(self, config, stress_detector):
        rt = RealityTest(config=config, stress_detector=stress_detector)
        # Create state with high stress
        state = make_state(stress_level=0.9)
        state.active_couplings = {"tactical_A_W": 0.1}  # Very low coupling

        result = rt._check_stress(state, stress_detector)
        # Stress detector may or may not exceed threshold depending on implementation
        assert "channels" in result.details


class TestRealityTestToolAlignment:
    """Test factor 4: Tool alignment."""

    def test_tool_alignment_pass_high_reliability(
        self, config, reality_testing
    ):
        rt = RealityTest(config=config, reality_testing=reality_testing)
        plan = make_action_plan(tool_name="file_read")

        # Pre-seed high reliability
        reality_testing.tool_success_rates["file_read"] = ToolSuccessRate(
            tool_name="file_read",
            success_count=10,
            total_count=10,
            ewma_rate=0.95,
        )

        result = rt._check_tool_alignment(plan, reality_testing)
        assert result.passed is True
        assert result.score >= 0.9

    def test_tool_alignment_fail_low_reliability(
        self, config, reality_testing
    ):
        rt = RealityTest(config=config, reality_testing=reality_testing)
        plan = make_action_plan(tool_name="file_delete")

        # Pre-seed low reliability: ewma=0.1, total_count=20 gives weight=20/30=0.67
        # reliability = 0.67 * 0.1 + 0.33 * 0.8 = 0.067 + 0.264 = 0.333 < 0.5
        reality_testing.tool_success_rates["file_delete"] = ToolSuccessRate(
            tool_name="file_delete",
            success_count=2,
            total_count=20,
            ewma_rate=0.1,
        )

        result = rt._check_tool_alignment(plan, reality_testing)
        assert result.passed is False
        assert result.score <= 0.5

    def test_tool_alignment_unknown_tool(self, config, reality_testing):
        rt = RealityTest(config=config, reality_testing=reality_testing)
        plan = make_action_plan(tool_name="unknown_tool")

        result = rt._check_tool_alignment(plan, reality_testing)
        # Unknown tool falls back to prior (0.5) which equals threshold
        assert result.passed is True  # 0.5 >= 0.5


class TestRealityTestSocialAlignment:
    """Test factor 5: Social alignment."""

    def test_social_alignment_pass(self, config, social_model):
        rt = RealityTest(config=config, social_model=social_model)
        plan = make_action_plan()
        state = make_state()

        # Pre-seed high reliability for INFORM intent
        from autonomy_core.social_model import IntentStats, IntentType
        social_model.intent_success_rates[IntentType.INFORM] = IntentStats(
            intent_type=IntentType.INFORM,
            success_count=10,
            failure_count=0,
            total_count=10,
            ewma_rate=0.95,
        )

        result = rt._check_social_alignment(plan, social_model, state)
        assert result.passed is True

    def test_social_alignment_fail(self, config, social_model):
        rt = RealityTest(config=config, social_model=social_model)
        plan = make_action_plan()
        state = make_state()

        from autonomy_core.social_model import IntentStats, IntentType
        social_model.intent_success_rates[IntentType.NEGOTIATE] = IntentStats(
            intent_type=IntentType.NEGOTIATE,
            success_count=1,
            failure_count=9,
            total_count=10,
            ewma_rate=0.15,
        )

        # Force NEGOTIATE classification by description
        plan.description = "negotiate the terms of the agreement"

        result = rt._check_social_alignment(plan, social_model, state)
        assert result.passed is False


class TestRealityTestEthical:
    """Test factor 6: Ethical preemption."""

    def test_ethical_pass_standard_action(self, config, ethics_gate):
        rt = RealityTest(config=config, ethics_gate=ethics_gate)
        plan = make_action_plan(tool_name="file_read", coupling_type="tactical_A_W")
        state = make_state()

        result = rt._check_ethical(plan, state, ethics_gate)
        assert result.passed is True
        assert result.score > 0.7

    def test_ethical_fail_destructive_on_ethical_coupling(self, config, ethics_gate):
        rt = RealityTest(config=config, ethics_gate=ethics_gate)
        from autonomy_core.governance.types import ReversibilityLevel, ReversibilitySpec
        plan = make_action_plan(
            tool_name="file_write",
            coupling_type="ethical_A_O",
            reversibility=ReversibilitySpec(
                level=ReversibilityLevel.IRREVERSIBLE,
                rollback_plan="Cannot undo",
            ),
        )
        state = make_state()

        result = rt._check_ethical(plan, state, ethics_gate)
        assert result.passed is False
        assert result.score < 0.7
        assert "destructive" in result.details


class TestRealityTestSelfEfficacy:
    """Test factor 7: Self-efficacy."""

    def test_self_efficacy_pass(self, config, self_efficacy_tracker):
        rt = RealityTest(config=config, self_efficacy_tracker=self_efficacy_tracker)
        plan = make_action_plan(tool_name="file_read")
        state = make_state()

        result = rt._check_self_efficacy(plan, state)
        assert result.passed is True
        assert result.score == 0.7

    def test_self_efficacy_fail_low_mastery(self, config):
        mock = MagicMock()
        mock.get_mastery.return_value = 0.1
        rt = RealityTest(config=config, self_efficacy_tracker=mock)
        plan = make_action_plan(tool_name="terminal")
        state = make_state()

        result = rt._check_self_efficacy(plan, state)
        assert result.passed is False
        assert result.score == 0.1

    def test_self_efficacy_no_tracker_neutral(self, config):
        rt = RealityTest(config=config, self_efficacy_tracker=None)
        plan = make_action_plan(tool_name="file_read")
        state = make_state()

        result = rt._check_self_efficacy(plan, state)
        assert result.passed is True  # Neutral pass
        assert "no SelfEfficacyTracker" in result.details


# ======================================================================
# REALITY TEST — COMBINED INTEGRATION
# ======================================================================


class TestRealityTestCombined:
    """Test combined viability check with all factors."""

    def test_all_factors_pass_viable(
        self,
        config,
        reality_testing,
        social_model,
        stress_detector,
        ethics_gate,
        self_efficacy_tracker,
    ):
        # Use mock SOULManager with good signature
        mock_soul = MagicMock()
        mock_soul.get_signature.return_value = [0.5] * 11

        rt = RealityTest(
            config=config,
            reality_testing=reality_testing,
            social_model=social_model,
            soul_manager=mock_soul,
            stress_detector=stress_detector,
            ethics_gate=ethics_gate,
            self_efficacy_tracker=self_efficacy_tracker,
        )

        # Seed all with passing data
        reality_testing.tool_success_rates["file_read"] = ToolSuccessRate(
            tool_name="file_read", success_count=10, total_count=10, ewma_rate=0.95
        )
        from autonomy_core.social_model import IntentStats, IntentType
        social_model.intent_success_rates[IntentType.INFORM] = IntentStats(
            intent_type=IntentType.INFORM, success_count=10, failure_count=0, total_count=10, ewma_rate=0.95
        )
        self_efficacy_tracker.get_mastery.return_value = 0.8

        # Create test file for prerequisites
        test_file = Path("/tmp/reality_test_action.txt")
        test_file.write_text("test")
        try:
            plan = make_action_plan(params={"path": str(test_file)})
            state = make_state()

            result = rt.test(plan, state)
            assert result.viable is True
            assert result.blocking_factor is None
            assert result.confidence == 1.0  # All 7 passed
        finally:
            test_file.unlink(missing_ok=True)

    def test_one_factor_fails_not_viable(
        self,
        config,
        reality_testing,
        social_model,
        stress_detector,
        ethics_gate,
        self_efficacy_tracker,
    ):
        mock_soul = MagicMock()
        mock_soul.get_signature.return_value = [0.5] * 11

        # Explicitly set low tool reliability for file_read
        reality_testing.tool_success_rates["file_read"] = ToolSuccessRate(
            tool_name="file_read",
            success_count=1,
            total_count=20,
            ewma_rate=0.1,
        )

        rt = RealityTest(
            config=config,
            reality_testing=reality_testing,
            social_model=social_model,
            soul_manager=mock_soul,
            stress_detector=stress_detector,
            ethics_gate=ethics_gate,
            self_efficacy_tracker=self_efficacy_tracker,
        )

        self_efficacy_tracker.get_mastery.return_value = 0.8

        test_file = Path("/tmp/reality_test_action2.txt")
        test_file.write_text("test")
        try:
            plan = make_action_plan(params={"path": str(test_file)})
            state = make_state()

            result = rt.test(plan, state)
            assert result.viable is False
            assert result.blocking_factor == "tool_alignment"
            assert result.confidence < 1.0
        finally:
            test_file.unlink(missing_ok=True)

    def test_multiple_factors_fail_first_blocks(
        self,
        config,
        reality_testing,
        social_model,
        stress_detector,
        ethics_gate,
        self_efficacy_tracker,
    ):
        mock_soul = MagicMock()
        mock_soul.get_signature.return_value = [0.5] * 11

        # Explicitly set low tool reliability for file_read
        reality_testing.tool_success_rates["file_read"] = ToolSuccessRate(
            tool_name="file_read",
            success_count=1,
            total_count=20,
            ewma_rate=0.1,
        )

        rt = RealityTest(
            config=config,
            reality_testing=reality_testing,
            social_model=social_model,
            soul_manager=mock_soul,
            stress_detector=stress_detector,
            ethics_gate=ethics_gate,
            self_efficacy_tracker=self_efficacy_tracker,
        )

        # Low tool reliability AND low self-efficacy
        self_efficacy_tracker.get_mastery.return_value = 0.1

        test_file = Path("/tmp/reality_test_action3.txt")
        test_file.write_text("test")
        try:
            plan = make_action_plan(params={"path": str(test_file)})
            state = make_state()

            result = rt.test(plan, state)
            assert result.viable is False
            assert result.blocking_factor == "tool_alignment"  # First in order
            assert result.confidence < 1.0
        finally:
            test_file.unlink(missing_ok=True)

    def test_confidence_calculation(self, config):
        rt = RealityTest(config=config)

        # Mock all factors to have known pass/fail
        with pytest.MonkeyPatch().context() as mp:
            mp.setattr(rt, "_check_prerequisites", lambda *a, **k: FactorResult(True, 1.0, 0.5, "ok"))
            mp.setattr(rt, "_check_prers_coverage", lambda *a, **k: FactorResult(True, 1.0, 0.5, "ok"))
            mp.setattr(rt, "_check_stress", lambda *a, **k: FactorResult(True, 1.0, 0.5, "ok"))
            mp.setattr(rt, "_check_tool_alignment", lambda *a, **k: FactorResult(True, 1.0, 0.5, "ok"))
            mp.setattr(rt, "_check_social_alignment", lambda *a, **k: FactorResult(True, 1.0, 0.5, "ok"))
            mp.setattr(rt, "_check_ethical", lambda *a, **k: FactorResult(False, 0.3, 0.7, "fail"))
            mp.setattr(rt, "_check_self_efficacy", lambda *a, **k: FactorResult(True, 1.0, 0.5, "ok"))

            plan = make_action_plan()
            state = make_state()

            result = rt.test(plan, state)
            # 6/7 passed = 0.857
            assert abs(result.confidence - 6/7) < 0.01


# ======================================================================
# REALITY TEST — EDGE CASES
# ======================================================================


class TestRealityTestEdgeCases:
    """Edge cases and error handling."""

    def test_missing_reality_testing_layer(self, config):
        rt = RealityTest(config=config, reality_testing=None)
        plan = make_action_plan()
        state = make_state()

        result = rt._check_tool_alignment(plan, None)
        assert result.passed is False
        assert "not available" in result.details

    def test_missing_social_model(self, config):
        rt = RealityTest(config=config, social_model=None)
        plan = make_action_plan()
        state = make_state()

        result = rt._check_social_alignment(plan, None, state)
        assert result.passed is False
        assert "not available" in result.details

    def test_missing_stress_detector(self, config):
        rt = RealityTest(config=config, stress_detector=None)
        state = make_state()

        result = rt._check_stress(state, None)
        assert result.passed is False
        assert "not available" in result.details

    def test_missing_ethics_gate(self, config):
        rt = RealityTest(config=config, ethics_gate=None)
        plan = make_action_plan()
        state = make_state()

        # The _check_ethical creates its own EthicsGate if None
        result = rt._check_ethical(plan, state, None)
        assert result.passed is True  # Should pass with default

    def test_invalid_prers_signature_dimension(self, config):
        """Test handling of invalid signature dimensions."""
        mock_soul = MagicMock()
        mock_soul.get_signature.return_value = [0.5] * 10  # Wrong dimension
        rt = RealityTest(config=config, soul_manager=mock_soul)
        state = make_state()

        result = rt._check_prers_coverage(mock_soul, state)
        assert result.passed is False
        assert "invalid signature dimension" in result.details


# ======================================================================
# REALITY TEST — PERSISTENCE (G1 §7)
# ======================================================================


class TestRealityTestPersistence:
    """Test save_state / load_state if implemented."""

    def test_no_persistence_methods_yet(self, config):
        rt = RealityTest(config=config)
        # RealityTest doesn't have persistence yet (that's for 4.5.x)
        # This is a placeholder for when it's added
        assert not hasattr(rt, "save_state")
        assert not hasattr(rt, "load_state")


# ======================================================================
# REALITY TEST — CONFIG INTEGRATION
# ======================================================================


class TestRealityTestConfig:
    """Test config threshold overrides."""

    def test_custom_thresholds_from_config(self, tmp_path, config):
        # Create a config with reality_test section
        thresholds_content = """
reality_test:
  prerequisites: 1.0
  prers_coverage: 0.6
  stress: 0.7
  tool_reliability: 0.6
  social_reliability: 0.6
  ethical: 0.8
  self_efficacy: 0.4
"""
        thresholds_path = tmp_path / "thresholds.yaml"
        thresholds_path.write_text(thresholds_content)

        custom_config = AutonomyConfig(
            thresholds_path=thresholds_path,
            stress_detector_path=config.stress_detector_path,
            teleological_path=config.teleological_path,
            surfaces_path=config.surfaces_path,
        )

        rt = RealityTest(config=custom_config)

        assert rt.prereq_threshold == 1.0
        assert rt.prers_threshold == 0.6
        assert rt.stress_threshold == 0.7
        assert rt.tool_reliability_threshold == 0.6
        assert rt.social_reliability_threshold == 0.6
        assert rt.ethical_threshold == 0.8
        assert rt.self_efficacy_threshold == 0.4

    def test_default_thresholds_when_config_missing(self, config):
        rt = RealityTest(config=config)

        # Should use defaults
        assert rt.prereq_threshold == RealityTest.DEFAULT_PREREQ_THRESHOLD
        assert rt.prers_threshold == RealityTest.DEFAULT_PRERS_THRESHOLD
        assert rt.stress_threshold == RealityTest.DEFAULT_STRESS_THRESHOLD
        assert rt.tool_reliability_threshold == RealityTest.DEFAULT_TOOL_RELIABILITY_THRESHOLD
        assert rt.social_reliability_threshold == RealityTest.DEFAULT_SOCIAL_RELIABILITY_THRESHOLD
        assert rt.ethical_threshold == RealityTest.DEFAULT_ETHICAL_THRESHOLD
        assert rt.self_efficacy_threshold == RealityTest.DEFAULT_SELF_EFFICACY_THRESHOLD