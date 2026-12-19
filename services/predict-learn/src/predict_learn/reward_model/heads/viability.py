"""Viability head — predicts survival probability and risk under load.

Ported from coupling-architecture
``reward_model_surgery/heads/viability_head.py`` (Phase 1.6).
"""

from __future__ import annotations

import torch
import torch.nn as nn


class ViabilityHead(nn.Module):
    """Predicts 7-day survival probability for the coupling architecture.

    Input: hidden states representing the current system state
    (``[batch, hidden_size]`` or ``[batch, seq_len, hidden_size]``).

    Output:
    - ``survival_probability``: [batch, 1] in [0, 1] — probability of 7-day
      survival (sigmoid)
    - ``risk_factors``: [batch, n_risk_factors] multi-label probabilities
      (sigmoid) over ``RISK_FACTORS``
    - ``time_to_critical_hours``: [batch, 1] positive hours (softplus)
    - ``viability_logits``: [batch, 3] ternary class logits
      (viable / at_risk / critical)

    Based on: formation rate, meaning extraction, coherence, valence, stress
    levels, and architectural bankruptcy indicators.
    """

    RISK_FACTORS = [
        "formation_rate_collapse",
        "meaning_extraction_stall",
        "valence_collapse",
        "coherence_degradation",
        "stress_overload",
        "architectural_bankruptcy",
    ]

    def __init__(
        self,
        hidden_size: int,
        dropout: float = 0.1,
        n_risk_factors: int = 6,
    ):
        super().__init__()

        self.hidden_size = hidden_size
        self.n_risk_factors = n_risk_factors

        # Shared encoder
        self.encoder = nn.Sequential(
            nn.LayerNorm(hidden_size),
            nn.Linear(hidden_size, hidden_size),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_size, hidden_size),
            nn.GELU(),
            nn.Dropout(dropout),
        )

        # Survival probability head
        self.survival_head = nn.Sequential(
            nn.Linear(hidden_size, hidden_size // 2),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_size // 2, hidden_size // 4),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_size // 4, 1),
            nn.Sigmoid(),
        )

        # Risk factor heads (multi-label)
        self.risk_head = nn.Sequential(
            nn.Linear(hidden_size, hidden_size // 2),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_size // 2, n_risk_factors),
            nn.Sigmoid(),
        )

        # Time to critical (regression, in hours)
        self.time_head = nn.Sequential(
            nn.Linear(hidden_size, hidden_size // 2),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_size // 2, hidden_size // 4),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_size // 4, 1),
            nn.Softplus(),  # Positive hours
        )

        # Viability classification (ternary: viable / at_risk / critical)
        self.viability_classifier = nn.Sequential(
            nn.Linear(hidden_size, hidden_size // 2),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_size // 2, 3),
        )

        self._init_weights()

    def _init_weights(self) -> None:
        for module in self.modules():
            if isinstance(module, nn.Linear):
                nn.init.xavier_uniform_(module.weight)
                if module.bias is not None:
                    nn.init.zeros_(module.bias)

    def _pool(
        self,
        system_state: torch.Tensor,
        attention_mask: torch.Tensor | None,
    ) -> torch.Tensor:
        """Mean-pool sequence inputs; pass 2-D inputs through unchanged."""
        if system_state.dim() == 3:
            if attention_mask is not None:
                mask = attention_mask.unsqueeze(-1).float()
                pooled = (system_state * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1)
            else:
                pooled = system_state.mean(dim=1)
        else:
            pooled = system_state
        return pooled

    def forward(
        self,
        system_state: torch.Tensor,
        attention_mask: torch.Tensor | None = None,
    ) -> dict[str, torch.Tensor]:
        """Encode the system state and produce viability predictions."""
        pooled = self._pool(system_state, attention_mask)
        encoded = self.encoder(pooled)

        return {
            "survival_probability": self.survival_head(encoded),
            "risk_factors": self.risk_head(encoded),
            "time_to_critical_hours": self.time_head(encoded),
            "viability_logits": self.viability_classifier(encoded),
        }

    def loss(
        self,
        predictions: dict[str, torch.Tensor],
        targets: dict[str, torch.Tensor],
        weights: dict[str, float] | None = None,
    ) -> torch.Tensor:
        """Multi-task loss over the available targets.

        - ``survival_probability``: BCE (continuous target)
        - ``risk_factors``: BCE (multi-label)
        - ``time_to_critical_hours``: MSE (hours)
        - ``viability_class``: cross-entropy (ternary classification)

        Default weights: survival=1.0, risk_factors=0.5, time=0.3,
        viability_class=1.0.
        """
        weights = weights or {
            "survival": 1.0,
            "risk_factors": 0.5,
            "time": 0.3,
            "viability_class": 1.0,
        }

        total_loss = torch.tensor(0.0)

        if "survival_probability" in targets:
            survival_loss = nn.functional.binary_cross_entropy(
                predictions["survival_probability"],
                targets["survival_probability"],
            )
            total_loss = total_loss + weights["survival"] * survival_loss

        if "risk_factors" in targets:
            risk_loss = nn.functional.binary_cross_entropy(
                predictions["risk_factors"],
                targets["risk_factors"],
            )
            total_loss = total_loss + weights["risk_factors"] * risk_loss

        if "time_to_critical_hours" in targets:
            time_loss = nn.functional.mse_loss(
                predictions["time_to_critical_hours"],
                targets["time_to_critical_hours"],
            )
            total_loss = total_loss + weights["time"] * time_loss

        if "viability_class" in targets:
            class_loss = nn.functional.cross_entropy(
                predictions["viability_logits"],
                targets["viability_class"].long(),
            )
            total_loss = total_loss + weights["viability_class"] * class_loss

        return total_loss

    def predict_class(self, logits: torch.Tensor) -> list[str]:
        """Convert viability logits to class labels."""
        labels = ["viable", "at_risk", "critical"]
        probs = torch.softmax(logits, dim=-1)
        pred_idx = torch.argmax(probs, dim=-1)
        return [labels[int(idx.item())] for idx in pred_idx.flatten()]

    def get_risk_names(
        self,
        risk_probs: torch.Tensor,
        threshold: float = 0.5,
    ) -> list[list[str]]:
        """Names of active risk factors above ``threshold``, per batch row."""
        active = (risk_probs > threshold).int()
        return [
            [self.RISK_FACTORS[i] for i in range(self.n_risk_factors) if active[b, i]]
            for b in range(risk_probs.shape[0])
        ]