"""Surface adapter — embed glue between the 53-dim forward-model surface and
the embedded reward model (Captain Decision #1, Option B).

Rationale (decision factor 1): the reward heads share the 53-dim surface with
the forward model, so embedding lets the reward model consume the SAME
surface vector the forward model consumes (zero-copy tensor sharing), with
lower latency than a separate service.

SCOPE GUARD (Sheckley-2) — OFFLINE EVALUATION ONLY
--------------------------------------------------
This adapter scores surface vectors on demand (offline eval / analysis). It is
deliberately NOT wired into the tick loop (ActivateStep): the Captain chose
Option B without resolving decision factor 4 (whether the reward signal feeds
ActivateStep or stays offline-only — see
docs/decisions/phase8/01-captain-decisions.md). Wiring the reward signal into
the runtime feedback path requires explicit Captain confirmation first.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import torch

from predict_learn.reward_model.model import RewardModelSurgery

# The predict-learn forward-model surface dimension (surfaces.yaml, G1 §1).
SURFACE_DIM = 53

_SCORE_KEYS = (
    "subjectivity_valence",
    "subjectivity_arousal",
    "subjectivity_clarity",
    "conflict_synthesis_quality",
    "conflict_synthesis_type",
    "viability_survival_probability",
    "viability_time_to_critical_hours",
    "viability_class",
    "viability_active_risks",
)


def build_surface_reward_model(
    hidden_size: int = SURFACE_DIM,
    seed: int | None = None,
    use_v2_subjectivity: bool = False,
) -> RewardModelSurgery:
    """Build a reward model sized for the 53-dim predict-learn surface.

    The returned model is placed in eval mode (dropout disabled) so that
    offline scoring is deterministic for a fixed initialization.

    Args:
        hidden_size: head input dimension; defaults to the surface dim (53).
        seed: optional torch seed for reproducible initialization.
        use_v2_subjectivity: use the uncertainty-aware subjectivity head.
    """
    if seed is not None:
        torch.manual_seed(seed)
    model = RewardModelSurgery(hidden_size=hidden_size, use_v2_subjectivity=use_v2_subjectivity)
    model.eval()
    return model


def _to_batch_tensor(features: np.ndarray | torch.Tensor, hidden_size: int) -> tuple[torch.Tensor, bool]:
    """Normalize input to ``[batch, hidden_size]``; return (tensor, was_single)."""
    if isinstance(features, np.ndarray):
        arr = features
    elif isinstance(features, torch.Tensor):
        arr = features.detach().cpu().numpy()
    else:
        raise TypeError(f"features must be np.ndarray or torch.Tensor, got {type(features).__name__}")

    if arr.ndim == 1:
        if arr.shape[0] != hidden_size:
            raise ValueError(
                f"surface features must have dim {hidden_size} "
                f"(predict-learn surface = {SURFACE_DIM}), got {arr.shape[0]}"
            )
        return torch.from_numpy(arr).unsqueeze(0), True

    if arr.ndim == 2:
        if arr.shape[1] != hidden_size:
            raise ValueError(
                f"surface features must have dim {hidden_size} "
                f"(predict-learn surface = {SURFACE_DIM}), got last dim {arr.shape[1]}"
            )
        return torch.from_numpy(arr), False

    raise ValueError(f"surface features must be 1-D (single) or 2-D (batch), got ndim={arr.ndim}")


def _score_batch(model: RewardModelSurgery, batch: torch.Tensor) -> list[dict[str, Any]]:
    """Score a ``[batch, hidden_size]`` tensor into per-sample result dicts."""
    with torch.no_grad():
        outputs = model(batch)

    subj = outputs["subjectivity"]
    conflict = outputs["conflict"]
    viab = outputs["viability"]

    type_labels = model.conflict_head.predict_type(conflict["synthesis_type_logits"])
    class_labels = model.viability_head.predict_class(viab["viability_logits"])
    risk_names = model.viability_head.get_risk_names(viab["risk_factors"])

    n = batch.shape[0]
    results: list[dict[str, Any]] = []
    for i in range(n):
        results.append(
            {
                "subjectivity_valence": float(subj["valence"][i, 0]),
                "subjectivity_arousal": float(subj["arousal"][i, 0]),
                "subjectivity_clarity": float(subj["clarity"][i, 0]),
                "conflict_synthesis_quality": float(conflict["synthesis_quality"][i, 0]),
                "conflict_synthesis_type": type_labels[i],
                "viability_survival_probability": float(viab["survival_probability"][i, 0]),
                "viability_time_to_critical_hours": float(viab["time_to_critical_hours"][i, 0]),
                "viability_class": class_labels[i],
                "viability_active_risks": risk_names[i],
            }
        )
    return results


def score_surface(
    model: RewardModelSurgery,
    features: np.ndarray | torch.Tensor,
) -> dict[str, Any] | list[dict[str, Any]]:
    """Score one or more surface vectors with the embedded reward model.

    Args:
        model: a ``RewardModelSurgery`` whose ``hidden_size`` matches the
            feature dimension (use ``build_surface_reward_model`` for the
            default 53-dim surface).
        features: surface vector(s) — ``(53,)`` single sample or
            ``(batch, 53)`` batch; numpy arrays or torch tensors.

    Returns:
        A single result dict for 1-D input, or a list of result dicts for 2-D
        input. Each dict carries subjectivity (valence/arousal/clarity),
        conflict (synthesis quality + type label) and viability (survival
        probability, time-to-critical hours, class label, active risk names).

    Raises:
        ValueError: when the feature dimension does not match the model's
            ``hidden_size``.
    """
    batch, was_single = _to_batch_tensor(features, model.hidden_size)
    results = _score_batch(model, batch)
    return results[0] if was_single else results