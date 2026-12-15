"""Eidos Predict-Learn Service: Forward Model + Preventive Branching + Acceptor Comparator."""

from .acceptor import Acceptor, AcceptorScore
from .config import PredictLearnConfig
from .continual import (
    ContinualCouplingFormation,
    ContinualLearning,
    CouplingProposal,
    Episode,
    FormationOutcome,
    ReplayBuffer,
)
from .forward_model import (
    ForwardModel,
    LinearForwardModel,
    PrecisionWeighting,
    build_forward_model,
    load_surface_spec,
)
from .free_energy import ExpectedFreeEnergy, FreeEnergyBreakdown
from .hindsight_client import HindsightClient
from .learn_step import AcceptorComparison, LearningSignal, LearnStep
from .predict_step import (
    PredictiveContext,
    PredictStep,
    ScoredCandidate,
    Trajectory,
    TrajectoryStep,
)
from .surfaces import SurfaceEncoder, SurfaceGroup, SurfaceSpec

__all__ = [
    "Acceptor",
    "AcceptorComparison",
    "AcceptorScore",
    "ContinualCouplingFormation",
    "ContinualLearning",
    "CouplingProposal",
    "Episode",
    "ExpectedFreeEnergy",
    "FormationOutcome",
    "ForwardModel",
    "FreeEnergyBreakdown",
    "HindsightClient",
    "LearnStep",
    "LearningSignal",
    "LinearForwardModel",
    "PrecisionWeighting",
    "PredictLearnConfig",
    "PredictStep",
    "PredictiveContext",
    "ReplayBuffer",
    "ScoredCandidate",
    "SurfaceEncoder",
    "SurfaceGroup",
    "SurfaceSpec",
    "Trajectory",
    "TrajectoryStep",
    "build_forward_model",
    "load_surface_spec",
]

__version__ = "0.1.0"
