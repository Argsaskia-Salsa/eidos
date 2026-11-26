"""Eidos Predict-Learn Service: Forward Model + Preventive Branching + Acceptor Comparator."""

from .acceptor import Acceptor, AcceptorScore
from .config import PredictLearnConfig
from .continual import ContinualCouplingFormation, CouplingProposal, FormationOutcome
from .forward_model import ForwardModel
from .hindsight_client import HindsightClient
from .learn_step import AcceptorComparison, LearningSignal, LearnStep
from .predict_step import PredictiveContext, PredictStep

__all__ = [
    "Acceptor",
    "AcceptorComparison",
    "AcceptorScore",
    "ContinualCouplingFormation",
    "CouplingProposal",
    "FormationOutcome",
    "ForwardModel",
    "HindsightClient",
    "LearnStep",
    "LearningSignal",
    "PredictLearnConfig",
    "PredictStep",
    "PredictiveContext",
]

__version__ = "0.1.0"
