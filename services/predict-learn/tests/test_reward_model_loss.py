"""Unit tests for the embedded reward-model multi-task loss and gradient surgery.

Ported from coupling-architecture ``reward_model_surgery/multitask_loss.py``
per Captain Decision #1 (Option B — embed in predict-learn), card t_b4c611e5.
"""

from __future__ import annotations

import torch

from predict_learn.reward_model.multitask_loss import GradientSurgeryLoss, MultiTaskLoss


class TestMultiTaskLoss:
    """L_total = L_rm + λ1*L_subj + λ2*L_conflict + λ3*L_viability."""

    def test_default_lambda_combination(self) -> None:
        loss_fn = MultiTaskLoss()
        base = torch.tensor(1.0)
        subj = torch.tensor(0.5)
        conflict = torch.tensor(0.3)
        viability = torch.tensor(0.2)
        total = loss_fn(base, subj, conflict, viability)
        # Defaults: λ_subj=0.3, λ_conflict=0.2, λ_viability=0.2
        expected = 1.0 + 0.3 * 0.5 + 0.2 * 0.3 + 0.2 * 0.2
        assert torch.allclose(total, torch.tensor(expected), atol=1e-6)

    def test_custom_lambdas(self) -> None:
        loss_fn = MultiTaskLoss(lambda_subj=1.0, lambda_conflict=2.0, lambda_viability=0.5)
        base = torch.tensor(0.0)
        subj = torch.tensor(1.0)
        conflict = torch.tensor(1.0)
        viability = torch.tensor(1.0)
        total = loss_fn(base, subj, conflict, viability)
        assert torch.allclose(total, torch.tensor(3.5), atol=1e-6)

    def test_missing_components_treated_as_zero(self) -> None:
        loss_fn = MultiTaskLoss()
        base = torch.tensor(2.0)
        assert torch.allclose(loss_fn(base), torch.tensor(2.0), atol=1e-6)
        assert torch.allclose(loss_fn(base, subj_loss=torch.tensor(1.0)), torch.tensor(2.3), atol=1e-6)
        assert torch.allclose(
            loss_fn(base, viability_loss=torch.tensor(1.0)), torch.tensor(2.2), atol=1e-6
        )

    def test_component_losses_breakdown(self) -> None:
        loss_fn = MultiTaskLoss(lambda_subj=0.3, lambda_conflict=0.2, lambda_viability=0.2)
        base = torch.tensor(1.0)
        subj = torch.tensor(0.5)
        components = loss_fn.get_component_losses(base, subj_loss=subj)
        assert set(components.keys()) == {
            "base_loss",
            "subj_loss",
            "conflict_loss",
            "viability_loss",
            "total_loss",
        }
        assert torch.allclose(components["base_loss"], base)
        assert torch.allclose(components["subj_loss"], subj)
        # Absent components reported as zero tensors.
        assert torch.allclose(components["conflict_loss"], torch.tensor(0.0))
        assert torch.allclose(components["viability_loss"], torch.tensor(0.0))
        assert torch.allclose(components["total_loss"], loss_fn(base, subj_loss=subj))

    def test_gradients_flow_through_weighted_sum(self) -> None:
        loss_fn = MultiTaskLoss()
        p = torch.nn.Parameter(torch.tensor(1.0))
        base = p * 1.0
        subj = p * 2.0
        total = loss_fn(base, subj_loss=subj)
        total.backward()
        # d(total)/dp = 1.0 + 0.3 * 2.0
        assert torch.allclose(p.grad, torch.tensor(1.6), atol=1e-6)


class TestGradientSurgeryLoss:
    """PCGrad-style projection of conflicting gradients (Yu et al., 2020)."""

    def _make(self, coeff_a: float, coeff_b: float) -> tuple[GradientSurgeryLoss, torch.nn.Parameter]:
        dummy = torch.nn.Linear(1, 1)
        surgery = GradientSurgeryLoss(dummy)
        param = torch.nn.Parameter(torch.tensor(0.5))
        return surgery, param

    def test_conflicting_gradients_projected_orthogonal(self) -> None:
        surgery, param = self._make(1.0, -1.0)
        # grad(loss_a)/dp = 1.0, grad(loss_b)/dp = -1.0 -> dot < 0 (conflict).
        loss_a = param * 1.0
        loss_b = param * -1.0
        grads = surgery.pcgrad_step([loss_a, loss_b], [param])
        ga, gb = grads[0][0], grads[1][0]
        assert ga is not None and gb is not None
        # First gradient untouched; conflicting one projected to zero dot product.
        assert torch.allclose(ga, torch.tensor(1.0), atol=1e-6)
        assert abs(float((ga * gb).sum())) < 1e-5

    def test_non_conflicting_gradients_unchanged(self) -> None:
        surgery, param = self._make(1.0, 2.0)
        loss_a = param * 1.0
        loss_b = param * 2.0
        grads = surgery.pcgrad_step([loss_a, loss_b], [param])
        ga, gb = grads[0][0], grads[1][0]
        assert torch.allclose(ga, torch.tensor(1.0), atol=1e-6)
        assert torch.allclose(gb, torch.tensor(2.0), atol=1e-6)

    def test_unused_parameters_return_none(self) -> None:
        surgery, param = self._make(1.0, 1.0)
        other = torch.nn.Parameter(torch.tensor(1.0))
        loss_a = param * 1.0
        grads = surgery.pcgrad_step([loss_a], [other])
        assert grads[0][0] is None