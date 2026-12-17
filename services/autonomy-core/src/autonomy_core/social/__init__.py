"""
Social Cognition Package — Theory of Mind, Mirror Neurons, Empathy, Joint Attention, Cultural Evolution.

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

from autonomy_core.social.joint_attention import (
    JointAttention,
    AttentionTarget,
    GazeDirection,
    JointAttentionEpisode,
    AttentionTargetType,
    JointAttentionState,
    establish_joint_attention,
    track_common_ground,
    coordinate_gaze,
)

from autonomy_core.social.cultural_evolution import (
    CulturalEvolution,
    CulturalUnit,
    AgentCultureProfile,
    CulturalUnitType,
    TransmissionMode,
    transmit_cultural_unit,
    innovate_cultural_unit,
    learn_norm,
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

    # Joint Attention
    "JointAttention",
    "AttentionTarget",
    "GazeDirection",
    "JointAttentionEpisode",
    "AttentionTargetType",
    "JointAttentionState",
    "establish_joint_attention",
    "track_common_ground",
    "coordinate_gaze",

    # Cultural Evolution
    "CulturalEvolution",
    "CulturalUnit",
    "AgentCultureProfile",
    "CulturalUnitType",
    "TransmissionMode",
    "transmit_cultural_unit",
    "innovate_cultural_unit",
    "learn_norm",
]
