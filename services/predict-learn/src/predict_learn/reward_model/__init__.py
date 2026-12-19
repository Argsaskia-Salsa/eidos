"""Embedded Reward Model — Captain Decision #1, Option B (embed in predict-learn).

Provenance
-----------
Migrated 2026-12-19 from coupling-architecture (card t_b4c611e5, Captain
Decision #1 recorded 2026-12-18 22:20 EET in
``docs/decisions/phase8/01-captain-decisions.md`` @ 2f92b14):

- ``reward_model_surgery/heads/``        -> ``predict_learn.reward_model.heads``
- ``reward_model_surgery/multitask_loss.py`` -> ``predict_learn.reward_model.multitask_loss``
- ``reward_model_surgery/train.py``     -> ``predict_learn.reward_model.model`` + ``.train``
- ``reward_model_surgery/export_onnx.py`` -> ``predict_learn.reward_model.export_onnx``
- ``src/coupling_architecture/reward_model.py`` -> ``predict_learn.reward_model.runtime``
  (runtime heads renamed with a ``Reward`` suffix to avoid collision with the
  surgery heads: SubjectivityRewardHead / ConflictNavigationRewardHead /
  ViabilityRewardHead / RewardBackbone)

Rationale for embedding (Option B): reward heads share the 53-dim forward
model surface with the forward model (zero-copy tensor sharing), lower
latency, simpler deploy. See ``surface_adapter`` for the surface wiring.

Scope guard (Sheckley-2)
------------------------
This package is EMBEDDED MODULE + OFFLINE EVALUATION ONLY. The reward signal
is deliberately NOT wired into the tick loop (ActivateStep): the Captain did
not resolve decision factor 4 (runtime feedback path) when choosing Option B.
Wiring reward feedback into ActivateStep requires explicit Captain
confirmation before any such change lands.
"""

from predict_learn.reward_model.heads import (
    ConflictNavigationHead,
    SubjectivityHead,
    SubjectivityHeadV2,
    ViabilityHead,
)
from predict_learn.reward_model.model import RewardModelSurgery, SyntheticDataset
from predict_learn.reward_model.multitask_loss import GradientSurgeryLoss, MultiTaskLoss
from predict_learn.reward_model.runtime import (
    CouplingRewardModel,
    PreferenceSample,
    RewardBackbone,
    RewardModelConfig,
    SubjectivityRewardHead,
    ViabilityRewardHead,
    ConflictNavigationRewardHead,
    compute_reward_from_coupling_state,
    create_reward_model,
    load_preference_data,
)
from predict_learn.reward_model.surface_adapter import (
    SURFACE_DIM,
    build_surface_reward_model,
    score_surface,
)

__all__ = [
    "SURFACE_DIM",
    "ConflictNavigationHead",
    "ConflictNavigationRewardHead",
    "CouplingRewardModel",
    "GradientSurgeryLoss",
    "MultiTaskLoss",
    "PreferenceSample",
    "RewardBackbone",
    "RewardModelConfig",
    "RewardModelSurgery",
    "SubjectivityHead",
    "SubjectivityHeadV2",
    "SubjectivityRewardHead",
    "SyntheticDataset",
    "ViabilityHead",
    "ViabilityRewardHead",
    "build_surface_reward_model",
    "compute_reward_from_coupling_state",
    "create_reward_model",
    "load_preference_data",
    "score_surface",
]