"""Complete surgery reward model: base encoder + three custom heads.

Ported from coupling-architecture ``reward_model_surgery/train.py``
(Phase 1.6). The training/evaluation CLI lives in
``predict_learn.reward_model.train``; this module holds the model and the
synthetic dataset used for offline head validation.
"""

from __future__ import annotations

import torch
import torch.nn as nn
from torch.utils.data import Dataset

from predict_learn.reward_model.heads import (
    ConflictNavigationHead,
    SubjectivityHead,
    SubjectivityHeadV2,
    ViabilityHead,
)
from predict_learn.reward_model.multitask_loss import MultiTaskLoss


class SyntheticDataset(Dataset):
    """Synthetic dataset for testing heads without a real base model.

    Each item is a random hidden-state sequence plus synthetic multi-head
    targets covering all three surgery heads.
    """

    def __init__(self, size: int = 1000, hidden_size: int = 768, seq_len: int = 128):
        self.size = size
        self.hidden_size = hidden_size
        self.seq_len = seq_len

    def __len__(self) -> int:
        return self.size

    def __getitem__(self, idx: int):
        # Random hidden states
        hidden = torch.randn(self.seq_len, self.hidden_size)
        mask = torch.ones(self.seq_len)

        # Synthetic targets. Class targets (synthesis_type, viability_class) are
        # 0-dim scalars so DataLoader batching yields 1-D [batch] class indices
        # as cross_entropy requires. (Source bug fix: the source used (1,)
        # tensors that batched to [batch, 1] and crashed cross_entropy.)
        targets = {
            # Subjectivity
            "valence": torch.rand(1) * 2 - 1,  # [-1, 1]
            "arousal": torch.rand(1),  # [0, 1]
            "clarity": torch.rand(1),  # [0, 1]
            # Conflict navigation
            "synthesis_quality": torch.rand(1),
            "synthesis_type": torch.randint(0, 4, ()),
            "voice_alignments": torch.rand(5),
            # Viability
            "survival_probability": torch.rand(1),
            "risk_factors": torch.randint(0, 2, (6,)).float(),
            "time_to_critical_hours": torch.rand(1) * 168,
            "viability_class": torch.randint(0, 3, ()),
        }

        return hidden, mask, targets


class RewardModelSurgery(nn.Module):
    """Complete reward model with the three custom surgery heads.

    Replaces UserSatisfactionHead (RLHF proxy gaming) with:
    - SubjectivityHead (valence/arousal/clarity; V2 variant adds aleatoric
      uncertainty)
    - ConflictNavigationHead (synthesis quality/type/alignment)
    - ViabilityHead (survival/risk/time/class)

    The ``base_model_name`` argument is kept for API compatibility with the
    source pipeline; the embedded model uses a trainable projection encoder in
    place of a frozen base LM (no transformer weights are loaded here — see
    ``predict_learn.reward_model.runtime`` for the frozen-base-LM variant).
    """

    def __init__(
        self,
        base_model_name: str = "nvidia/nemotron-3-ultra-550b-a55b:free",
        hidden_size: int = 768,
        use_v2_subjectivity: bool = False,
    ):
        super().__init__()

        self.hidden_size = hidden_size

        # Base encoder placeholder (production would load an actual base model;
        # see runtime.RewardBackbone for the frozen-base-LM architecture).
        self.base_encoder = nn.Sequential(
            nn.Linear(hidden_size, hidden_size),
            nn.LayerNorm(hidden_size),
            nn.GELU(),
            nn.Linear(hidden_size, hidden_size),
        )

        # Custom heads
        if use_v2_subjectivity:
            self.subjectivity_head: nn.Module = SubjectivityHeadV2(hidden_size)
        else:
            self.subjectivity_head = SubjectivityHead(hidden_size)

        self.conflict_head = ConflictNavigationHead(hidden_size)
        self.viability_head = ViabilityHead(hidden_size)

        # Multi-task loss
        self.loss_fn = MultiTaskLoss(
            lambda_subj=0.3,
            lambda_conflict=0.2,
            lambda_viability=0.2,
        )

    def forward(
        self,
        hidden_states: torch.Tensor,
        attention_mask: torch.Tensor | None = None,
    ) -> dict[str, torch.Tensor]:
        """Forward pass through the base encoder + all heads.

        Args:
            hidden_states: ``[batch, seq_len, hidden_size]`` (or
                ``[batch, hidden_size]``) encoded states.
            attention_mask: optional ``[batch, seq_len]`` mask.

        Returns:
            Dict with ``encoded`` (full sequence encoding, ONNX contract) plus
            per-head output dicts (``subjectivity``, ``conflict``,
            ``viability``), each predicting per-sample.

        Deviation from source (bug fix): the source passed the 3-D encoded
        states straight to the conflict/viability heads, producing
        per-position outputs that broadcast-mismatched batched scalar targets
        (PyTorch MSE/CE broadcast warning). Here the encoded sequence is
        mask-aware mean-pooled before those heads so every head predicts
        per-sample; ``encoded`` itself is returned unpooled for the ONNX
        contract.
        """
        encoded = self.base_encoder(hidden_states)

        # Mask-aware mean pooling over the sequence dimension (per-sample heads).
        if encoded.dim() == 3:
            if attention_mask is not None:
                mask = attention_mask.unsqueeze(-1).float()
                pooled = (encoded * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1)
            else:
                pooled = encoded.mean(dim=1)
        else:
            pooled = encoded

        subj_out = self.subjectivity_head(pooled)
        conflict_out = self.conflict_head(pooled)
        viability_out = self.viability_head(pooled)

        return {
            "encoded": encoded,
            "subjectivity": subj_out,
            "conflict": conflict_out,
            "viability": viability_out,
        }

    def compute_loss(
        self,
        outputs: dict[str, torch.Tensor],
        targets: dict[str, torch.Tensor],
    ) -> tuple[torch.Tensor, dict[str, torch.Tensor]]:
        """Compute the weighted multi-task loss and its component breakdown."""
        subj_loss = self.subjectivity_head.loss(outputs["subjectivity"], targets)
        conflict_loss = self.conflict_head.loss(outputs["conflict"], targets)
        viability_loss = self.viability_head.loss(outputs["viability"], targets)

        # Combined loss (base loss = 0 for synthetic offline validation)
        base_loss = torch.tensor(0.0)
        total_loss = self.loss_fn(
            base_loss=base_loss,
            subj_loss=subj_loss,
            conflict_loss=conflict_loss,
            viability_loss=viability_loss,
        )

        components = self.loss_fn.get_component_losses(
            base_loss=base_loss,
            subj_loss=subj_loss,
            conflict_loss=conflict_loss,
            viability_loss=viability_loss,
        )

        return total_loss, components