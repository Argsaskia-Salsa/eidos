"""Unit tests for the embedded reward-model surgery heads.

Ported from coupling-architecture ``reward_model_surgery/heads/`` per
Captain Decision #1 (Option B — embed in predict-learn), card t_b4c611e5.
"""

from __future__ import annotations

import pytest
import torch

from predict_learn.reward_model.heads import (
    ConflictNavigationHead,
    SubjectivityHead,
    SubjectivityHeadV2,
    ViabilityHead,
)

BATCH = 4
SEQ = 8
HIDDEN = 32


@pytest.fixture
def seq_input() -> tuple[torch.Tensor, torch.Tensor]:
    """Random [B, seq, H] hidden states with an all-ones mask."""
    torch.manual_seed(7)
    hidden = torch.randn(BATCH, SEQ, HIDDEN)
    mask = torch.ones(BATCH, SEQ)
    return hidden, mask


class TestSubjectivityHead:
    """SubjectivityHead: valence [-1,1] (tanh), arousal/clarity [0,1] (sigmoid)."""

    @pytest.fixture
    def head(self) -> SubjectivityHead:
        torch.manual_seed(0)
        return SubjectivityHead(HIDDEN, dropout=0.0)

    def test_output_keys_and_shapes_2d(self, head: SubjectivityHead) -> None:
        hidden = torch.randn(BATCH, HIDDEN)
        out = head(hidden)
        assert set(out.keys()) == {"valence", "arousal", "clarity"}
        for value in out.values():
            assert value.shape == (BATCH, 1)

    def test_output_keys_and_shapes_3d_with_mask(
        self, head: SubjectivityHead, seq_input: tuple[torch.Tensor, torch.Tensor]
    ) -> None:
        hidden, mask = seq_input
        out = head(hidden, mask)
        for value in out.values():
            assert value.shape == (BATCH, 1)

    def test_activation_ranges(self, head: SubjectivityHead) -> None:
        out = head(torch.randn(BATCH, HIDDEN))
        assert bool((out["valence"].abs() <= 1.0).all())
        assert bool((out["arousal"] >= 0.0).all() and (out["arousal"] <= 1.0).all())
        assert bool((out["clarity"] >= 0.0).all() and (out["clarity"] <= 1.0).all())

    def test_masked_pooling_matches_manual_mean(
        self, head: SubjectivityHead, seq_input: tuple[torch.Tensor, torch.Tensor]
    ) -> None:
        hidden, mask = seq_input
        # Half the positions masked out per row; compare against manual pooling.
        mask2 = mask.clone()
        mask2[:, SEQ // 2 :] = 0.0
        out_masked = head(hidden, mask2)
        pooled = (hidden * mask2.unsqueeze(-1)).sum(dim=1) / mask2.sum(dim=1, keepdim=True).clamp(min=1)
        out_manual = head(pooled)
        for key in out_masked:
            assert torch.allclose(out_masked[key], out_manual[key], atol=1e-5)

    def test_loss_uses_present_targets(self, head: SubjectivityHead) -> None:
        out = head(torch.randn(BATCH, HIDDEN))
        targets = {
            "valence": torch.rand(BATCH, 1) * 2 - 1,
            "arousal": torch.rand(BATCH, 1),
        }
        loss = head.loss(out, targets)
        assert loss.shape == ()
        assert torch.isfinite(loss)
        # Missing 'clarity' target must not contribute.
        expected = torch.nn.functional.mse_loss(out["valence"], targets["valence"]) + torch.nn.functional.mse_loss(
            out["arousal"], targets["arousal"]
        )
        assert torch.allclose(loss, expected, atol=1e-6)

    def test_loss_weights(self, head: SubjectivityHead) -> None:
        out = head(torch.randn(BATCH, HIDDEN))
        targets = {"valence": torch.rand(BATCH, 1) * 2 - 1}
        unweighted = head.loss(out, targets)
        weighted = head.loss(out, targets, weights={"valence": 3.0})
        assert torch.allclose(weighted, unweighted * 3.0, atol=1e-6)


class TestSubjectivityHeadV2:
    """SubjectivityHeadV2: aleatoric uncertainty (mean + log-variance per dim)."""

    @pytest.fixture
    def head(self) -> SubjectivityHeadV2:
        torch.manual_seed(1)
        return SubjectivityHeadV2(HIDDEN, dropout=0.0)

    def test_output_keys_mean_and_logvar(self, head: SubjectivityHeadV2) -> None:
        out = head(torch.randn(BATCH, HIDDEN))
        assert set(out.keys()) == {
            "valence_mean",
            "valence_logvar",
            "arousal_mean",
            "arousal_logvar",
            "clarity_mean",
            "clarity_logvar",
        }
        for value in out.values():
            assert value.shape == (BATCH, 1)

    def test_mean_activation_ranges(self, head: SubjectivityHeadV2) -> None:
        out = head(torch.randn(BATCH, HIDDEN))
        assert bool((out["valence_mean"].abs() <= 1.0).all())
        assert bool((out["arousal_mean"] >= 0.0).all() and (out["arousal_mean"] <= 1.0).all())

    def test_nll_loss_finite_and_weighted(self, head: SubjectivityHeadV2) -> None:
        out = head(torch.randn(BATCH, HIDDEN))
        targets = {
            "valence": torch.rand(BATCH, 1) * 2 - 1,
            "arousal": torch.rand(BATCH, 1),
            "clarity": torch.rand(BATCH, 1),
        }
        loss = head.nll_loss(out, targets)
        assert torch.isfinite(loss)
        # Zero log-variance and perfect prediction -> NLL = 0.5 * logvar term only.
        perfect = {k: v for k, v in targets.items()}
        zero_lv = {k: torch.zeros_like(v) for k, v in out.items() if k.endswith("_logvar")}
        merged = dict(out)
        merged.update(zero_lv)
        # Replace means with targets to make mse = 0.
        for key in targets:
            merged[f"{key}_mean"] = targets[key].clamp(-1.0, 1.0)
        loss_zero = head.nll_loss(merged, perfect)
        assert torch.isclose(loss_zero, torch.tensor(0.0), atol=1e-6)


class TestConflictNavigationHead:
    """ConflictNavigationHead: synthesis quality/type/voice alignments."""

    @pytest.fixture
    def head(self) -> ConflictNavigationHead:
        torch.manual_seed(2)
        return ConflictNavigationHead(HIDDEN, dropout=0.0)

    def test_output_shapes_without_voice_states(self, head: ConflictNavigationHead) -> None:
        out = head(torch.randn(BATCH, HIDDEN))
        assert set(out.keys()) == {"synthesis_quality", "synthesis_type_logits"}
        assert out["synthesis_quality"].shape == (BATCH, 1)
        assert out["synthesis_type_logits"].shape == (BATCH, 4)
        assert bool((out["synthesis_quality"] >= 0.0).all() and (out["synthesis_quality"] <= 1.0).all())

    def test_voice_alignments_when_voice_states_given(self, head: ConflictNavigationHead) -> None:
        voices = torch.randn(BATCH, 5, HIDDEN)
        out = head(torch.randn(BATCH, HIDDEN), voices)
        assert "voice_alignments" in out
        assert out["voice_alignments"].shape == (BATCH, 5)
        assert bool((out["voice_alignments"] >= 0.0).all() and (out["voice_alignments"] <= 1.0).all())

    def test_loss_components_and_weights(self, head: ConflictNavigationHead) -> None:
        out = head(torch.randn(BATCH, HIDDEN), torch.randn(BATCH, 5, HIDDEN))
        targets = {
            "synthesis_quality": torch.rand(BATCH, 1),
            "synthesis_type": torch.randint(0, 4, (BATCH,)),
            "voice_alignments": torch.rand(BATCH, 5),
        }
        loss = head.loss(out, targets)
        assert torch.isfinite(loss)
        quality_loss = torch.nn.functional.mse_loss(out["synthesis_quality"], targets["synthesis_quality"])
        type_loss = torch.nn.functional.cross_entropy(out["synthesis_type_logits"], targets["synthesis_type"].long())
        align_loss = torch.nn.functional.binary_cross_entropy(out["voice_alignments"], targets["voice_alignments"])
        expected = quality_loss + type_loss + 0.5 * align_loss
        assert torch.allclose(loss, expected, atol=1e-6)

    def test_predict_type_labels(self, head: ConflictNavigationHead) -> None:
        logits = torch.tensor([[10.0, 0.0, 0.0, 0.0], [0.0, 0.0, 10.0, 0.0]])
        labels = head.predict_type(logits)
        assert labels == ["consensus", "arbitration"]
        assert all(label in head.synthesis_type_labels for label in labels)


class TestViabilityHead:
    """ViabilityHead: survival / risk factors / time-to-critical / class."""

    @pytest.fixture
    def head(self) -> ViabilityHead:
        torch.manual_seed(3)
        return ViabilityHead(HIDDEN, dropout=0.0)

    def test_risk_factor_catalog(self, head: ViabilityHead) -> None:
        assert head.RISK_FACTORS == [
            "formation_rate_collapse",
            "meaning_extraction_stall",
            "valence_collapse",
            "coherence_degradation",
            "stress_overload",
            "architectural_bankruptcy",
        ]

    def test_output_shapes_and_ranges(self, head: ViabilityHead) -> None:
        out = head(torch.randn(BATCH, HIDDEN))
        assert set(out.keys()) == {
            "survival_probability",
            "risk_factors",
            "time_to_critical_hours",
            "viability_logits",
        }
        assert out["survival_probability"].shape == (BATCH, 1)
        assert out["risk_factors"].shape == (BATCH, 6)
        assert out["time_to_critical_hours"].shape == (BATCH, 1)
        assert out["viability_logits"].shape == (BATCH, 3)
        assert bool((out["survival_probability"] >= 0.0).all() and (out["survival_probability"] <= 1.0).all())
        # Softplus activation -> strictly positive hours.
        assert bool((out["time_to_critical_hours"] > 0.0).all())

    def test_loss_components_and_weights(self, head: ViabilityHead) -> None:
        out = head(torch.randn(BATCH, HIDDEN))
        targets = {
            "survival_probability": torch.rand(BATCH, 1),
            "risk_factors": torch.randint(0, 2, (BATCH, 6)).float(),
            "time_to_critical_hours": torch.rand(BATCH, 1) * 168.0,
            "viability_class": torch.randint(0, 3, (BATCH,)),
        }
        loss = head.loss(out, targets)
        assert torch.isfinite(loss)
        expected = (
            torch.nn.functional.binary_cross_entropy(out["survival_probability"], targets["survival_probability"])
            + 0.5 * torch.nn.functional.binary_cross_entropy(out["risk_factors"], targets["risk_factors"])
            + 0.3 * torch.nn.functional.mse_loss(out["time_to_critical_hours"], targets["time_to_critical_hours"])
            + torch.nn.functional.cross_entropy(out["viability_logits"], targets["viability_class"].long())
        )
        assert torch.allclose(loss, expected, atol=1e-6)

    def test_predict_class_labels(self, head: ViabilityHead) -> None:
        logits = torch.tensor([[10.0, 0.0, 0.0], [0.0, 10.0, 0.0], [0.0, 0.0, 10.0]])
        assert head.predict_class(logits) == ["viable", "at_risk", "critical"]

    def test_get_risk_names_threshold(self, head: ViabilityHead) -> None:
        probs = torch.zeros(BATCH, 6)
        probs[0, 0] = 0.9  # formation_rate_collapse above threshold
        probs[1, 4] = 0.8  # stress_overload above threshold
        names = head.get_risk_names(probs, threshold=0.5)
        assert names[0] == ["formation_rate_collapse"]
        assert names[1] == ["stress_overload"]
        assert names[2] == []