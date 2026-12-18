"""Phase 7.7 — ExpectedFreeEnergy.select_coupling: affordance-candidate
G-minimization and blend-vector generation for ActivateStep (Epic 7.7).

Covers the 7.7.1/7.7.3 extension (new methods only — existing EFE behavior
is regression-gated by test_expected_free_energy.py):

* Candidate → predicted-outcome mapping (valence/arousal/clarity)
* G-minimization: lowest-G coupling chosen, ranked ascending, blend vector
  sums to ~1 and aggregates per coupling target
* Duck-typed affordance spaces: mapping, get_affordances object, plain
  sequence; fs_id resolution (explicit / dominant_fs_id / errors)
* Viability filtering (viable_only)
* Neuromodulator modulation: NE clarity flip, novelty squeeze, 5-HT
  widening, DA commitment, instance immutability, validation
* metadata["prediction_confidence"] per-candidate override
* Precision interaction, custom desired state, empty/fail-soft selection
* Integration with the real generative_types (importorskip)

Hand-computed reference values (default EFE: channel weights 1/3 each,
risk_weight = ambiguity_weight = 1, min_ambiguity = 0.1, no precision;
DEFAULT_DESIRED_STATE = valence 0.5 / arousal 0.3 / clarity 0.7;
prediction_confidence = 0.7, formation_rate = 1.0, novelty = 0.0):

X = ("ethical_A_O", vp=0.12, clarity_cost=0.40, effort=0.34)
    predicted: valence 0.56, arousal 0.34, clarity 0.60
    risk = (0.06 + 0.04 + 0.10)/3 = 0.0666667; ambiguity = 0.3/3 = 0.1
    G = 0.1666667
Y = ("tactical_A_W", vp=0.40, clarity_cost=0.28, effort=0.30)
    predicted: valence 0.70, arousal 0.30, clarity 0.72
    risk = (0.20 + 0.00 + 0.02)/3 = 0.0733333; ambiguity = 0.1
    G = 0.1733333
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest

from autonomy_core.expected_free_energy import (
    ExpectedFreeEnergy,
)

# Reference affordances (see module docstring for hand computations).
X_VP, X_CLARITY_COST, X_EFFORT = 0.12, 0.40, 0.34
Y_VP, Y_CLARITY_COST, Y_EFFORT = 0.40, 0.28, 0.30
X_G = 0.16666666666666666
Y_G = 0.17333333333333334


@dataclass
class FakeAffordance:
    """Duck-typed stand-in for generative_types.AffordanceVector."""

    coupling_target: str
    valence_potential: float
    clarity_cost: float
    effort_estimate: float
    spatial_weight: float = 0.5
    metadata: dict = field(default_factory=dict)
    _viable: bool = True

    def is_viable(self) -> bool:
        return self._viable


def make_x(**kwargs) -> FakeAffordance:
    return FakeAffordance(
        coupling_target="ethical_A_O",
        valence_potential=X_VP,
        clarity_cost=X_CLARITY_COST,
        effort_estimate=X_EFFORT,
        **kwargs,
    )


def make_y(**kwargs) -> FakeAffordance:
    return FakeAffordance(
        coupling_target="tactical_A_W",
        valence_potential=Y_VP,
        clarity_cost=Y_CLARITY_COST,
        effort_estimate=Y_EFFORT,
        **kwargs,
    )


class FakeSpace:
    """Duck-typed stand-in for generative_types.AffordanceSpace."""

    def __init__(self, fs_id: str, vectors: list, dominant: str | None = None):
        self._vectors = {fs_id: list(vectors)}
        self.dominant_fs_id = dominant if dominant is not None else fs_id

    def get_affordances(self, fs_id: str) -> list:
        return self._vectors.get(fs_id, [])


@pytest.fixture
def efe() -> ExpectedFreeEnergy:
    return ExpectedFreeEnergy()


# ======================================================================
# G-minimization + blend vector (7.7.1)
# ======================================================================


def test_select_coupling_picks_lowest_G(efe: ExpectedFreeEnergy) -> None:
    selection = efe.select_coupling([make_x(), make_y()])
    assert selection.chosen_coupling == "ethical_A_O"  # X: 0.1667 < Y: 0.1733
    assert selection.n_candidates == 2
    assert selection.ranked[0]["coupling"] == "ethical_A_O"
    assert selection.ranked[0]["G"] == pytest.approx(X_G)
    assert selection.ranked[1]["G"] == pytest.approx(Y_G)
    assert selection.ranked[0]["G"] <= selection.ranked[1]["G"]


def test_blend_vector_sums_to_one_and_ranks_ascending(
    efe: ExpectedFreeEnergy,
) -> None:
    selection = efe.select_coupling([make_x(), make_y()])
    assert sum(selection.blend_vector.values()) == pytest.approx(1.0)
    assert set(selection.blend_vector) == {"ethical_A_O", "tactical_A_W"}
    # softmax(-(G - G_min)/T) with T=1: X leads, Y trails by exp(-0.00667).
    assert selection.blend_vector["ethical_A_O"] == pytest.approx(0.5016672, abs=1e-6)
    assert selection.blend_vector["tactical_A_W"] == pytest.approx(0.4983328, abs=1e-6)
    assert selection.ranked[0]["weight"] == pytest.approx(
        selection.blend_vector["ethical_A_O"]
    )


def test_blend_vector_aggregates_shared_coupling_targets(
    efe: ExpectedFreeEnergy,
) -> None:
    # Two candidates on the same coupling target aggregate under one key.
    selection = efe.select_coupling([make_x(), make_x(), make_y()])
    assert selection.n_candidates == 3
    assert sum(selection.blend_vector.values()) == pytest.approx(1.0)
    assert set(selection.blend_vector) == {"ethical_A_O", "tactical_A_W"}
    assert selection.blend_vector["ethical_A_O"] > selection.blend_vector["tactical_A_W"]


def test_single_candidate_gets_full_weight(efe: ExpectedFreeEnergy) -> None:
    selection = efe.select_coupling([make_y()])
    assert selection.chosen_coupling == "tactical_A_W"
    assert selection.blend_vector == {"tactical_A_W": 1.0}
    assert selection.ranked[0]["weight"] == pytest.approx(1.0)


def test_predicted_outcome_mapping(efe: ExpectedFreeEnergy) -> None:
    selection = efe.select_coupling([make_x()])
    predicted = selection.ranked[0]["predicted_outcome"]
    assert predicted == pytest.approx({"valence": 0.56, "arousal": 0.34, "clarity": 0.60})
    # Breakdown contract: G = pragmatic + epistemic.
    breakdown = selection.breakdown
    assert breakdown is not None
    assert breakdown.G == pytest.approx(breakdown.pragmatic_value + breakdown.epistemic_value)
    assert breakdown.risk == pytest.approx(X_G - 0.1)


def test_breakdown_attached_and_selection_to_dict(
    efe: ExpectedFreeEnergy,
) -> None:
    selection = efe.select_coupling([make_x(), make_y()])
    assert selection.breakdown is not None
    payload = selection.to_dict()
    assert payload["chosen_coupling"] == "ethical_A_O"
    assert payload["n_candidates"] == 2
    assert payload["breakdown"]["G"] == pytest.approx(X_G)
    # Object references stripped from the ranked payload.
    assert all("affordance" not in entry for entry in payload["ranked"])
    assert all("breakdown" not in entry for entry in payload["ranked"])


def test_temperature_sharpens_selection(efe: ExpectedFreeEnergy) -> None:
    sharp = efe.select_coupling([make_x(), make_y()], temperature=0.01)
    flat = efe.select_coupling([make_x(), make_y()], temperature=100.0)
    assert sharp.blend_vector["ethical_A_O"] > flat.blend_vector["ethical_A_O"]
    assert sum(sharp.blend_vector.values()) == pytest.approx(1.0)
    assert sum(flat.blend_vector.values()) == pytest.approx(1.0)


def test_custom_desired_state_reorders(efe: ExpectedFreeEnergy) -> None:
    # Y is a perfect match for this acceptor state → risk 0.
    desired = {"valence": 0.70, "arousal": 0.30, "clarity": 0.72}
    selection = efe.select_coupling([make_x(), make_y()], desired_state=desired)
    assert selection.chosen_coupling == "tactical_A_W"
    assert selection.ranked[0]["risk"] == pytest.approx(0.0)
    assert selection.ranked[0]["G"] == pytest.approx(0.1)  # ambiguity floor only


# ======================================================================
# Duck-typed affordance spaces + fs_id resolution (7.7.3 contract)
# ======================================================================


def test_mapping_space_requires_fs_id(efe: ExpectedFreeEnergy) -> None:
    with pytest.raises(ValueError, match="fs_id is required"):
        efe.select_coupling({"fs_a": [make_x()]})


def test_mapping_space_unknown_fs_id(efe: ExpectedFreeEnergy) -> None:
    with pytest.raises(ValueError, match="no entry for fs_id"):
        efe.select_coupling({"fs_a": [make_x()]}, fs_id="fs_b")


def test_mapping_space_selects_entry(efe: ExpectedFreeEnergy) -> None:
    selection = efe.select_coupling({"fs_a": [make_x(), make_y()]}, fs_id="fs_a")
    assert selection.chosen_coupling == "ethical_A_O"


def test_object_space_uses_dominant_fs_id(efe: ExpectedFreeEnergy) -> None:
    space = FakeSpace("fs_x", [make_x(), make_y()])
    selection = efe.select_coupling(space)  # fs_id=None → dominant_fs_id
    assert selection.chosen_coupling == "ethical_A_O"
    explicit = efe.select_coupling(space, fs_id="fs_x")
    assert explicit.chosen_coupling == "ethical_A_O"


def test_object_space_without_dominant_requires_fs_id(
    efe: ExpectedFreeEnergy,
) -> None:
    space = SimpleNamespace(get_affordances=lambda fid: [make_x()])
    with pytest.raises(ValueError, match="dominant_fs_id"):
        efe.select_coupling(space)
    ok = efe.select_coupling(space, fs_id="any")
    assert ok.chosen_coupling == "ethical_A_O"


def test_sequence_space_without_fs_id(efe: ExpectedFreeEnergy) -> None:
    selection = efe.select_coupling([make_y(), make_x()])
    assert selection.chosen_coupling == "ethical_A_O"


def test_empty_fs_id_normalizes_to_dominant(efe: ExpectedFreeEnergy) -> None:
    # ActivateStep passes rhythmic_state.current_fs_id, which may be "" —
    # empty/whitespace fs_id must resolve via dominant_fs_id, not literal key.
    space = FakeSpace("fs_x", [make_x(), make_y()])
    for empty in ("", "   ", None):
        selection = efe.select_coupling(space, fs_id=empty)
        assert selection.chosen_coupling == "ethical_A_O", f"failed for fs_id={empty!r}"


def test_unusable_space_raises(efe: ExpectedFreeEnergy) -> None:
    with pytest.raises(ValueError, match="affordance_space must be"):
        efe.select_coupling(42)


def test_empty_candidates_fail_soft(efe: ExpectedFreeEnergy) -> None:
    selection = efe.select_coupling([])
    assert selection.chosen_coupling is None
    assert selection.chosen_affordance is None
    assert selection.blend_vector == {}
    assert selection.ranked == []
    assert selection.n_candidates == 0
    assert selection.breakdown is None

    empty_mapping = efe.select_coupling({"fs_a": []}, fs_id="fs_a")
    assert empty_mapping.chosen_coupling is None


def test_viability_filtering(efe: ExpectedFreeEnergy) -> None:
    dead_x = make_x(_viable=False)
    selection = efe.select_coupling([dead_x, make_y()], viable_only=True)
    assert selection.n_candidates == 1
    assert selection.chosen_coupling == "tactical_A_W"

    both = efe.select_coupling([dead_x, make_y()], viable_only=False)
    assert both.n_candidates == 2
    assert both.chosen_coupling == "ethical_A_O"  # X wins on G when unfiltered


# ======================================================================
# Candidate validation
# ======================================================================


def test_candidate_missing_coupling_target(efe: ExpectedFreeEnergy) -> None:
    with pytest.raises(ValueError, match="coupling_target"):
        efe.select_coupling([object()])


def test_candidate_empty_coupling_target(efe: ExpectedFreeEnergy) -> None:
    bad = FakeAffordance(
        coupling_target="", valence_potential=0.1, clarity_cost=0.1, effort_estimate=0.1
    )
    with pytest.raises(ValueError, match="coupling_target"):
        efe.select_coupling([bad])


def test_candidate_non_numeric_field(efe: ExpectedFreeEnergy) -> None:
    bad = FakeAffordance(
        coupling_target="ethical_A_O",
        valence_potential="high",  # type: ignore[arg-type]
        clarity_cost=0.1,
        effort_estimate=0.1,
    )
    with pytest.raises(ValueError, match="valence_potential must be numeric"):
        efe.select_coupling([bad])


def test_invalid_scalar_arguments(efe: ExpectedFreeEnergy) -> None:
    with pytest.raises(ValueError, match="temperature"):
        efe.select_coupling([make_x()], temperature=0.0)
    with pytest.raises(ValueError, match="temperature"):
        efe.select_coupling([make_x()], temperature=-1.0)
    with pytest.raises(ValueError, match="prediction_confidence"):
        efe.select_coupling([make_x()], prediction_confidence="0.7")
    with pytest.raises(ValueError, match="desired_state"):
        efe.select_coupling([make_x()], desired_state={"valence": "x"})


# ======================================================================
# Neuromodulator modulation (state-driven weights — design decision A)
# ======================================================================


def test_no_neuromodulator_uses_static_weights(
    efe: ExpectedFreeEnergy,
) -> None:
    baseline = efe.select_coupling([make_x(), make_y()])
    neutral = efe.select_coupling(
        [make_x(), make_y()],
        neuromodulator={"serotonin": 0.5, "dopamine": 0.5, "norepinephrine": 0.5},
    )
    assert neutral.ranked[0]["G"] == pytest.approx(baseline.ranked[0]["G"])
    assert neutral.chosen_coupling == baseline.chosen_coupling


def test_ne_above_baseline_flips_toward_clarity(
    efe: ExpectedFreeEnergy,
) -> None:
    # Baseline: X wins (0.1667 < 0.1733). High NE boosts the clarity channel
    # weight (1/3 → 1/2), where Y's clarity error (0.02) beats X's (0.10).
    baseline = efe.select_coupling([make_x(), make_y()])
    assert baseline.chosen_coupling == "ethical_A_O"

    high_ne = efe.select_coupling(
        [make_x(), make_y()],
        neuromodulator={"norepinephrine": 1.0},
    )
    assert high_ne.chosen_coupling == "tactical_A_W"
    # X risk under NE: (1/3)(0.06) + (1/3)(0.04) + (1/2)(0.10) = 0.0833333.
    assert high_ne.ranked[0]["risk"] == pytest.approx(0.07666666666666666)  # Y
    assert high_ne.ranked[1]["risk"] == pytest.approx(0.08333333333333333)  # X


def test_ne_novelty_squeeze_changes_ambiguity(
    efe: ExpectedFreeEnergy,
) -> None:
    # novelty=0.5, NE=1.0: novelty weight (1/3)*(1-0.5) = 1/6.
    # ambiguity = (1/3)(0.3) + (1/6)(0.5) = 0.1833333 (vs 0.2666667 baseline).
    selection = efe.select_coupling(
        [make_x()],
        neuromodulator={"norepinephrine": 1.0},
        novelty=0.5,
    )
    assert selection.ranked[0]["ambiguity"] == pytest.approx(0.18333333333333332)
    # clarity weight also boosted: X risk = 0.0833333.
    assert selection.ranked[0]["G"] == pytest.approx(0.26666666666666666)


def test_serotonin_widens_exploration(efe: ExpectedFreeEnergy) -> None:
    # 5-HT=1.0 (deviation +0.5): novelty weight (1/3)·1.5 = 0.5; novelty=0.5 →
    # ambiguity = (1/3)(0.3) + (0.5)(0.5) = 0.35.
    selection = efe.select_coupling(
        [make_x()],
        neuromodulator={"serotonin": 1.0},
        novelty=0.5,
    )
    assert selection.ranked[0]["ambiguity"] == pytest.approx(0.35)


def test_dopamine_sharpens_risk_commitment(efe: ExpectedFreeEnergy) -> None:
    # DA=1.0: risk_weight 1 → 1.5; G = 1.5·0.0666667 + 0.1 = 0.2.
    selection = efe.select_coupling(
        [make_x()], neuromodulator={"dopamine": 1.0}
    )
    assert selection.ranked[0]["G"] == pytest.approx(0.2)


def test_neuromodulator_object_attributes(efe: ExpectedFreeEnergy) -> None:
    levels = SimpleNamespace(serotonin=0.5, dopamine=0.5, norepinephrine=1.0)
    selection = efe.select_coupling([make_x(), make_y()], neuromodulator=levels)
    assert selection.chosen_coupling == "tactical_A_W"


def test_neuromodulator_levels_clipped(efe: ExpectedFreeEnergy) -> None:
    over = efe.select_coupling([make_x(), make_y()], neuromodulator={"norepinephrine": 5.0})
    clipped = efe.select_coupling([make_x(), make_y()], neuromodulator={"norepinephrine": 1.0})
    assert over.ranked[0]["G"] == pytest.approx(clipped.ranked[0]["G"])


def test_attributeless_object_is_neutral(efe: ExpectedFreeEnergy) -> None:
    baseline = efe.select_coupling([make_x(), make_y()])
    neutral = efe.select_coupling([make_x(), make_y()], neuromodulator=SimpleNamespace())
    assert neutral.ranked[0]["G"] == pytest.approx(baseline.ranked[0]["G"])


def test_instance_state_never_mutated(efe: ExpectedFreeEnergy) -> None:
    efe.select_coupling(
        [make_x(), make_y()],
        neuromodulator={"serotonin": 1.0, "dopamine": 1.0, "norepinephrine": 1.0},
    )
    # Static configuration untouched (diff-based AC: no behavior change).
    assert efe.channel_weights == pytest.approx(
        {"valence": 1 / 3, "arousal": 1 / 3, "clarity": 1 / 3}
    )
    assert efe.ambiguity_weights == pytest.approx(
        {"confidence": 1 / 3, "formation": 1 / 3, "novelty": 1 / 3}
    )
    assert efe.risk_weight == pytest.approx(1.0)
    # And a follow-up static call still uses the static weights.
    after = efe.select_coupling([make_x(), make_y()])
    assert after.chosen_coupling == "ethical_A_O"


def test_invalid_neuromodulator_value(efe: ExpectedFreeEnergy) -> None:
    with pytest.raises(ValueError, match=r"neuromodulator\.norepinephrine"):
        efe.select_coupling([make_x()], neuromodulator={"norepinephrine": "high"})


# ======================================================================
# Per-candidate confidence override + precision interaction
# ======================================================================


def test_metadata_confidence_override(efe: ExpectedFreeEnergy) -> None:
    # formation_rate=0.5 → ambiguity baseline (1/3)(0.3 + 0.5) = 0.2666667.
    # X overrides confidence to 0.99 → (1/3)(0.01 + 0.5) = 0.17.
    x_confident = make_x(metadata={"prediction_confidence": 0.99})
    selection = efe.select_coupling(
        [x_confident, make_y()], formation_rate=0.5
    )
    assert selection.chosen_coupling == "ethical_A_O"
    assert selection.ranked[0]["G"] == pytest.approx(0.23666666666666667)
    assert selection.ranked[1]["G"] == pytest.approx(0.34)


def test_precision_modulates_candidate_G(efe: ExpectedFreeEnergy) -> None:
    # clarity precision 2.0: X risk = 0.1 → G 0.2; Y risk = 0.08 → G 0.18.
    # Precision alone flips the baseline ordering to Y.
    efe.set_precision("clarity", 2.0)
    selection = efe.select_coupling([make_x(), make_y()])
    assert selection.chosen_coupling == "tactical_A_W"
    assert selection.ranked[0]["G"] == pytest.approx(0.18)
    assert selection.ranked[1]["G"] == pytest.approx(0.2)


# ======================================================================
# Integration with the real generative_types (Epic 7.1 port)
# ======================================================================


def test_select_coupling_real_affordance_space() -> None:
    gt = pytest.importorskip("autonomy_core.generative_types")
    efe = ExpectedFreeEnergy()
    space = gt.AffordanceSpace(dominant_fs_id="fs_test")
    space.add_affordance(
        "fs_test",
        gt.AffordanceVector(
            action_type="recover",
            coupling_target="ethical_A_O",
            valence_potential=0.4,
            clarity_cost=0.2,
            effort_estimate=0.3,
            spatial_weight=0.8,
            source_memory=gt.MemoryLayer.OPERON,
            fs_id="fs_test",
        ),
    )
    space.add_affordance(
        "fs_test",
        gt.AffordanceVector(
            action_type="guard",
            coupling_target="tactical_A_W",
            valence_potential=0.1,
            clarity_cost=0.1,
            effort_estimate=0.2,
            spatial_weight=0.6,
            source_memory=gt.MemoryLayer.FUNCOR,
            fs_id="fs_test",
        ),
    )
    # Non-viable candidate (effort above the viability ceiling).
    space.add_affordance(
        "fs_test",
        gt.AffordanceVector(
            action_type="desperate",
            coupling_target="strategic_A_W",
            valence_potential=0.9,
            clarity_cost=0.9,
            effort_estimate=0.9,
            spatial_weight=0.9,
            source_memory=gt.MemoryLayer.HOLON,
            fs_id="fs_test",
        ),
    )

    selection = efe.select_coupling(space)  # dominant_fs_id resolution
    assert selection.n_candidates == 2  # desperate filtered by is_viable()
    # recover: risk = (0.2 + 0.0 + 0.1)/3 = 0.1 → G 0.2 (guard: 0.2167).
    assert selection.chosen_coupling == "ethical_A_O"
    assert selection.ranked[0]["G"] == pytest.approx(0.2)
    assert sum(selection.blend_vector.values()) == pytest.approx(1.0)

    unfiltered = efe.select_coupling(space, viable_only=False)
    assert unfiltered.n_candidates == 3


def test_select_coupling_real_neuromodulator_state() -> None:
    gt = pytest.importorskip("autonomy_core.generative_types")
    from eidos_shared.types import NeuromodulatorState

    efe = ExpectedFreeEnergy()
    space = gt.AffordanceSpace(dominant_fs_id="fs_test")
    space.add_affordance(
        "fs_test",
        gt.AffordanceVector(
            action_type="recover",
            coupling_target="ethical_A_O",
            valence_potential=0.4,
            clarity_cost=0.2,
            effort_estimate=0.3,
            spatial_weight=0.8,
            source_memory=gt.MemoryLayer.OPERON,
            fs_id="fs_test",
        ),
    )
    selection = efe.select_coupling(
        space, neuromodulator=NeuromodulatorState(norepinephrine=0.9)
    )
    assert selection.chosen_coupling == "ethical_A_O"
    assert selection.blend_vector == {"ethical_A_O": 1.0}
