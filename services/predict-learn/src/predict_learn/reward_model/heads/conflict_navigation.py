"""Conflict navigation head — predicts synthesis quality for multi-voice conflicts.

Ported from coupling-architecture
``reward_model_surgery/heads/conflict_navigation_head.py`` (Phase 1.6).
Used by the arbiter to predict resolution viability before committing.
"""

from __future__ import annotations

import torch
import torch.nn as nn


class ConflictNavigationHead(nn.Module):
    """Predicts synthesis quality for multi-voice conflict resolution.

    Input: hidden states representing the conflict context (aggregated
    positions of the conflicting voices), plus optional per-voice states.

    Output:
    - ``synthesis_quality``: [batch, 1] in [0, 1] — likelihood of successful
      synthesis (sigmoid)
    - ``synthesis_type_logits``: [batch, n_synthesis_types] categorical logits
      over {consensus, compromise, arbitration, deadlock}
    - ``voice_alignments``: [batch, n_voices] in [0, 1] (only when
      ``voice_states`` is provided)
    """

    def __init__(
        self,
        hidden_size: int,
        max_voices: int = 5,
        n_synthesis_types: int = 4,
        dropout: float = 0.1,
    ):
        super().__init__()

        self.hidden_size = hidden_size
        self.max_voices = max_voices
        self.n_synthesis_types = n_synthesis_types

        # Encoder for conflict context
        self.context_encoder = nn.Sequential(
            nn.LayerNorm(hidden_size),
            nn.Linear(hidden_size, hidden_size),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_size, hidden_size),
            nn.GELU(),
            nn.Dropout(dropout),
        )

        # Voice alignment projection (shared across voices)
        self.voice_proj = nn.Sequential(
            nn.Linear(hidden_size, hidden_size // 2),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_size // 2, 1),
            nn.Sigmoid(),
        )

        # Synthesis quality head
        self.quality_head = nn.Sequential(
            nn.Linear(hidden_size, hidden_size // 2),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_size // 2, 1),
            nn.Sigmoid(),
        )

        # Synthesis type classification
        self.type_head = nn.Sequential(
            nn.Linear(hidden_size, hidden_size // 2),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_size // 2, n_synthesis_types),
        )

        # Metadata: synthesis type label order
        self.synthesis_type_labels = ["consensus", "compromise", "arbitration", "deadlock"]

        self._init_weights()

    def _init_weights(self) -> None:
        for module in self.modules():
            if isinstance(module, nn.Linear):
                nn.init.xavier_uniform_(module.weight)
                if module.bias is not None:
                    nn.init.zeros_(module.bias)

    def forward(
        self,
        conflict_context: torch.Tensor,
        voice_states: torch.Tensor | None = None,
    ) -> dict[str, torch.Tensor]:
        """Encode the conflict context and produce synthesis predictions.

        Args:
            conflict_context: ``[batch, hidden_size]`` aggregated conflict
                representation.
            voice_states: optional ``[batch, n_voices, hidden_size]`` per-voice
                hidden states.

        Returns:
            Dict with ``synthesis_quality``, ``synthesis_type_logits`` and
            (optionally) ``voice_alignments``.
        """
        encoded = self.context_encoder(conflict_context)

        quality = self.quality_head(encoded)
        type_logits = self.type_head(encoded)

        out: dict[str, torch.Tensor] = {
            "synthesis_quality": quality,
            "synthesis_type_logits": type_logits,
        }

        # Per-voice alignment if voice states provided
        if voice_states is not None:
            batch_size, n_voices, _ = voice_states.shape
            voice_flat = voice_states.reshape(-1, self.hidden_size)
            alignments_flat = self.voice_proj(voice_flat)
            out["voice_alignments"] = alignments_flat.reshape(batch_size, n_voices)

        return out

    def loss(
        self,
        predictions: dict[str, torch.Tensor],
        targets: dict[str, torch.Tensor],
        weights: dict[str, float] | None = None,
    ) -> torch.Tensor:
        """Multi-task loss: quality MSE + type cross-entropy + alignment BCE.

        Only components whose targets are present contribute; default weights
        are quality=1.0, type=1.0, alignments=0.5.
        """
        weights = weights or {
            "quality": 1.0,
            "type": 1.0,
            "alignments": 0.5,
        }

        total_loss = torch.tensor(0.0)

        if "synthesis_quality" in targets:
            quality_loss = nn.functional.mse_loss(
                predictions["synthesis_quality"],
                targets["synthesis_quality"],
            )
            total_loss = total_loss + weights["quality"] * quality_loss

        if "synthesis_type" in targets:
            type_loss = nn.functional.cross_entropy(
                predictions["synthesis_type_logits"],
                targets["synthesis_type"].long(),
            )
            total_loss = total_loss + weights["type"] * type_loss

        if "voice_alignments" in targets and "voice_alignments" in predictions:
            align_loss = nn.functional.binary_cross_entropy(
                predictions["voice_alignments"],
                targets["voice_alignments"],
            )
            total_loss = total_loss + weights["alignments"] * align_loss

        return total_loss

    def predict_type(self, logits: torch.Tensor) -> list[str]:
        """Convert synthesis-type logits to label strings."""
        probs = torch.softmax(logits, dim=-1)
        pred_idx = torch.argmax(probs, dim=-1)
        return [self.synthesis_type_labels[int(idx.item())] for idx in pred_idx.flatten()]