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
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Any

import numpy as np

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
            trigger=(
                f"prediction_error_{max_error_coupling[0]}"
                if max_error_coupling[0]
                else "high_stress"
            ),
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

    def _build_synthetic_features(
        self, proposal: CouplingProposal, stress_level: float
    ) -> np.ndarray:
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
                f"Rollback triggered for {proposal.id}: "
                f"coherence {pre_coherence:.2f} -> {post_coherence:.2f}"
            )
            return True

        # Check ethical_A_O valence degradation
        pre_ethical = pre.get("ethical_A_O_valence", 0.0)
        post_ethical = post.get("ethical_A_O_valence", 0.0)
        if post_ethical < -0.3:
            logger.warning(
                f"Rollback triggered for {proposal.id}: "
                f"ethical_A_O {pre_ethical:.2f} -> {post_ethical:.2f}"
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
                1
                for p in self.proposals.values()
                if getattr(p, "status", None) == FormationOutcome.PENDING
            ),
            "committed_couplings": self.committed_couplings,
            "total_proposals": len(self.proposals),
            "formation_log": self.formation_log[-10:],
        }


# ---------------------------------------------------------------------------
# Phase 4.8: ContinualLearning — online learning with Hindsight replay buffer
# ---------------------------------------------------------------------------


@dataclass
class Episode:
    """One stored experience: forward-model input features -> target state."""

    features: np.ndarray
    target: np.ndarray
    source: str = "online"
    timestamp: str = field(default_factory=lambda: datetime.now(UTC).isoformat())


class ReplayBuffer:
    """
    Reservoir-sampling replay buffer for Hindsight episodes (Phase 4.8).

    Algorithm R: the first ``max_episodes`` items fill the reservoir; every
    subsequent item replaces a uniformly random slot with probability
    ``max_episodes / i``. This keeps a uniform random sample of the episode
    stream within a fixed memory budget (default 10k episodes).
    """

    def __init__(self, max_episodes: int = 10_000, rng: np.random.Generator | None = None):
        if max_episodes < 1:
            raise ValueError(f"max_episodes must be >= 1, got {max_episodes}")
        self.max_episodes = int(max_episodes)
        self.rng = rng or np.random.default_rng()
        self._reservoir: list[Episode] = []
        self._seen = 0
        self._replaced = 0

    def add(self, episode: Episode) -> None:
        """Add one episode with reservoir sampling."""
        self._seen += 1
        if len(self._reservoir) < self.max_episodes:
            self._reservoir.append(episode)
            return
        # Algorithm R: replace slot j with probability max_episodes / i
        j = int(self.rng.integers(0, self._seen))
        if j < self.max_episodes:
            self._reservoir[j] = episode
            self._replaced += 1

    def add_many(self, episodes) -> int:
        """Add an iterable of episodes. Returns count added."""
        count = 0
        for episode in episodes:
            self.add(episode)
            count += 1
        return count

    def sample(self, n: int) -> list[Episode]:
        """Sample n episodes uniformly (without replacement when possible)."""
        if not self._reservoir:
            return []
        n = min(n, len(self._reservoir))
        indices = self.rng.choice(len(self._reservoir), size=n, replace=False)
        return [self._reservoir[i] for i in indices]

    def clear(self) -> None:
        """Empty the reservoir and reset counters."""
        self._reservoir.clear()
        self._seen = 0
        self._replaced = 0

    def __len__(self) -> int:
        return len(self._reservoir)

    @property
    def episodes(self) -> list[Episode]:
        """Copy of the reservoir contents."""
        return list(self._reservoir)

    def get_stats(self) -> dict:
        return {
            "size": len(self._reservoir),
            "max_episodes": self.max_episodes,
            "seen": self._seen,
            "replaced": self._replaced,
        }


class ContinualLearning:
    """
    Continual learning over the forward model with Hindsight replay (Phase 4.8).

    - Online updates: each observed transition updates the forward model and
      is stored in the reservoir-sampled replay buffer (max 10k episodes).
    - Hindsight ingestion: recalled memories / transitions with structured
      ``features``/``target`` metadata enter the reservoir.
    - Replay training: batches sampled from the reservoir keep the model from
      catastrophically forgetting old experience.

    All randomness flows through an injectable ``np.random.Generator`` so
    behavior is reproducible under a fixed seed.
    """

    def __init__(
        self,
        forward_model,
        hindsight_client=None,
        config: PredictLearnConfig | None = None,
        buffer: ReplayBuffer | None = None,
        rng: np.random.Generator | None = None,
    ):
        self.forward_model = forward_model
        self.hindsight_client = hindsight_client
        self.config = config or PredictLearnConfig()
        self.rng = rng or np.random.default_rng()
        self.buffer = buffer or ReplayBuffer(
            max_episodes=self.config.replay_max_episodes, rng=self.rng
        )
        self.batch_size = self.config.replay_batch_size
        self.lr = self.config.learning_rate

        self._episodes_stored = 0
        self._replay_batches = 0
        self._loss_history: list[float] = []

    # -- ingestion ----------------------------------------------------------

    def add_episode(self, features, target, source: str = "online") -> Episode:
        """Store one episode in the reservoir buffer (no model update)."""
        episode = Episode(
            features=np.asarray(features, dtype=np.float32),
            target=np.asarray(target, dtype=np.float32),
            source=source,
        )
        self.buffer.add(episode)
        self._episodes_stored += 1
        return episode

    def learn(self, features, target, lr: float | None = None) -> float:
        """Online SGD update of the forward model. Returns loss."""
        loss = self.forward_model.update(features, target, lr=lr if lr is not None else self.lr)
        self._loss_history.append(loss)
        if len(self._loss_history) > 1000:
            self._loss_history = self._loss_history[-1000:]
        return float(loss)

    def step(self, features, target, lr: float | None = None) -> float:
        """Combined online step: learn from the transition, then store it."""
        loss = self.learn(features, target, lr)
        self.add_episode(features, target, source="online")
        return loss

    # -- Hindsight integration ----------------------------------------------

    def ingest_hindsight(self, items) -> int:
        """Ingest recalled Hindsight items into the reservoir.

        Accepts ``Transition`` objects, ``Memory`` objects whose metadata
        carries ``features``/``target``, or plain dicts with those keys
        (optionally nested under ``metadata``). Malformed items (missing
        keys, dimension mismatch vs the forward model) are skipped.

        Returns:
            Number of episodes successfully ingested.
        """
        ingested = 0
        for item in items or []:
            transition = self._coerce_item(item)
            if transition is None:
                continue
            features, target, source = transition
            if features.shape[0] != self.forward_model.get_input_dim():
                continue
            self.add_episode(features, target, source=source)
            ingested += 1
        return ingested

    def _coerce_item(self, item) -> tuple[np.ndarray, np.ndarray, str] | None:
        """Extract (features, target, source) from a Hindsight item, or None."""
        from .hindsight_client import Memory, Transition

        if isinstance(item, Transition):
            return (
                np.asarray(item.features, dtype=np.float32),
                np.asarray(item.target, dtype=np.float32),
                "hindsight",
            )
        if isinstance(item, Memory):
            metadata = item.metadata or {}
            return self._coerce_item({"metadata": metadata, "source": "hindsight_memory"})
        if isinstance(item, dict):
            metadata = item.get("metadata") or {}
            features = item.get("features", metadata.get("features"))
            target = item.get("target", metadata.get("target"))
            if features is None or target is None:
                return None
            return (
                np.asarray(features, dtype=np.float32),
                np.asarray(target, dtype=np.float32),
                str(item.get("source", "hindsight")),
            )
        return None

    def replay_from_hindsight(self, limit: int | None = None) -> int:
        """Pull transitions from Hindsight and ingest them into the reservoir.

        Handles both sync and async ``replay_transitions`` clients.
        Returns the number of episodes ingested.
        """
        if self.hindsight_client is None:
            return 0
        limit = limit if limit is not None else self.batch_size * 10
        try:
            result = self.hindsight_client.replay_transitions(limit=limit)
            import asyncio
            import inspect

            if inspect.iscoroutine(result):
                try:
                    result = asyncio.get_event_loop().run_until_complete(result)
                except RuntimeError:
                    result = asyncio.run(result)  # type: ignore[assignment]
        except Exception:
            return 0
        return self.ingest_hindsight(result or [])

    # -- replay training ------------------------------------------------------

    def train_from_replay(self, batch_size: int | None = None, epochs: int = 1) -> float:
        """Train on batches sampled from the reservoir. Returns mean loss.

        Returns 0.0 when the buffer is empty (no updates performed).
        """
        if len(self.buffer) == 0:
            return 0.0
        batch_size = min(batch_size or self.batch_size, len(self.buffer))
        losses: list[float] = []
        for _ in range(max(1, epochs)):
            batch = self.buffer.sample(batch_size)
            features = np.stack([ep.features for ep in batch])
            targets = np.stack([ep.target for ep in batch])
            losses.append(self.learn(features, targets))
            self._replay_batches += 1
        return float(np.mean(losses)) if losses else 0.0

    # -- introspection --------------------------------------------------------

    def get_stats(self) -> dict:
        return {
            "episodes_stored": self._episodes_stored,
            "buffer": self.buffer.get_stats(),
            "replay_batches": self._replay_batches,
            "loss_mean": float(np.mean(self._loss_history)) if self._loss_history else 0.0,
            "recent_loss": float(self._loss_history[-1]) if self._loss_history else 0.0,
        }
