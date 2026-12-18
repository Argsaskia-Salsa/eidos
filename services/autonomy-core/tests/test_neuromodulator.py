"""Unit tests for Epic 7.8 — NeuromodulatorState estimation.

Covers 7.8.2 (estimation function) and 7.8.3 (edge-case unit tests, >=10):
- Exact parity with coupling_architecture.autonomous_v2.core.state_manager
  ._estimate_neuromodulator_state (reference reimplemented inline below)
- Bound clipping (upper and lower), edge cases: high stress, negative
  valence, zero inputs, out-of-range inputs
- Purity/determinism, monotonicity, return type
- Measurement helpers (measure_actual_valence/arousal/clarity)

Reference source (verbatim formulas):
  /home/erika/projects/tmp/coupling-architecture/src/coupling_architecture/
  autonomous_v2/core/state_manager.py, _estimate_neuromodulator_state
  (lines 107-130), where clip(x) == clip(x, 0.0, 1.0) == max(0.0, min(1.0, x)).
"""

from unittest.mock import MagicMock

import pytest

from eidos_shared.types import NeuromodulatorState

from autonomy_core.neuromodulator import (
    estimate_neuromodulator_state,
    measure_actual_arousal,
    measure_actual_clarity,
    measure_actual_valence,
)


def _clip01(value: float) -> float:
    """coupling-arch clip(x, 0.0, 1.0) — identical semantics to eidos_shared._clip01."""
    return max(0.0, min(1.0, value))


def _reference_estimate(
    actual_valence: float,
    actual_arousal: float,
    actual_clarity: float,
    stress_level: float,
) -> NeuromodulatorState:
    """Inline reimplementation of coupling-arch _estimate_neuromodulator_state."""
    serotonin = _clip01(0.5 + 0.3 * (actual_clarity - stress_level))
    dopamine = _clip01(0.5 + 0.4 * (actual_valence - 0.2 * actual_arousal))
    norepinephrine = _clip01(0.5 + 0.4 * (actual_arousal + stress_level * 0.5))
    return NeuromodulatorState(
        serotonin=serotonin, dopamine=dopamine, norepinephrine=norepinephrine
    )


# ============================================================================
# PARITY WITH COUPLING-ARCHITECTURE (7.8.2 acceptance: matches exactly)
# ============================================================================


@pytest.mark.parametrize(
    "valence,arousal,clarity,stress",
    [
        (0.0, 0.0, 0.0, 0.0),  # all-zero baseline
        (0.5, 0.5, 0.5, 0.5),  # neutral mid-range
        (1.0, 1.0, 1.0, 1.0),  # all-ones in-range
        (-1.0, 1.0, 0.0, 1.0),  # negative valence + max stress
        (-0.5, -0.5, -0.5, -0.5),  # all-negative out-of-range
        (2.0, -1.0, 0.5, 2.0),  # extreme out-of-range mix
        (1.5, 0.0, -2.0, 0.5),  # extreme out-of-range mix 2
        (-1.3, 0.0, 0.5, 0.0),  # dopamine lower-clip trigger
        (0.0, 1.0, 0.0, 1.0),  # clarity=0, stress=1 -> serotonin lower region
        (0.3, 0.7, 0.9, 0.2),  # realistic high-clarity low-stress
    ],
)
def test_exact_parity_with_coupling_arch_reference(
    valence, arousal, clarity, stress
):
    """Estimation must be bit-for-bit identical to the coupling-arch formula."""
    result = estimate_neuromodulator_state(
        actual_valence=valence,
        actual_arousal=arousal,
        actual_clarity=clarity,
        stress_level=stress,
    )
    expected = _reference_estimate(valence, arousal, clarity, stress)
    assert result.serotonin == expected.serotonin
    assert result.dopamine == expected.dopamine
    assert result.norepinephrine == expected.norepinephrine


def test_serotonin_formula_hand_computed():
    """Serotonin = clip(0.5 + 0.3*(clarity - stress)); 0.9/0.2 -> 0.71."""
    result = estimate_neuromodulator_state(
        actual_valence=0.0,
        actual_arousal=0.0,
        actual_clarity=0.9,
        stress_level=0.2,
    )
    assert result.serotonin == pytest.approx(0.5 + 0.3 * (0.9 - 0.2))
    assert result.serotonin == pytest.approx(0.71)


def test_dopamine_formula_hand_computed():
    """Dopamine = clip(0.5 + 0.4*(valence - 0.2*arousal)); 0.5/0.3 -> 0.676."""
    result = estimate_neuromodulator_state(
        actual_valence=0.5,
        actual_arousal=0.3,
        actual_clarity=0.5,
        stress_level=0.0,
    )
    assert result.dopamine == pytest.approx(0.5 + 0.4 * (0.5 - 0.2 * 0.3))
    assert result.dopamine == pytest.approx(0.676)


def test_norepinephrine_formula_hand_computed():
    """NE = clip(0.5 + 0.4*(arousal + 0.5*stress)); 0.6/0.4 -> 0.82."""
    result = estimate_neuromodulator_state(
        actual_valence=0.0,
        actual_arousal=0.6,
        actual_clarity=0.5,
        stress_level=0.4,
    )
    assert result.norepinephrine == pytest.approx(0.5 + 0.4 * (0.6 + 0.4 * 0.5))
    assert result.norepinephrine == pytest.approx(0.82)


# ============================================================================
# EDGE CASES (7.8.3: high stress, negative valence, clipping bounds)
# ============================================================================


def test_high_stress_lowers_serotonin_raises_ne():
    """High stress + low clarity must suppress serotonin and saturate NE."""
    result = estimate_neuromodulator_state(
        actual_valence=-0.5,
        actual_arousal=0.9,
        actual_clarity=0.2,
        stress_level=0.8,
    )
    # serotonin = 0.5 + 0.3*(0.2 - 0.8) = 0.32
    assert result.serotonin == pytest.approx(0.32)
    assert result.serotonin < 0.5
    # NE = 0.5 + 0.4*(0.9 + 0.4) = 1.02 -> clipped to 1.0
    assert result.norepinephrine == pytest.approx(1.0)


def test_negative_valence_lowers_dopamine():
    """Negative valence must reduce dopamine vs the positive-valence case."""
    low = estimate_neuromodulator_state(
        actual_valence=-0.5, actual_arousal=0.3, actual_clarity=0.5, stress_level=0.0
    )
    high = estimate_neuromodulator_state(
        actual_valence=0.5, actual_arousal=0.3, actual_clarity=0.5, stress_level=0.0
    )
    assert low.dopamine < high.dopamine


def test_extreme_negative_valence_clips_dopamine_lower_bound():
    """valence=-1.3, arousal=0 -> 0.5 + 0.4*(-1.3) = -0.02 -> clipped to 0.0."""
    result = estimate_neuromodulator_state(
        actual_valence=-1.3,
        actual_arousal=0.0,
        actual_clarity=0.5,
        stress_level=0.0,
    )
    assert result.dopamine == 0.0
    assert 0.0 <= result.dopamine <= 1.0


def test_zero_clarity_high_stress_clips_serotonin_lower_bound():
    """clarity=0, stress=2 -> 0.5 + 0.3*(-2) = -0.1 -> clipped to 0.0."""
    result = estimate_neuromodulator_state(
        actual_valence=0.0,
        actual_arousal=0.0,
        actual_clarity=0.0,
        stress_level=2.0,
    )
    assert result.serotonin == 0.0


def test_extreme_inputs_clip_all_upper_bounds():
    """Out-of-range high inputs must saturate every channel at 1.0."""
    result = estimate_neuromodulator_state(
        actual_valence=2.0,  # DA: 0.5 + 0.4*2.0 = 1.3 -> 1.0
        actual_arousal=0.0,
        actual_clarity=2.0,  # 5-HT: 0.5 + 0.3*2.0 = 1.1 -> 1.0
        stress_level=0.0,
    )
    assert result.dopamine == 1.0
    assert result.serotonin == 1.0

    ne_result = estimate_neuromodulator_state(
        actual_valence=0.0,
        actual_arousal=2.0,  # NE: 0.5 + 0.4*(2.0 + 1.0) = 1.7 -> 1.0
        actual_clarity=0.0,
        stress_level=2.0,
    )
    assert ne_result.norepinephrine == 1.0


def test_in_range_inputs_ne_clips_at_one():
    """Even fully in-range inputs can saturate NE: arousal=1, stress=1 -> 1.1."""
    result = estimate_neuromodulator_state(
        actual_valence=0.5,
        actual_arousal=1.0,
        actual_clarity=0.5,
        stress_level=1.0,
    )
    assert result.norepinephrine == 1.0


def test_zero_inputs_give_half_baseline():
    """All-zero inputs must yield the 0.5 baseline on every channel."""
    result = estimate_neuromodulator_state(
        actual_valence=0.0,
        actual_arousal=0.0,
        actual_clarity=0.0,
        stress_level=0.0,
    )
    assert result.serotonin == 0.5
    assert result.dopamine == 0.5
    assert result.norepinephrine == 0.5


def test_all_ones_in_range_expected_values():
    """v=a=c=s=1: 5-HT 0.5, DA 0.5+0.4*0.8=0.82, NE 0.5+0.4*1.5=1.1->1.0."""
    result = estimate_neuromodulator_state(
        actual_valence=1.0,
        actual_arousal=1.0,
        actual_clarity=1.0,
        stress_level=1.0,
    )
    assert result.serotonin == pytest.approx(0.5)
    assert result.dopamine == pytest.approx(0.82)
    assert result.norepinephrine == 1.0


# ============================================================================
# FUNCTION PROPERTIES (pure, deterministic, monotonic, typed)
# ============================================================================


def test_estimation_is_pure_and_deterministic():
    """Same inputs -> identical outputs; no hidden state between calls."""
    kwargs = dict(
        actual_valence=0.3, actual_arousal=0.6, actual_clarity=0.7, stress_level=0.4
    )
    first = estimate_neuromodulator_state(**kwargs)
    # Interleave an unrelated call, then repeat — result must not drift.
    estimate_neuromodulator_state(
        actual_valence=-1.0, actual_arousal=1.0, actual_clarity=0.0, stress_level=2.0
    )
    second = estimate_neuromodulator_state(**kwargs)
    assert first == second


def test_monotonic_in_clarity_for_serotonin():
    """Higher clarity (ceteris paribus) must raise serotonin only."""
    low = estimate_neuromodulator_state(
        actual_valence=0.2, actual_arousal=0.5, actual_clarity=0.2, stress_level=0.3
    )
    high = estimate_neuromodulator_state(
        actual_valence=0.2, actual_arousal=0.5, actual_clarity=0.8, stress_level=0.3
    )
    assert high.serotonin > low.serotonin
    assert high.dopamine == low.dopamine
    assert high.norepinephrine == low.norepinephrine


def test_monotonic_in_stress_anti_serotonin_pro_ne():
    """Higher stress (ceteris paribus) must lower serotonin and raise NE."""
    calm = estimate_neuromodulator_state(
        actual_valence=0.2, actual_arousal=0.4, actual_clarity=0.6, stress_level=0.1
    )
    stressed = estimate_neuromodulator_state(
        actual_valence=0.2, actual_arousal=0.4, actual_clarity=0.6, stress_level=0.9
    )
    assert stressed.serotonin < calm.serotonin
    assert stressed.norepinephrine > calm.norepinephrine


def test_returns_neuromodulator_state_with_bounded_float_fields():
    """Return type is NeuromodulatorState; all fields float within [0, 1]."""
    result = estimate_neuromodulator_state(
        actual_valence=-0.4, actual_arousal=1.2, actual_clarity=0.0, stress_level=0.5
    )
    assert isinstance(result, NeuromodulatorState)
    for value in (result.serotonin, result.dopamine, result.norepinephrine):
        assert isinstance(value, float)
        assert 0.0 <= value <= 1.0


# ============================================================================
# MEASUREMENT HELPERS (same module)
# ============================================================================


def test_measure_actual_valence_empty_signatures():
    """Empty signature list -> 0.0 valence baseline."""
    assert measure_actual_valence([]) == 0.0


def test_measure_actual_valence_averages_signatures():
    """Valence is the mean of signature valences."""
    sig1 = MagicMock()
    sig1.valence = 0.5
    sig2 = MagicMock()
    sig2.valence = -0.3
    sig3 = MagicMock()
    sig3.valence = 0.1
    assert measure_actual_valence([sig1, sig2, sig3]) == pytest.approx(0.3 / 3)


def test_measure_actual_arousal_from_stress():
    """Arousal = min(1.0, stress * 1.2), clipped."""
    assert measure_actual_arousal(0.0) == 0.0
    assert measure_actual_arousal(0.5) == pytest.approx(0.6)
    assert measure_actual_arousal(1.0) == 1.0
    assert measure_actual_arousal(2.0) == 1.0  # clipped


def test_measure_actual_clarity_default_and_attribute():
    """Clarity falls back to 0.7 baseline; uses last_coherence when present."""
    assert measure_actual_clarity(None) == 0.7

    apperception = MagicMock()
    apperception.last_coherence = 0.8
    assert measure_actual_clarity(apperception) == 0.8

    incomplete = MagicMock(spec=[])  # spec=[] -> no attributes at all
    assert measure_actual_clarity(incomplete) == 0.7


if __name__ == "__main__":
    pytest.main([__file__, "-v"])