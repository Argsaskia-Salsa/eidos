"""Surgery reward heads — ported from coupling-architecture reward_model_surgery/heads/.

These are the three custom heads that replace UserSatisfactionHead (RLHF proxy
gaming) in the reward-model surgery:

- ``SubjectivityHead`` / ``SubjectivityHeadV2``: valence / arousal / clarity
- ``ConflictNavigationHead``: synthesis quality / type / voice alignments
- ``ViabilityHead``: survival probability / risk factors / time-to-critical / class

They operate on hidden states of arbitrary ``hidden_size`` (the embedded
configuration uses hidden_size=53, the predict-learn forward-model surface
dimension — see ``predict_learn.reward_model.surface_adapter``).
"""

from predict_learn.reward_model.heads.conflict_navigation import ConflictNavigationHead
from predict_learn.reward_model.heads.subjectivity import SubjectivityHead, SubjectivityHeadV2
from predict_learn.reward_model.heads.viability import ViabilityHead

__all__ = ["ConflictNavigationHead", "SubjectivityHead", "SubjectivityHeadV2", "ViabilityHead"]