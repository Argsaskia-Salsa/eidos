"""Phase 7.7 (Epic 7.7.2) — FreeEnergyMetric affordance-outcome evaluation.

Covers ``FreeEnergyMetric.evaluate_channel_outcome``: predicted vs measured
valence/arousal/clarity pooled as an RMS prediction error and grounded
through ``compute()`` with the coupling precision/entropy baselines
(Anokhin acceptor-of-results feedback). Existing FreeEnergyMetric behavior
is regression-gated by test_free_energy.py (diff-based AC: new method only).

Hand-computed reference (default metric: error_weight 0.5,
entropy_subtract True):

    predicted = {valence 0.5, arousal 0.4, clarity 0.8}
    measured  = {valence 0.6, arousal 0.4, clarity 0.75}
    deviations: 0.1, 0.0, 0.05 → mean(dev²) = (0.01 + 0 + 0.0025)/3
                = 0.0041666667 → RMS error = 0.06454972
    strategic_A_W: precision 1.0, entropy 0.5
        surprise = 0.5 · 0.0041666667 · 1.0 = 0.0020833333
        F = surprise - 0.5 = -0.4979166667
    ethical_A_O: precision 2.0, entropy 0.3
        surprise = 0.5 · 0.0041666667 · 2.0 = 0.0041666667
        F = surprise - 0.3 = -0.2958333333
"""

from __future__ import annotations

import pytest

from autonomy_core.expected_free_energy import CHANNELS
from autonomy_core.free_energy import (
    OUTCOME_CHANNELS,
    FreeEnergyMetric,
)

PREDICTED = {"valence": 0.5, "arousal": 0.4, "clarity": 0.8}
MEASURED = {"valence": 0.6, "arousal": 0.4, "clarity": 0.75}
MEAN_DEV_SQ = (0.01 + 0.0 + 0.0025) / 3  # 0.0041666667


@pytest.fixture
def metric() -> FreeEnergyMetric:
    return FreeEnergyMetric()


# ======================================================================
# Channel alignment drift guard
# ======================================================================


def test_outcome_channels_aligned_with_efe() -> None:
    """OUTCOME_CHANNELS must mirror expected_free_energy.CHANNELS."""
    assert OUTCOME_CHANNELS == CHANNELS


# ======================================================================
# evaluate_channel_outcome — formula grounding
# ======================================================================


def test_evaluate_channel_outcome_strategic_baseline(metric: FreeEnergyMetric) -> None:
    result = metric.evaluate_channel_outcome(PREDICTED, MEASURED, coupling="strategic_A_W")
    assert result.error == pytest.approx(MEAN_DEV_SQ**0.5)
    assert result.precision == pytest.approx(1.0)
    assert result.complexity == pytest.approx(0.5)
    assert result.surprise == pytest.approx(0.5 * MEAN_DEV_SQ)
    assert result.free_energy == pytest.approx(0.5 * MEAN_DEV_SQ - 0.5)
    assert result.coupling == "strategic_A_W"


def test_evaluate_channel_outcome_ethical_precision(metric: FreeEnergyMetric) -> None:
    result = metric.evaluate_channel_outcome(PREDICTED, MEASURED, coupling="ethical_A_O")
    assert result.precision == pytest.approx(2.0)
    assert result.complexity == pytest.approx(0.3)
    assert result.surprise == pytest.approx(0.5 * MEAN_DEV_SQ * 2.0)
    assert result.free_energy == pytest.approx(0.5 * MEAN_DEV_SQ * 2.0 - 0.3)


def test_evaluate_channel_outcome_unknown_coupling_fallback(
    metric: FreeEnergyMetric,
) -> None:
    result = metric.evaluate_channel_outcome(
        PREDICTED, MEASURED, coupling="nonexistent_XY"
    )
    assert result.precision == pytest.approx(1.0)
    assert result.complexity == pytest.approx(0.5)
    assert result.free_energy == pytest.approx(0.5 * MEAN_DEV_SQ - 0.5)


def test_evaluate_channel_outcome_no_coupling(metric: FreeEnergyMetric) -> None:
    result = metric.evaluate_channel_outcome(PREDICTED, MEASURED)
    assert result.coupling is None
    assert result.precision == pytest.approx(1.0)
    assert result.complexity == pytest.approx(0.0)  # no entropy without coupling
    assert result.free_energy == pytest.approx(result.surprise)


def test_entropy_subtract_disabled(metric_no_entropy: FreeEnergyMetric) -> None:
    result = metric_no_entropy.evaluate_channel_outcome(
        PREDICTED, MEASURED, coupling="strategic_A_W"
    )
    assert result.free_energy == pytest.approx(result.surprise)
    assert result.complexity == pytest.approx(0.5)  # still reported for diagnostics


@pytest.fixture
def metric_no_entropy() -> FreeEnergyMetric:
    return FreeEnergyMetric(entropy_subtract=False)


def test_perfect_prediction_zero_error(metric: FreeEnergyMetric) -> None:
    result = metric.evaluate_channel_outcome(PREDICTED, PREDICTED, coupling="strategic_A_W")
    assert result.error == pytest.approx(0.0)
    assert result.surprise == pytest.approx(0.0)
    assert result.free_energy == pytest.approx(-0.5)  # entropy allowance only


def test_sign_irrelevant(metric: FreeEnergyMetric) -> None:
    forward = metric.evaluate_channel_outcome(PREDICTED, MEASURED, coupling="ethical_A_O")
    backward = metric.evaluate_channel_outcome(MEASURED, PREDICTED, coupling="ethical_A_O")
    assert forward.surprise == pytest.approx(backward.surprise)
    assert forward.free_energy == pytest.approx(backward.free_energy)


def test_partial_channel_overlap(metric: FreeEnergyMetric) -> None:
    # Only valence shared → single-channel RMS = |deviation| = 0.1.
    result = metric.evaluate_channel_outcome(
        {"valence": 0.5}, {"valence": 0.6}, coupling="strategic_A_W"
    )
    assert result.error == pytest.approx(0.1)
    assert result.surprise == pytest.approx(0.5 * 0.01)


def test_extra_keys_ignored(metric: FreeEnergyMetric) -> None:
    result = metric.evaluate_channel_outcome(
        {**PREDICTED, "mood": 0.9}, {**MEASURED, "mood": 0.1}, coupling="strategic_A_W"
    )
    assert result.surprise == pytest.approx(0.5 * MEAN_DEV_SQ)


# ======================================================================
# Validation (explicit failures — no masquerading perfect fit)
# ======================================================================


def test_no_shared_channels_raises(metric: FreeEnergyMetric) -> None:
    with pytest.raises(ValueError, match="share no outcome"):
        metric.evaluate_channel_outcome({"valence": 0.5}, {"arousal": 0.4})


def test_empty_mappings_raise(metric: FreeEnergyMetric) -> None:
    with pytest.raises(ValueError, match="share no outcome"):
        metric.evaluate_channel_outcome({}, {})


def test_non_mapping_raises(metric: FreeEnergyMetric) -> None:
    with pytest.raises(ValueError, match="predicted_outcome must be a mapping"):
        metric.evaluate_channel_outcome(0.5, MEASURED)
    with pytest.raises(ValueError, match="measured_outcome must be a mapping"):
        metric.evaluate_channel_outcome(PREDICTED, [0.5])


def test_non_numeric_value_raises(metric: FreeEnergyMetric) -> None:
    with pytest.raises(ValueError, match="must be numeric"):
        metric.evaluate_channel_outcome({**PREDICTED, "valence": "high"}, MEASURED)
    with pytest.raises(ValueError, match="must be numeric"):
        metric.evaluate_channel_outcome(PREDICTED, {**MEASURED, "clarity": None})


def test_non_string_key_raises(metric: FreeEnergyMetric) -> None:
    with pytest.raises(ValueError, match="keys must be strings"):
        metric.evaluate_channel_outcome({1: 0.5, **PREDICTED}, MEASURED)


def test_outcome_record_shape_supported(metric: FreeEnergyMetric) -> None:
    """OutcomeRecord-style field mappings score through the same contract."""
    record = {
        "predicted_valence": 0.5,
        "predicted_arousal": 0.4,
        "predicted_clarity": 0.8,
        "measured_valence": 0.6,
        "measured_arousal": 0.4,
        "measured_clarity": 0.75,
    }
    result = metric.evaluate_channel_outcome(
        {
            "valence": record["predicted_valence"],
            "arousal": record["predicted_arousal"],
            "clarity": record["predicted_clarity"],
        },
        {
            "valence": record["measured_valence"],
            "arousal": record["measured_arousal"],
            "clarity": record["measured_clarity"],
        },
        coupling="ethical_A_O",
    )
    assert result.surprise == pytest.approx(0.5 * MEAN_DEV_SQ * 2.0)
