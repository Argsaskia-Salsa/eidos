from datetime import datetime
from typing import Any

import numpy as np
from eidos_shared.logging import setup_logging

from .config import ApperceptionConfig
from .filter import ApperceptionFilter
from .types import (
    ApperceptionMode,
    ApperceptionResult,
    CrystallizationEvent,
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
        }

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
