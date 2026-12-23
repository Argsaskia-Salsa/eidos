from collections import deque
from datetime import datetime
from typing import Any, ClassVar

import numpy as np
from eidos_shared.logging import setup_logging

from .config import ApperceptionConfig
from .filter import ApperceptionFilter
from .types import (
    ApperceptionMode,
    ApperceptionResult,
    CrystallizationEvent,
    GenerativeCandidate,
    GroundAlignmentReport,
    SelfAwarenessReport,
    ThoughtVector,
)
from .whitenoise import WhiteNoiseField

logger = setup_logging("apperception", log_level="INFO")


class RuminationDetector:
    """
    Detects repetitive negative cognitive loops (rumination).
    """

    def __init__(self, window: int = 10, similarity_threshold: float = 0.7):
        self.window = window
        self.threshold = similarity_threshold
        self.thought_history: list[dict[str, Any]] = []

    def update(
        self,
        thought: ThoughtVector,
        valence: float,
        arousal: float,
        themes: list[str] | None = None,
    ) -> float:
        if themes is None:
            themes = self._extract_themes_from_thought(thought)

        direction_copy = (
            thought.direction.copy()
            if hasattr(thought.direction, "copy")
            else thought.direction
        )
        snapshot = {
            "valence": valence,
            "arousal": arousal,
            "themes": themes,
            "direction": direction_copy,
            "timestamp": datetime.now().timestamp(),
            "coherence": thought.magnitude,
        }
        self.thought_history.append(snapshot)
        if len(self.thought_history) > self.window:
            self.thought_history.pop(0)

        if len(self.thought_history) < 3:
            return 0.0

        recent = self.thought_history[-5:]
        similarities = []
        for i in range(len(recent)):
            for j in range(i + 1, len(recent)):
                sim = self._semantic_similarity(recent[i]["themes"], recent[j]["themes"])
                similarities.append(sim)

        mean_sim = float(np.mean(similarities)) if similarities else 0.0
        neg_valence = float(np.mean([(1 - t["valence"]) / 2 for t in recent]))
        mean_arousal = float(np.mean([t["arousal"] for t in recent]))

        rumination = mean_sim * neg_valence * mean_arousal
        return float(np.clip(rumination, 0.0, 1.0))

    def _semantic_similarity(self, themes1: list[str], themes2: list[str]) -> float:
        if not themes1 or not themes2:
            return 0.0
        set1 = set(" ".join(themes1).lower().split())
        set2 = set(" ".join(themes2).lower().split())
        if not set1 or not set2:
            return 0.0
        intersection = len(set1 & set2)
        union = len(set1 | set2)
        return intersection / union if union > 0 else 0.0

    def _extract_themes_from_thought(self, thought: ThoughtVector) -> list[str]:
        themes = []
        if thought.ground_alignment > 0.7:
            themes.append("aligned")
        elif thought.ground_alignment < 0.3:
            themes.append("misaligned")
        if thought.magnitude > 0.8:
            themes.append("high_coherence")
        elif thought.magnitude < 0.5:
            themes.append("low_coherence")
        return themes if themes else ["neutral"]

    def reset(self) -> None:
        self.thought_history.clear()


class RuminationBreaker:
    """
    Injects circuit-breaker interventions when rumination detected.
    """

    def __init__(
        self,
        rumination_threshold: float = 0.6,
        severe_threshold: float = 0.8,
        cooldown_ticks: int = 20,
    ):
        self.rumination_threshold = rumination_threshold
        self.severe_threshold = severe_threshold
        self.cooldown_ticks = cooldown_ticks
        self._last_intervention_tick = -cooldown_ticks
        self.intervention_history: list[dict[str, Any]] = []

    def check_and_intervene(
        self,
        rumination_score: float,
        current_tick: int,
        apperception_layer: Any,
        system_state: Any,
        context: Any,
    ) -> dict[str, Any]:
        intervention: dict[str, Any] = {
            "triggered": False,
            "score": rumination_score,
            "interventions": [],
            "tick": current_tick,
        }

        if rumination_score < self.rumination_threshold:
            return intervention

        if current_tick - self._last_intervention_tick < self.cooldown_ticks:
            intervention["cooldown_active"] = True
            return intervention

        intervention["triggered"] = True
        self._last_intervention_tick = current_tick

        if hasattr(apperception_layer, "noise_field"):
            apperception_layer.noise_field.set_temperature(
                min(0.8, apperception_layer.noise_temperature + 0.2)
            )
            intervention["interventions"].append("novelty_boost")

        if hasattr(apperception_layer, "max_synthesis_steps"):
            apperception_layer.max_synthesis_steps = min(apperception_layer.max_synthesis_steps, 50)
            intervention["interventions"].append("constrain_reframe")

        if rumination_score > self.severe_threshold:
            if system_state and hasattr(system_state, "metadata"):
                system_state.metadata["request_break"] = True
            intervention["interventions"].append("micro_break")

        self.intervention_history.append(intervention)

        logger.warning(
            f"RuminationBreaker triggered: score={rumination_score:.3f}, "
            f"interventions={intervention['interventions']}"
        )

        return intervention


class SelfAwarenessCheck:
    """Monitor thought-vector coherence and detect fragmentation (4.7.4).

    Kantian self-awareness ("I am synthesizing this") becomes actionable
    when the stream of thought vectors is tracked over a window: a coherent
    stream produces near-parallel directions; fragmentation shows up as
    diverging directions, magnitude collapse, or ground drift.
    """

    def __init__(
        self,
        window: int = 10,
        fragmentation_threshold: float = 0.65,
        coherence_floor: float = 0.2,
        ground_floor: float = 0.25,
    ):
        self.window = window
        self.fragmentation_threshold = fragmentation_threshold
        self.coherence_floor = coherence_floor
        self.ground_floor = ground_floor
        # Each entry: (unit_direction, magnitude, ground_alignment)
        self._history: deque[tuple[np.ndarray, float, float]] = deque(maxlen=window)

    @property
    def observations(self) -> int:
        return len(self._history)

    def update(self, thought: ThoughtVector) -> SelfAwarenessReport:
        """Record ``thought`` and evaluate self-awareness over the window."""
        direction = np.asarray(thought.direction, dtype=np.float64)
        norm = float(np.linalg.norm(direction))
        unit = direction / (norm + 1e-8)
        magnitude = float(np.clip(thought.magnitude, 0.0, 1.0))
        ground = float(np.clip(thought.ground_alignment, -1.0, 1.0))
        self._history.append((unit, magnitude, ground))
        return self.evaluate()

    def evaluate(self) -> SelfAwarenessReport:
        """Evaluate the current window without adding an observation."""
        n = len(self._history)
        if n == 0:
            return SelfAwarenessReport(
                coherent=True,
                coherence_score=0.0,
                fragmentation_score=0.0,
                magnitude_stability=0.0,
                n_observed=0,
                flags=["no_observations"],
            )

        mean_magnitude = float(np.mean([m for _, m, _ in self._history]))
        mean_ground = float(np.mean([g for _, _, g in self._history]))
        flags: list[str] = []

        if n < 2:
            # A single thought cannot fragment; grade it on its own terms.
            coherence_score = float(np.clip(mean_magnitude, 0.0, 1.0))
            fragmentation_score = 0.0
            directional_coherence = 1.0
            flags.append("insufficient_history")
        else:
            directions = np.stack([d for d, _, _ in self._history])
            cosines: list[float] = []
            for i in range(len(directions)):
                for j in range(i + 1, len(directions)):
                    cos = float(
                        np.dot(directions[i], directions[j])
                        / (
                            np.linalg.norm(directions[i]) * np.linalg.norm(directions[j])
                            + 1e-8
                        )
                    )
                    cosines.append(float(np.clip(cos, -1.0, 1.0)))
            mean_cosine = float(np.mean(cosines)) if cosines else 0.0
            directional_coherence = (1.0 + mean_cosine) / 2.0
            fragmentation_score = float(np.clip(1.0 - directional_coherence, 0.0, 1.0))
            magnitude_factor = float(np.clip(mean_magnitude, 0.0, 1.0))
            coherence_score = float(
                np.clip(0.7 * directional_coherence + 0.3 * magnitude_factor, 0.0, 1.0)
            )

        if fragmentation_score > self.fragmentation_threshold:
            flags.append("fragmentation")
        if mean_magnitude < self.coherence_floor:
            flags.append("magnitude_collapse")
        if mean_ground < self.ground_floor:
            flags.append("ground_drift")

        coherent = (
            fragmentation_score <= self.fragmentation_threshold
            and mean_magnitude >= self.coherence_floor
            and mean_ground >= self.ground_floor
        )
        return SelfAwarenessReport(
            coherent=bool(coherent),
            coherence_score=float(np.clip(coherence_score, 0.0, 1.0)),
            fragmentation_score=fragmentation_score,
            magnitude_stability=float(np.clip(mean_magnitude, 0.0, 1.0)),
            n_observed=n,
            flags=flags,
        )

    def reset(self) -> None:
        self._history.clear()


class GroundAlignment:
    """Validate thought vectors against grounding sources (4.7.5).

    Components (each in [0, 1], None when unavailable):
    - ``geometric``: cosine between thought direction and the ground vector
    - ``reality``:  mean tool reliability via a RealityTestingLayer-like
      collaborator (``get_tool_reliability(tool_name) -> float``), duck-typed
      so the apperception service keeps no hard dependency on autonomy-core
    - ``social``:   intent reliability via a SocialModel-like collaborator
      (``get_intent_reliability(intent_type) -> float``), duck-typed likewise

    The score is the weighted mean over *available* components (weights
    renormalized), so missing sources degrade gracefully instead of
    zeroing the score.
    """

    DEFAULT_WEIGHTS: ClassVar[dict[str, float]] = {
        "geometric": 0.5,
        "reality": 0.25,
        "social": 0.25,
    }

    def __init__(
        self,
        ground: np.ndarray | None = None,
        reality_testing: Any | None = None,
        social_model: Any | None = None,
        weights: dict[str, float] | None = None,
        validation_threshold: float = 0.5,
    ):
        self.ground = (
            np.asarray(ground, dtype=np.float64) if ground is not None else None
        )
        self.reality_testing = reality_testing
        self.social_model = social_model
        self.weights = dict(self.DEFAULT_WEIGHTS)
        if weights:
            for key in self.weights:
                if key in weights and isinstance(weights[key], (int, float)):
                    self.weights[key] = float(weights[key])
        self.validation_threshold = float(validation_threshold)

    def validate(
        self, thought: ThoughtVector, context: dict | None = None
    ) -> GroundAlignmentReport:
        """Validate ``thought``; ``context`` may carry ``tools``/``intent``."""
        context = context or {}
        components: dict[str, float | None] = {}
        flags: list[str] = []

        components["geometric"] = self._geometric_component(thought)
        if components["geometric"] is None:
            flags.append("no_ground_vector")

        components["reality"] = self._reality_component(thought, context)
        if self.reality_testing is not None and components["reality"] is None:
            flags.append("no_tool_evidence")

        components["social"] = self._social_component(thought, context)
        if self.social_model is not None and components["social"] is None:
            flags.append("no_intent_evidence")

        available = {k: v for k, v in components.items() if v is not None}
        if not available:
            return GroundAlignmentReport(
                score=0.0,
                validated=False,
                components=components,
                flags=[*flags, "no_grounding_data"],
            )

        weight_sum = sum(self.weights[k] for k in available)
        weighted_sum = sum(self.weights[k] * v for k, v in available.items())
        score = float(np.clip(weighted_sum / (weight_sum + 1e-8), 0.0, 1.0))
        return GroundAlignmentReport(
            score=score,
            validated=bool(score >= self.validation_threshold),
            components=components,
            flags=flags,
        )

    def _geometric_component(self, thought: ThoughtVector) -> float | None:
        if self.ground is None:
            return None
        direction = np.asarray(thought.direction, dtype=np.float64)
        cos = float(
            np.dot(direction, self.ground)
            / (np.linalg.norm(direction) * np.linalg.norm(self.ground) + 1e-8)
        )
        return float(np.clip(cos, 0.0, 1.0))

    def _reality_component(self, thought: ThoughtVector, context: dict) -> float | None:
        if self.reality_testing is None:
            return None
        tools = self._extract_tools(thought, context)
        if not tools:
            return None
        reliabilities = []
        for tool in tools:
            try:
                reliabilities.append(float(self.reality_testing.get_tool_reliability(tool)))
            except Exception:
                continue
        if not reliabilities:
            return None
        return float(np.clip(float(np.mean(reliabilities)), 0.0, 1.0))

    def _social_component(self, thought: ThoughtVector, context: dict) -> float | None:
        if self.social_model is None:
            return None
        intent = context.get("intent")
        if intent is None:
            intent = thought.metadata.get("intent")
        if intent is None:
            return None
        try:
            return float(np.clip(float(self.social_model.get_intent_reliability(intent)), 0.0, 1.0))
        except ValueError:
            return None
        except Exception:
            return None

    @staticmethod
    def _extract_tools(thought: ThoughtVector, context: dict) -> list[str]:
        raw = context.get("tools")
        if raw is None:
            raw = thought.metadata.get("tools")
        if raw is None:
            single = context.get("tool")
            if single is None:
                single = thought.metadata.get("tool")
            raw = [single] if single else []
        if isinstance(raw, str):
            raw = [raw]
        return [str(t) for t in raw if t]


class ApperceptionGenerative:
    """Generative integration for dream-cycle MICE exploration (4.7.6).

    MICE = Maximally Irreducible Cause-Effect Structures (see
    ``identity/dream.py`` REM phase). During NREM/REM the dream cycle asks
    this generator for hypothetical thought vectors — candidate structures
    to evaluate for irreducibility — instead of waiting for perception.

    Four generative drives, cycled across candidates:
    - ``exploration``:     near-random direction orthogonal to ground
                           (maximal novelty; probes unclaimed structure)
    - ``mass_consistent``: perturbation of the current/memory direction
                           (tests whether the apperceptive mass holds)
    - ``prers_focused``:   energy concentrated on PRERS dimension indices
                           (directed probes of the 11-dim PRERS space)
    - ``ground_challenge``: anti-ground direction (stress-tests grounding)

    Deterministic when ``seed`` is given (required for reproducible dream
    cycles); each candidate carries its own novelty estimate so downstream
    Φ/MICE evaluation can rank them.
    """

    MICE_DRIVES: tuple[str, ...] = (
        "exploration",
        "mass_consistent",
        "prers_focused",
        "ground_challenge",
    )

    def __init__(
        self,
        layer: "ApperceptionLayer",
        n_candidates: int = 4,
        seed: int | None = None,
        prers_dims: list[str] | None = None,
    ):
        self.layer = layer
        self.n_candidates = max(1, int(n_candidates))
        self.seed = seed
        self._rng = np.random.default_rng(seed)
        # Canonical single source (G1 §274): eidos_shared.types, 11 dims.
        from eidos_shared.types import PRERS_DIMENSIONS

        self.prers_dims = list(prers_dims) if prers_dims else list(PRERS_DIMENSIONS)

    def explore(
        self,
        memory: dict | None = None,
        soul_modulation: dict | None = None,
        current: ThoughtVector | None = None,
    ) -> list[GenerativeCandidate]:
        """Produce ``n_candidates`` MICE exploration candidates."""
        memory = memory or {}
        soul_modulation = soul_modulation or {}
        current = current or self.layer._last_thought or self.layer.pending_thought

        candidates: list[GenerativeCandidate] = []
        for idx in range(self.n_candidates):
            drive = self.MICE_DRIVES[idx % len(self.MICE_DRIVES)]
            direction, novelty, hypothesis = self._generate(drive, memory, soul_modulation, current)
            ground_alignment = self._ground_alignment(direction)
            thought = ThoughtVector(
                direction=direction,
                magnitude=float(np.clip(0.4 + 0.3 * novelty, 0.0, 1.0)),
                persistence=float(np.clip(0.3 + 0.4 * novelty, 0.0, 1.0)),
                ground_alignment=ground_alignment,
                birth_step=self.layer._synthesis_step + idx + 1,
                metadata={
                    "mice_drive": drive,
                    "phase": "REM",
                    "seeded": self.seed is not None,
                    "hypothesis": hypothesis,
                },
            )
            candidates.append(
                GenerativeCandidate(
                    thought=thought,
                    mice_drive=drive,
                    hypothesis=hypothesis,
                    novelty=float(np.clip(novelty, 0.0, 1.0)),
                    metadata={"drive_index": idx, "generator": "apperception_generative"},
                )
            )
        return candidates

    def _generate(
        self,
        drive: str,
        memory: dict,
        soul_modulation: dict,
        current: ThoughtVector | None,
    ) -> tuple[np.ndarray, float, str]:
        dim = self.layer.dim
        ground = np.asarray(self.layer.ground, dtype=np.float64)

        if drive == "exploration":
            raw = self._rng.normal(0.0, 1.0, dim)
            direction = self._orthogonalize(raw, ground)
            novelty = 1.0
            hypothesis = "MICE probe: maximally orthogonal cause-effect structure"
        elif drive == "mass_consistent":
            base = self._base_direction(memory, current, ground)
            raw = base + self._rng.normal(0.0, 0.05, dim)
            direction = self._normalize(raw)
            cos = float(np.dot(direction, base))
            novelty = float(np.clip(0.5 * (1.0 - cos), 0.0, 1.0))
            hypothesis = "MICE probe: perturbation of established apperceptive mass"
        elif drive == "prers_focused":
            focus = soul_modulation.get("prers_focus") or []
            direction = self._prers_direction(dim, focus)
            novelty = 0.5
            dims = [
                self.prers_dims[int(i)]
                for i in focus
                if isinstance(i, (int, np.integer)) and 0 <= int(i) < len(self.prers_dims)
            ]
            hypothesis = (
                "MICE probe: PRERS-directed structure "
                + (f"({', '.join(dims)})" if dims else "(all dimensions)")
            )
        else:  # ground_challenge
            raw = -ground + self._rng.normal(0.0, 0.1, dim)
            direction = self._normalize(raw)
            novelty = 0.8
            hypothesis = "MICE probe: anti-ground structure (grounding stress test)"
        return direction, novelty, hypothesis

    def _base_direction(
        self, memory: dict, current: ThoughtVector | None, ground: np.ndarray
    ) -> np.ndarray:
        if current is not None:
            return self._normalize(np.asarray(current.direction, dtype=np.float64))
        mass_dir = memory.get("direction")
        if mass_dir is not None:
            return self._normalize(np.asarray(mass_dir, dtype=np.float64))
        return ground

    def _orthogonalize(self, raw: np.ndarray, ground: np.ndarray) -> np.ndarray:
        """Gram-Schmidt: remove the ground component, then normalize."""
        ground_unit = self._normalize(ground)
        component = float(np.dot(raw, ground_unit))
        residual = raw - component * ground_unit
        return self._normalize(residual)

    def _prers_direction(self, dim: int, focus: list) -> np.ndarray:
        """Spread energy across PRERS dimension indices mapped onto ``dim``."""
        vec = np.zeros(dim, dtype=np.float64)
        n_dims = len(self.prers_dims)
        indices = focus if focus else range(n_dims)
        for i in indices:
            if not isinstance(i, (int, np.integer)) or not 0 <= int(i) < n_dims:
                continue
            pos = (int(i) * dim) // n_dims
            vec[pos % dim] += 1.0
        if not np.any(vec):
            vec = np.zeros(dim, dtype=np.float64)
            vec[0] = 1.0
        return self._normalize(vec)

    def _ground_alignment(self, direction: np.ndarray) -> float:
        cos = float(
            np.dot(direction, np.asarray(self.layer.ground, dtype=np.float64))
            / (np.linalg.norm(direction) * np.linalg.norm(self.layer.ground) + 1e-8)
        )
        return float(np.clip(cos, 0.0, 1.0))

    @staticmethod
    def _normalize(vec: np.ndarray) -> np.ndarray:
        vec = np.asarray(vec, dtype=np.float64)
        norm = float(np.linalg.norm(vec))
        if norm < 1e-8:
            vec = np.zeros_like(vec)
            vec[0] = 1.0
            return vec
        return vec / norm


class ApperceptionLayer:
    """
    Main Apperception Layer - synthesis of perception and apperceptive mass.
    Implements the 5-step synthesis:
    1. PERCEPTION - raw input
    2. APPERCEPTIVE MASS - accumulated experience
    3. SYNTHESIS - WhiteNoiseField + ApperceptionFilter
    4. SELF-AWARENESS - "I am synthesizing this" (refusal space)
    5. CRYSTALLIZATION -> Action (or None)
    """

    def __init__(
        self,
        dim: int = 256,
        ground: np.ndarray | None = None,
        apperceptive_mass: dict | None = None,
        config: ApperceptionConfig | None = None,
        reality_testing: Any | None = None,
        social_model: Any | None = None,
        generative_seed: int | None = None,
    ):
        self.dim = dim
        self._config = config

        if ground is None:
            self.ground = np.random.normal(0, 0.1, self.dim).astype(np.float32)
            self.ground = self.ground / (np.linalg.norm(self.ground) + 1e-8)
        else:
            self.ground = ground.astype(np.float32)
            self.ground = self.ground / (np.linalg.norm(self.ground) + 1e-8)

        cfg = config or ApperceptionConfig()
        self.noise_temperature = cfg.noise_temperature
        self.noise_momentum = cfg.noise_momentum
        self.coherence_threshold = cfg.crystallization_threshold
        self.min_synthesis_steps = cfg.min_synthesis_steps
        self.max_synthesis_steps = cfg.max_synthesis_steps

        self.noise_field = WhiteNoiseField(
            dim=self.dim,
            ground=self.ground,
            temperature=self.noise_temperature,
            momentum=self.noise_momentum,
        )

        self.filter = ApperceptionFilter(
            ground=self.ground,
            window=50,
            coherence_threshold=cfg.crystallization_threshold,
            min_steps=cfg.min_synthesis_steps,
        )

        self.rumination_detector = RuminationDetector(
            window=cfg.rumination_window,
            similarity_threshold=cfg.rumination_similarity_threshold,
        )
        self.rumination_score: float = 0.0
        self.rumination_breaker = RuminationBreaker(
            rumination_threshold=cfg.rumination_threshold,
            severe_threshold=cfg.rumination_severe_threshold,
            cooldown_ticks=cfg.rumination_cooldown_ticks,
        )
        self._tick_counter = 0

        # Phase 4.7: Kantian synthesis collaborators (4.7.3-4.7.6)
        self.self_awareness = SelfAwarenessCheck()
        self.ground_alignment = GroundAlignment(
            ground=self.ground,
            reality_testing=reality_testing,
            social_model=social_model,
        )
        self.generative = ApperceptionGenerative(self, seed=generative_seed)
        self._last_thought: ThoughtVector | None = None
        self._synthesis_step = 0

        self.apperceptive_mass = apperceptive_mass or {}

        self.mode = ApperceptionMode.IDLE
        self.current_synthesis_steps = 0
        self.pending_thought: ThoughtVector | None = None
        self.crystallization_events: list[CrystallizationEvent] = []

        self._current_prompt: np.ndarray | str | None = None
        self._current_context: dict[str, Any] = {}

        ground_norm = float(np.linalg.norm(self.ground))
        logger.info(
            f"ApperceptionLayer initialized: dim={self.dim}, ground_norm={ground_norm:.3f}"
        )

    def receive_perception(self, prompt_embedding: np.ndarray | str, context: dict) -> None:
        """Step 1: PERCEPTION - Receive raw prompt embedding and context."""
        self._current_context = context
        self._current_prompt = prompt_embedding
        self.mode = ApperceptionMode.PERCEIVING
        logger.debug("Perception received, entering synthesis")

    def begin_synthesis(self, apperceptive_mass: dict | None = None) -> None:
        """Step 2: APPERCEPTIVE MASS - Load accumulated experience."""
        if apperceptive_mass is not None and isinstance(apperceptive_mass, dict):
            self.apperceptive_mass.update(apperceptive_mass)

        self.mode = ApperceptionMode.SYNTHESIZING
        self.current_synthesis_steps = 0
        self.filter.reset()
        self.noise_field.reset(near_ground=True)
        logger.debug(f"Synthesis started: max_steps={self.max_synthesis_steps}")

    def synthesis_step(self, valence: float = 0.0, arousal: float = 0.0) -> ThoughtVector | None:
        """
        Step 3: SYNTHESIS - Single step of noise evolution and filtering.
        Returns ThoughtVector if crystallization occurred, else None.
        """
        if self.mode != ApperceptionMode.SYNTHESIZING:
            return None

        self.current_synthesis_steps += 1

        self.noise_field.step()

        thought = self.filter.update(self.noise_field.get_current_state())

        if thought is not None:
            self.mode = ApperceptionMode.CRYSTALLIZING
            self.pending_thought = thought
            self._last_thought = thought
            logger.info(
                f"Crystallization at step {self.current_synthesis_steps}: "
                f"coherence={thought.magnitude:.3f}, "
                f"ground_align={thought.ground_alignment:.3f}"
            )

            self.rumination_score = self.rumination_detector.update(
                thought=thought, valence=valence, arousal=arousal
            )

            self._tick_counter += 1
            intervention = self.rumination_breaker.check_and_intervene(
                rumination_score=self.rumination_score,
                current_tick=self._tick_counter,
                apperception_layer=self,
                system_state=None,
                context=None,
            )
            if intervention["triggered"]:
                logger.warning(f"Rumination intervention: {intervention['interventions']}")

            return thought

        if self.current_synthesis_steps >= self.max_synthesis_steps:
            logger.debug(
                f"Max synthesis steps reached ({self.max_synthesis_steps}), no crystallization"
            )
            self.mode = ApperceptionMode.IDLE

        return None

    def self_awareness_check(self, thought: ThoughtVector) -> bool:
        """
        Step 4: SELF-AWARENESS - "I am aware that I am synthesizing this"
        Returns True if thought passes self-awareness check (can proceed to action).
        """
        self.mode = ApperceptionMode.REFLECTING

        if not self._validate_against_mass(thought):
            logger.warning("Thought failed mass validation")
            self.filter.register_crystallization(validated=False)
            return False

        if not self._check_mass_coherence(thought):
            logger.warning("Thought failed mass coherence check")
            self.filter.register_crystallization(validated=False)
            return False

        if thought.ground_alignment < 0.3:
            logger.info("Thought rejected in self-awareness: low ground alignment")
            self.filter.register_crystallization(validated=False)
            return False

        self.filter.register_crystallization(validated=True)

        event = CrystallizationEvent(thought=thought, validated=True)
        self.crystallization_events.append(event)

        logger.info(f"Self-awareness passed: coherence={thought.magnitude:.3f}")

        # Record thought in self-awareness history for PRERS metrics
        self.self_awareness.update(thought)

        return True

    def crystallize_to_action(self, thought: ThoughtVector) -> dict | None:
        """
        Step 5: CRYSTALLIZATION -> ACTION
        Translate validated thought into executable action.
        """
        self.mode = ApperceptionMode.CRYSTALLIZING

        action = self._thought_to_action(thought)

        if action is not None:
            event = CrystallizationEvent(
                thought=thought, timestamp=datetime.now(), validated=True, action=action
            )
            if self.crystallization_events:
                self.crystallization_events[-1] = event
            logger.info(f"Crystallized to action: {action.get('type', 'unknown')}")
            self.mode = ApperceptionMode.IDLE
            return action

        logger.debug("No action generated from thought")
        self.mode = ApperceptionMode.IDLE
        return None

    def apperceive(
        self,
        apperceptive_mass: dict | None = None,
        prompt_embedding: np.ndarray | str = "stress analysis",
        context: dict | None = None,
    ) -> ApperceptionResult:
        """
        Full apperception pipeline: perception -> mass -> synthesis ->
        crystallization -> self-awareness -> action.
        Returns ApperceptionResult.
        """
        context = context or {}
        self.receive_perception(prompt_embedding, context)
        self.begin_synthesis(apperceptive_mass)

        valence = context.get("valence", 0.0)
        arousal = context.get("arousal", 0.0)

        thought = None
        for _ in range(self.max_synthesis_steps):
            thought = self.synthesis_step(valence=valence, arousal=arousal)
            if thought is not None:
                break

        if thought is None:
            logger.debug("No crystallization after max steps")
            self.mode = ApperceptionMode.IDLE
            return ApperceptionResult(
                mode=ApperceptionMode.IDLE,
                coherence=0.0,
                synthesized_mass={},
                stress_level=0.0,
            )

        if not self.self_awareness_check(thought):
            self.mode = ApperceptionMode.IDLE
            return ApperceptionResult(
                mode=ApperceptionMode.IDLE,
                coherence=thought.magnitude,
                synthesized_mass={},
                stress_level=1.0 - thought.magnitude,
            )

        action = self.crystallize_to_action(thought)

        return ApperceptionResult(
            mode=self.mode,
            coherence=thought.magnitude,
            synthesized_mass={
                "action": action,
                "thought_direction": thought.direction.tolist(),
                "ground_alignment": thought.ground_alignment,
                "persistence": thought.persistence,
                "birth_step": thought.birth_step,
            },
            stress_level=1.0 - thought.magnitude,
        )

    def _validate_against_mass(self, thought: ThoughtVector) -> bool:
        return True

    # ------------------------------------------------------------------
    # Phase 4.7: Kantian synthesis (4.7.1-4.7.3)
    # ------------------------------------------------------------------

    # SOUL modulation anchors (4.7.3): evolution lowers the apperceptive
    # mass weight (the mass is being rewritten) and raises perceptual
    # precision (attend to what is new); stability does the inverse.
    MASS_WEIGHT_BASE: float = 0.5
    PRECISION_BASE: float = 0.75

    def synthesize(
        self,
        percepts: list[Any] | None,
        memory: dict | None = None,
        soul_modulation: dict | None = None,
    ) -> ApperceptionResult:
        """Kantian synthesis: intuition (percepts) + concept (memory) → thought.

        Produces a :class:`ThoughtVector` by blending the precision-weighted
        percept direction with the SOUL-modulated apperceptive-mass weight:

        ``blended = precision * percept_dir + mass_weight * mass_dir``

        - ``mass_weight = clip(MASS_WEIGHT_BASE + coherence_mod, 0.05, 0.95)``
        - ``precision   = clip(PRECISION_BASE  + temperature_mod,  0.05, 0.95)``

        where ``coherence_mod``/``temperature_mod`` come from
        ``SOULManager.get_evolution_modulation()`` (4.7.3). The thought's
        ``magnitude`` is the resultant coherence (alignment of the two
        sources); ``self_awareness_score`` and ``ground_alignment_score``
        come from :class:`SelfAwarenessCheck` (4.7.4) and
        :class:`GroundAlignment` (4.7.5).

        Percepts: list of dicts with ``embedding`` (required, dim must match
        the layer), plus optional ``weight``, ``valence``, ``arousal``,
        ``tool``, ``intent``; bare ndarrays are accepted as unweighted
        embeddings. Memory: dict that may carry ``direction`` (or
        ``mass_direction``) and ``prers_profile``.

        With no percept/memory evidence no thought is formed: the result
        carries ``thought_vector=None`` and ``no_evidence`` in the mass.
        """
        memory = memory or {}
        soul_modulation = soul_modulation or {}
        self.mode = ApperceptionMode.SYNTHESIZING
        self._synthesis_step += 1

        percept_items = self._parse_percepts(percepts)

        coherence_mod = float(soul_modulation.get("apperception_coherence_mod") or 0.0)
        temperature_mod = float(soul_modulation.get("apperception_temperature_mod") or 0.0)
        mass_weight = float(np.clip(self.MASS_WEIGHT_BASE + coherence_mod, 0.05, 0.95))
        precision = float(np.clip(self.PRECISION_BASE + temperature_mod, 0.05, 0.95))

        percept_dir = self._percept_direction(percept_items)
        mass_dir = self._memory_direction(memory)

        blended = precision * percept_dir + mass_weight * mass_dir
        blended_norm = float(np.linalg.norm(blended))

        if blended_norm < 1e-8:
            logger.debug("Kantian synthesis: no percept or memory evidence, no thought")
            self.mode = ApperceptionMode.IDLE
            return ApperceptionResult(
                mode=self.mode,
                coherence=0.0,
                synthesized_mass={
                    "no_evidence": True,
                    "mass_weight": mass_weight,
                    "precision_weight": precision,
                    "soul_modulation_applied": bool(soul_modulation),
                },
                stress_level=1.0,
                thought_vector=None,
                self_awareness_score=0.0,
                ground_alignment_score=0.0,
            )

        direction = blended / blended_norm
        magnitude = float(np.clip(blended_norm / (precision + mass_weight), 0.0, 1.0))
        persistence = self._synthesis_persistence(magnitude)
        ground_cos = float(
            np.dot(direction, self.ground) / (np.linalg.norm(self.ground) + 1e-8)
        )

        metadata: dict[str, Any] = {
            "synthesis": "kantian",
            "mass_weight": mass_weight,
            "precision_weight": precision,
            "soul_modulation_applied": bool(soul_modulation),
            "percept_count": len(percept_items),
            "memory_used": bool(np.any(mass_dir)),
        }
        prers_profile = memory.get("prers_profile")
        if prers_profile is not None:
            metadata["prers_profile"] = [float(x) for x in prers_profile]

        thought = ThoughtVector(
            direction=direction,
            magnitude=magnitude,
            persistence=persistence,
            ground_alignment=float(np.clip(ground_cos, 0.0, 1.0)),
            birth_step=self._synthesis_step,
            metadata=metadata,
        )
        self._last_thought = thought

        # 4.7.4 self-awareness + 4.7.5 ground alignment
        sa_report = self.self_awareness.update(thought)
        context: dict[str, Any] = {}
        tools = [it["tool"] for it in percept_items if it.get("tool")]
        intents = [it["intent"] for it in percept_items if it.get("intent")]
        if tools:
            context["tools"] = tools
        if intents:
            context["intent"] = intents[0]
        ga_report = self.ground_alignment.validate(thought, context)

        # Rumination bookkeeping shared with the crystallization path.
        valence = (
            float(np.mean([it["valence"] for it in percept_items])) if percept_items else 0.0
        )
        arousal = (
            float(np.mean([it["arousal"] for it in percept_items])) if percept_items else 0.0
        )
        self.rumination_score = self.rumination_detector.update(
            thought=thought, valence=valence, arousal=arousal
        )

        validated = bool(sa_report.coherent and ga_report.validated)
        if validated:
            self.crystallization_events.append(
                CrystallizationEvent(thought=thought, validated=True)
            )

        self.mode = ApperceptionMode.IDLE
        logger.info(
            f"Kantian synthesis step {self._synthesis_step}: "
            f"magnitude={magnitude:.3f}, mass_weight={mass_weight:.3f}, "
            f"precision={precision:.3f}, self_awareness={sa_report.coherence_score:.3f}, "
            f"ground_alignment={ga_report.score:.3f}, validated={validated}"
        )

        return ApperceptionResult(
            mode=self.mode,
            coherence=magnitude,
            synthesized_mass={
                "thought_direction": direction.tolist(),
                "ground_alignment": thought.ground_alignment,
                "persistence": persistence,
                "birth_step": thought.birth_step,
                "mass_weight": mass_weight,
                "precision_weight": precision,
                "soul_modulation_applied": bool(soul_modulation),
                "self_awareness": {
                    "coherent": sa_report.coherent,
                    "score": sa_report.coherence_score,
                    "fragmentation": sa_report.fragmentation_score,
                    "flags": sa_report.flags,
                },
                "ground_validation": {
                    "score": ga_report.score,
                    "validated": ga_report.validated,
                    "components": ga_report.components,
                    "flags": ga_report.flags,
                },
                "validated": validated,
            },
            stress_level=float(np.clip(1.0 - magnitude, 0.0, 1.0)),
            thought_vector=thought,
            self_awareness_score=sa_report.coherence_score,
            ground_alignment_score=ga_report.score,
        )

    def get_apperception_vector(self) -> dict[str, Any] | None:
        """G1 §4 StateVector contract payload for the apperception service.

        autonomy-core reads this via RPC (``GET /api/state/apperception_vector``,
        100ms timeout, stale-vector fallback). Returns the most recent
        synthesized or crystallized thought vector as plain JSON-safe data,
        or ``None`` when no thought exists yet.
        """
        thought = self._last_thought or self.pending_thought
        if thought is None:
            return None
        return {
            "direction": [float(x) for x in thought.direction],
            "magnitude": float(thought.magnitude),
            "persistence": float(thought.persistence),
            "ground_alignment": float(thought.ground_alignment),
            "birth_step": int(thought.birth_step),
            "metadata": self._json_safe(thought.metadata),
        }

    def _parse_percepts(self, percepts: list[Any] | None) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for percept in percepts or []:
            if isinstance(percept, np.ndarray):
                embedding = percept
                extra = {"weight": 1.0, "valence": 0.0, "arousal": 0.0}
            elif isinstance(percept, dict):
                embedding = percept.get("embedding")
                if embedding is None:
                    continue
                extra = {
                    "weight": float(percept.get("weight", 1.0)),
                    "valence": float(percept.get("valence", 0.0)),
                    "arousal": float(percept.get("arousal", 0.0)),
                    "tool": percept.get("tool"),
                    "intent": percept.get("intent"),
                }
            else:
                continue
            arr = np.asarray(embedding, dtype=np.float64)
            if arr.ndim != 1 or arr.shape[0] != self.dim:
                raise ValueError(
                    f"percept embedding dim {arr.shape} does not match layer dim {self.dim}"
                )
            item: dict[str, Any] = {"embedding": arr}
            item.update(extra)
            items.append(item)
        return items

    def _percept_direction(self, items: list[dict[str, Any]]) -> np.ndarray:
        """Weighted mean of unit-normalized percept embeddings."""
        if not items:
            return np.zeros(self.dim, dtype=np.float64)
        weighted: list[np.ndarray] = []
        weights: list[float] = []
        for item in items:
            norm = float(np.linalg.norm(item["embedding"]))
            if norm < 1e-8:
                continue
            weighted.append(item["embedding"] / norm)
            weights.append(item["weight"])
        if not weighted:
            return np.zeros(self.dim, dtype=np.float64)
        weight_sum = sum(weights)
        mean = sum(w * v for w, v in zip(weights, weighted)) / (weight_sum + 1e-8)
        norm = float(np.linalg.norm(mean))
        if norm < 1e-8:
            return np.zeros(self.dim, dtype=np.float64)
        return mean / norm

    def _memory_direction(self, memory: dict[str, Any]) -> np.ndarray:
        raw = memory.get("direction")
        if raw is None:
            raw = memory.get("mass_direction")
        if raw is None:
            return np.zeros(self.dim, dtype=np.float64)
        arr = np.asarray(raw, dtype=np.float64)
        if arr.ndim != 1 or arr.shape[0] != self.dim:
            raise ValueError(
                f"memory direction dim {arr.shape} does not match layer dim {self.dim}"
            )
        norm = float(np.linalg.norm(arr))
        if norm < 1e-8:
            return np.zeros(self.dim, dtype=np.float64)
        return arr / norm

    def _synthesis_persistence(self, magnitude: float) -> float:
        """Persistence blends thought coherence with filter-trajectory ACF."""
        acf = self._acf_persistence()
        if acf is None:
            return float(np.clip(magnitude, 0.0, 1.0))
        return float(np.clip(0.5 * magnitude + 0.5 * acf, 0.0, 1.0))

    def _acf_persistence(self) -> float | None:
        """ACF-based persistence from filter history; None when too short."""
        if len(self.filter._history) < 3:
            return None
        states = np.stack(list(self.filter._history))
        centered = states - np.mean(states, axis=0, keepdims=True)
        acf = np.sum(centered * np.roll(centered, 1, axis=0), axis=1)
        acf = acf / (acf[0] + 1e-8)
        positive_acf = acf[1:][acf[1:] > 0]
        if len(positive_acf) == 0:
            return 0.0
        return float(np.clip(np.sum(positive_acf) / (len(positive_acf) + 1e-8), 0.0, 1.0))

    @staticmethod
    def _json_safe(value: Any) -> Any:
        """Recursively convert numpy scalars/arrays to JSON-native types."""
        result: Any
        if isinstance(value, dict):
            result = {str(k): ApperceptionLayer._json_safe(v) for k, v in value.items()}
        elif isinstance(value, (list, tuple)):
            result = [ApperceptionLayer._json_safe(v) for v in value]
        elif isinstance(value, np.ndarray):
            result = [float(x) for x in value.ravel().tolist()]
        elif isinstance(value, np.integer):
            result = int(value)
        elif isinstance(value, np.floating):
            result = float(value)
        else:
            result = value
        return result

    def _check_mass_coherence(self, thought: ThoughtVector) -> bool:
        if len(self.crystallization_events) > 1:
            recent = [e.thought.direction for e in self.crystallization_events[-5:]]
            recent_mean = np.mean(recent, axis=0)
            similarity = np.dot(thought.direction, recent_mean) / (
                np.linalg.norm(thought.direction) * np.linalg.norm(recent_mean) + 1e-8
            )
            if similarity < -0.5:
                logger.warning(f"Thought anti-correlated with recent history: {similarity:.3f}")
                return False
        return True

    def _thought_to_action(self, thought: ThoughtVector) -> dict | None:
        return {
            "type": "apperception_action",
            "thought_coherence": thought.magnitude,
            "thought_ground_alignment": thought.ground_alignment,
            "thought_direction": thought.direction.tolist(),
            "timestamp": datetime.now().isoformat(),
            "source": "apperception_layer",
        }

    def get_status(self) -> dict:
        """Current layer status for diagnostics."""
        return {
            "mode": self.mode.value,
            "ground_norm": float(np.linalg.norm(self.ground)),
            "noise_state_norm": float(np.linalg.norm(self.noise_field.state)),
            "synthesis_steps": self.current_synthesis_steps,
            "filter_history_len": len(self.filter._history),
            "crystallization_count": self.filter._crystallization_count,
            "pending_thought": self.pending_thought is not None,
            "events_count": len(self.crystallization_events),
            "rumination_score": self.rumination_score,
            "rumination_history_len": len(self.rumination_detector.thought_history),
            "rumination_interventions": len(self.rumination_breaker.intervention_history),
            "synthesis_step": self._synthesis_step,
            "last_vector": self._last_thought is not None,
            "self_awareness_observations": self.self_awareness.observations,
        }

    def prers_metrics(self) -> dict[str, dict[str, float]]:
        """PRERS metric stems for the apperception service (PRER1_01, PRER1_02, PRER8_01).

        Returns a dict mapping metric names to their constraint stems. Each stem
        is a float in [0, 1]. Missing/insufficient data returns None for that
        metric (key omitted by the caller). Fail-soft: never raises.

        Metrics:
        - ``object_stability`` (PRER1_01): count + stability of crystallized objects.
          Stems: ``count``, ``stability`` (cosine consistency of recent events).
        - ``precision`` (PRER1_02): filter precision proxy from self-awareness coherence.
          Stems: ``precision``.
        - ``recall`` (PRER1_02): crystallization rate (validated / attempted).
          Stems: ``recall``.
        - ``identity_tracking`` (PRER1_03): identity continuity across formation window.
          Delegated to CouplingMonitor in autonomy-core; here we return the
          self-awareness directional coherence as a local proxy.
          Stems: ``identity_tracking``.
        - ``pattern_coherence`` (PRER8_01): mean cosine similarity between
          consecutive thought vectors in the filter history.
          Stems: ``pattern_coherence``.
        """
        metrics: dict[str, dict[str, float]] = {}

        # --- object_stability (PRER1_01) ---
        events = self.crystallization_events
        if events:
            count = float(len(events))
            # Stability: cosine consistency of the last up to 10 event directions
            recent = [e.thought.direction for e in events[-10:]]
            if len(recent) >= 2:
                cosines = []
                for i in range(len(recent)):
                    for j in range(i + 1, len(recent)):
                        a = np.asarray(recent[i], dtype=np.float64)
                        b = np.asarray(recent[j], dtype=np.float64)
                        na = float(np.linalg.norm(a))
                        nb = float(np.linalg.norm(b))
                        if na > 1e-8 and nb > 1e-8:
                            cos = float(np.dot(a, b) / (na * nb))
                            cosines.append(float(np.clip(cos, 0.0, 1.0)))
                stability = float(np.mean(cosines)) if cosines else 0.0
            else:
                stability = 1.0  # single event is perfectly self-consistent
            metrics["object_stability"] = {"count": count, "stability": stability}

        # --- precision (PRER1_02) ---
        # Self-awareness coherence_score is a graded signal in [0,1] that
        # reflects how parallel the recent thought directions are — a precision
        # proxy for the apperceptive synthesis.
        sa_report = self.self_awareness.evaluate()
        if sa_report.coherence_score > 0.0 or sa_report.n_observed > 0:
            metrics["precision"] = {"precision": float(np.clip(sa_report.coherence_score, 0.0, 1.0))}

        # --- recall (PRER1_02) ---
        # Crystallization rate: validated crystallizations / total synthesis steps
        # that reached crystallization attempt. The filter tracks crystallization_count
        # and we can approximate attempts from synthesis steps.
        total_crystallizations = self.filter._crystallization_count
        if total_crystallizations > 0:
            # validated events / total crystallizations (including unvalidated)
            validated = sum(1 for e in events if e.validated)
            recall_val = float(validated) / float(total_crystallizations)
            metrics["recall"] = {"recall": float(np.clip(recall_val, 0.0, 1.0))}

        # --- identity_tracking (PRER1_03) ---
        # Local proxy: self-awareness directional coherence over the window.
        # The authoritative producer is CouplingMonitor in autonomy-core;
        # this is a fallback when the monitor is not wired.
        sa_report = self.self_awareness.evaluate()
        if sa_report.n_observed >= 2:
            # directional_coherence is (1 + mean_cosine) / 2
            directions = np.stack([d for d, _, _ in self.self_awareness._history])
            if len(directions) >= 2:
                cosines = []
                for i in range(len(directions)):
                    for j in range(i + 1, len(directions)):
                        a = directions[i]
                        b = directions[j]
                        na = float(np.linalg.norm(a))
                        nb = float(np.linalg.norm(b))
                        if na > 1e-8 and nb > 1e-8:
                            cos = float(np.dot(a, b) / (na * nb))
                            cosines.append(float(np.clip(cos, 0.0, 1.0)))
                if cosines:
                    mean_cosine = float(np.mean(cosines))
                    identity_val = float(np.clip((1.0 + mean_cosine) / 2.0, 0.0, 1.0))
                    metrics["identity_tracking"] = {"identity_tracking": identity_val}

        # --- pattern_coherence (PRER8_01) ---
        # Mean cosine similarity between consecutive filter history states.
        if len(self.filter._history) >= 2:
            states = np.stack(list(self.filter._history))
            cosines = []
            for i in range(len(states) - 1):
                a = states[i]
                b = states[i + 1]
                na = float(np.linalg.norm(a))
                nb = float(np.linalg.norm(b))
                if na > 1e-8 and nb > 1e-8:
                    cos = float(np.dot(a, b) / (na * nb))
                    cosines.append(float(np.clip(cos, 0.0, 1.0)))
            if cosines:
                metrics["pattern_coherence"] = {"pattern_coherence": float(np.mean(cosines))}

        return metrics

    @property
    def last_coherence(self) -> float:
        """Last coherence value for SystemState clarity measurement."""
        if self.pending_thought:
            return self.pending_thought.magnitude
        if len(self.filter._history) > 0:
            states = np.stack(list(self.filter._history))
            centered = states - np.mean(states, axis=0, keepdims=True)
            acf = np.sum(centered * np.roll(centered, 1, axis=0), axis=1)
            acf = acf / (acf[0] + 1e-8)
            positive_acf = acf[1:][acf[1:] > 0]
            persistence = (
                float(np.sum(positive_acf) / (len(positive_acf) + 1e-8))
                if len(positive_acf) > 0
                else 0.0
            )
            return float(np.clip(persistence, 0.0, 1.0))
        return 0.7

    def reset(self) -> None:
        """Full reset of layer."""
        self.noise_field.reset()
        self.filter.reset()
        self.rumination_detector.reset()
        self.rumination_score = 0.0
        self.rumination_breaker = RuminationBreaker(
            rumination_threshold=self.rumination_breaker.rumination_threshold,
            severe_threshold=self.rumination_breaker.severe_threshold,
            cooldown_ticks=self.rumination_breaker.cooldown_ticks,
        )
        self._tick_counter = 0
        self.mode = ApperceptionMode.IDLE
        self.current_synthesis_steps = 0
        self.pending_thought = None
        # Phase 4.7 state (generative RNG intentionally preserved: dream-cycle
        # reproducibility depends on the seeded stream surviving resets).
        self.self_awareness.reset()
        self._last_thought = None
        self._synthesis_step = 0

    def apply_evolution_modulation(self, evolution_mod: dict) -> None:
        """Apply evolution vector modulation to apperception parameters."""
        coherence_mod = evolution_mod.get("apperception_coherence_mod", 0.0)
        temperature_mod = evolution_mod.get("apperception_temperature_mod", 0.0)
        prers_focus = evolution_mod.get("prers_focus", [])

        if coherence_mod != 0.0:
            old_threshold = self.coherence_threshold
            self.coherence_threshold = float(
                np.clip(self.coherence_threshold + coherence_mod, 0.5, 0.9)
            )
            self.filter.coherence_threshold = self.coherence_threshold
            if abs(coherence_mod) > 0.01:
                msg = (
                    f"Apperception: coherence_threshold "
                    f"{old_threshold:.3f} -> {self.coherence_threshold:.3f} "
                    f"(mod={coherence_mod:+.3f})"
                )
                logger.info(msg)

        if temperature_mod != 0.0:
            old_temp = self.noise_temperature
            self.noise_temperature = float(
                np.clip(self.noise_temperature + temperature_mod, 0.1, 0.8)
            )
            self.noise_field.set_temperature(self.noise_temperature)
            if abs(temperature_mod) > 0.01:
                msg = (
                    f"Apperception: noise_temperature "
                    f"{old_temp:.3f} -> {self.noise_temperature:.3f} "
                    f"(mod={temperature_mod:+.3f})"
                )
                logger.info(msg)

        if prers_focus:
            logger.info(f"Apperception: PRERS focus dimensions = {prers_focus}")
