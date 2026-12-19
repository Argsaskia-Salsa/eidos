"""Runtime multi-head reward model on a frozen base LM.

Ported from coupling-architecture ``src/coupling_architecture/reward_model.py``
(542 LOC, Phase 1.6) per Captain Decision #1 (Option B), card t_b4c611e5.

Replaces UserSatisfactionHead (RLHF proxy gaming) with three runtime heads:
- ``SubjectivityRewardHead``: refusal rate, conflict resolution, viability
- ``ConflictNavigationRewardHead``: conflict resolution action quality
- ``ViabilityRewardHead``: viability under load

Naming deviation from the source (documented): the runtime heads carry a
``Reward`` suffix (and ``RewardBackbone`` for the frozen-base wrapper) to
avoid collision with the surgery heads of the same conceptual names in
``predict_learn.reward_model.heads``. Class semantics are unchanged.

Scope guard (Sheckley-2): offline evaluation only — see the package docstring.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

import torch
import torch.nn as nn
import torch.nn.functional as F

logger = logging.getLogger(__name__)


# ============================================================================
# Base Reward Model Architecture
# ============================================================================


class RewardBackbone(nn.Module):
    """Base reward model with a frozen backbone and trainable heads.

    Uses a frozen base LM (e.g., Nous Hermes) plus trainable reward heads;
    the backbone is placed in eval mode and its parameters get no gradient.
    The last-token hidden state is extracted and cast to float32 for the
    heads.
    """

    def __init__(
        self,
        base_model: nn.Module,
        hidden_size: int,
        dropout: float = 0.1,
    ):
        super().__init__()
        self.base_model = base_model
        self.hidden_size = hidden_size
        self.dropout = nn.Dropout(dropout)

        # Freeze base model
        for param in self.base_model.parameters():
            param.requires_grad = False
        self.base_model.eval()

    def forward(
        self,
        input_ids: torch.Tensor,
        attention_mask: torch.Tensor | None = None,
    ) -> torch.Tensor:
        """Get last-token hidden states from the frozen base model."""
        with torch.no_grad():
            outputs = self.base_model(
                input_ids=input_ids,
                attention_mask=attention_mask,
                output_hidden_states=True,
            )
            # Get last hidden state [batch, seq, hidden] from the last layer
            hidden = outputs.hidden_states[-1]
        # Convert to float32 for the heads (which use float32)
        hidden = hidden.to(torch.float32)
        return self.dropout(hidden[:, -1, :])  # Use last token [batch, hidden]


# ============================================================================
# Runtime Reward Heads
# ============================================================================


class SubjectivityRewardHead(nn.Module):
    """Subjectivity head: refusal rate, conflict resolution, viability.

    (Source name: ``SubjectivityHead`` in coupling-architecture
    reward_model.py; renamed to avoid collision with the surgery head.)

    Targets:
    - refusal_rate: probability of refusal (ASK/DEFER)
    - conflict_resolution: probability of successful synthesis (PASS/ASK)
    - viability_score: overall system viability under load

    Output: ``[batch, 3]`` logits -> sigmoid probabilities.
    """

    def __init__(self, hidden_size: int, dropout: float = 0.1):
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(hidden_size, hidden_size // 2),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_size // 2, hidden_size // 4),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_size // 4, 3),  # refusal, conflict, viability
        )

    def forward(self, hidden: torch.Tensor) -> dict[str, torch.Tensor]:
        """Return probabilities for the 3 subjectivity metrics + raw logits."""
        logits = self.net(hidden)  # [batch, 3]
        probs = torch.sigmoid(logits)
        return {
            "refusal_rate": probs[:, 0],
            "conflict_resolution": probs[:, 1],
            "viability_score": probs[:, 2],
            "logits": logits,
        }

    def compute_loss(
        self,
        hidden: torch.Tensor,
        targets: dict[str, torch.Tensor],
    ) -> tuple[torch.Tensor, dict[str, float]]:
        """BCE loss for each metric (missing/None targets default to zero).

        Deviation from source (bug fix): the source used ``targets.get(key,
        default)``, which does not fire when the key is present with a ``None``
        value — CouplingRewardModel.compute_loss passes exactly such explicit
        Nones, crashing ``torch.stack``. Explicit None checks fix that.
        """
        outputs = self.forward(hidden)
        logits = outputs["logits"]

        def _or_zero(value: torch.Tensor | None, like: torch.Tensor) -> torch.Tensor:
            return torch.zeros_like(like) if value is None else value

        target_refusal = _or_zero(targets.get("refusal_rate"), logits[:, 0])
        target_conflict = _or_zero(targets.get("conflict_resolution"), logits[:, 1])
        target_viability = _or_zero(targets.get("viability_score"), logits[:, 2])

        target_stack = torch.stack([target_refusal, target_conflict, target_viability], dim=1)

        loss = F.binary_cross_entropy_with_logits(logits, target_stack)

        # Per-metric losses for monitoring
        with torch.no_grad():
            refusal_loss = F.binary_cross_entropy_with_logits(logits[:, 0], target_refusal)
            conflict_loss = F.binary_cross_entropy_with_logits(logits[:, 1], target_conflict)
            viability_loss = F.binary_cross_entropy_with_logits(logits[:, 2], target_viability)

        return loss, {
            "refusal_loss": refusal_loss.item(),
            "conflict_loss": conflict_loss.item(),
            "viability_loss": viability_loss.item(),
            "total_loss": loss.item(),
        }


class ConflictNavigationRewardHead(nn.Module):
    """Conflict navigation head: predicted conflict resolution quality.

    (Source name: ``ConflictNavigationHead``; renamed to avoid collision with
    the surgery head.)

    Inputs: hidden state + 8-dim conflict context features (stress level,
    coupling types, voices involved). Outputs:
    - synthesis_probability: P(synthesis | conflict)
    - escalation_risk: P(escalation | conflict)
    - recommended_action: distribution over {synthesize, defer, escalate, abort}
    """

    def __init__(self, hidden_size: int, dropout: float = 0.1):
        super().__init__()
        self.context_encoder = nn.Sequential(
            nn.Linear(hidden_size + 8, hidden_size),  # +8 for conflict context features
            nn.GELU(),
            nn.Dropout(dropout),
        )
        self.head = nn.Sequential(
            nn.Linear(hidden_size, hidden_size // 2),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_size // 2, 4),  # synthesize, defer, escalate, abort
        )

    def forward(
        self,
        hidden: torch.Tensor,
        conflict_context: torch.Tensor,
    ) -> dict[str, torch.Tensor]:
        """Return the action distribution for conflict resolution."""
        combined = torch.cat([hidden, conflict_context], dim=-1)
        encoded = self.context_encoder(combined)
        logits = self.head(encoded)
        probs = F.softmax(logits, dim=-1)
        return {
            "synthesize": probs[:, 0],
            "defer": probs[:, 1],
            "escalate": probs[:, 2],
            "abort": probs[:, 3],
            "logits": logits,
        }

    def compute_loss(
        self,
        hidden: torch.Tensor,
        conflict_context: torch.Tensor,
        target_action: torch.Tensor,  # [batch] class indices 0-3
    ) -> tuple[torch.Tensor, dict[str, float]]:
        """Cross-entropy loss for action prediction + accuracy metric."""
        outputs = self.forward(hidden, conflict_context)
        logits = outputs["logits"]

        loss = F.cross_entropy(logits, target_action)

        with torch.no_grad():
            pred = logits.argmax(dim=-1)
            accuracy = (pred == target_action).float().mean()

        return loss, {
            "ce_loss": loss.item(),
            "accuracy": accuracy.item(),
        }


class ViabilityRewardHead(nn.Module):
    """Viability head: system viability under load.

    (Source name: ``ViabilityHead``; renamed to avoid collision with the
    surgery head.)

    Inputs: system state hidden representation. Outputs:
    - viability_score: continuous [0, 1] viability
    - risk_level: categorical {low, medium, high, critical}
    """

    def __init__(self, hidden_size: int, dropout: float = 0.1):
        super().__init__()
        self.shared = nn.Sequential(
            nn.Linear(hidden_size, hidden_size // 2),
            nn.GELU(),
            nn.Dropout(dropout),
        )
        self.viability_head = nn.Sequential(
            nn.Linear(hidden_size // 2, hidden_size // 4),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_size // 4, 1),  # viability score
        )
        self.risk_head = nn.Sequential(
            nn.Linear(hidden_size // 2, hidden_size // 4),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_size // 4, 4),  # risk levels: low..critical
        )

    def forward(self, hidden: torch.Tensor) -> dict[str, torch.Tensor]:
        """Return viability score + risk distribution."""
        shared = self.shared(hidden)
        viability = torch.sigmoid(self.viability_head(shared).squeeze(-1))
        risk_logits = self.risk_head(shared)
        risk_probs = F.softmax(risk_logits, dim=-1)
        return {
            "viability_score": viability,
            "risk_probs": risk_probs,
            "risk_logits": risk_logits,
        }

    def compute_loss(
        self,
        hidden: torch.Tensor,
        targets: dict[str, torch.Tensor],
    ) -> tuple[torch.Tensor, dict[str, float]]:
        """Combined loss: MSE for viability + cross-entropy for risk.

        Missing/None targets default to zero viability / class 0 (None-safe,
        mirroring the SubjectivityRewardHead fix).
        """
        outputs = self.forward(hidden)

        # Viability: MSE
        viability_target = targets.get("viability_score")
        if viability_target is None:
            viability_target = torch.zeros_like(outputs["viability_score"])
        viability_loss = F.mse_loss(outputs["viability_score"], viability_target)

        # Risk: CE
        risk_target = targets.get("risk_level")
        if risk_target is None:
            risk_target = torch.zeros_like(outputs["risk_logits"][:, 0]).long()
        risk_loss = F.cross_entropy(outputs["risk_logits"], risk_target)

        # Combined loss
        loss = viability_loss + risk_loss

        with torch.no_grad():
            mse = viability_loss.item()
            ce = risk_loss.item()
            risk_pred = outputs["risk_logits"].argmax(dim=-1)
            risk_acc = (risk_pred == risk_target).float().mean().item()

        return loss, {
            "viability_mse": mse,
            "risk_ce": ce,
            "risk_accuracy": risk_acc,
            "total_loss": loss.item(),
        }


# ============================================================================
# Multi-Head Reward Model (replaces UserSatisfactionHead)
# ============================================================================


class CouplingRewardModel(nn.Module):
    """Multi-head reward model replacing UserSatisfactionHead.

    Combines SubjectivityRewardHead, ConflictNavigationRewardHead and
    ViabilityRewardHead over a frozen-base backbone. No UserSatisfactionHead —
    eliminates proxy gaming.
    """

    def __init__(
        self,
        base_model: nn.Module,
        hidden_size: int,
        dropout: float = 0.1,
        # Loss weights
        w_subjectivity: float = 1.0,
        w_conflict: float = 1.0,
        w_viability: float = 1.0,
    ):
        super().__init__()
        self.backbone = RewardBackbone(base_model, hidden_size, dropout)

        self.subjectivity = SubjectivityRewardHead(hidden_size, dropout)
        self.conflict_nav = ConflictNavigationRewardHead(hidden_size, dropout)
        self.viability = ViabilityRewardHead(hidden_size, dropout)

        # Loss weights (configurable)
        self.register_buffer("w_subjectivity", torch.tensor(w_subjectivity))
        self.register_buffer("w_conflict", torch.tensor(w_conflict))
        self.register_buffer("w_viability", torch.tensor(w_viability))

    @property
    def device(self) -> torch.device:
        """Device of the model (from the first parameter)."""
        return next(self.parameters()).device

    def forward(
        self,
        input_ids: torch.Tensor,
        attention_mask: torch.Tensor | None = None,
        conflict_context: torch.Tensor | None = None,
    ) -> dict[str, Any]:
        """Return all head outputs (conflict_navigation is None without context)."""
        hidden = self.backbone(input_ids, attention_mask)

        subjectivity = self.subjectivity(hidden)
        conflict = (
            self.conflict_nav(hidden, conflict_context) if conflict_context is not None else None
        )
        viability = self.viability(hidden)

        return {
            "subjectivity": subjectivity,
            "conflict_navigation": conflict,
            "viability": viability,
        }

    def compute_loss(
        self,
        input_ids: torch.Tensor,
        attention_mask: torch.Tensor | None,
        conflict_context: torch.Tensor | None,
        targets: dict[str, torch.Tensor],
    ) -> tuple[torch.Tensor, dict[str, float]]:
        """Weighted combined multi-head loss + merged metrics."""
        hidden = self.backbone(input_ids, attention_mask)

        # Subjectivity loss
        subj_loss, subj_metrics = self.subjectivity.compute_loss(
            hidden,
            {
                "refusal_rate": targets.get("refusal_rate"),
                "conflict_resolution": targets.get("conflict_resolution"),
                "viability_score": targets.get("viability_score"),
            },
        )

        # Conflict navigation loss (if context provided)
        conflict_loss = torch.tensor(0.0, device=hidden.device)
        conflict_metrics: dict[str, float] = {}
        if conflict_context is not None and "conflict_action" in targets:
            conflict_loss, conflict_metrics = self.conflict_nav.compute_loss(
                hidden, conflict_context, targets["conflict_action"]
            )

        # Viability loss
        viab_loss, viab_metrics = self.viability.compute_loss(hidden, targets)

        # Weighted total loss
        total_loss = (
            self.w_subjectivity * subj_loss
            + self.w_conflict * conflict_loss
            + self.w_viability * viab_loss
        )

        metrics = {
            "total_loss": total_loss.item(),
            "subjectivity_loss": subj_loss.item(),
            "conflict_loss": conflict_loss.item(),
            "viability_loss": viab_loss.item(),
            # Per-head detail metrics, namespaced to avoid key collisions.
            # (Source bug: the subjectivity head's per-metric keys
            # "conflict_loss"/"viability_loss"/"total_loss" silently
            # overwrote the head-level aggregates when spread into this dict.)
            **{f"subj_{k}": v for k, v in subj_metrics.items()},
            **{f"conflict_{k}": v for k, v in conflict_metrics.items()},
            **{f"viab_{k}": v for k, v in viab_metrics.items() if k != "total_loss"},
        }

        return total_loss, metrics


# ============================================================================
# Training Pipeline Configuration
# ============================================================================


@dataclass
class RewardModelConfig:
    """Configuration for frozen-base-LM reward model training."""

    # Model
    base_model_name: str = "NousResearch/Nous-Hermes-2-7b"
    hidden_size: int = 4096
    dropout: float = 0.1

    # Training
    learning_rate: float = 1e-5
    weight_decay: float = 0.01
    warmup_steps: int = 100
    max_steps: int = 1000
    batch_size: int = 4
    gradient_accumulation: int = 4

    # Loss weights
    w_subjectivity: float = 1.0
    w_conflict: float = 1.0
    w_viability: float = 1.0

    # Data
    max_seq_len: int = 2048
    pref_data_path: str = "data/preferences.jsonl"

    # Optimization
    optimizer: str = "adamw"
    scheduler: str = "cosine"
    fp16: bool = True
    gradient_checkpointing: bool = True

    # Logging
    log_every: int = 10
    eval_every: int = 100
    save_every: int = 500
    output_dir: str = "models/coupling_reward_model"


def create_reward_model(config: RewardModelConfig) -> CouplingRewardModel:
    """Factory creating the frozen-base-LM reward model from config.

    Requires ``transformers`` and access to the base model weights — both are
    heavy runtime dependencies, imported lazily so that importing this module
    never pulls them in.
    """
    from transformers import AutoModelForCausalLM

    logger.info(f"Loading base model: {config.base_model_name}")
    base_model = AutoModelForCausalLM.from_pretrained(
        config.base_model_name,
        torch_dtype=torch.float16 if config.fp16 else torch.float32,
        device_map="auto" if torch.cuda.is_available() else None,
        low_cpu_mem_usage=True,
    )

    model = CouplingRewardModel(
        base_model=base_model,
        hidden_size=config.hidden_size,
        dropout=config.dropout,
        w_subjectivity=config.w_subjectivity,
        w_conflict=config.w_conflict,
        w_viability=config.w_viability,
    )

    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    logger.info(f"Reward model created with {trainable:,} trainable params")
    return model


# ============================================================================
# Preference Data Format
# ============================================================================


@dataclass
class PreferenceSample:
    """Single preference comparison for reward model training.

    Metadata can carry:
    - subjectivity targets (refusal_rate, conflict_resolution, viability)
    - conflict_navigation target (action class)
    - viability targets (viability_score, risk_level)
    """

    prompt: str
    chosen: str  # Better response
    rejected: str  # Worse response
    metadata: dict = field(default_factory=dict)


def load_preference_data(path: str) -> list[PreferenceSample]:
    """Load preference data from JSONL (blank lines skipped)."""
    samples: list[PreferenceSample] = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                data = json.loads(line)
                samples.append(PreferenceSample(**data))
    return samples


# ============================================================================
# Integration with Coupling Architecture
# ============================================================================


def compute_reward_from_coupling_state(
    reward_model: CouplingRewardModel,
    tokenizer: Any,
    state: dict[str, Any],
    action_result: dict[str, Any],
) -> dict[str, float]:
    """Compute reward from coupling architecture state + action result.

    Used by the autonomous core for intrinsic reward shaping. NOTE: faithful
    port — the ``tokenizer`` argument is accepted for API compatibility but
    the model's own backbone tokenizer is used (source behavior preserved).

    OFFLINE SCORING ONLY: must not be wired into the tick loop (ActivateStep)
    without Captain confirmation of the runtime feedback path.
    """
    # Build prompt from state + action
    prompt = f"""
State: valence={state.get('valence', 0):.2f}, stress={state.get('stress', 0):.2f},
clarity={state.get('clarity', 0):.2f}, formation_rate={state.get('formation_rate', 1.0):.2f}
Action: {action_result.get('action_type', 'unknown')} on {action_result.get('target', 'unknown')}
Result: {action_result.get('success', False)}, error={action_result.get('error', 'none')}
"""

    inputs = reward_model.backbone.base_model.tokenizer(
        prompt, return_tensors="pt", truncation=True, max_length=512
    )

    with torch.no_grad():
        outputs = reward_model.forward(
            input_ids=inputs.input_ids.to(reward_model.device),
            attention_mask=inputs.attention_mask.to(reward_model.device),
        )

    # Extract scalar rewards
    rewards: dict[str, float] = {}
    if "subjectivity" in outputs:
        subj = outputs["subjectivity"]
        rewards["refusal_penalty"] = -subj["refusal_rate"].item() * 0.5
        rewards["conflict_bonus"] = subj["conflict_resolution"].item() * 0.3
        rewards["viability_bonus"] = subj["viability_score"].item() * 0.2

    if "viability" in outputs:
        viab = outputs["viability"]
        rewards["viability_score"] = viab["viability_score"].item()
        risk = viab["risk_probs"].argmax().item()
        rewards["risk_penalty"] = -risk * 0.1

    return rewards