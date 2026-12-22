"""Steps Package — autonomous tick step classes (Epic 7.2).

The eleven decomposed cognitive-primitive steps of the autonomous tick,
ported from ``coupling_architecture.autonomous_v2.steps`` and adapted to
eidos service boundaries (dependency injection, fail-soft periphery,
governed execution paths).

Step classes (execution order per the Epic 7.3 TickPipeline — data
dependencies are authoritative; MOTIVE precedes PERCEIVE/PREDICT because
the apperception context carries the leading motive and PredictStep takes
``leading_motive`` as a hard input, matching the source pipeline):

    ScanStep        — coupling stress detection (StressSignal)
    MotiveStep      — leading motive selection (MotiveResult)
    PerceiveStep    — apperception synthesis (thought vector)
    PredictStep     — forward model / predictive phase (PredictiveContext)
    GoalStep        — goal generation + monitoring (bankruptcy-gated)
    PrioritizeStep  — coupling priority resolution
    RealityTestStep — 7-factor viability gate (ViabilityResult)
    ActivateStep    — G-minimized activation via EffectGateway
    LearnStep       — acceptor comparison, mastery, meaning, SOUL update
    DreamStep       — activation-outcome recording (identity dream cycle)
    VoiceStep       — stress-triggered bicameral voice spawning

Support modules (not step classes):
    constants         — ported maps/thresholds (source autonomous_constants)
    adapters          — StressSignal view adapters (couplings/metadata)
    bankruptcy        — BankruptcyGate (architectural bankruptcy hard gate)
    mastery_detector  — MasteryDetector (Bandura attribution for LearnStep)

No circular imports: steps depend only on leaf autonomy_core modules
(motive, goal, goal_monitor, reality_test, expected_free_energy, meaning)
plus eidos_shared types; nothing imports steps yet (TickPipeline 7.3 does).
"""

from .activate_step import ActivateResult, ActivateStep
from .adapters import (
    stress_couplings,
    stress_metadata,
    stress_source_name,
    stress_voice_attribution,
)
from .bankruptcy import BankruptcyDecision, BankruptcyGate
from .constants import (
    COUPLING_PRECISION,
    GOAL_SOURCE_TO_COUPLING,
    PREDICT_STEP_CONFIG,
    VOICE_COUPLING_MAP,
)
from .dream_step import DreamCycleLog, DreamResult, DreamStep
from .goal_step import GoalStep, GoalStepResult
from .learn_step import AcceptorComparison, LearnResult, LearnStep
from .mastery_detector import MasteryDetector, MasteryEvent
from .motive_step import MotiveResult, MotiveStep
from .perceive_step import PerceiveResult, PerceiveStep
from .predict_step import PlanContext, PredictStep, PredictiveContext, PrecisionWeighting
from .prioritize_step import PrioritizeResult, PrioritizeStep
from .reality_test_step import RealityTestResult, RealityTestStep
from .scan_step import ScanResult, ScanStep
from .stress_history_step import StressHistoryResult, StressHistoryStep
from .voice_step import VoiceResult, VoiceStep

__all__ = [
    # Step classes + results
    "ActivateResult",
    "ActivateStep",
    "DreamCycleLog",
    "DreamResult",
    "DreamStep",
    "GoalStep",
    "GoalStepResult",
    "AcceptorComparison",
    "LearnResult",
    "LearnStep",
    "MotiveResult",
    "MotiveStep",
    "PerceiveResult",
    "PerceiveStep",
    "PlanContext",
    "PredictStep",
    "PredictiveContext",
    "PrecisionWeighting",
    "PrioritizeResult",
    "PrioritizeStep",
    "RealityTestResult",
    "RealityTestStep",
    "ScanResult",
    "ScanStep",
    "StressHistoryResult",
    "StressHistoryStep",
    "VoiceResult",
    "VoiceStep",
    # Support
    "BankruptcyDecision",
    "BankruptcyGate",
    "MasteryDetector",
    "MasteryEvent",
    "COUPLING_PRECISION",
    "GOAL_SOURCE_TO_COUPLING",
    "PREDICT_STEP_CONFIG",
    "VOICE_COUPLING_MAP",
    "stress_couplings",
    "stress_metadata",
    "stress_source_name",
    "stress_voice_attribution",
]