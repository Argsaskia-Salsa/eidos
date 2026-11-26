"""Unit tests for Acceptor."""

import pytest

from predict_learn.acceptor import Acceptor, AcceptorScore
from predict_learn.config import PredictLearnConfig


class TestAcceptor:
    """Tests for Acceptor class."""

    @pytest.fixture
    def config(self) -> PredictLearnConfig:
        return PredictLearnConfig(viability_threshold=0.5)

    @pytest.fixture
    def acceptor(self, config: PredictLearnConfig) -> Acceptor:
        return Acceptor(config)

    def test_evaluate_returns_scores_in_range(self, acceptor: Acceptor) -> None:
        """Test that all scores are in [0, 1]."""
        predicted_state = {
            "valence": 0.0,
            "arousal": 0.4,
            "clarity": 0.8,
        }

        score = acceptor.evaluate(predicted_state)

        assert isinstance(score, AcceptorScore)
        assert 0.0 <= score.viability <= 1.0
        assert 0.0 <= score.valence <= 1.0
        assert 0.0 <= score.arousal <= 1.0
        assert 0.0 <= score.clarity <= 1.0

    def test_viability_is_min_of_three(self, acceptor: Acceptor) -> None:
        """Test viability equals minimum of three dimension scores."""
        # Perfect match on all dimensions
        predicted_state = {
            "valence": 0.0,    # target_valence
            "arousal": 0.4,    # target_arousal
            "clarity": 0.8,    # target_clarity
        }

        score = acceptor.evaluate(predicted_state)

        assert score.valence == 1.0
        assert score.arousal == 1.0
        assert score.clarity == 1.0
        assert score.viability == 1.0

    def test_viability_threshold_works(self, acceptor: Acceptor) -> None:
        """Test viability threshold filtering."""
        # Below threshold
        predicted_state = {
            "valence": -1.0,   # max distance from target (0.0)
            "arousal": 1.0,    # max distance from target (0.4)
            "clarity": 0.0,    # max distance from target (0.8)
        }

        score = acceptor.evaluate(predicted_state)

        # valence_score = 1 - abs(-1.0 - 0.0) / 2 = 0.5
        # arousal_score = 1 - abs(1.0 - 0.4) = 0.6
        # clarity_score = 1 - abs(0.0 - 0.8) = 0.2
        # viability = min(0.5, 0.6, 0.2) = 0.2
        assert score.viability == pytest.approx(0.2, abs=0.01)
        assert not acceptor.is_viable(predicted_state)

    def test_is_viable_above_threshold(self, acceptor: Acceptor) -> None:
        """Test is_viable returns True for states above threshold."""
        predicted_state = {
            "valence": 0.1,
            "arousal": 0.4,
            "clarity": 0.75,
        }

        assert acceptor.is_viable(predicted_state)

    def test_is_viable_below_threshold(self, acceptor: Acceptor) -> None:
        """Test is_viable returns False for states below threshold."""
        predicted_state = {
            "valence": -0.8,
            "arousal": 0.9,
            "clarity": 0.2,
        }

        assert not acceptor.is_viable(predicted_state)

    def test_valence_score_calculation(self, acceptor: Acceptor) -> None:
        """Test valence score formula: 1 - abs(pred - target) / 2."""
        # At target
        assert acceptor.evaluate({"valence": 0.0, "arousal": 0.4, "clarity": 0.8}).valence == 1.0

        # At edge (-1.0 or 1.0)
        assert acceptor.evaluate({"valence": 1.0, "arousal": 0.4, "clarity": 0.8}).valence == 0.5
        assert acceptor.evaluate({"valence": -1.0, "arousal": 0.4, "clarity": 0.8}).valence == 0.5

    def test_arousal_score_calculation(self, acceptor: Acceptor) -> None:
        """Test arousal score formula: 1 - abs(pred - target)."""
        # At target (0.4)
        assert acceptor.evaluate({"valence": 0.0, "arousal": 0.4, "clarity": 0.8}).arousal == 1.0

        # At edges (0.0 or 1.0)
        assert acceptor.evaluate({"valence": 0.0, "arousal": 0.0, "clarity": 0.8}).arousal == pytest.approx(0.6)
        # 1 - abs(1.0 - 0.4) = 0.4
        assert acceptor.evaluate({"valence": 0.0, "arousal": 1.0, "clarity": 0.8}).arousal == pytest.approx(0.4)

    def test_clarity_score_calculation(self, acceptor: Acceptor) -> None:
        """Test clarity score formula: 1 - abs(pred - target)."""
        # At target (0.8)
        assert acceptor.evaluate({"valence": 0.0, "arousal": 0.4, "clarity": 0.8}).clarity == 1.0

        # At edges (0.0 or 1.0)
        assert acceptor.evaluate({"valence": 0.0, "arousal": 0.4, "clarity": 0.0}).clarity == pytest.approx(0.2)
        assert acceptor.evaluate({"valence": 0.0, "arousal": 0.4, "clarity": 1.0}).clarity == pytest.approx(0.8)

    def test_default_values_handled(self, acceptor: Acceptor) -> None:
        """Test default values for missing keys."""
        # Missing keys should default to 0.0
        score = acceptor.evaluate({})

        # valence defaults to 0.0, target is 0.0 -> valence_score = 1.0
        assert score.valence == 1.0
        # arousal defaults to 0.0, target is 0.4 -> arousal_score = 0.6
        assert score.arousal == pytest.approx(0.6)
        # clarity defaults to 0.0, target is 0.8 -> clarity_score = 0.2
        assert score.clarity == pytest.approx(0.2)
        # viability = min(1.0, 0.6, 0.2) = 0.2
        assert score.viability == pytest.approx(0.2, abs=0.01)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
