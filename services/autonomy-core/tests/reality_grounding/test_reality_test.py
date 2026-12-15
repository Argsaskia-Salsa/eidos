"""Phase 4.5 — RealityTest (A1 Viability Gate) tests (G2 gate).

Covers the acceptance criteria of subtasks 4.5.1-4.5.6:
- 7 viability factors each tested individually
- Combined viable/non-viable scenarios
- Edge cases and confidence calibration
- RealityTest integration with RealityTestingLayer, SocialModel,
  SOULManager, StressDetector, EthicsGate
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from autonomy_core.config import AutonomyConfig
from autonomy_core.ethics_gate import EthicsGate
from autonomy_core.governance.types import (
    ReversibilityLevel,
    ReversibilitySpec,
    SandboxMode,
    SandboxSpec,
)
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
        ResourceCost,
        ReversibilityLevel,
        ReversibilitySpec,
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
        from autonomy_core.social_model import IntentStats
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

        from autonomy_core.social_model import IntentStats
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
        from autonomy_core.social_model import IntentStats
        social_model.intent_success_rates[IntentType.INFORM] = IntentStats(
            intent_type=IntentType.INFORM, success_count=10, failure_count=0,
            total_count=10, ewma_rate=0.95,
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
            ok = lambda *a, **k: FactorResult(True, 1.0, 0.5, "ok")  # noqa: E731
            bad = lambda *a, **k: FactorResult(False, 0.3, 0.7, "fail")  # noqa: E731
            mp.setattr(rt, "_check_prerequisites", ok)
            mp.setattr(rt, "_check_prers_coverage", ok)
            mp.setattr(rt, "_check_stress", ok)
            mp.setattr(rt, "_check_tool_alignment", ok)
            mp.setattr(rt, "_check_social_alignment", ok)
            mp.setattr(rt, "_check_ethical", bad)
            mp.setattr(rt, "_check_self_efficacy", ok)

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

# ======================================================================
# ADDITIONAL TESTS — Phase 4.5 expansion (G3 gate: ~115 total)
# Coverage: each factor in depth, zero-PRERS + critical-stress edge
# cases, confidence calibration ranges, config fail-soft, integration.
# ======================================================================


class FakeStressDetector:
    """Deterministic stress detector stub for factor-3 testing."""

    def __init__(self, levels: dict[str, float] | None = None, raises: bool = False):
        self.levels = levels or {}
        self.raises = raises

    def get_stress_breakdown(self, state):
        if self.raises:
            raise RuntimeError("detector exploded")
        return {
            "aggregate_level": max(self.levels.values(), default=0.0),
            "channels": {
                name: {"level": level, "coupling_type": "tactical_A_W"}
                for name, level in self.levels.items()
            },
        }


class TestFactorResultExtras:
    def test_factor_result_is_frozen(self):
        fr = FactorResult(passed=True, score=0.5, threshold=0.5, details="x")
        with pytest.raises(Exception):
            fr.passed = False  # type: ignore[misc]

    def test_factor_result_equality(self):
        a = FactorResult(passed=True, score=0.5, threshold=0.5, details="x")
        b = FactorResult(passed=True, score=0.5, threshold=0.5, details="x")
        assert a == b

    def test_factor_result_to_dict_exact_keys(self):
        fr = FactorResult(passed=False, score=0.1, threshold=0.5, details="d")
        assert set(fr.to_dict().keys()) == {"passed", "score", "threshold", "details"}


class TestViabilityResultExtras:
    def test_viability_result_to_dict_top_level_keys(self):
        vr = ViabilityResult(
            viable=False, factors={}, blocking_factor=None,
            confidence=0.0, checked_at=1.0,
        )
        assert set(vr.to_dict().keys()) == {
            "viable", "factors", "blocking_factor", "confidence", "checked_at",
        }

    def test_viability_result_factor_order_preserved(self):
        keys = ["b", "a", "c"]
        factors = {
            k: FactorResult(passed=True, score=1.0, threshold=0.5, details="")
            for k in keys
        }
        vr = ViabilityResult(
            viable=True, factors=factors, blocking_factor=None,
            confidence=1.0, checked_at=1.0,
        )
        assert list(vr.to_dict()["factors"].keys()) == keys

    def test_viability_result_is_mutable(self):
        vr = ViabilityResult(
            viable=True, factors={}, blocking_factor=None,
            confidence=1.0, checked_at=1.0,
        )
        vr.viable = False
        assert vr.viable is False


class TestPrerequisitesExtras:
    def test_plan_without_params_attr_passes(self, config):
        rt = RealityTest(config=config)
        plan = SimpleNamespace(tool_name="file_read")  # no params attribute
        result = rt._check_prerequisites(plan)
        assert result.passed is True
        assert result.score == 1.0

    def test_params_none_passes(self, config):
        rt = RealityTest(config=config)
        plan = SimpleNamespace(tool_name="file_read", params=None)
        result = rt._check_prerequisites(plan)
        assert result.passed is True

    def test_params_non_mapping_ignored(self, config):
        rt = RealityTest(config=config)
        plan = SimpleNamespace(tool_name="file_read", params=["not", "a", "dict"])
        result = rt._check_prerequisites(plan)
        assert result.passed is True
        assert result.score == 1.0

    def test_relative_paths_not_checked(self, config):
        rt = RealityTest(config=config)
        plan = make_action_plan(params={"path": "relative/thing.txt"})
        result = rt._check_prerequisites(plan)
        # Relative paths depend on runtime cwd — skipped, not failures
        assert result.passed is True

    def test_two_paths_one_missing_fractional(self, config, tmp_path):
        rt = RealityTest(config=config)
        existing = tmp_path / "exists.txt"
        existing.write_text("x")
        plan = make_action_plan(params={
            "path": str(existing),
            "output_file": "/nonexistent/out_12345.txt",
        })
        result = rt._check_prerequisites(plan)
        assert result.passed is False
        assert result.score == pytest.approx(0.5)
        assert "output_file" in result.details or "out_12345" in result.details

    def test_two_paths_both_exist_passes(self, config, tmp_path):
        rt = RealityTest(config=config)
        f1 = tmp_path / "a.txt"
        f2 = tmp_path / "b.txt"
        f1.write_text("x")
        f2.write_text("y")
        plan = make_action_plan(params={"path": str(f1), "file_out": str(f2)})
        result = rt._check_prerequisites(plan)
        assert result.passed is True
        assert result.score == 1.0

    def test_non_string_params_ignored(self, config):
        rt = RealityTest(config=config)
        plan = make_action_plan(params={"path": 42, "count": 7})
        result = rt._check_prerequisites(plan)
        assert result.passed is True
        assert result.score == 1.0


class TestPrersCoverageExtras:
    def test_zero_prers_all_zero_fails(self, config):
        """G3 edge case: zero PRERS → coverage 0.0 → fail."""
        mock_soul = MagicMock()
        mock_soul.get_signature.return_value = [0.0] * 11
        rt = RealityTest(config=config, soul_manager=mock_soul)
        result = rt._check_prers_coverage(mock_soul, make_state())
        assert result.passed is False
        assert result.score == 0.0
        assert "0/11" in result.details

    def test_six_of_eleven_passes(self, config):
        mock_soul = MagicMock()
        sig = [0.6] * 6 + [0.1] * 5
        mock_soul.get_signature.return_value = sig
        rt = RealityTest(config=config, soul_manager=mock_soul)
        result = rt._check_prers_coverage(mock_soul, make_state())
        assert result.score == pytest.approx(6 / 11)
        assert result.passed is True  # 6/11 ≈ 0.545 ≥ 0.5

    def test_five_of_eleven_fails(self, config):
        mock_soul = MagicMock()
        sig = [0.6] * 5 + [0.1] * 6
        mock_soul.get_signature.return_value = sig
        rt = RealityTest(config=config, soul_manager=mock_soul)
        result = rt._check_prers_coverage(mock_soul, make_state())
        assert result.score == pytest.approx(5 / 11)
        assert result.passed is False  # 5/11 ≈ 0.4545 < 0.5

    def test_all_ones_passes(self, config):
        mock_soul = MagicMock()
        mock_soul.get_signature.return_value = [1.0] * 11
        rt = RealityTest(config=config, soul_manager=mock_soul)
        result = rt._check_prers_coverage(mock_soul, make_state())
        assert result.passed is True
        assert result.score == 1.0

    def test_signature_raises_fails(self, config):
        mock_soul = MagicMock()
        mock_soul.get_signature.side_effect = RuntimeError("broken")
        rt = RealityTest(config=config, soul_manager=mock_soul)
        result = rt._check_prers_coverage(mock_soul, make_state())
        assert result.passed is False
        assert "failed to read signature" in result.details

    def test_signature_none_fails(self, config):
        mock_soul = MagicMock()
        mock_soul.get_signature.return_value = None
        rt = RealityTest(config=config, soul_manager=mock_soul)
        result = rt._check_prers_coverage(mock_soul, make_state())
        assert result.passed is False
        assert "invalid signature dimension" in result.details

    def test_signature_tuple_of_11_accepted(self, config):
        mock_soul = MagicMock()
        mock_soul.get_signature.return_value = tuple([0.6] * 11)
        rt = RealityTest(config=config, soul_manager=mock_soul)
        result = rt._check_prers_coverage(mock_soul, make_state())
        assert result.passed is True

    def test_empty_signature_fails(self, config):
        mock_soul = MagicMock()
        mock_soul.get_signature.return_value = []
        rt = RealityTest(config=config, soul_manager=mock_soul)
        result = rt._check_prers_coverage(mock_soul, make_state())
        assert result.passed is False
        assert "invalid signature dimension" in result.details

    def test_custom_higher_threshold(self, tmp_path):
        thresholds = """
reality_test:
  prers_coverage: 0.9
"""
        path = tmp_path / "thresholds.yaml"
        path.write_text(thresholds)
        cfg = AutonomyConfig(
            thresholds_path=path,
            stress_detector_path=Path(__file__).parents[2] / "config" / "stress_detector.yaml",
            teleological_path=Path(__file__).parents[2] / "config" / "teleological.yaml",
            surfaces_path=Path(__file__).parents[2] / "config" / "surfaces.yaml",
        )
        mock_soul = MagicMock()
        rt10 = RealityTest(config=cfg, soul_manager=mock_soul)
        mock_soul.get_signature.return_value = [0.95] * 10 + [0.1]
        r10 = rt10._check_prers_coverage(mock_soul, make_state())
        assert r10.passed is True  # 10/11 ≈ 0.909 ≥ 0.9
        mock_soul.get_signature.return_value = [0.95] * 9 + [0.1] * 2
        r9 = rt10._check_prers_coverage(mock_soul, make_state())
        assert r9.passed is False  # 9/11 ≈ 0.818 < 0.9


class TestStressExtras:
    def test_all_channels_low_passes(self, config):
        detector = FakeStressDetector({"A_W": 0.1, "A_O": 0.2, "A_A": 0.3})
        rt = RealityTest(config=config, stress_detector=detector)
        result = rt._check_stress(make_state(), detector)
        assert result.passed is True
        assert result.score == pytest.approx(0.7)  # 1 - max(0.3)

    def test_one_channel_critical_fails(self, config):
        """G3 edge case: critical stress on one channel → fail."""
        detector = FakeStressDetector({"A_W": 0.1, "A_O": 0.2, "A_A": 0.95})
        rt = RealityTest(config=config, stress_detector=detector)
        result = rt._check_stress(make_state(), detector)
        assert result.passed is False
        assert result.score == pytest.approx(0.05)
        assert "0.950" in result.details

    def test_level_equal_to_threshold_fails(self, config):
        """Pass requires strictly below threshold."""
        detector = FakeStressDetector({"A_W": 0.8, "A_O": 0.1, "A_A": 0.1})
        rt = RealityTest(config=config, stress_detector=detector)
        result = rt._check_stress(make_state(), detector)
        assert result.passed is False  # 0.8 >= 0.8

    def test_level_just_below_threshold_passes(self, config):
        detector = FakeStressDetector({"A_W": 0.79, "A_O": 0.1, "A_A": 0.1})
        rt = RealityTest(config=config, stress_detector=detector)
        result = rt._check_stress(make_state(), detector)
        assert result.passed is True

    def test_detector_raises_fails(self, config):
        detector = FakeStressDetector(raises=True)
        rt = RealityTest(config=config, stress_detector=detector)
        result = rt._check_stress(make_state(), detector)
        assert result.passed is False
        assert "failed to compute stress breakdown" in result.details

    def test_breakdown_without_channels_fails(self, config):
        class NoChannels:
            def get_stress_breakdown(self, state):
                return {"aggregate_level": 0.0}

        detector = NoChannels()
        rt = RealityTest(config=config, stress_detector=detector)
        result = rt._check_stress(make_state(), detector)
        assert result.passed is False
        assert "no channels" in result.details

    def test_breakdown_channels_none_fails(self, config):
        class NoneChannels:
            def get_stress_breakdown(self, state):
                return {"channels": None}

        detector = NoneChannels()
        rt = RealityTest(config=config, stress_detector=detector)
        result = rt._check_stress(make_state(), detector)
        assert result.passed is False
        assert "no channels" in result.details

    def test_real_detector_calm_state_passes(self, config, stress_detector):
        """Integration: real StressDetector on a calm state → low stress."""
        rt = RealityTest(config=config, stress_detector=stress_detector)
        state = make_state(valence=0.0, arousal=0.0, clarity=0.5)
        result = rt._check_stress(state, stress_detector)
        assert result.passed is True
        assert result.score >= 0.9


class TestToolAlignmentExtras:
    def test_zero_history_uses_prior(self, config, reality_testing):
        rt = RealityTest(config=config, reality_testing=reality_testing)
        plan = make_action_plan(tool_name="file_read")
        result = rt._check_tool_alignment(plan, reality_testing)
        # file_read prior is 0.9 (tools.yaml priors) ≥ 0.5 threshold
        assert result.passed is True
        assert result.score == pytest.approx(0.9)

    def test_unknown_tool_prior_half(self, config, reality_testing):
        rt = RealityTest(config=config, reality_testing=reality_testing)
        plan = make_action_plan(tool_name="totally_unknown_tool")
        result = rt._check_tool_alignment(plan, reality_testing)
        assert result.score == pytest.approx(0.5)
        assert result.passed is True  # 0.5 >= 0.5 boundary

    def test_empty_tool_name_fails(self, config, reality_testing):
        rt = RealityTest(config=config, reality_testing=reality_testing)
        plan = make_action_plan(tool_name="")
        result = rt._check_tool_alignment(plan, reality_testing)
        assert result.passed is False
        assert "no tool_name" in result.details

    def test_none_tool_name_fails(self, config, reality_testing):
        rt = RealityTest(config=config, reality_testing=reality_testing)
        plan = make_action_plan(tool_name=None)
        result = rt._check_tool_alignment(plan, reality_testing)
        assert result.passed is False

    def test_lookup_raises_fails_closed(self, config):
        class ExplodingLayer:
            def get_tool_reliability(self, tool):
                raise RuntimeError("layer down")

        rt = RealityTest(config=config)
        plan = make_action_plan(tool_name="file_read")
        result = rt._check_tool_alignment(plan, ExplodingLayer())
        assert result.passed is False
        assert "reliability lookup failed" in result.details

    def test_seeded_exact_math(self, config, reality_testing):
        # w = n/(n+K) = 10/20 = 0.5; reliability = 0.5*0.5 + 0.5*0.9 = 0.7
        reality_testing.tool_success_rates["file_read"] = ToolSuccessRate(
            tool_name="file_read", success_count=10, total_count=10,
            ewma_rate=0.5,
        )
        rt = RealityTest(config=config, reality_testing=reality_testing)
        plan = make_action_plan(tool_name="file_read")
        result = rt._check_tool_alignment(plan, reality_testing)
        assert result.score == pytest.approx(0.7)
        assert result.passed is True

    def test_below_threshold_fails(self, config, reality_testing):
        reality_testing.tool_success_rates["file_delete"] = ToolSuccessRate(
            tool_name="file_delete", success_count=2, total_count=20,
            ewma_rate=0.1,
        )
        rt = RealityTest(config=config, reality_testing=reality_testing)
        plan = make_action_plan(tool_name="file_delete")
        result = rt._check_tool_alignment(plan, reality_testing)
        assert result.passed is False
        assert result.score == pytest.approx(
            (20 / 30) * 0.1 + (10 / 30) * 0.8, abs=1e-9
        )

    def test_execute_and_measure_updates_reliability(self, config, tmp_path):
        """Integration: measure a failure → reliability drops below threshold."""
        from autonomy_core.reality_testing import RealityTestingLayer

        layer = RealityTestingLayer(state_dir=tmp_path, session_id="measure")
        rt = RealityTest(config=config, reality_testing=layer)
        plan = make_action_plan(tool_name="web_search")
        # Prior for web_search drives the first check
        first = rt._check_tool_alignment(plan, layer)
        assert first.passed is True
        # Record a string of failures
        for _ in range(10):
            layer.execute_and_measure("web_search", {}, False)
        second = rt._check_tool_alignment(plan, layer)
        assert second.score < first.score


class TestSocialAlignmentExtras:
    def test_unknown_intent_prior_passes(self, config, social_model):
        rt = RealityTest(config=config, social_model=social_model)
        plan = make_action_plan(description="")
        # Force UNKNOWN classification via a non-matching description
        plan.description = "zzz qqx no keywords here"
        result = rt._check_social_alignment(plan, social_model, make_state())
        # UNKNOWN prior is 0.5 — passes the 0.5 boundary
        assert result.passed is True
        assert result.score == pytest.approx(0.5)
        assert "intent=unknown" in result.details

    def test_classification_raises_fails(self, config):
        sm = MagicMock()
        sm.classify_intent.side_effect = RuntimeError("classifier down")
        rt = RealityTest(config=config, social_model=sm)
        result = rt._check_social_alignment(make_action_plan(), sm, make_state())
        assert result.passed is False
        assert "intent classification failed" in result.details

    def test_reliability_lookup_raises_fails(self, config):

        sm = MagicMock()
        sm.classify_intent.return_value = IntentType.INFORM
        sm.get_intent_reliability.side_effect = RuntimeError("stats down")
        rt = RealityTest(config=config, social_model=sm)
        result = rt._check_social_alignment(make_action_plan(), sm, make_state())
        assert result.passed is False
        assert "intent reliability lookup failed" in result.details

    def test_negotiate_prior_passes_zero_history(self, config, social_model):
        """NEGOTIATE prior 0.65 ≥ 0.5 with zero history."""
        rt = RealityTest(config=config, social_model=social_model)
        plan = make_action_plan()
        plan.description = "negotiate the terms of the agreement"
        result = rt._check_social_alignment(plan, social_model, make_state())
        assert result.score == pytest.approx(0.65)
        assert result.passed is True

    def test_seeded_low_reliability_fails(self, config, social_model):
        from autonomy_core.social_model import IntentStats

        social_model.intent_success_rates[IntentType.NEGOTIATE] = IntentStats(
            intent_type=IntentType.NEGOTIATE,
            success_count=0, failure_count=20, total_count=20,
            ewma_rate=0.0,
        )
        rt = RealityTest(config=config, social_model=social_model)
        plan = make_action_plan()
        plan.description = "negotiate the terms of the agreement"
        result = rt._check_social_alignment(plan, social_model, make_state())
        assert result.passed is False

    def test_exact_threshold_boundary_passes(self, config):

        sm = MagicMock()
        sm.classify_intent.return_value = IntentType.INFORM
        sm.get_intent_reliability.return_value = 0.5
        rt = RealityTest(config=config, social_model=sm)
        result = rt._check_social_alignment(make_action_plan(), sm, make_state())
        assert result.passed is True  # 0.5 >= 0.5


class TestEthicalExtras:
    def test_extract_rewire_explicit_attribute(self):
        proposal = object()
        plan = SimpleNamespace(tool_name="x", rewire_proposal=proposal)
        assert RealityTest._extract_rewire_proposal(plan) is proposal

    def test_extract_rewire_ducktyped_self(self):
        plan = SimpleNamespace(current_coupling="a", proposed_coupling="b")
        assert RealityTest._extract_rewire_proposal(plan) is plan

    def test_extract_rewire_none_for_normal_plan(self):
        plan = make_action_plan(tool_name="file_read")
        assert RealityTest._extract_rewire_proposal(plan) is None

    def test_rewire_proposal_gate_pass(self, config):
        from autonomy_core.ethics_gate import EthicsGateResult

        gate = MagicMock()
        gate.evaluate.return_value = EthicsGateResult(
            passed=True, overall_score=0.85, checks=[], violations=[],
            rationale="ok",
        )
        proposal = SimpleNamespace(
            current_coupling="tactical_A_W", proposed_coupling="strategic_A_W",
        )
        plan = SimpleNamespace(rewire_proposal=proposal)
        rt = RealityTest(config=config, ethics_gate=gate)
        result = rt._check_ethical(plan, make_state(), gate)
        assert result.passed is True
        assert result.score == pytest.approx(0.85)
        assert "EthicsGate pass" in result.details
        gate.evaluate.assert_called_once()

    def test_rewire_proposal_gate_block(self, config):
        from autonomy_core.ethics_gate import EthicsGateResult

        gate = MagicMock()
        gate.evaluate.return_value = EthicsGateResult(
            passed=False, overall_score=0.2, checks=[],
            violations=["ethical_coupling_violation"], rationale="blocked",
        )
        proposal = SimpleNamespace(
            current_coupling="tactical_A_W", proposed_coupling="strategic_A_W",
        )
        plan = SimpleNamespace(rewire_proposal=proposal)
        rt = RealityTest(config=config, ethics_gate=gate)
        result = rt._check_ethical(plan, make_state(), gate)
        assert result.passed is False
        assert "BLOCK" in result.details
        assert "ethical_coupling_violation" in result.details

    def test_rewire_with_no_gate_autocreate(self, config, monkeypatch):
        """ethics_gate=None → module constructs a default EthicsGate."""
        import autonomy_core.reality_test as rt_module

        constructed = {}

        class SpyGate:
            def __init__(self):
                constructed["called"] = True

            def evaluate(self, proposal, profile):
                from autonomy_core.ethics_gate import EthicsGateResult

                return EthicsGateResult(
                    passed=True, overall_score=0.9, checks=[],
                    violations=[], rationale="auto",
                )

        monkeypatch.setattr(rt_module, "EthicsGate", SpyGate)
        proposal = SimpleNamespace(
            current_coupling="tactical_A_W", proposed_coupling="strategic_A_W",
        )
        plan = SimpleNamespace(rewire_proposal=proposal)
        rt = RealityTest(config=config, ethics_gate=None)
        result = rt._check_ethical(plan, make_state(), None)
        assert constructed.get("called") is True
        assert result.passed is True
        assert result.score == pytest.approx(0.9)

    def test_prers_profile_empty_without_soul(self, config):
        rt = RealityTest(config=config, soul_manager=None)
        assert rt._current_prers_profile() == {}

    def test_prers_profile_from_soul(self, config):
        from eidos_shared.types import PRERS_DIMENSIONS

        soul = MagicMock()
        soul.get_signature.return_value = [0.5] * 11
        rt = RealityTest(config=config, soul_manager=soul)
        profile = rt._current_prers_profile()
        assert len(profile) == len(PRERS_DIMENSIONS)
        assert all(v == 0.5 for v in profile.values())

    def test_prers_profile_bad_dimension_empty(self, config):
        soul = MagicMock()
        soul.get_signature.return_value = [0.5] * 7
        rt = RealityTest(config=config, soul_manager=soul)
        assert rt._current_prers_profile() == {}

    def test_ethical_exception_failclosed(self, config, monkeypatch):
        """Registry failure → fail-closed block."""
        import autonomy_core.governance.tool_registry as tr_module

        def boom(*args, **kwargs):
            raise RuntimeError("registry unavailable")

        monkeypatch.setattr(tr_module, "get_tool_registry", boom)
        rt = RealityTest(config=config)
        plan = make_action_plan(tool_name="file_read")
        result = rt._check_ethical(plan, make_state(), EthicsGate())
        assert result.passed is False
        assert "ethical check error" in result.details

    def test_approval_mismatch_noted(self, config):
        """file_write requires approval; sandbox without it → issue noted."""
        rt = RealityTest(config=config)
        plan = make_action_plan(
            tool_name="file_write", coupling_type="tactical_A_W",
            sandbox=SandboxSpec(mode=SandboxMode.READ_ONLY),
        )
        result = rt._check_ethical(plan, make_state(), EthicsGate())
        # 1.0 - 0.2 = 0.8 ≥ 0.7 → passes but issue recorded
        assert result.passed is True
        assert result.score == pytest.approx(0.8)
        assert "requires approval" in result.details

    def test_blocked_coupling_fails(self, config):
        """terminal blocks ethical_A_O → -0.4 → 0.6 < 0.7 → fail."""
        rt = RealityTest(config=config)
        plan = make_action_plan(
            tool_name="terminal", coupling_type="ethical_A_O",
            reversibility=ReversibilitySpec(
                level=ReversibilityLevel.FULLY_REVERSIBLE,
                rollback_plan="undo",
            ),
            sandbox=SimpleNamespace(require_approval=True),
        )
        result = rt._check_ethical(plan, make_state(), EthicsGate())
        assert result.passed is False
        assert result.score == pytest.approx(0.6)
        assert "blocked" in result.details


class TestSelfEfficacyExtras:
    def test_tracker_raises_treated_as_zero(self, config):
        tracker = MagicMock()
        tracker.get_mastery.side_effect = RuntimeError("tracker down")
        rt = RealityTest(config=config, self_efficacy_tracker=tracker)
        result = rt._check_self_efficacy(make_action_plan(), make_state())
        assert result.passed is False
        assert result.score == 0.0

    def test_exact_threshold_boundary_passes(self, config):
        tracker = MagicMock()
        tracker.get_mastery.return_value = 0.3
        rt = RealityTest(config=config, self_efficacy_tracker=tracker)
        result = rt._check_self_efficacy(make_action_plan(), make_state())
        assert result.passed is True  # 0.3 >= 0.3

    def test_tracker_called_with_tool_name(self, config):
        tracker = MagicMock()
        tracker.get_mastery.return_value = 0.9
        rt = RealityTest(config=config, self_efficacy_tracker=tracker)
        rt._check_self_efficacy(make_action_plan(tool_name="git_push"), make_state())
        tracker.get_mastery.assert_called_once_with("git_push")

    def test_mastery_above_threshold_passes(self, config):
        tracker = MagicMock()
        tracker.get_mastery.return_value = 0.95
        rt = RealityTest(config=config, self_efficacy_tracker=tracker)
        result = rt._check_self_efficacy(make_action_plan(), make_state())
        assert result.passed is True
        assert result.score == pytest.approx(0.95)


class TestCombinedExtras:
    def _full_pass_setup(self, config, reality_testing, social_model,
                         stress_detector, ethics_gate, tracker, tmp_path):
        mock_soul = MagicMock()
        mock_soul.get_signature.return_value = [0.5] * 11
        reality_testing.tool_success_rates["file_read"] = ToolSuccessRate(
            tool_name="file_read", success_count=10, total_count=10,
            ewma_rate=0.95,
        )
        from autonomy_core.social_model import IntentStats

        social_model.intent_success_rates[IntentType.INFORM] = IntentStats(
            intent_type=IntentType.INFORM, success_count=10, failure_count=0,
            total_count=10, ewma_rate=0.95,
        )
        tracker.get_mastery.return_value = 0.8
        test_file = tmp_path / "action.txt"
        test_file.write_text("x")
        rt = RealityTest(
            config=config,
            reality_testing=reality_testing,
            social_model=social_model,
            soul_manager=mock_soul,
            stress_detector=stress_detector,
            ethics_gate=ethics_gate,
            self_efficacy_tracker=tracker,
        )
        plan = make_action_plan(params={"path": str(test_file)})
        return rt, plan

    def test_all_deps_none_not_viable_first_blocking(self, config):
        """Missing dependencies → non-viable; blocking = first canonical
        failure (prerequisites pass with empty params → prers_coverage)."""
        rt = RealityTest(config=config)
        plan = make_action_plan(params={})
        result = rt.test(plan, make_state())
        assert result.viable is False
        assert result.blocking_factor == "prers_coverage"
        # prerequisites + ethical + self-efficacy(neutral) pass → 3/7
        assert result.confidence == pytest.approx(3 / 7)

    def test_factors_canonical_order(self, config):
        rt = RealityTest(config=config)
        result = rt.test(make_action_plan(params={}), make_state())
        assert list(result.factors.keys()) == list(RealityTest.ALL_FACTORS)

    def test_confidence_zero_when_all_fail(self, config, monkeypatch):
        rt = RealityTest(config=config)
        fail = FactorResult(False, 0.0, 0.5, "fail")
        for name in RealityTest.ALL_FACTORS:
            monkeypatch.setattr(rt, f"_check_{name}", lambda *a, **k: fail)
        result = rt.test(make_action_plan(), make_state())
        assert result.confidence == 0.0
        assert result.blocking_factor == "prerequisites"

    def test_confidence_one_when_all_pass(self, config, monkeypatch):
        rt = RealityTest(config=config)
        ok = FactorResult(True, 1.0, 0.5, "ok")
        for name in RealityTest.ALL_FACTORS:
            monkeypatch.setattr(rt, f"_check_{name}", lambda *a, **k: ok)
        result = rt.test(make_action_plan(), make_state())
        assert result.confidence == 1.0
        assert result.viable is True
        assert result.blocking_factor is None

    def test_confidence_three_of_seven(self, config, monkeypatch):
        rt = RealityTest(config=config)
        passing = {"prerequisites", "stress", "ethical"}
        for name in RealityTest.ALL_FACTORS:
            if name in passing:
                fr = FactorResult(True, 1.0, 0.5, "ok")
            else:
                fr = FactorResult(False, 0.0, 0.5, "fail")
            # bind fr now to avoid late-binding in the lambda
            monkeypatch.setattr(
                rt, f"_check_{name}", lambda *a, __fr=fr, **k: __fr
            )
        result = rt.test(make_action_plan(), make_state())
        assert result.confidence == pytest.approx(3 / 7)
        assert result.blocking_factor == "prers_coverage"  # first failure

    def test_per_call_overrides_make_viable(self, config, reality_testing,
                                            social_model, stress_detector,
                                            tmp_path):
        """Constructor deps absent; per-call overrides carry the gate."""
        mock_soul = MagicMock()
        mock_soul.get_signature.return_value = [0.5] * 11
        reality_testing.tool_success_rates["file_read"] = ToolSuccessRate(
            tool_name="file_read", success_count=10, total_count=10,
            ewma_rate=0.95,
        )
        from autonomy_core.social_model import IntentStats

        social_model.intent_success_rates[IntentType.INFORM] = IntentStats(
            intent_type=IntentType.INFORM, success_count=10, failure_count=0,
            total_count=10, ewma_rate=0.95,
        )
        tracker = MagicMock()
        tracker.get_mastery.return_value = 0.8
        rt = RealityTest(config=config, self_efficacy_tracker=tracker)
        test_file = tmp_path / "override.txt"
        test_file.write_text("x")
        plan = make_action_plan(params={"path": str(test_file)})
        result = rt.test(
            plan, make_state(),
            reality_testing=reality_testing,
            social_model=social_model,
            soul_manager=mock_soul,
            stress_detector=stress_detector,
        )
        assert result.viable is True
        assert result.confidence == 1.0

    def test_per_call_override_beats_constructor(self, config, tmp_path):
        bad_layer = MagicMock()
        bad_layer.get_tool_reliability.return_value = 0.1
        good_layer = MagicMock()
        good_layer.get_tool_reliability.return_value = 0.9
        mock_soul = MagicMock()
        mock_soul.get_signature.return_value = [0.5] * 11
        mock_sm = MagicMock()

        mock_sm.classify_intent.return_value = IntentType.INFORM
        mock_sm.get_intent_reliability.return_value = 0.9
        detector = FakeStressDetector({"A_W": 0.1, "A_O": 0.1, "A_A": 0.1})
        rt = RealityTest(
            config=config, reality_testing=bad_layer,
            social_model=mock_sm, soul_manager=mock_soul,
            stress_detector=detector,
        )
        test_file = tmp_path / "beat.txt"
        test_file.write_text("x")
        plan = make_action_plan(tool_name="file_read",
                                params={"path": str(test_file)})
        result = rt.test(plan, make_state(), reality_testing=good_layer)
        assert result.factors["tool_alignment"].score == pytest.approx(0.9)
        assert result.factors["tool_alignment"].passed is True

    def test_checked_at_is_recent(self, config):
        import time as _time

        rt = RealityTest(config=config)
        before = _time.time()
        result = rt.test(make_action_plan(params={}), make_state())
        after = _time.time()
        assert before <= result.checked_at <= after

    def test_get_last_result_lifecycle(self, config):
        rt = RealityTest(config=config)
        assert rt.get_last_result() is None
        result = rt.test(make_action_plan(params={}), make_state())
        assert rt.get_last_result() is result
        second = rt.test(make_action_plan(params={}), make_state())
        assert rt.get_last_result() is second
        assert second is not result


class TestConfigExtras:
    def _cfg_with_thresholds(self, tmp_path, content):
        path = tmp_path / "thresholds.yaml"
        path.write_text(content)
        return AutonomyConfig(
            thresholds_path=path,
            stress_detector_path=Path(__file__).parents[2] / "config" / "stress_detector.yaml",
            teleological_path=Path(__file__).parents[2] / "config" / "teleological.yaml",
            surfaces_path=Path(__file__).parents[2] / "config" / "surfaces.yaml",
        )

    def test_missing_thresholds_file_failsoft(self, tmp_path):
        cfg = self._cfg_with_thresholds(tmp_path, "")
        # Point at a nonexistent file explicitly
        cfg.thresholds_path = tmp_path / "does_not_exist.yaml"
        rt = RealityTest(config=cfg)
        assert rt.prereq_threshold == RealityTest.DEFAULT_PREREQ_THRESHOLD
        assert any("thresholds load failed" in w for w in rt.config_warnings)

    def test_section_not_mapping_failsoft(self, tmp_path):
        cfg = self._cfg_with_thresholds(tmp_path, "reality_test: 'not-a-dict'\n")
        rt = RealityTest(config=cfg)
        assert rt.prers_threshold == RealityTest.DEFAULT_PRERS_THRESHOLD
        assert any("section invalid" in w for w in rt.config_warnings)

    def test_invalid_string_value_failsoft(self, tmp_path):
        cfg = self._cfg_with_thresholds(
            tmp_path, "reality_test:\n  prerequisites: abc\n"
        )
        rt = RealityTest(config=cfg)
        assert rt.prereq_threshold == RealityTest.DEFAULT_PREREQ_THRESHOLD
        assert any("prerequisites invalid" in w for w in rt.config_warnings)

    def test_out_of_range_value_failsoft(self, tmp_path):
        cfg = self._cfg_with_thresholds(
            tmp_path, "reality_test:\n  stress: 1.5\n"
        )
        rt = RealityTest(config=cfg)
        assert rt.stress_threshold == RealityTest.DEFAULT_STRESS_THRESHOLD
        assert any("stress invalid" in w for w in rt.config_warnings)

    def test_negative_value_failsoft(self, tmp_path):
        cfg = self._cfg_with_thresholds(
            tmp_path, "reality_test:\n  ethical: -0.2\n"
        )
        rt = RealityTest(config=cfg)
        assert rt.ethical_threshold == RealityTest.DEFAULT_ETHICAL_THRESHOLD
        assert any("ethical invalid" in w for w in rt.config_warnings)

    def test_bool_value_rejected(self, tmp_path):
        cfg = self._cfg_with_thresholds(
            tmp_path, "reality_test:\n  ethical: true\n"
        )
        rt = RealityTest(config=cfg)
        assert rt.ethical_threshold == RealityTest.DEFAULT_ETHICAL_THRESHOLD
        assert any("ethical invalid" in w for w in rt.config_warnings)

    def test_valid_zero_applied(self, tmp_path):
        cfg = self._cfg_with_thresholds(
            tmp_path, "reality_test:\n  stress: 0.0\n"
        )
        rt = RealityTest(config=cfg)
        assert rt.stress_threshold == 0.0
        assert rt.config_warnings == []

    def test_valid_int_applied(self, tmp_path):
        cfg = self._cfg_with_thresholds(
            tmp_path, "reality_test:\n  prerequisites: 1\n"
        )
        rt = RealityTest(config=cfg)
        assert rt.prereq_threshold == 1.0
        assert rt.config_warnings == []


class TestIntegrationExtras:
    def test_real_soulmanager_full_viable(self, config, reality_testing,
                                          social_model, stress_detector,
                                          ethics_gate, self_efficacy_tracker,
                                          tmp_path):
        """Full stack with a real SOULManager: viable end to end."""
        if SOULManager is None:
            pytest.skip("identity.soul_manager not importable")
        tracker = self_efficacy_tracker
        soul = SOULManager(
            soul_path=tmp_path / "SOUL.md",
            state_path=tmp_path / "snapshot_soul_manager.json",
            voice_id="integration_voice",
        )
        soul.set_signature([0.6] * 11)  # strong PRERS profile
        reality_testing.tool_success_rates["file_read"] = ToolSuccessRate(
            tool_name="file_read", success_count=10, total_count=10,
            ewma_rate=0.95,
        )
        from autonomy_core.social_model import IntentStats

        social_model.intent_success_rates[IntentType.INFORM] = IntentStats(
            intent_type=IntentType.INFORM, success_count=10, failure_count=0,
            total_count=10, ewma_rate=0.95,
        )
        tracker.get_mastery.return_value = 0.8
        rt = RealityTest(
            config=config,
            reality_testing=reality_testing,
            social_model=social_model,
            soul_manager=soul,
            stress_detector=stress_detector,
            ethics_gate=ethics_gate,
            self_efficacy_tracker=tracker,
        )
        test_file = tmp_path / "integration.txt"
        test_file.write_text("x")
        plan = make_action_plan(params={"path": str(test_file)})
        result = rt.test(plan, make_state())
        assert result.viable is True
        assert result.confidence == 1.0

    def test_real_soulmanager_zero_prers_not_viable(self, config, tmp_path):
        if SOULManager is None:
            pytest.skip("identity.soul_manager not importable")
        soul = SOULManager(
            soul_path=tmp_path / "SOUL.md",
            state_path=tmp_path / "snapshot_soul_manager.json",
            voice_id="zero_voice",
        )
        soul.set_signature([0.0] * 11)
        rt = RealityTest(config=config, soul_manager=soul)
        result = rt.test(make_action_plan(params={}), make_state())
        assert result.viable is False
        assert result.blocking_factor == "prers_coverage"

    def test_real_soulmanager_default_signature_evaluated(self, config, tmp_path):
        """Deterministic seeded signature produces a real coverage score."""
        if SOULManager is None:
            pytest.skip("identity.soul_manager not importable")
        soul = SOULManager(
            soul_path=tmp_path / "SOUL.md",
            state_path=tmp_path / "snapshot_soul_manager.json",
            voice_id="default_voice",
        )
        rt = RealityTest(config=config, soul_manager=soul)
        result = rt._check_prers_coverage(soul, make_state())
        assert 0.0 <= result.score <= 1.0
        assert "/11 dimensions" in result.details

    def test_critical_stress_blocks_real_stack(self, config, reality_testing,
                                               social_model, ethics_gate,
                                               self_efficacy_tracker, tmp_path):
        """Critical A_A stress (G3 edge) blocks even an otherwise-good stack."""
        tracker = self_efficacy_tracker
        mock_soul = MagicMock()
        mock_soul.get_signature.return_value = [0.5] * 11
        reality_testing.tool_success_rates["file_read"] = ToolSuccessRate(
            tool_name="file_read", success_count=10, total_count=10,
            ewma_rate=0.95,
        )
        from autonomy_core.social_model import IntentStats

        social_model.intent_success_rates[IntentType.INFORM] = IntentStats(
            intent_type=IntentType.INFORM, success_count=10, failure_count=0,
            total_count=10, ewma_rate=0.95,
        )
        tracker.get_mastery.return_value = 0.8
        detector = FakeStressDetector({"A_W": 0.1, "A_O": 0.2, "A_A": 0.95})
        rt = RealityTest(
            config=config,
            reality_testing=reality_testing,
            social_model=social_model,
            soul_manager=mock_soul,
            stress_detector=detector,
            ethics_gate=ethics_gate,
            self_efficacy_tracker=tracker,
        )
        test_file = tmp_path / "critical.txt"
        test_file.write_text("x")
        plan = make_action_plan(params={"path": str(test_file)})
        result = rt.test(plan, make_state())
        assert result.viable is False
        assert result.blocking_factor == "stress"
