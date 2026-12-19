"""Subjectivity head — predicts valence, arousal, clarity.

Ported from coupling-architecture ``reward_model_surgery/heads/subjectivity_head.py``
(Phase 1.6, Coupling Architecture v2). Faithful port; deviations recorded in
the package ``__init__`` provenance note.
"""

from __future__ import annotations

import torch
import torch.nn as nn


class SubjectivityHead(nn.Module):
    """Predicts the three-dimensional subjective state from hidden states.

    Outputs:
    - valence: pleasant/unpleasant, [-1, 1] (tanh)
    - arousal: calm/excited, [0, 1] (sigmoid)
    - clarity: confused/clear, [0, 1] (sigmoid)

    Input: hidden states from a base encoder — ``[batch, hidden_size]`` or
    ``[batch, seq_len, hidden_size]`` (sequence inputs are mean-pooled, with
    optional attention mask). Output: each value ``[batch, 1]``.
    """

    def __init__(
        self,
        hidden_size: int,
        dropout: float = 0.1,
        use_layer_norm: bool = True,
    ):
        super().__init__()

        self.hidden_size = hidden_size

        # Shared projection
        layers: list[nn.Module] = []
        if use_layer_norm:
            layers.append(nn.LayerNorm(hidden_size))
        layers.extend([
            nn.Linear(hidden_size, hidden_size // 2),
            nn.GELU(),
            nn.Dropout(dropout),
        ])
        self.shared_proj = nn.Sequential(*layers)

        # Three separate output heads
        self.valence_head = nn.Sequential(
            nn.Linear(hidden_size // 2, hidden_size // 4),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_size // 4, 1),
            nn.Tanh(),  # valence in [-1, 1]
        )

        self.arousal_head = nn.Sequential(
            nn.Linear(hidden_size // 2, hidden_size // 4),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_size // 4, 1),
            nn.Sigmoid(),  # arousal in [0, 1]
        )

        self.clarity_head = nn.Sequential(
            nn.Linear(hidden_size // 2, hidden_size // 4),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_size // 4, 1),
            nn.Sigmoid(),  # clarity in [0, 1]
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
        hidden_states: torch.Tensor,
        attention_mask: torch.Tensor | None,
    ) -> torch.Tensor:
        """Mean-pool sequence inputs; pass 2-D inputs through unchanged."""
        if hidden_states.dim() == 3:
            if attention_mask is not None:
                mask = attention_mask.unsqueeze(-1).float()
                pooled = (hidden_states * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1)
            else:
                pooled = hidden_states.mean(dim=1)
        else:
            pooled = hidden_states
        return pooled

    def forward(
        self,
        hidden_states: torch.Tensor,
        attention_mask: torch.Tensor | None = None,
    ) -> dict[str, torch.Tensor]:
        """Return ``valence`` / ``arousal`` / ``clarity``, each ``[batch, 1]``."""
        pooled = self._pool(hidden_states, attention_mask)
        features = self.shared_proj(pooled)

        return {
            "valence": self.valence_head(features),
            "arousal": self.arousal_head(features),
            "clarity": self.clarity_head(features),
        }

    def loss(
        self,
        predictions: dict[str, torch.Tensor],
        targets: dict[str, torch.Tensor],
        weights: dict[str, float] | None = None,
    ) -> torch.Tensor:
        """MSE loss per dimension with optional per-dimension weighting.

        Only dimensions present in ``targets`` contribute (``[batch, 1]``
        target tensors expected).
        """
        weights = weights or {"valence": 1.0, "arousal": 1.0, "clarity": 1.0}

        total_loss = torch.tensor(0.0)
        for key in ["valence", "arousal", "clarity"]:
            if key in targets:
                mse = nn.functional.mse_loss(predictions[key], targets[key])
                total_loss = total_loss + weights[key] * mse

        return total_loss


class SubjectivityHeadV2(nn.Module):
    """Enhanced subjectivity head with aleatoric uncertainty estimation.

    Each dimension outputs both a prediction (``<key>_mean``) and a
    log-variance (``<key>_logvar``), trained with a heteroscedastic
    negative log-likelihood loss.
    """

    def __init__(
        self,
        hidden_size: int,
        dropout: float = 0.1,
        use_layer_norm: bool = True,
    ):
        super().__init__()

        self.hidden_size = hidden_size

        layers: list[nn.Module] = []
        if use_layer_norm:
            layers.append(nn.LayerNorm(hidden_size))
        layers.extend([
            nn.Linear(hidden_size, hidden_size // 2),
            nn.GELU(),
            nn.Dropout(dropout),
        ])
        self.shared_proj = nn.Sequential(*layers)

        # Each head outputs [mean, log_var] for aleatoric uncertainty
        def make_uncertainty_head() -> nn.Sequential:
            return nn.Sequential(
                nn.Linear(hidden_size // 2, hidden_size // 4),
                nn.GELU(),
                nn.Dropout(dropout),
                nn.Linear(hidden_size // 4, 2),  # [mean, log_var]
            )

        self.valence_head = make_uncertainty_head()
        self.arousal_head = make_uncertainty_head()
        self.clarity_head = make_uncertainty_head()

        self.output_activations: dict[str, nn.Module] = {
            "valence": nn.Tanh(),
            "arousal": nn.Sigmoid(),
            "clarity": nn.Sigmoid(),
        }

        self._init_weights()

    def _init_weights(self) -> None:
        for module in self.modules():
            if isinstance(module, nn.Linear):
                nn.init.xavier_uniform_(module.weight)
                if module.bias is not None:
                    nn.init.zeros_(module.bias)

    def forward(
        self,
        hidden_states: torch.Tensor,
        attention_mask: torch.Tensor | None = None,
    ) -> dict[str, torch.Tensor]:
        """Return ``<key>_mean`` / ``<key>_logvar`` for each of the three dims."""
        if hidden_states.dim() == 3:
            if attention_mask is not None:
                mask = attention_mask.unsqueeze(-1).float()
                pooled = (hidden_states * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1)
            else:
                pooled = hidden_states.mean(dim=1)
        else:
            pooled = hidden_states

        features = self.shared_proj(pooled)

        out: dict[str, torch.Tensor] = {}
        for key, head in [
            ("valence", self.valence_head),
            ("arousal", self.arousal_head),
            ("clarity", self.clarity_head),
        ]:
            raw = head(features)
            mean = self.output_activations[key](raw[:, :1])
            logvar = raw[:, 1:]
            out[f"{key}_mean"] = mean
            out[f"{key}_logvar"] = logvar

        return out

    def nll_loss(
        self,
        predictions: dict[str, torch.Tensor],
        targets: dict[str, torch.Tensor],
        weights: dict[str, float] | None = None,
    ) -> torch.Tensor:
        """Negative log-likelihood loss for heteroscedastic regression.

        ``L = 0.5 * sum( (y - mu)^2 / exp(logvar) + logvar )`` per dimension.
        """
        weights = weights or {"valence": 1.0, "arousal": 1.0, "clarity": 1.0}

        total_loss = torch.tensor(0.0)
        for key in ["valence", "arousal", "clarity"]:
            if key in targets:
                mean = predictions[f"{key}_mean"]
                logvar = predictions[f"{key}_logvar"]
                target = targets[key]

                precision = torch.exp(-logvar)
                mse = (target - mean) ** 2
                nll = 0.5 * (precision * mse + logvar)
                total_loss = total_loss + weights[key] * nll.mean()

        return total_loss