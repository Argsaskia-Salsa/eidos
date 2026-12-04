from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
import asyncio

from eidos_shared.types import (
    CouplingType,
    SystemState,
)

from autonomy_core.agenda import AgendaEngine
from autonomy_core.config import AutonomyConfig
from autonomy_core.desire import IntrinsicDesireEngine, MotiveHierarchy
from autonomy_core.governance import GovernanceEngine
from autonomy_core.mcp_client import ApperceptionClient, CuriosityClient, PredictLearnClient, ReflexdClient, TemporalStoreClient
from autonomy_core.social import EmpathyEngine, MirrorNeuronSystem, TheoryOfMind, EmpathyTrigger
from autonomy_core.state import StateVector, StateVectorPersistence
from autonomy_core.stress import StressDetector, StressSignal


@dataclass
class TickResult:
    """Result of a single autonomy tick cycle."""

    tick_count: int
    timestamp: datetime
    stress_signal: StressSignal
    apperception_mode: str | None = None
    coherence: float | None = None
    desire_cycle_run: bool = False
    curiosity_cycle_run: bool = False
    goals_generated: int = 0
    preventive_plans: int = 0
    top_action: str | None = None
    governance_passed: bool = True
    governance_reason: str | None = None
    action_executed: bool = False
    learn_signal: dict[str, Any] | None = None
    state_persisted: bool = False
    dream_cycle_triggered: bool = False
    error: str | None = None
    social_cognition: dict[str, Any] | None = None


class AutonomousCore:
    """Main autonomous agent core with dependency injection."""

    def __init__(
        self,
        config: AutonomyConfig,
        agenda_engine: AgendaEngine,
        desire_engine: IntrinsicDesireEngine,
        motive_hierarchy: MotiveHierarchy,
        governance_engine: GovernanceEngine,
        stress_detector: StressDetector,
        state_vector: StateVector,
        state_persistence: StateVectorPersistence,
        apperception_client: ApperceptionClient,
        predict_learn_client: PredictLearnClient,
        reflexd_client: ReflexdClient,
        temporal_store_client: TemporalStoreClient,
        curiosity_client: CuriosityClient | None = None,
    ):
        self.config = config
        self.agenda = agenda_engine
        self.desire_engine = desire_engine
        self.motive_hierarchy = motive_hierarchy
        self.governance = governance_engine
        self.stress_detector = stress_detector
        self.state = state_vector
        self.state_persistence = state_persistence
        self.apperception_client = apperception_client
        self.predict_learn_client = predict_learn_client
        self.reflexd_client = reflexd_client
        self.temporal_store_client = temporal_store_client
        self.curiosity_client = curiosity_client

        # Phase 2A: Social Cognition modules
        self.theory_of_mind = TheoryOfMind(self_agent_id="autonomy_core")
        self.mirror_neurons = MirrorNeuronSystem(self_agent_id="autonomy_core")
        self.empathy_engine = EmpathyEngine(self_agent_id="autonomy_core")

        # Initialize social bonds from config
        for agent_id, bond_strength in config.social_bonds.items():
            self.empathy_engine.set_social_bond(agent_id, bond_strength)

        self._tick_count = 0
        self._running = False
        self._curiosity_tick_counter = 0

    async def autonomous_tick(self, external_input: dict[str, Any] | None = None) -> TickResult:
        """Execute one autonomous tick cycle."""
        print(f"[DEBUG] autonomous_tick started, tick_count={self._tick_count + 1}")
        self._tick_count += 1
        start_time = datetime.now(UTC)

        result = TickResult(
            tick_count=self._tick_count,
            timestamp=start_time,
            stress_signal=StressSignal(
                level=0.0,
                source="A_W",
                coupling_type=CouplingType.TACTICAL_A_W,
                timestamp=start_time,
            ),
        )

        try:
            print("[DEBUG] Building system state")
            system_state = self._build_system_state()

            print("[DEBUG] Detecting stress")
            stress_signal = self.stress_detector.detect(system_state)
            result.stress_signal = stress_signal
            system_state.stress_level = stress_signal.level
            system_state.stress_source = stress_signal.source

            print("[DEBUG] Calling _perceive")
            apperception_result = await self._perceive(system_state, stress_signal, external_input)
            print(f"[DEBUG] _perceive returned: coherence={apperception_result.coherence}")
            result.apperception_mode = apperception_result.mode.value
            result.coherence = apperception_result.coherence
            mass = apperception_result.synthesized_mass
            system_state.valence = mass.get("valence", system_state.valence)
            system_state.arousal = mass.get("arousal", system_state.arousal)
            system_state.clarity = mass.get("clarity", system_state.clarity)

            # Phase 2A: Process social cognition
            social_result = await self._process_social_cognition(system_state, external_input)
            result.social_cognition = social_result

            desire_cycle_run = await self._maybe_run_desire_cycle(system_state)
            result.desire_cycle_run = desire_cycle_run

            # Run curiosity tick if enabled and due
            curiosity_cycle_run = await self._maybe_run_curiosity_tick(system_state, result.coherence)
            result.curiosity_cycle_run = curiosity_cycle_run

            preventive_plans = await self._predict(system_state)
            result.preventive_plans = len(preventive_plans)

            goals_generated = self._generate_goals(system_state)
            result.goals_generated = goals_generated

            self.agenda.reprioritize(system_state)

            top_action = await self._govern_and_activate(system_state, preventive_plans)
            result.top_action = top_action.get("tool") if top_action else None
            result.governance_passed = top_action is not None
            result.governance_reason = "governance blocked" if top_action is None else "passed"
            result.action_executed = top_action is not None

            await self._learn(system_state, preventive_plans, top_action)
            result.learn_signal = {"status": "completed"}

            self.state_persistence.save(self.state)
            result.state_persisted = True

            dream_triggered = await self._maybe_trigger_dream_cycle()
            result.dream_cycle_triggered = dream_triggered

        except Exception as e:
            result.error = str(e)

        return result

    def _build_system_state(self) -> SystemState:
        """Build SystemState from current state vector."""
        return self.state.to_system_state()

    async def _perceive(
        self, system_state: SystemState, stress_signal: StressSignal, external_input: dict[str, Any] | None
    ) -> Any:
        """Call apperception service via MCP."""
        print(f"[DEBUG] _perceive ENTERED", flush=True)
        mass = {
            "raw_perception": external_input or {},
            "stress": {
                "level": stress_signal.level,
                "source": stress_signal.source.value if hasattr(stress_signal.source, 'value') else str(stress_signal.source),
                "coupling_type": stress_signal.coupling_type.value if hasattr(stress_signal.coupling_type, 'value') else str(stress_signal.coupling_type),
            },
            "chosen_family": system_state.leading_motive,
            "soul_signature": system_state.active_couplings,
        }
        print(f"[DEBUG] Calling apperceive with mass keys: {list(mass.keys())}", flush=True)
        try:
            response = await self.apperception_client.apperceive(mass)
            print(f"[DEBUG] Apperceive response: {response}")
            from eidos_shared.types import ApperceptionMode, ApperceptionResult
            mode_str = response.mode.value if hasattr(response.mode, 'value') else str(response.mode)
            try:
                mode = ApperceptionMode(mode_str)
            except ValueError:
                mode = ApperceptionMode.NORMAL
            result = ApperceptionResult(
                mode=mode,
                coherence=response.coherence,
                synthesized_mass=response.synthesized_mass,
                stress_level=response.stress_level,
            )
            print(f"[DEBUG] Created ApperceptionResult: coherence={result.coherence}")
            return result
        except Exception as e:
            print(f"[DEBUG] Apperceive exception: {e}")
            import traceback
            traceback.print_exc()
            from eidos_shared.types import ApperceptionMode, ApperceptionResult
            return ApperceptionResult(
                mode=ApperceptionMode.NORMAL,
                coherence=0.5,
                synthesized_mass={},
                stress_level=system_state.stress_level,
            )

    async def _process_social_cognition(self, system_state: SystemState, external_input: dict[str, Any] | None) -> dict[str, Any]:
        """
        Process social cognition: observe agents, simulate actions, empathize.

        This runs each tick to maintain social awareness.
        """
        social_result = {
            "agents_observed": 0,
            "simulations_generated": 0,
            "empathy_responses": 0,
            "compassion_actions": 0
        }

        # Extract observed agents from external input or system state
        observed_agents = external_input.get("observed_agents", []) if external_input else []

        # Also check for agent interactions in active couplings
        for coupling_type, strength in system_state.active_couplings.items():
            if strength > 0.3:  # Meaningful coupling
                agent_id = coupling_type.value if hasattr(coupling_type, 'value') else str(coupling_type)
                if agent_id not in [a.get("id") for a in observed_agents]:
                    observed_agents.append({
                        "id": agent_id,
                        "coupling_strength": strength,
                        "last_interaction": "tick"
                    })

        for agent_info in observed_agents:
            agent_id = agent_info.get("id", "unknown")

            # 1. Theory of Mind: Observe and model beliefs/desires
            if "action" in agent_info:
                self.theory_of_mind.observe_agent(
                    agent_id=agent_id,
                    action=agent_info["action"],
                    context=agent_info.get("context")
                )
                social_result["agents_observed"] += 1

            # 2. Mirror Neurons: Simulate observed actions
            if "action" in agent_info:
                from autonomy_core.social import ObservedAction, ObservationType
                observed = ObservedAction(
                    actor_id=agent_id,
                    action_type=ObservationType.COGNITIVE,
                    description=agent_info["action"],
                    context=agent_info.get("context", {})
                )
                self.mirror_neurons.observe_action(observed)
                social_result["simulations_generated"] += 1

                # Emotional resonance if emotional cues present
                if "emotion" in agent_info:
                    self.mirror_neurons.resonate_emotion(
                        source_agent=agent_id,
                        emotion=agent_info["emotion"],
                        intensity=agent_info.get("intensity", 1.0)
                    )

            # 3. Empathy: Process empathy triggers
            agent_state = {
                "valence": agent_info.get("valence", 0.0),
                "arousal": agent_info.get("arousal", 0.5),
                "emotion": agent_info.get("emotion", "neutral")
            }

            # Determine trigger
            trigger = EmpathyTrigger.OBSERVED_DISTRESS
            if agent_state["valence"] > 0.3:
                trigger = EmpathyTrigger.OBSERVED_JOY
            elif agent_info.get("shared_experience"):
                trigger = EmpathyTrigger.SHARED_EXPERIENCE
            elif self.empathy_engine.get_social_bond(agent_id) > 0.5:
                trigger = EmpathyTrigger.SOCIAL_BOND

            empathy_response = self.empathy_engine.process_empathy_trigger(
                source_agent=agent_id,
                trigger=trigger,
                observed_state=agent_state,
                context=agent_info.get("context")
            )
            social_result["empathy_responses"] += 1

            # Check for compassionate action
            if empathy_response.helping_intention:
                social_result["compassion_actions"] += 1

        # Update internal state with social information
        contagion = self.mirror_neurons.get_contagion_state()
        if contagion["strength"] > 0.1:
            # Blend contagion into system valence/arousal
            system_state.valence = 0.8 * system_state.valence + 0.2 * contagion["valence"]
            system_state.arousal = 0.8 * system_state.arousal + 0.2 * contagion["arousal"]

        return social_result

    async def _maybe_run_desire_cycle(self, system_state: SystemState) -> bool:
        """Run desire cycle if due."""
        if not self.state.desire_cycle_due(self.config.desire_cycle_interval_hours):
            return False

        desires = self.desire_engine.generate_desires(system_state)
        leading_motive = self.motive_hierarchy.select_leading(system_state, desires)

        system_state.leading_motive = leading_motive.leading_motive
        system_state.valence = leading_motive.valence

        goal_specs = self.desire_engine.create_goal_specs(desires)
        for goal in goal_specs:
            self.agenda.enqueue(goal)

        self.state.last_desire_cycle = datetime.now(UTC)
        return True

    async def _predict(self, system_state: SystemState) -> list[Any]:
        """Call predict-learn service for preventive branching."""
        candidates = self._generate_action_candidates(system_state)
        if not candidates:
            return []

        try:
            response = await self.predict_learn_client.predict(candidates, system_state)
            return response.get("plans", [])
        except Exception:
            return []

    def _generate_action_candidates(self, system_state: SystemState) -> list[dict[str, Any]]:
        """Generate action candidates from agenda and preventive plans."""
        candidates = []
        pending = self.agenda.get_pending()
        for intent in pending[:5]:
            candidates.append({
                "tool": intent.assigned_t1_tool or "speak",
                "description": intent.goal_spec.description,
                "parameters": {"text": intent.goal_spec.description},
                "goal_spec": intent.goal_spec,
                "intent_id": intent.id,
            })
        return candidates

    def _generate_goals(self, system_state: SystemState) -> int:
        """Generate additional goals from desire engine."""
        desires = self.desire_engine.generate_desires(system_state)
        goal_specs = self.desire_engine.create_goal_specs(desires)
        for goal in goal_specs:
            self.agenda.enqueue(goal)
        return len(goal_specs)

    async def _govern_and_activate(
        self, system_state: SystemState, preventive_plans: list[Any]
    ) -> dict[str, Any] | None:
        """Run governance checks and activate top action."""
        top_intent = self.agenda.pop_next_action()
        if not top_intent:
            return None

        action = {
            "tool": top_intent.assigned_t1_tool or "speak",
            "description": top_intent.goal_spec.description,
            "parameters": {"text": top_intent.goal_spec.description},
            "goal_spec": top_intent.goal_spec,
        }

        if not self.governance.check(action, system_state, top_intent.goal_spec):
            self.agenda.block_intent(top_intent, "governance")
            return None

        try:
            await self.reflexd_client.execute_tool(action["tool"], action["parameters"])
            self.agenda.complete_intent(top_intent)
            return action
        except Exception:
            self.agenda.fail_intent(top_intent)
            return None

    async def _learn(
        self, system_state: SystemState, preventive_plans: list[Any], action: dict[str, Any] | None
    ) -> None:
        """Call predict-learn service for learning step."""
        if not preventive_plans or not action:
            return

        predicted = preventive_plans[0].get("predicted_state", {}) if preventive_plans else {}
        actual = {
            "valence": system_state.valence,
            "arousal": system_state.arousal,
            "clarity": system_state.clarity,
        }

        try:
            await self.predict_learn_client.learn(predicted, actual)
        except Exception:
            pass

    async def _maybe_trigger_dream_cycle(self) -> bool:
        """Trigger dream cycle if due."""
        if not self.state.dream_cycle_due(self.config.dream_cycle_interval_hours):
            return False

        self.state.last_dream_cycle = datetime.now(UTC)
        return True

    async def _maybe_run_curiosity_tick(self, system_state: SystemState, coherence: float) -> bool:
        """Run curiosity cycle if enabled and due."""
        if not self.config.curiosity_enabled or not self.curiosity_client:
            return False

        curiosity_interval = getattr(self.config, 'curiosity_tick_interval', 60)
        autonomy_tick_interval = self.config.tick_interval
        ticks_per_curiosity = max(1, curiosity_interval // autonomy_tick_interval)

        self._curiosity_tick_counter += 1
        if self._curiosity_tick_counter < ticks_per_curiosity:
            return False

        self._curiosity_tick_counter = 0

        try:
            # Build relational data from coupling strengths
            relational_data = {}
            for coupling_type, strength in system_state.active_couplings.items():
                if strength < 0.4:  # Weak coupling = high uncertainty
                    agent_id = coupling_type
                    relational_data[agent_id] = {
                        "trust_uncertainty": 1.0 - strength,
                        "intention_entropy": 0.5,
                        "importance": 2.0 if "A_O" in coupling_type else 1.0,
                    }

            # Build competence data from PRERS scores
            competence_data = {}
            for dim, score in system_state.prers_scores.items():
                if score < 0.7:  # Room for improvement
                    competence_data[dim] = {
                        "mastery": score,
                        "learning_velocity": 0.05,
                    }

            # Call curiosity service
            result = await self.curiosity_client.tick(
                system_state={
                    "stress_level": system_state.stress_level,
                    "coherence": coherence,
                },
                relational_data=relational_data or None,
                competence_data=competence_data or None,
            )

            # Parse result (handle both MCP response formats)
            drive_data = result.get("result", {}).get("structuredContent", {})
            if not drive_data and "structured_content" in result:
                drive_data = result["structured_content"]
            if not drive_data:
                drive_data = result  # Direct response

            if drive_data:
                # Store in state for other components
                self.state.curiosity_drive = drive_data.get("drive_value", 0.3)
                self.state.curiosity_components = drive_data.get("components", {})
                self.state.curiosity_safety_gate = drive_data.get("safety_gate_open", True)
                self.state.curiosity_modulations = drive_data.get("modulations", {})
                self.state.last_curiosity_tick = datetime.now(UTC)

                # Apply modulations to system parameters
                self._apply_curiosity_modulations(drive_data.get("modulations", {}))

            return True

        except Exception as e:
            import logging
            logging.getLogger("autonomy-core").warning("curiosity_tick_failed: %s", str(e))
            return False

    def _apply_curiosity_modulations(self, modulations: dict[str, float]) -> None:
        """Apply curiosity modulations to system parameters."""
        # LLM temperature modulation
        if "llm_temperature" in modulations:
            self.config.llm_temperature = modulations["llm_temperature"]

        # Pixie weight modulation - store for bicameral
        if "pixie_weight" in modulations:
            self.state.pixie_weight_modulation = modulations["pixie_weight"]

        # Goal spawn threshold - store for desire engine
        if "goal_spawn_threshold" in modulations:
            self.state.goal_spawn_threshold = modulations["goal_spawn_threshold"]

    def inject_event(self, event_type: str, data: dict[str, Any]) -> None:
        """Inject external event into the system."""
        if event_type == "perception":
            pass
        elif event_type == "goal":
            if "goal_spec" in data:
                from eidos_shared.types import GoalSpec
                goal = GoalSpec(**data["goal_spec"])
                self.agenda.enqueue(goal)

    def get_coupling_health(self) -> dict[CouplingType, float]:
        """Get current coupling health."""
        return {CouplingType(k): v for k, v in self.state.active_couplings.items()}

    def shutdown(self) -> None:
        """Graceful shutdown."""
        self._running = False
        self.state_persistence.save(self.state)

        # Close MCP clients
        if hasattr(self, 'apperception_client'):
            asyncio.create_task(self.apperception_client.close())
        if hasattr(self, 'predict_learn_client'):
            asyncio.create_task(self.predict_learn_client.close())
        if hasattr(self, 'reflexd_client'):
            asyncio.create_task(self.reflexd_client.close())
        if hasattr(self, 'temporal_store_client'):
            asyncio.create_task(self.temporal_store_client.close())
        if hasattr(self, 'curiosity_client') and self.curiosity_client:
            asyncio.create_task(self.curiosity_client.close())

    @property
    def tick_count(self) -> int:
        return self._tick_count