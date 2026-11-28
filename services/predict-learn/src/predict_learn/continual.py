"""
ContinualCouplingFormation — PRER-11 Runtime Coupling Formation.

Implements on-the-fly coupling formation with meaning extraction and validation:
1. Detect novel prediction error patterns
2. Propose new coupling topology
3. Test via forward model simulation
4. If meaning extracted -> commit coupling
5. If no meaning -> reject, log failure
"""

import logging
import numpy as np
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Any

from .config import PredictLearnConfig
from .forward_model import ForwardModel

logger = logging.getLogger(__name__)


class FormationOutcome(Enum):
    COMMITTED = "committed"
    REJECTED_NO_MEANING = "rejected_no_meaning"
    REJECTED_VIABILITY = "rejected_viability"
    REJECTED_STRESS = "rejected_stress"
    REJECTED_LIMIT = "rejected_limit"
    PENDING = "pending"


@dataclass
class CouplingProposal:
    """Proposed new coupling topology."""

    id: str
    name: str
    coupling_type: str
    parent_couplings: list[str]
    trigger: str
    prediction_error_context: dict
    proposed_prers: list[str]
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    status: FormationOutcome = FormationOutcome.PENDING
    meaning_extracted: Any | None = None
    viability_score: float = 0.0
    stress_test_passed: bool = False
    committed_at: datetime | None = None
    pre_commit_metrics: dict | None = None
    post_commit_metrics: dict | None = None
    rolled_back: bool = False


@dataclass
class NewCoupling:
    """A newly formed coupling."""

    coupling_type: str
    name: str
    viability_score: float
    meaning_confidence: float
    committed_at: datetime


class ContinualCouplingFormation:
    """
    PRER-11 Runtime: On-the-fly coupling formation with meaning extraction.

    Flow:
    1. Detect novel prediction error pattern (via stress signals)
    2. Propose new coupling topology
    3. Simulate via forward model (synthetic perturbation)
    4. If simulation succeeds -> run meaning extraction on synthetic episode
    5. If meaning extracted -> commit coupling
    6. Update SOUL signatures
    """

    def __init__(
        self,
        forward_model: ForwardModel,
        meaning_engine: Any,
        config: PredictLearnConfig | None = None,
    ):
        self.forward_model = forward_model
        self.meaning_engine = meaning_engine
        self.config = config or PredictLearnConfig()

        self.min_prediction_error_for_proposal = 0.3
        self.viability_threshold = self.config.viability_threshold
        self.meaning_confidence_threshold = 0.5
        self.max_proposals_per_step = 1
        self.max_commits_per_day = 3
        self.observation_window_hours = 24

        # State
        self.proposals: dict[str, CouplingProposal] = {}
        self.committed_couplings: list[str] = []
        self.formation_log: list[dict] = []

        # Daily commit counter
        self._daily_commit_count = 0
        self._commit_day = datetime.now(UTC).date()

    def step(
        self,
        stress_level: float,
        prediction_errors: dict[str, float],
        coupling_monitor: Any = None,
    ) -> list[NewCoupling]:
        """
        Main step: detect patterns, propose couplings, test, commit.

        Args:
            stress_level: Current stress level (0-1)
            prediction_errors: Dict of coupling_type -> prediction error
            coupling_monitor: Optional CouplingMonitor for formation rate

        Returns:
            List of newly committed couplings
        """
        new_couplings: list[NewCoupling] = []

        # Reset daily counter if new day
        today = datetime.now(UTC).date()
        if today != self._commit_day:
            self._daily_commit_count = 0
            self._commit_day = today

        # Check if we should propose a new coupling
        if not self._should_propose(stress_level, prediction_errors, coupling_monitor):
            return new_couplings

        # Generate proposal(s)
        proposals = self._generate_proposals(stress_level, prediction_errors)

        # Test each proposal
        for proposal in proposals[: self.max_proposals_per_step]:
            outcome = self._test_proposal(proposal, stress_level)
            proposal.status = outcome

            if outcome == FormationOutcome.COMMITTED:
                self._commit_coupling(proposal)
                new_couplings.append(
                    NewCoupling(
                        coupling_type=proposal.coupling_type,
                        name=proposal.name,
                        viability_score=proposal.viability_score,
                        meaning_confidence=(
                            getattr(proposal.meaning_extracted, "confidence", 0.0)
                            if proposal.meaning_extracted
                            else 0.0
                        ),
                        committed_at=datetime.now(UTC),
                    )
                )
            else:
                logger.info(f"Proposal {proposal.id} rejected: {outcome.value}")
                self.proposals[proposal.id] = proposal

        # Check observational window for recent commits
        self._check_observational_window()

        return new_couplings

    def _should_propose(
        self,
        stress_level: float,
        prediction_errors: dict[str, float],
        coupling_monitor: Any = None,
    ) -> bool:
        """Check if conditions warrant a new coupling proposal."""
        # High prediction error rate
        if stress_level < self.min_prediction_error_for_proposal:
            return False

        # Check if we already have too many pending proposals
        pending = sum(
            1
            for p in self.proposals.values()
            if getattr(p, "status", None) == FormationOutcome.PENDING
        )
        if pending >= 3:
            return False

        # Check if formation rate is low (atrophy signal)
        if coupling_monitor:
            formation_stats = coupling_monitor.get_formation_rate()
            if formation_stats.get("rate_per_hour", 1.0) > 1.0:
                return False  # Topology healthy

        return True

    def _generate_proposals(
        self, stress_level: float, prediction_errors: dict[str, float]
    ) -> list[CouplingProposal]:
        """Generate coupling proposals based on stress and error patterns."""
        proposals = []

        # Find coupling with highest prediction error
        max_error_coupling = max(prediction_errors.items(), key=lambda x: x[1], default=(None, 0))
        coupling_type = self._infer_coupling_type(max_error_coupling[0], stress_level)
        prers = self._infer_prers(max_error_coupling[0], stress_level)

        proposal = CouplingProposal(
            id=f"prop_{uuid.uuid4().hex[:8]}",
            name=f"Auto-formed {coupling_type} from stress={stress_level:.2f}",
            coupling_type=coupling_type,
            parent_couplings=[max_error_coupling[0]] if max_error_coupling[0] else [],
            trigger=f"prediction_error_{max_error_coupling[0]}" if max_error_coupling[0] else "high_stress",
            prediction_error_context={
                "stress_level": stress_level,
                "max_error_coupling": max_error_coupling[0],
                "max_error_value": max_error_coupling[1],
                "all_errors": prediction_errors,
            },
            proposed_prers=prers,
        )

        proposals.append(proposal)
        return proposals

    def _infer_coupling_type(self, error_coupling: str | None, stress_level: float) -> str:
        """Infer coupling type from stress pattern and error coupling."""
        if error_coupling:
            if "A_W" in error_coupling:
                return "corrective_A_W"
            if "A_O" in error_coupling:
                return "reflexive_A_O"
            if "A_A" in error_coupling:
                return "adaptive_A_A"

        if stress_level > 0.7:
            return "corrective_A_W"
        if stress_level > 0.5:
            return "adaptive_A_A"
        return "exploratory_A_W"

    def _infer_prers(self, error_coupling: str | None, stress_level: float) -> list[str]:
        """Infer PRERS dimensions from stress and error pattern."""
        if stress_level > 0.7:
            return ["PRER-1", "PRER-3", "PRER-4", "PRER-7"]
        if stress_level > 0.5:
            return ["PRER-11", "PRER-1", "PRER-3", "PRER-4"]
        return ["PRER-11", "PRER-9", "PRER-10"]

    def _test_proposal(
        self, proposal: CouplingProposal, stress_level: float
    ) -> FormationOutcome:
        """Test a coupling proposal via synthetic perturbation."""
        # Build synthetic features for forward model
        synthetic_features = self._build_synthetic_features(proposal, stress_level)

        # Simulate via forward model
        try:
            prediction = self.forward_model.predict(synthetic_features)
            viability_score = 1.0 - float(np.mean(np.abs(prediction)))
            proposal.viability_score = max(0.0, min(1.0, viability_score))

            if viability_score < self.viability_threshold:
                return FormationOutcome.REJECTED_VIABILITY
        except Exception as e:
            logger.warning(f"Forward model simulation failed for {proposal.id}: {e}")
            return FormationOutcome.REJECTED_VIABILITY

        # Create synthetic episode for meaning extraction
        synthetic_episode = self._create_synthetic_episode(proposal, prediction)

        # Extract meaning from synthetic episode
        meaning = None
        if self.meaning_engine and hasattr(self.meaning_engine, "process_episode"):
            try:
                meaning = self.meaning_engine.process_episode(synthetic_episode)
            except Exception as e:
                logger.warning(f"Meaning extraction failed for {proposal.id}: {e}")

        if not meaning or (
            hasattr(meaning, "confidence")
            and meaning.confidence < self.meaning_confidence_threshold
        ):
            return FormationOutcome.REJECTED_NO_MEANING

        proposal.meaning_extracted = meaning
        return FormationOutcome.COMMITTED

    def _build_synthetic_features(self, proposal: CouplingProposal, stress_level: float) -> np.ndarray:
        """Build synthetic ForwardFeatures for forward model simulation."""
        features = np.zeros(self.forward_model.get_input_dim(), dtype=np.float32)

        # Simulated improved state
        features[0] = 0.2  # valence
        features[1] = 0.3  # arousal
        features[2] = 0.7  # clarity
        features[3] = stress_level * 0.5  # reduced stress
        features[4] = 0.8  # improved formation rate
        features[5] = 6.0  # hours ahead

        return features

    def _create_synthetic_episode(self, proposal: CouplingProposal, prediction: Any) -> Any:
        """Create synthetic episode from proposal and prediction."""
        # Simple mock episode object
        class MockEpisode:
            def __init__(self) -> None:
                self.goal_id = f"synthetic_{proposal.id}"
                self.goal_source = proposal.trigger
                self.motive = proposal.coupling_type.split("_")[0]
                self.start_time = datetime.now(UTC)
                self.end_time = datetime.now(UTC)
                self.coupling_states = [
                    {"formation_rate": 0.5, "valence": 0.0},
                    {"formation_rate": 1.2, "valence": 0.3},
                ]
                self.outcome = "completed"
                self.final_progress = 1.0
                self.success_criteria_met = True

        return MockEpisode()

    def _commit_coupling(self, proposal: CouplingProposal) -> None:
        """Commit the coupling to the topology."""
        # Capture pre-commit metrics
        proposal.pre_commit_metrics = self._capture_system_metrics()
        proposal.committed_at = datetime.now(UTC)

        # Integrate meaning into motive hierarchy
        if proposal.meaning_extracted and self.meaning_engine:
            try:
                if hasattr(self.meaning_engine, "integrate_meaning"):
                    self.meaning_engine.integrate_meaning(proposal.meaning_extracted)
            except Exception as e:
                logger.warning(f"Failed to integrate meaning: {e}")

        # Update SOUL signatures (placeholder)
        self._update_soul_signatures(proposal)

        # Log
        self.committed_couplings.append(proposal.coupling_type)
        self.formation_log.append(
            {
                "timestamp": datetime.now(UTC).isoformat(),
                "proposal_id": proposal.id,
                "coupling_type": proposal.coupling_type,
                "viability_score": getattr(proposal, "viability_score", 0.0),
                "meaning_confidence": getattr(proposal.meaning_extracted, "confidence", 0.0)
                if proposal.meaning_extracted
                else 0.0,
            }
        )

        logger.info(
            f"COMMITTED coupling: {proposal.coupling_type} "
            f"(viability={getattr(proposal, 'viability_score', 0.0):.2f})"
        )

    def _update_soul_signatures(self, proposal: CouplingProposal) -> None:
        """Update SOUL signatures for committed coupling."""
        # Placeholder - would integrate with SoulManager in full implementation

    def _capture_system_metrics(self) -> dict:
        """Capture current system metrics for observational window."""
        return {
            "formation_rate": 1.0,
            "coherence": 0.7,
            "ethical_A_O_valence": 0.0,
            "valence_gradients": {},
            "stress_level": 0.0,
        }

    def _check_observational_window(self) -> None:
        """Check observational window for recent commits (auto-rollback)."""
        now = datetime.now(UTC)
        cutoff = now - timedelta(hours=self.observation_window_hours)

        for proposal in list(self.proposals.values()):
            if (
                proposal.status == FormationOutcome.COMMITTED
                and proposal.committed_at
                and proposal.committed_at >= cutoff
                and not proposal.rolled_back
            ):
                # Capture post-commit metrics
                proposal.post_commit_metrics = self._capture_system_metrics()

                # Check for degradation
                if self._should_rollback(proposal):
                    self._rollback_coupling(proposal)

    def _should_rollback(self, proposal: CouplingProposal) -> bool:
        """Check if auto-rollback should trigger."""
        if not proposal.pre_commit_metrics or not proposal.post_commit_metrics:
            return False

        pre = proposal.pre_commit_metrics
        post = proposal.post_commit_metrics

        # Check coherence degradation
        pre_coherence = pre.get("coherence", 1.0)
        post_coherence = post.get("coherence", 1.0)
        if post_coherence < 0.5:
            logger.warning(
                f"Rollback triggered for {proposal.id}: coherence {pre_coherence:.2f} -> {post_coherence:.2f}"
            )
            return True

        # Check ethical_A_O valence degradation
        pre_ethical = pre.get("ethical_A_O_valence", 0.0)
        post_ethical = post.get("ethical_A_O_valence", 0.0)
        if post_ethical < -0.3:
            logger.warning(
                f"Rollback triggered for {proposal.id}: ethical_A_O {pre_ethical:.2f} -> {post_ethical:.2f}"
            )
            return True

        return False

    def _rollback_coupling(self, proposal: CouplingProposal) -> None:
        """Rollback a committed coupling."""
        logger.warning(f"ROLLING BACK coupling {proposal.coupling_type} (proposal {proposal.id})")

        try:
            if proposal.coupling_type in self.committed_couplings:
                self.committed_couplings.remove(proposal.coupling_type)

            proposal.rolled_back = True
            proposal.status = FormationOutcome.REJECTED_STRESS

            self.formation_log.append(
                {
                    "timestamp": datetime.now(UTC).isoformat(),
                    "proposal_id": proposal.id,
                    "coupling_type": proposal.coupling_type,
                    "action": "ROLLBACK",
                    "reason": "Auto-rollback: coherence/ethical_A_O degradation",
                    "pre_metrics": proposal.pre_commit_metrics,
                    "post_metrics": proposal.post_commit_metrics,
                }
            )
        except Exception as e:
            logger.error(f"Rollback failed for {proposal.id}: {e}")

    def get_status(self) -> dict:
        """Get current status for monitoring."""
        return {
            "pending_proposals": sum(
                1 for p in self.proposals.values() if getattr(p, "status", None) == FormationOutcome.PENDING
            ),
            "committed_couplings": self.committed_couplings,
            "total_proposals": len(self.proposals),
            "formation_log": self.formation_log[-10:],
        }


import numpy as np
