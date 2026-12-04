from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
import asyncio
import random

from eidos_shared.types import (
    CouplingType,
    SystemState,
)

from autonomy_core.agenda import AgendaEngine
from autonomy_core.config import AutonomyConfig
from autonomy_core.desire import IntrinsicDesireEngine, MotiveHierarchy
from autonomy_core.governance import GovernanceEngine
from autonomy_core.mcp_client import ApperceptionClient, CuriosityClient, PredictLearnClient, ReflexdClient, TemporalStoreClient
from autonomy_core.meta import (MetacognitiveMonitor, FeelingOfKnowing, AgencyModule, ErrorMonitor,
                                MonitoringTarget, ErrorType, ErrorSeverity)
from autonomy_core.social import (EmpathyEngine, MirrorNeuronSystem, TheoryOfMind,
                                  JointAttention, CulturalEvolution,
                                  EmpathyTrigger, AttentionTarget, GazeDirection,
                                  AttentionTargetType, JointAttentionState,
                                  CulturalUnit, CulturalUnitType)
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
    metacognition: dict[str, Any] | None = None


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
        self.joint_attention = JointAttention(self_agent_id="autonomy_core")
        self.cultural_evolution = CulturalEvolution(self_agent_id="autonomy_core")

        # Register self in cultural evolution
        self.cultural_evolution.register_agent("autonomy_core", innovation_tendency=0.4, conformity_tendency=0.6)

        # Initialize social bonds from config
        for agent_id, bond_strength in config.social_bonds.items():
            self.empathy_engine.set_social_bond(agent_id, bond_strength)

        # Phase 2B: Metacognition modules
        self.metacognitive_monitor = MetacognitiveMonitor(self_agent_id="autonomy_core")
        self.feeling_of_knowing = FeelingOfKnowing(self_agent_id="autonomy_core")
        self.agency_module = AgencyModule(self_agent_id="autonomy_core")
        self.error_monitor = ErrorMonitor(self_agent_id="autonomy_core")

        self._tick_count = 0
        self._running = False
        self._curiosity_tick_counter = 0
        self._cultural_evolution_counter = 0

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

            # Phase 2B: Process metacognition
            meta_result = await self._process_metacognition(system_state, external_input, result)
            result.metacognition = meta_result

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

        # 4. Joint Attention: Track shared attention
        ja_result = await self._process_joint_attention(system_state, external_input)
        social_result["joint_attention"] = ja_result

        # 5. Cultural Evolution: Process cultural transmission (runs less frequently)
        ce_result = await self._process_cultural_evolution(system_state)
        social_result["cultural_evolution"] = ce_result

        return social_result

    async def _process_joint_attention(self, system_state: SystemState, external_input: dict[str, Any] | None) -> dict[str, Any]:
        """Process joint attention: initiate, maintain, and track shared attention."""
        ja_result = {
            "episodes_active": 0,
            "episodes_initiated": 0,
            "gaze_following_events": 0,
            "common_ground_updates": 0
        }

        # Decay common ground
        self.joint_attention.decay_common_ground()

        # Process observed agents for joint attention
        observed_agents = external_input.get("observed_agents", []) if external_input else []

        for coupling_type, strength in system_state.active_couplings.items():
            if strength > 0.3:
                agent_id = coupling_type.value if hasattr(coupling_type, 'value') else str(coupling_type)
                if agent_id not in [a.get("id") for a in observed_agents]:
                    observed_agents.append({
                        "id": agent_id,
                        "coupling_strength": strength,
                        "last_interaction": "tick"
                    })

        for agent_info in observed_agents:
            agent_id = agent_info.get("id", "unknown")

            # Check for gaze initiation from external input
            if "gaze" in agent_info and "target" in agent_info:
                target = AttentionTarget(
                    target_type=AttentionTargetType(agent_info["target"].get("type", "object")),
                    description=agent_info["target"].get("description", "unknown"),
                    salience=agent_info["target"].get("salience", 0.5)
                )
                gaze = GazeDirection(
                    yaw=agent_info["gaze"].get("yaw", 0.0),
                    pitch=agent_info["gaze"].get("pitch", 0.0),
                    confidence=agent_info["gaze"].get("confidence", 0.5)
                )

                # Check if we have an existing episode
                existing = self.joint_attention.get_active_episodes(with_agent=agent_id)
                if existing:
                    # Update existing episode
                    for ep in existing:
                        self.joint_attention.update_episode(ep.id, target=target, gaze=gaze, role="responder")
                        ja_result["gaze_following_events"] += 1
                else:
                    # Initiate new joint attention
                    self.joint_attention.initiate_joint_attention(agent_id, target, gaze)
                    ja_result["episodes_initiated"] += 1

            # Update all active episodes
            active = self.joint_attention.get_active_episodes(with_agent=agent_id)
            for ep in active:
                if self.joint_attention.update_episode(ep.id, role="initiator"):
                    ja_result["episodes_active"] += 1
                else:
                    # Episode terminated
                    pass

            # Track common ground
            if "common_ground" in agent_info:
                for key, value in agent_info["common_ground"].items():
                    self.joint_attention.add_common_ground(agent_id, key, value)
                    ja_result["common_ground_updates"] += 1

        return ja_result

    async def _process_cultural_evolution(self, system_state: SystemState) -> dict[str, Any]:
        """Process cultural evolution: transmission, innovation, selection (runs periodically)."""
        ce_result = {
            "transmissions": 0,
            "innovations": 0,
            "selections": {},
            "diversity": {}
        }

        # Run cultural evolution every N ticks (e.g., every 10 ticks = 5 minutes at 30s interval)
        self._cultural_evolution_counter += 1
        if self._cultural_evolution_counter < 10:
            return ce_result

        self._cultural_evolution_counter = 0

        # Transmit cultural units between coupled agents
        for coupling_type, strength in system_state.active_couplings.items():
            if strength > 0.5:  # Strong coupling enables cultural transmission
                agent_id = coupling_type.value if hasattr(coupling_type, 'value') else str(coupling_type)

                # Register agent if not known
                if agent_id not in self.cultural_evolution.agent_profiles:
                    self.cultural_evolution.register_agent(agent_id)

                # Get our cultural units
                our_units = list(self.cultural_evolution.agent_profiles["autonomy_core"].cultural_units.keys())

                for unit_id in our_units[:3]:  # Transmit up to 3 units per tick
                    if self.cultural_evolution.transmit_unit("autonomy_core", agent_id, unit_id):
                        ce_result["transmissions"] += 1

        # Innovation: we may innovate
        our_profile = self.cultural_evolution.agent_profiles.get("autonomy_core")
        if our_profile and our_profile.cultural_units:
            base_unit = random.choice(list(our_profile.cultural_units.keys()))
            if random.random() < 0.1:  # 10% chance to innovate
                new_unit = self.cultural_evolution.innovate("autonomy_core", base_unit_id=base_unit)
                if new_unit:
                    ce_result["innovations"] += 1

        # Apply selection
        changes = self.cultural_evolution.apply_selection()
        ce_result["selections"] = changes

        # Update population norms
        self.cultural_evolution.update_population_norms()

        # Get diversity metrics
        ce_result["diversity"] = self.cultural_evolution.get_cultural_diversity()

        return ce_result

    async def _process_metacognition(self, system_state: SystemState, external_input: dict[str, Any] | None, tick_result: Any) -> dict[str, Any]:
        """
        Process metacognition: monitoring, FoK, agency, error monitoring.

        Runs each tick for metacognitive awareness.
        """
        meta_result = {
            "monitoring": {},
            "feeling_of_knowing": {},
            "agency": {},
            "error_monitoring": {}
        }

        # 1. Metacognitive Monitoring: Make judgment about current decision quality
        if tick_result.top_action:
            self.metacognitive_monitor.make_judgment(
                target=MonitoringTarget.ACTION,
                target_id=f"action_{self._tick_count}",
                predicted_accuracy=system_state.coherence if system_state.coherence else 0.5,
                confidence=system_state.coherence if system_state.coherence else 0.5,
                context={"action": tick_result.top_action}
            )

        # Record outcome for previous action's judgment (simplified)
        cal = self.metacognitive_monitor.get_calibration_metrics()
        meta_result["monitoring"] = cal

        # 2. Feeling of Knowing: Assess knowledge about current goals
        if system_state.active_couplings:
            for coupling_type, strength in list(system_state.active_couplings.items())[:2]:
                agent_id = coupling_type.value if hasattr(coupling_type, 'value') else str(coupling_type)
                self.feeling_of_knowing.make_fok_judgment(
                    query=f"Understanding of {agent_id}",
                    cue_familiarity=min(1.0, strength),
                    partial_access=0.5,
                    domain_knowledge=0.7,
                    context={"coupling_strength": strength}
                )

        fok_cal = self.feeling_of_knowing.get_fok_calibration()
        meta_result["feeling_of_knowing"] = fok_cal

        # 3. Agency: Attribute agency for top action
        if tick_result.top_action:
            self.agency_module.attribute_agency(
                action_id=f"action_{self._tick_count}",
                action_description=tick_result.top_action,
                predicted_outcome={"success": True, "valence": system_state.valence},
                confidence=system_state.coherence if system_state.coherence else 0.5
            )

            agency_cal = self.agency_module.get_agency_calibration()
            meta_result["agency"] = agency_cal

        # 4. Error Monitoring: Check for errors and apply post-error slowing
        self.error_monitor.decay_post_error_slowing()

        # Check for governance failures as errors
        if not tick_result.governance_passed and tick_result.governance_reason:
            self.error_monitor.detect_error(
                error_type=ErrorType.GOVERNANCE,
                severity=ErrorSeverity.MODERATE,
                description=tick_result.governance_reason,
                expected={"governance": "pass"},
                actual={"governance": "fail", "reason": tick_result.governance_reason},
                detected_by="governance"
            )

        # Check for conflict
        if self.error_monitor.is_high_conflict():
            self.error_monitor.detect_conflict(
                competing_actions=["alternative_actions"],
                conflict_level=self.error_monitor.get_conflict_level()
            )

        meta_result["error_monitoring"] = {
            "post_error_slowing": self.error_monitor.get_post_error_slowing_factor(),
            "conflict_level": self.error_monitor.get_conflict_level(),
            "ern_amplitude": self.error_monitor.get_ern_amplitude(),
            "correction_success_rate": self.error_monitor.correction_success_rate,
            "should_correct": self.error_monitor.should_engage_correction()[0]
        }

        return meta_result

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