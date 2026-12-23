"""
Tests for PRERS Validation Suite.
"""

from datetime import UTC, datetime

import numpy as np
import pytest

from autonomy_core.prers_validation import (
    DimensionalityResult,
    NormativeResult,
    PRERSSample,
    PRERSValidationConfig,
    PRERSValidationReport,
    PRERSValidator,
    ReliabilityResult,
    ValidityResult,
    generate_synthetic_samples,
)
from eidos_shared.types import PRERS_DIMENSIONS


class TestPRERSValidationConfig:
    """Tests for validation configuration."""

    def test_default_config(self):
        """Test default configuration values."""
        config = PRERSValidationConfig()
        assert config.min_sample_size == 30
        assert config.cronbach_alpha_threshold == 0.7
        assert config.icc_threshold == 0.75
        assert config.test_retest_correlation_threshold == 0.7
        assert config.convergent_correlation_threshold == 0.5
        assert config.discriminant_correlation_max == 0.3
        assert config.eigenvalue_threshold == 1.0
        assert config.variance_explained_threshold == 0.6


class TestPRERSSample:
    """Tests for PRERS sample data class."""

    def test_sample_creation(self):
        """Test creating a PRERS sample."""
        sample = PRERSSample(
            timestamp=datetime.now(UTC),
            prers_scores={"architectural_clarity": 0.8, "risk_calibration": 0.7},
            source="test",
            session_id="session_1",
        )
        assert sample.prers_scores["architectural_clarity"] == 0.8
        assert sample.source == "test"
        assert sample.session_id == "session_1"


class TestPRERSValidator:
    """Tests for PRERSValidator."""

    @pytest.fixture
    def validator(self):
        """Create validator with synthetic data."""
        validator = PRERSValidator()
        samples = generate_synthetic_samples(n=50, seed=42)
        for s in samples:
            validator.add_sample(s)
        return validator

    @pytest.fixture
    def small_validator(self):
        """Create validator with small sample."""
        validator = PRERSValidator()
        samples = generate_synthetic_samples(n=10, seed=123)
        for s in samples:
            validator.add_sample(s)
        return validator

    def test_add_sample(self, validator):
        """Test adding samples."""
        initial_count = len(validator.samples)
        sample = PRERSSample(
            timestamp=datetime.now(UTC),
            prers_scores=dict.fromkeys(PRERSValidator.PRERS_DIMENSIONS, 0.5),
            source="manual",
        )
        validator.add_sample(sample)
        assert len(validator.samples) == initial_count + 1

    def test_get_score_matrix(self, validator):
        """Test score matrix extraction."""
        matrix = validator.get_score_matrix()
        assert matrix.shape[0] == len(validator.samples)
        assert matrix.shape[1] == len(PRERSValidator.PRERS_DIMENSIONS)
        assert np.all(matrix >= 0)
        assert np.all(matrix <= 1)

    def test_analyze_dimensionality(self, validator):
        """Test dimensionality analysis."""
        result = validator.analyze_dimensionality()

        assert isinstance(result, DimensionalityResult)
        assert result.n_components >= 1
        assert len(result.eigenvalues) == len(PRERS_DIMENSIONS)
        assert len(result.variance_explained) == len(PRERS_DIMENSIONS)
        assert len(result.cumulative_variance) == len(PRERS_DIMENSIONS)
        # component_loadings is now list[list[float]] for JSON serialization
        assert len(result.component_loadings) == len(PRERS_DIMENSIONS)
        assert len(result.component_loadings[0]) == result.n_components
        assert isinstance(result.kaiser_criterion_met, bool)
        assert isinstance(result.variance_threshold_met, bool)

    def test_analyze_dimensionality_insufficient_samples(self, small_validator):
        """Test dimensionality with insufficient samples."""
        result = small_validator.analyze_dimensionality()

        # Should return default structure with warnings
        assert result.n_components == 1
        assert not result.kaiser_criterion_met
        assert not result.variance_threshold_met

    def test_analyze_reliability(self, validator):
        """Test reliability analysis."""
        result = validator.analyze_reliability()

        assert isinstance(result, ReliabilityResult)
        assert 0 <= result.cronbach_alpha <= 1
        assert len(result.cronbach_alpha_ci) == 2
        assert result.cronbach_alpha_ci[0] <= result.cronbach_alpha <= result.cronbach_alpha_ci[1]
        assert 0 <= result.icc <= 1
        assert len(result.icc_ci) == 2
        assert all(0 <= r <= 1 for r in result.test_retest_correlations.values())
        assert 0 <= result.split_half_reliability <= 1
        assert 0 <= result.omega_hierarchical <= 1
        assert isinstance(result.meets_thresholds, bool)

    def test_analyze_validity(self, validator):
        """Test validity analysis."""
        result = validator.analyze_validity()

        assert isinstance(result, ValidityResult)
        assert isinstance(result.convergent_correlations, dict)
        assert isinstance(result.discriminant_correlations, dict)
        # mtmm_matrix is now list[list[float]] for JSON serialization
        assert len(result.mtmm_matrix) == len(PRERS_DIMENSIONS)
        assert len(result.mtmm_matrix[0]) == len(PRERS_DIMENSIONS)
        assert all(0 <= v <= 1 for v in result.ave_scores.values())
        assert all(0 <= v <= 1 for v in result.composite_reliability.values())
        assert isinstance(result.convergent_validity, bool)
        assert isinstance(result.discriminant_validity, bool)

    def test_convergent_validity_with_criteria(self, validator):
        """Test convergent validity with external criteria."""
        # Add external criterion that correlates with architectural_clarity
        matrix = validator.get_score_matrix()
        arch_scores = matrix[:, 0] + np.random.randn(len(matrix)) * 0.1
        validator.add_external_criterion("external_arch", arch_scores.tolist())

        result = validator.analyze_validity()

        # Should find some convergent correlations
        assert len(result.convergent_correlations) > 0

    def test_compute_normative(self, validator):
        """Test normative benchmarks."""
        result = validator.compute_normative()

        assert isinstance(result, NormativeResult)
        assert result.sample_size == len(validator.samples)
        assert all(dim in result.means for dim in PRERSValidator.PRERS_DIMENSIONS)
        assert all(dim in result.stds for dim in PRERSValidator.PRERS_DIMENSIONS)
        assert all(dim in result.percentiles for dim in PRERSValidator.PRERS_DIMENSIONS)

        for dim in PRERSValidator.PRERS_DIMENSIONS:
            assert all(p in result.percentiles[dim] for p in [10, 25, 50, 75, 90])
            assert 0 <= result.means[dim] <= 1
            assert result.stds[dim] >= 0

    def test_run_full_validation(self, validator):
        """Test full validation suite."""
        report = validator.run_full_validation()

        assert isinstance(report, PRERSValidationReport)
        assert isinstance(report.dimensionality, DimensionalityResult)
        assert isinstance(report.reliability, ReliabilityResult)
        assert isinstance(report.validity, ValidityResult)
        assert isinstance(report.normative, NormativeResult)
        assert isinstance(report.overall_pass, bool)
        assert isinstance(report.recommendations, list)
        assert len(report.recommendations) > 0
        assert isinstance(report.generated_at, datetime)

    def test_generate_recommendations(self, validator):
        """Test recommendation generation."""
        dim_result = validator.analyze_dimensionality()
        rel_result = validator.analyze_reliability()
        val_result = validator.analyze_validity()

        recs = validator._generate_recommendations(dim_result, rel_result, val_result)

        assert isinstance(recs, list)
        assert len(recs) > 0


class TestSyntheticDataGeneration:
    """Tests for synthetic data generation."""

    def test_generate_synthetic_samples(self):
        """Test synthetic sample generation."""
        samples = generate_synthetic_samples(n=20, seed=999)

        assert len(samples) == 20
        assert all(isinstance(s, PRERSSample) for s in samples)
        assert all(len(s.prers_scores) == len(PRERS_DIMENSIONS) for s in samples)
        assert all(all(0 <= v <= 1 for v in s.prers_scores.values()) for s in samples)

    def test_synthetic_structure(self):
        """Test synthetic data has expected factor structure."""
        samples = generate_synthetic_samples(n=100, seed=42)
        matrix = np.array([[s.prers_scores[dim] for dim in PRERS_DIMENSIONS] for s in samples])

        # Check correlations match expected factor structure
        corr = np.corrcoef(matrix, rowvar=False)

        # Cognitive factor (first 3) should correlate
        cognitive_corr = corr[:3, :3]
        assert np.mean(cognitive_corr[np.triu_indices(3, 1)]) > 0.3

        # Behavioral factor (next 3) should correlate
        behavioral_corr = corr[3:6, 3:6]
        assert np.mean(behavioral_corr[np.triu_indices(3, 1)]) > 0.3


class TestCronbachAlpha:
    """Tests for Cronbach's alpha computation."""

    def test_perfect_reliability(self):
        """Test alpha with perfectly correlated items."""
        validator = PRERSValidator()
        # All items identical
        matrix = np.tile(np.arange(30) / 30, (7, 1)).T
        for i, row in enumerate(matrix):
            sample = PRERSSample(
                timestamp=datetime.now(UTC),
                prers_scores=dict(zip(PRERSValidator.PRERS_DIMENSIONS, row)),
                source="test",
            )
            validator.add_sample(sample)

        alpha, ci = validator._cronbach_alpha(matrix)
        assert alpha > 0.95  # Near perfect

    def test_zero_reliability(self):
        """Test alpha with uncorrelated items."""
        validator = PRERSValidator()
        np.random.seed(42)
        matrix = np.random.rand(100, 7)
        for i, row in enumerate(matrix):
            sample = PRERSSample(
                timestamp=datetime.now(UTC),
                prers_scores=dict(zip(PRERSValidator.PRERS_DIMENSIONS, row)),
                source="test",
            )
            validator.add_sample(sample)

        alpha, ci = validator._cronbach_alpha(matrix)
        assert alpha < 0.2  # Near zero


class TestSplitHalfReliability:
    """Tests for split-half reliability."""

    def test_split_half(self):
        """Test split-half computation."""
        validator = PRERSValidator()
        np.random.seed(42)
        matrix = np.random.rand(50, 7)

        split_half = validator._split_half_reliability(matrix)
        assert 0 <= split_half <= 1


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
