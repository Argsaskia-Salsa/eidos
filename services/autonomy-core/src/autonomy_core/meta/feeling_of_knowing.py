"""
Feeling of Knowing (FoK) — Tip-of-the-tongue states, familiarity vs recollection, retrieval prediction.

Implements:
- Tip-of-the-tongue (TOT) states for memory retrieval
- Familiarity vs recollection discrimination
- Retrieval effort prediction
- FoK accuracy tracking
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any
import uuid
import math


class MemoryState(Enum):
    """States of memory access."""
    TOT = "tot"                    # Tip-of-the-tongue (know but can't retrieve)
    FAMILIAR = "familiar"          # Familiarity without recollection
    RECOLLECTION = "recollection"  # Full recollection with details
    UNKNOWN = "unknown"            # No familiarity
    PARTIAL = "partial"            # Partial retrieval


class FoKJudgmentType(Enum):
    """Types of FoK judgments."""
    RETRIEVABILITY = "retrievability"   # "Will I be able to recall this?"
    FAMILIARITY = "familiarity"         # "Have I encountered this before?"
    CONFIDENCE = "confidence"           # "How confident am I in my answer?"


@dataclass
class FoKJudgment:
    """A single Feeling of Knowing judgment."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    query: str = ""                      # The memory query
    judgment_type: FoKJudgmentType = FoKJudgmentType.RETRIEVABILITY
    predicted_retrievability: float = 0.5  # 0-1: How likely to retrieve
    confidence: float = 0.5               # Subjective confidence in judgment
    memory_state: MemoryState = MemoryState.UNKNOWN
    actual_retrieved: bool | None = None  # Whether retrieval succeeded
    retrieval_time_ms: float | None = None
    retrieval_accuracy: float | None = None  # Accuracy of retrieved content
    calibration_error: float | None = None
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    context: dict[str, Any] = field(default_factory=dict)


@dataclass
class MemoryProbe:
    """A memory probe for testing FoK."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    cue: str = ""                        # Retrieval cue
    target: str = ""                     # Target memory
    domain: str = ""                     # Domain (semantic, episodic, procedural)
    difficulty: float = 0.5              # 0-1: Expected difficulty
    related_cues: list[str] = field(default_factory=list)


@dataclass
class RetrievalAttempt:
    """Record of a retrieval attempt."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    probe_id: str = ""
    fok_judgment: FoKJudgment | None = None
    retrieved_content: str | None = None
    success: bool = False
    accuracy: float = 0.0                # 0-1: How accurate the retrieval
    time_ms: float = 0.0
    partial_info: list[str] = field(default_factory=list)  # Partial info retrieved
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


class FeelingOfKnowing:
    """
    Feeling of Knowing (FoK) system for memory retrieval prediction.

    Functions:
    1. Make FoK judgments before retrieval attempts
    2. Discriminate familiarity vs recollection
    3. Predict retrieval success and effort
    4. Track FoK accuracy (calibration)
    4. Model tip-of-the-tongue states
    """

    def __init__(self, self_agent_id: str = "autonomy_core"):
        self.self_agent_id = self_agent_id
        self.fok_judgments: list[FoKJudgment] = []
        self.retrieval_attempts: list[RetrievalAttempt] = []
        self.memory_probes: dict[str, MemoryProbe] = {}

        # FoK parameters
        self.familiarity_weight = 0.4
        self.recollection_weight = 0.6
        self.accessibility_threshold = 0.3  # Below this = TOT likely
        self.calibration_window = 50

    def make_fok_judgment(
        self,
        query: str,
        judgment_type: FoKJudgmentType = FoKJudgmentType.RETRIEVABILITY,
        cue_familiarity: float = 0.5,
        partial_access: float = 0.0,
        domain_knowledge: float = 0.5,
        context: dict[str, Any] | None = None
    ) -> FoKJudgment:
        """
        Make a Feeling of Knowing judgment.

        Args:
            query: The memory query
            judgment_type: Type of FoK judgment
            cue_familiarity: How familiar the cue feels (0-1)
            partial_access: Amount of partial info accessible (0-1)
            domain_knowledge: Knowledge in this domain (0-1)
            context: Additional context

        Returns:
            FoKJudgment
        """
        # Compute predicted retrievability
        # Based on: cue familiarity, partial access, domain knowledge
        predicted = (
            cue_familiarity * self.familiarity_weight +
            partial_access * 0.3 +
            domain_knowledge * 0.2
        )
        predicted = max(0.0, min(1.0, predicted))

        # Determine memory state
        if predicted > 0.7 and partial_access > 0.5:
            state = MemoryState.RECOLLECTION
        elif predicted > 0.5 and partial_access > 0.2:
            state = MemoryState.FAMILIAR
        elif predicted > self.accessibility_threshold and partial_access < 0.3:
            state = MemoryState.TOT
        elif partial_access > 0.1:
            state = MemoryState.PARTIAL
        else:
            state = MemoryState.UNKNOWN

        # Confidence in the FoK judgment itself
        confidence = (cue_familiarity + domain_knowledge) / 2

        judgment = FoKJudgment(
            query=query,
            judgment_type=judgment_type,
            predicted_retrievability=predicted,
            confidence=confidence,
            memory_state=state,
            context={
                "cue_familiarity": cue_familiarity,
                "partial_access": partial_access,
                "domain_knowledge": domain_knowledge,
                **(context or {})
            }
        )

        self.fok_judgments.append(judgment)
        return judgment

    def predict_retrieval_effort(
        self,
        query: str,
        cue_familiarity: float,
        domain_knowledge: float
    ) -> dict[str, float]:
        """
        Predict retrieval effort and time.

        Returns:
            Dict with predicted_time_ms, effort_level, success_probability
        """
        # Higher familiarity and knowledge = faster, easier retrieval
        base_time = 2000  # ms
        familiarity_factor = 1.0 - cue_familiarity * 0.5
        knowledge_factor = 1.0 - domain_knowledge * 0.3

        predicted_time = base_time * familiarity_factor * knowledge_factor
        predicted_time = max(200, min(10000, predicted_time))

        effort = 1.0 - (cue_familiarity + domain_knowledge) / 2
        success_prob = (cue_familiarity + domain_knowledge) / 2

        return {
            "predicted_time_ms": predicted_time,
            "effort_level": effort,
            "success_probability": success_prob
        }

    def attempt_retrieval(
        self,
        probe_id: str,
        retrieved_content: str | None,
        success: bool,
        accuracy: float,
        time_ms: float,
        partial_info: list[str] | None = None
    ) -> RetrievalAttempt:
        """
        Record a retrieval attempt and update FoK calibration.

        Args:
            probe_id: The memory probe ID
            retrieved_content: What was retrieved
            success: Whether retrieval succeeded
            accuracy: Accuracy of retrieved content (0-1)
            time_ms: Retrieval time
            partial_info: Any partial information retrieved

        Returns:
            RetrievalAttempt
        """
        # Find the FoK judgment for this probe
        fok_judgment = None
        for j in reversed(self.fok_judgments):
            if j.context.get("probe_id") == probe_id:
                fok_judgment = j
                break

        attempt = RetrievalAttempt(
            probe_id=probe_id,
            fok_judgment=fok_judgment,
            retrieved_content=retrieved_content,
            success=success,
            accuracy=accuracy,
            time_ms=time_ms,
            partial_info=partial_info or []
        )

        self.retrieval_attempts.append(attempt)

        # Update FoK judgment with actual outcome
        if fok_judgment:
            fok_judgment.actual_retrieved = success
            fok_judgment.retrieval_time_ms = time_ms
            fok_judgment.retrieval_accuracy = accuracy
            if success:
                fok_judgment.calibration_error = fok_judgment.predicted_retrievability - 1.0
            else:
                fok_judgment.calibration_error = fok_judgment.predicted_retrievability - 0.0

        return attempt

    def register_probe(self, probe: MemoryProbe) -> None:
        """Register a memory probe for testing."""
        self.memory_probes[probe.id] = probe

    def get_fok_calibration(self, window: int | None = None) -> dict[str, float]:
        """Get FoK calibration metrics."""
        w = window or self.calibration_window
        recent = [j for j in self.fok_judgments[-w:] if j.calibration_error is not None]

        if not recent:
            return {
                "mean_calibration_error": 0.0,
                "mean_absolute_error": 0.0,
                "gamma_correlation": 0.0,
                "resolution": 0.0,
                "n_judgments": 0
            }

        errors = [j.calibration_error for j in recent if j.calibration_error is not None]
        abs_errors = [abs(e) for e in errors]

        if not errors:
            return {
                "mean_calibration_error": 0.0,
                "mean_absolute_error": 0.0,
                "gamma_correlation": 0.0,
                "resolution": 0.0,
                "n_judgments": 0
            }

        mean_error = sum(errors) / len(errors)
        mean_abs_error = sum(abs_errors) / len(abs_errors)

        # Gamma correlation (Goodman-Kruskal) - simplified
        # Correlation between predicted retrievability and actual outcome
        pred = [j.predicted_retrievability for j in recent]
        actual = [1.0 if j.actual_retrieved else 0.0 for j in recent]

        if len(set(pred)) > 1 and len(set(actual)) > 1:
            # Simplified gamma
            concordant = 0
            discordant = 0
            for i in range(len(pred)):
                for j in range(i+1, len(pred)):
                    if (pred[i] - pred[j]) * (actual[i] - actual[j]) > 0:
                        concordant += 1
                    elif (pred[i] - pred[j]) * (actual[i] - actual[j]) < 0:
                        discordant += 1
            gamma = (concordant - discordant) / max(1, concordant + discordant)
        else:
            gamma = 0.0

        # Resolution: variance in predictions for different outcomes
        pred_retrieved = [p for p, a in zip(pred, actual) if a == 1.0]
        pred_not = [p for p, a in zip(pred, actual) if a == 0.0]
        resolution = 0.0
        if pred_retrieved and pred_not:
            resolution = abs(sum(pred_retrieved)/len(pred_retrieved) - sum(pred_not)/len(pred_not))

        return {
            "mean_calibration_error": mean_error,
            "mean_absolute_error": mean_abs_error,
            "gamma_correlation": gamma,
            "resolution": resolution,
            "n_judgments": len(recent)
        }

    def get_tot_rate(self, window: int | None = None) -> float:
        """Get tip-of-the-tongue rate."""
        w = window or self.calibration_window
        recent = [j for j in self.fok_judgments[-w:]]
        if not recent:
            return 0.0
        tot_count = sum(1 for j in recent if j.memory_state == MemoryState.TOT)
        return tot_count / len(recent)

    def get_memory_state_distribution(self, window: int | None = None) -> dict[str, float]:
        """Get distribution of memory states."""
        w = window or self.calibration_window
        recent = [j for j in self.fok_judgments[-w:]]
        if not recent:
            return {}

        counts = {}
        for state in MemoryState:
            counts[state.value] = sum(1 for j in recent if j.memory_state == state)

        total = len(recent)
        return {k: v/total for k, v in counts.items()}

    def predict_knowledge_gap(self, domain: str, queries: list[str]) -> dict[str, float]:
        """
        Predict knowledge gaps in a domain based on FoK history.

        Returns:
            Dict of query -> predicted retrievability
        """
        domain_judgments = [
            j for j in self.fok_judgments
            if j.context.get("domain") == domain
        ]

        if not domain_judgments:
            return {q: 0.5 for q in queries}

        # Average retrievability for this domain
        avg_retrievability = sum(j.predicted_retrievability for j in domain_judgments) / len(domain_judgments)

        return {q: avg_retrievability for q in queries}

    def export_state(self) -> dict:
        """Export FoK state."""
        cal = self.get_fok_calibration()
        tot_rate = self.get_tot_rate()
        state_dist = self.get_memory_state_distribution()

        return {
            "self_agent_id": self.self_agent_id,
            "total_judgments": len(self.fok_judgments),
            "total_attempts": len(self.retrieval_attempts),
            "memory_probes": len(self.memory_probes),
            "calibration": cal,
            "tot_rate": tot_rate,
            "memory_state_distribution": state_dist,
            "parameters": {
                "familiarity_weight": self.familiarity_weight,
                "recollection_weight": self.recollection_weight,
                "accessibility_threshold": self.accessibility_threshold
            }
        }


# MCP Tool Interface Functions

def assess_knowing(query: str, cue_familiarity: float, partial_access: float, domain_knowledge: float) -> dict[str, Any]:
    """
    MCP Tool: Assess Feeling of Knowing for a query.

    Args:
        query: The memory query
        cue_familiarity: How familiar the cue feels (0-1)
        partial_access: Partial information accessible (0-1)
        domain_knowledge: Knowledge in this domain (0-1)

    Returns:
        FoKJudgment with predicted retrievability and memory state
    """
    return {
        "tool": "assess_knowing",
        "query": query,
        "cue_familiarity": cue_familiarity,
        "partial_access": partial_access,
        "domain_knowledge": domain_knowledge,
        "status": "interface_only"
    }


def predict_retrieval_effort(query: str, cue_familiarity: float, domain_knowledge: float) -> dict[str, Any]:
    """
    MCP Tool: Predict retrieval effort and time.

    Args:
        query: The memory query
        cue_familiarity: Cue familiarity (0-1)
        domain_knowledge: Domain knowledge (0-1)

    Returns:
        Predicted effort, time, and success probability
    """
    return {
        "tool": "predict_retrieval_effort",
        "query": query,
        "cue_familiarity": cue_familiarity,
        "domain_knowledge": domain_knowledge,
        "status": "interface_only"
    }


def record_retrieval_attempt(probe_id: str, success: bool, accuracy: float, time_ms: float) -> dict[str, Any]:
    """
    MCP Tool: Record a retrieval attempt for FoK calibration.

    Args:
        probe_id: Memory probe ID
        success: Whether retrieval succeeded
        accuracy: Accuracy of retrieved content
        time_ms: Retrieval time in milliseconds

    Returns:
        RetrievalAttempt
    """
    return {
        "tool": "record_retrieval_attempt",
        "probe_id": probe_id,
        "success": success,
        "accuracy": accuracy,
        "time_ms": time_ms,
        "status": "interface_only"
    }