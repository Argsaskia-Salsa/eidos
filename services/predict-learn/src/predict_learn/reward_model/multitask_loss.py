"""Multi-task loss + PCGrad gradient surgery for the reward model.

Ported from coupling-architecture ``reward_model_surgery/multitask_loss.py``
(Phase 1.6).
"""

from __future__ import annotations

import torch
import torch.nn as nn


class MultiTaskLoss(nn.Module):
    """Combines losses from all three custom heads plus the base reward loss.

    ``L_total = L_rm + λ1*L_subj + λ2*L_conflict + λ3*L_viability``

    Where:
    - L_rm: base reward model loss (e.g., Bradley-Terry, DPO) — required
    - L_subj: SubjectivityHead loss (valence/arousal/clarity)
    - L_conflict: ConflictNavigationHead loss (quality/type/alignments)
    - L_viability: ViabilityHead loss (survival/risk/time/class)

    Missing component losses are treated as zero.
    """

    def __init__(
        self,
        lambda_subj: float = 0.3,
        lambda_conflict: float = 0.2,
        lambda_viability: float = 0.2,
    ):
        super().__init__()
        self.lambda_subj = lambda_subj
        self.lambda_conflict = lambda_conflict
        self.lambda_viability = lambda_viability

    def forward(
        self,
        base_loss: torch.Tensor,
        subj_loss: torch.Tensor | None = None,
        conflict_loss: torch.Tensor | None = None,
        viability_loss: torch.Tensor | None = None,
    ) -> torch.Tensor:
        """Combine all losses with weighting."""
        total = base_loss

        if subj_loss is not None:
            total = total + self.lambda_subj * subj_loss

        if conflict_loss is not None:
            total = total + self.lambda_conflict * conflict_loss

        if viability_loss is not None:
            total = total + self.lambda_viability * viability_loss

        return total

    def get_component_losses(
        self,
        base_loss: torch.Tensor,
        subj_loss: torch.Tensor | None = None,
        conflict_loss: torch.Tensor | None = None,
        viability_loss: torch.Tensor | None = None,
    ) -> dict[str, torch.Tensor]:
        """Return individual component losses for logging (absent -> zero)."""
        return {
            "base_loss": base_loss,
            "subj_loss": subj_loss if subj_loss is not None else torch.tensor(0.0),
            "conflict_loss": conflict_loss if conflict_loss is not None else torch.tensor(0.0),
            "viability_loss": viability_loss if viability_loss is not None else torch.tensor(0.0),
            "total_loss": self.forward(base_loss, subj_loss, conflict_loss, viability_loss),
        }


class GradientSurgeryLoss(nn.Module):
    """PCGrad-style gradient surgery to prevent conflicting gradients.

    Projects conflicting task gradients to be (approximately) orthogonal
    (Yu et al., 2020, "Gradient Surgery for Multi-Task Learning"). When the
    dot product of two task gradients over shared parameters is negative, the
    later gradient is projected away from the earlier one.
    """

    def __init__(self, base_model: nn.Module):
        super().__init__()
        self.base_model = base_model

    def pcgrad_step(
        self,
        losses: list[torch.Tensor],
        shared_params: list[nn.Parameter],
    ) -> list[tuple[torch.Tensor | None, ...]]:
        """Apply PCGrad to a list of task losses.

        Args:
            losses: scalar loss for each task.
            shared_params: parameters shared across tasks.

        Returns:
            Per-task gradient tuples (``None`` entries where unused), with
            conflicting gradients projected in place.
        """
        grads: list[tuple[torch.Tensor | None, ...]] = []
        for loss in losses:
            grad = torch.autograd.grad(
                loss, shared_params, retain_graph=True, allow_unused=True
            )
            grads.append(grad)

        # PCGrad: project conflicting gradients
        for i in range(len(grads)):
            for j in range(i + 1, len(grads)):
                for gi, gj in zip(grads[i], grads[j]):
                    if gi is not None and gj is not None:
                        dot = (gi * gj).sum()
                        if dot < 0:
                            # Project gj away from gi
                            gj.data = gj - (dot / (gi.norm() ** 2 + 1e-8)) * gi

        return grads