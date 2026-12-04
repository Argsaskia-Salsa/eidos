"""
Social Cognition Package — Theory of Mind, Mirror Neurons, Empathy.

Phase 2A: Social Cognition & Theory of Mind
"""

from autonomy_core.social.theory_of_mind import (
    TheoryOfMind,
    Belief,
    Desire,
    Intention,
    BeliefState,
    BeliefType,
    DesireType,
    model_agent_beliefs,
    predict_agent_intentions,
    run_false_belief_task,
)

from autonomy_core.social.mirror_neurons import (
    MirrorNeuronSystem,
    ObservedAction,
    MotorSimulation,
    EmotionalContagion,
    ImitationAttempt,
    ObservationType,
    ResonanceType,
    simulate_observed_action,
    resonate_emotion,
    imitate_skill,
)

from autonomy_core.social.empathy import (
    EmpathyEngine,
    EmpathyResponse,
    PerspectiveState,
    EmpathyType,
    EmpathyTrigger,
    empathize_with,
    regulate_empathic_distress,
    take_perspective,
)

__all__ = [
    # Theory of Mind
    "TheoryOfMind",
    "Belief",
    "Desire",
    "Intention",
    "BeliefState",
    "BeliefType",
    "DesireType",
    "model_agent_beliefs",
    "predict_agent_intentions",
    "run_false_belief_task",

    # Mirror Neurons
    "MirrorNeuronSystem",
    "ObservedAction",
    "MotorSimulation",
    "EmotionalContagion",
    "ImitationAttempt",
    "ObservationType",
    "ResonanceType",
    "simulate_observed_action",
    "resonate_emotion",
    "imitate_skill",

    # Empathy
    "EmpathyEngine",
    "EmpathyResponse",
    "PerspectiveState",
    "EmpathyType",
    "EmpathyTrigger",
    "empathize_with",
    "regulate_empathic_distress",
    "take_perspective",
]