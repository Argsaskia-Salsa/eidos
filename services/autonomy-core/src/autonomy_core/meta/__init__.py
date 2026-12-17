"""
Metacognition Package — Monitoring, Feeling of Knowing, Agency, Error Monitoring.

Phase 2B: Metacognition & Self-Regulation
"""

from autonomy_core.meta.monitoring import (
    MetacognitiveMonitor,
    MetacognitiveJudgment,
    UncertaintyEstimate,
    PreMortemResult,
    MonitoringTarget,
    ConfidenceLevel,
    monitor_cognition,
    quantify_decision_uncertainty,
    run_premortem,
)

from autonomy_core.meta.feeling_of_knowing import (
    FeelingOfKnowing,
    FoKJudgment,
    MemoryProbe,
    RetrievalAttempt,
    MemoryState,
    FoKJudgmentType,
    assess_knowing,
    predict_retrieval_effort,
    record_retrieval_attempt,
)

from autonomy_core.meta.agency import (
    AgencyModule,
    AgencyJudgment,
    ActionOutcome,
    AuthorshipAttribution,
    AgencySource,
    IntentionalityLevel,
    attribute_ownership,
    detect_intervention,
    compare_intention,
)

from autonomy_core.meta.error_monitoring import (
    ErrorMonitor,
    ErrorSignal,
    ErrorEvent,
    ConflictSignal,
    ErrorType,
    ErrorSeverity,
    detect_error,
    monitor_conflict,
    get_post_error_slowing,
)

__all__ = [
    # Monitoring
    "MetacognitiveMonitor",
    "MetacognitiveJudgment",
    "UncertaintyEstimate",
    "PreMortemResult",
    "MonitoringTarget",
    "ConfidenceLevel",
    "monitor_cognition",
    "quantify_decision_uncertainty",
    "run_premortem",

    # Feeling of Knowing
    "FeelingOfKnowing",
    "FoKJudgment",
    "MemoryProbe",
    "RetrievalAttempt",
    "MemoryState",
    "FoKJudgmentType",
    "assess_knowing",
    "predict_retrieval_effort",
    "record_retrieval_attempt",

    # Agency
    "AgencyModule",
    "AgencyJudgment",
    "ActionOutcome",
    "AuthorshipAttribution",
    "AgencySource",
    "IntentionalityLevel",
    "attribute_ownership",
    "detect_intervention",
    "compare_intention",

    # Error Monitoring
    "ErrorMonitor",
    "ErrorSignal",
    "ErrorEvent",
    "ConflictSignal",
    "ErrorType",
    "ErrorSeverity",
    "detect_error",
    "monitor_conflict",
    "get_post_error_slowing",
]
