"""
Affective Neuroscience Package — Panksepp's 7 Systems + Interoception + Allostasis.

Phase 2C: Affective Neuroscience
"""

from autonomy_core.affect.seeking import (
    SeekingSystem,
    SeekingSignal,
    AppetitiveGoal,
    SeekingMode,
    activate_seeking,
    compute_reward_prediction_error,
)

from autonomy_core.affect.rage import (
    RageSystem,
    RageSignal,
    RageEpisode,
    RageTrigger,
    RageIntensity,
    trigger_rage,
    goal_blocked,
)

from autonomy_core.affect.fear import (
    FearSystem,
    FearSignal,
    FearMemory,
    FearTrigger,
    FearResponse,
    detect_threat,
    condition_fear,
    extinguish_fear,
)

from autonomy_core.affect.lust import (
    LustSystem,
    LustSignal,
    PairBond,
    LustTrigger,
    LustIntensity,
    activate_lust,
    interact_with_partner,
)

from autonomy_core.affect.care import (
    CareSystem,
    CareSignal,
    AttachmentBond,
    CareTrigger,
    CareIntensity,
    activate_care,
    provide_care,
)

from autonomy_core.affect.panic_grief import (
    PanicGriefSystem,
    PanicSignal,
    GriefProcess,
    PanicTrigger,
    GriefStage,
    PanicIntensity,
    trigger_panic,
    separation_event,
)

from autonomy_core.affect.play import (
    PlaySystem,
    PlaySignal,
    PlaySession,
    PlayType,
    PlayIntensity,
    initiate_play,
    end_play_session,
)

from autonomy_core.affect.interoception import (
    InteroceptionSystem,
    VisceralSignal,
    BodyBudget,
    VisceralState,
    HomeostaticVariable,
    update_homeostatic_variable,
    check_body_budget,
)

from autonomy_core.affect.allostasis import (
    AllostasisSystem,
    AllostaticSignal,
    AllostaticBudget,
    AllostaticMode,
    AllostaticThreat,
    predict_allostatic_demand,
    allocate_allostatic_resources,
)

__all__ = [
    # SEEKING
    "SeekingSystem",
    "SeekingSignal",
    "AppetitiveGoal",
    "SeekingMode",
    "activate_seeking",
    "compute_reward_prediction_error",

    # RAGE
    "RageSystem",
    "RageSignal",
    "RageEpisode",
    "RageTrigger",
    "RageIntensity",
    "trigger_rage",
    "goal_blocked",

    # FEAR
    "FearSystem",
    "FearSignal",
    "FearMemory",
    "FearTrigger",
    "FearResponse",
    "detect_threat",
    "condition_fear",
    "extinguish_fear",

    # LUST
    "LustSystem",
    "LustSignal",
    "PairBond",
    "LustTrigger",
    "LustIntensity",
    "activate_lust",
    "interact_with_partner",

    # CARE
    "CareSystem",
    "CareSignal",
    "AttachmentBond",
    "CareTrigger",
    "CareIntensity",
    "activate_care",
    "provide_care",

    # PANIC/GRIEF
    "PanicGriefSystem",
    "PanicSignal",
    "GriefProcess",
    "PanicTrigger",
    "GriefStage",
    "PanicIntensity",
    "trigger_panic",
    "separation_event",

    # PLAY
    "PlaySystem",
    "PlaySignal",
    "PlaySession",
    "PlayType",
    "PlayIntensity",
    "initiate_play",
    "end_play_session",

    # Interoception
    "InteroceptionSystem",
    "VisceralSignal",
    "BodyBudget",
    "VisceralState",
    "HomeostaticVariable",
    "update_homeostatic_variable",
    "check_body_budget",

    # Allostasis
    "AllostasisSystem",
    "AllostaticSignal",
    "AllostaticBudget",
    "AllostaticMode",
    "AllostaticThreat",
    "predict_allostatic_demand",
    "allocate_allostatic_resources",
]
