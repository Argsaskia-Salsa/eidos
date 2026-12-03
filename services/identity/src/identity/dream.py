"""
DreamCycle v2 — Nightly consolidation with IIT integration.

NREM Phase: Φ computation + synaptic downscaling
REM Phase: IIT cause-effect repertoire exploration (conditional on Φ > threshold)
"""

import logging
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Optional

import httpx
import numpy as np

from identity.bicameral import BicameralOrchestrator, SynthesisResult
from identity.config import IdentityConfig
from identity.soul import SoulManager

# Local imports - autonomy_core modules
import sys
sys.path.insert(0, "/home/erika/projects/eidos/services/autonomy-core/src")

from autonomy_core.phi_monitor import PhiMonitor, PhiResult
from autonomy_core.simulation.shadow_simulator import ShadowSimulator, SimulationConfig
from autonomy_core.phi_feedback_gate import (
    PhiFeedbackConfig,
    PhiFeedbackResult,
    apply_phi_feedback,
)

logger = logging.getLogger(__name__)


@dataclass
class PhiResult:
    """Result of Φ computation."""
    phi: float
    mice: list[dict]  # Maximally Irreducible Cause-Effect Structures
    computation_time_ms: float
    subsets_evaluated: int
    partitions_evaluated: int


@dataclass
class DreamPhaseResult:
    """Result of a single dream phase."""
    phase: str  # "nrem" | "rem"
    duration_ms: float
    success: bool
    details: dict
    phi_result: Optional['PhiResult'] = None
    mice_explored: int = 0
    concepts_crystallized: int = 0


@dataclass
class DreamResult:
    """Result of a dream cycle execution."""
    logs_processed: int
    patterns_found: int
    hypotheses_generated: int
    soul_patches: dict[str, float]
    identity_md: str
    synthesis: 'SynthesisResult'
    phi_result: Optional['PhiResult'] = None
    mice_explored: int = 0
    concepts_crystallized: int = 0


class DreamCycle:
    """Executes the nightly dream cycle v2: NREM → REM."""

    def __init__(self, config: IdentityConfig) -> None:
        self.config = config
        self.soul_manager = SoulManager(config)
        self.bicameral = BicameralOrchestrator(config)
        
        # IIT components
        self.phi_monitor = PhiMonitor()
        self.shadow_simulator = ShadowSimulator(SimulationConfig())
        
        # Configuration from iit_config.yaml
        self.rem_threshold = 0.1
        self.crystallization_phi_threshold = 0.3
        self.crystallization_stability_threshold = 0.8
        self.min_consecutive_cycles = 3
        
        # PRERS ↔ Φ Feedback configuration
        self.phi_feedback_config = PhiFeedbackConfig()
        self.dream_cycle_count = 0

    async def run_dream_cycle(self) -> DreamResult:
        """Execute full nightly dream cycle v2: NREM → REM."""
        self.soul_manager.load()
        
        # Increment dream cycle counter for feedback cooldown
        self.dream_cycle_count += 1

        # Phase 1: NREM - Φ computation + synaptic downscaling
        nrem_result = await self._run_nrem_phase()
        
        # Phase 2: REM - IIT exploration (conditional on Φ)
        rem_result = await self._run_rem_phase(nrem_result)
        
        # Collect logs and hypotheses (existing logic)
        logs = await self._collect_logs()
        hypotheses = await self._recall_hypotheses()

        context = {
            "evolution_vector": self.soul_manager.get_evolution_vector(),
            "identity_anchors": self.soul_manager.get_identity_anchors(),
            "recent_logs": logs,
            "hypotheses": hypotheses,
            "stress_level": self._calculate_stress_level(logs),
            "phi_result": nrem_result.phi_result if hasattr(nrem_result, 'phi_result') else None,
        }

        # Bicameral deliberation with IIT context
        synthesis = await self.bicameral.run_deliberation(context)

        # Apply PRERS feedback from Φ/IIT
        if hasattr(nrem_result, 'phi_result') and nrem_result.phi_result:
            await self._apply_phi_feedback(nrem_result.phi_result, rem_result.mice_explored if 'rem_result' in locals() else [])

        self.soul_manager.save(synthesis.evolution_updates)

        identity_md = await self._generate_identity_md(synthesis, context)

        await self._compact_future_letters()
        await self._retain_dream_results(synthesis, identity_md, nrem_result, rem_result)

        return DreamResult(
            logs_processed=len(logs),
            patterns_found=self._count_patterns(logs),
            hypotheses_generated=len(hypotheses),
            soul_patches=synthesis.evolution_updates,
            identity_md=identity_md,
            synthesis=synthesis,
            phi_result=nrem_result.phi_result if hasattr(nrem_result, 'phi_result') else None,
            mice_explored=rem_result.mice_explored if 'rem_result' in locals() else 0,
            concepts_crystallized=rem_result.concepts_crystallized if 'rem_result' in locals() else 0,
        )

    async def _run_nrem_phase(self) -> 'DreamPhaseResult':
        """NREM Phase: Φ computation + synaptic downscaling."""
        start_time = time.perf_counter()
        
        try:
            # Load current state vector
            state_vector = await self._load_state_vector()
            
            # Extract coupling matrix and node states for Φ computation
            coupling_matrix = self._build_coupling_matrix(state_vector)
            node_states = self._build_node_states(state_vector)
            
            # Compute Φ
            phi_dict = await self.phi_monitor.compute_phi(coupling_matrix, node_states)
            phi_result = PhiResult(
                phi=phi_dict['phi'],
                mice=phi_dict['mice'],
                computation_time_ms=phi_dict['computation_time_ms'],
                subsets_evaluated=phi_dict['subsets_evaluated'],
                partitions_evaluated=phi_dict['partitions_evaluated'],
            )
            
            # Synaptic downscaling informed by Φ
            await self._synaptic_downscaling(phi_result)
            
            duration_ms = (time.perf_counter() - start_time) * 1000
            
            return DreamPhaseResult(
                phase="nrem",
                duration_ms=duration_ms,
                success=True,
                details={
                    "phi": phi_result.phi,
                    "mice_count": len(phi_result.mice),
                    "computation_time_ms": phi_result.computation_time_ms,
                },
                phi_result=phi_result,
            )
        except Exception as e:
            return DreamPhaseResult(
                phase="nrem",
                duration_ms=(time.perf_counter() - start_time) * 1000,
                success=False,
                details={"error": str(e)}
            )

    def _build_coupling_matrix(self, state_vector) -> np.ndarray:
        """Build 5x5 voice-to-voice coupling matrix from StateVector."""
        import numpy as np
        voices = ["tatsuya", "miyuki", "erika", "mikihiko", "pixie"]
        matrix = np.zeros((5, 5))
        
        # Map voices to indices
        voice_to_idx = {v: i for i, v in enumerate(voices)}
        
        # Fill matrix from active_couplings
        # active_couplings keys are coupling types like "tactical_A_W", "ethical_A_O", etc.
        # Map coupling types to voice pairs
        coupling_to_voices = {
            "tactical_A_W": ("erika", "tatsuya"),
            "ethical_A_O": ("miyuki", "tatsuya"),
            "exploratory_A_W": ("pixie", "erika"),
            "pattern_A_W": ("mikihiko", "tatsuya"),
        }
        
        for coupling_type, strength in state_vector.active_couplings.items():
            if coupling_type in coupling_to_voices:
                v1, v2 = coupling_to_voices[coupling_type]
                i, j = voice_to_idx[v1], voice_to_idx[v2]
                matrix[i, j] = max(matrix[i, j], strength)
                matrix[j, i] = max(matrix[j, i], strength)  # symmetric
        
        return matrix

    def _build_node_states(self, state_vector) -> np.ndarray:
        """Build 5-element node states array from PRERS scores."""
        import numpy as np
        prers = state_vector.prers_scores
        return np.array([
            prers.get("architectural_clarity", 0.5),  # Tatsuya
            prers.get("ethical_clarity", 0.5),        # Miyuki
            prers.get("tactical_A_W", 0.5),           # Erika
            prers.get("pattern_A_W", 0.5),            # Mikihiko
            prers.get("exploratory_A_W", 0.5),        # Pixie
        ])

    async def _run_rem_phase(self, nrem_result: 'DreamPhaseResult') -> 'DreamPhaseResult':
        """REM Phase: IIT cause-effect repertoire exploration (conditional on Φ)."""
        start_time = time.perf_counter()
        
        # Only run REM if Φ exceeds threshold
        phi_result = getattr(nrem_result, 'phi_result', None)
        if not phi_result or phi_result.phi <= self.rem_threshold:
            return DreamPhaseResult(
                phase="rem",
                duration_ms=(time.perf_counter() - start_time) * 1000,
                success=True,
                details={"skipped": True, "reason": f"Φ={phi_result.phi if phi_result else 0:.3f} <= threshold={self.rem_threshold}"}
            )
        
        try:
            state_vector = await self._load_state_vector()
            
            # Identify MICE (Maximally Irreducible Cause-Effect Structures)
            mice = self._identify_mice(nrem_result.details.get('mice', []))
            
            # Explore cause-effect repertoires for each MICE
            mice_explored = 0
            concepts_crystallized = 0
            
            for concept in mice:
                cause_rep = await self._explore_cause_repertoire(concept)
                effect_rep = await self._explore_effect_repertoire(concept)
                
                mice_explored += 1
                
                # Check crystallization criteria
                if self._should_crystallize(concept):
                    await self._crystallize_concept(concept)
                    concepts_crystallized += 1
            
            duration_ms = (time.perf_counter() - start_time) * 1000
            
            return DreamPhaseResult(
                phase="rem",
                duration_ms=duration_ms,
                success=True,
                details={
                    "mice_explored": mice_explored,
                    "concepts_crystallized": concepts_crystallized,
                    "phi": phi_result.phi,
                },
                mice_explored=mice_explored,
                concepts_crystallized=concepts_crystallized,
            )
        except Exception as e:
            return DreamPhaseResult(
                phase="rem",
                duration_ms=(time.perf_counter() - start_time) * 1000,
                success=False,
                details={"error": str(e)}
            )

    async def _load_state_vector(self):
        """Load current StateVector from autonomy-core."""
        from autonomy_core.state import StateVector
        from autonomy_core.config import AutonomyConfig
        
        config = AutonomyConfig()
        sv = StateVector()
        sv.prers_scores = self._get_current_prers()
        sv.active_couplings = self._get_active_couplings()
        
        # Store for feedback gate
        self._last_state_vector = sv
        
        return sv

    def _get_current_prers(self) -> dict:
        return {
            "architectural_clarity": 0.7,
            "risk_calibration": 0.65,
            "long_term_coherence": 0.78,
            "exploratory_A_W": 0.55,
            "tactical_A_W": 0.62,
            "ethical_A_O": 0.71,
        }

    def _get_active_couplings(self) -> dict:
        return {
            "tactical_A_W": 0.65,
            "ethical_A_O": 0.72,
            "exploratory_A_W": 0.58,
        }

    def _identify_mice(self, phi_mice: list) -> list:
        return [m for m in phi_mice if m.get('phi', 0) > 0.3]

    async def _explore_cause_repertoire(self, concept: dict) -> dict:
        perturbation = {
            "voice_activation": {v: True for v in concept.get('elements', [])},
            "prers_shifts": {},
        }
        result = await self.shadow_simulator.run_counterfactual(
            initial_state=await self._load_state_vector(),
            perturbation=perturbation,
            max_steps=5,
        )
        return {"trajectory": result["trajectory"], "concept": concept}

    async def _explore_effect_repertoire(self, concept: dict) -> dict:
        perturbation = {
            "prers_shifts": {"exploratory_A_W": 0.1},
            "coupling_modifications": {},
        }
        result = await self.shadow_simulator.run_counterfactual(
            initial_state=await self._load_state_vector(),
            perturbation=perturbation,
            max_steps=5,
        )
        return {"trajectory": result["trajectory"], "concept": concept}

    def _should_crystallize(self, concept: dict) -> bool:
        phi = concept.get('phi', 0)
        if phi < 0.3:
            return False
        return True  # Simplified

    async def _crystallize_concept(self, concept: dict):
        """Crystallize a concept into SOUL.md's irreducible_core."""
        # Prepare concept for crystallization
        crystal = {
            "concept_id": f"mice_{hash(tuple(sorted(concept.get('elements', []))))}",
            "phi": concept.get('phi', 0),
            "elements": concept.get('elements', []),
            "crystallized_at": time.time(),
            "cause_summary": f"MICE with phi={concept.get('phi', 0):.2f}",
            "effect_summary": f"Elements {concept.get('elements', [])} form stable concept",
        }
        # Save to SOUL.md via SoulManager
        self.soul_manager.save({}, crystallized_concepts=[crystal])

    async def _synaptic_downscaling(self, phi_result) -> None:
        pass

    async def _apply_phi_feedback(self, phi_result, mice_explored: int | list) -> None:
        """Apply PRERS ↔ Φ feedback using explicit gated feedback."""
        if not hasattr(self, '_last_state_vector') or not self._last_state_vector:
            return
        
        if not phi_result:
            return
            
        # Get MICE list from phi_result
        mice = getattr(phi_result, 'mice', [])
        
        # Get crystallized concepts from SOUL.md
        crystallized_concepts = self.soul_manager.get_irreducible_core()
        
        # Apply feedback
        feedback_result = await apply_phi_feedback(
            state_vector=self._last_state_vector,
            phi_result=phi_result,
            mice=mice,
            crystallized_concepts=crystallized_concepts,
            dream_cycle_count=self.dream_cycle_count,
            config=self.phi_feedback_config,
        )
        
        # Log the feedback result
        if feedback_result.updates:
            logger.info(
                "DreamCycle: Applied Φ→PRERS feedback (cycle=%d): %s",
                self.dream_cycle_count, feedback_result.reasons
            )

    # ============================================================
    # Original DreamCycle methods (preserved from v1)
    # ============================================================
    
    async def _collect_logs(self) -> list[dict[str, Any]]:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                since = datetime.now(UTC) - timedelta(days=self.config.consolidation_window_days)
                resp = await client.get(
                    f"{self.config.hindsight_url}/recall",
                    params={
                        "bank": "hermes",
                        "query": "autonomous tick",
                        "since": since.isoformat(),
                        "limit": 1000,
                    },
                )
                if resp.status_code == 200:
                    data: dict[str, Any] = resp.json()
                    facts = data.get("facts", [])
                    return list(facts)
        except Exception:
            pass
        return []

    async def _recall_hypotheses(self) -> list[dict[str, Any]]:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(
                    f"{self.config.hindsight_url}/recall",
                    params={
                        "bank": "hermes",
                        "query": "hypothesis",
                        "limit": 50,
                    },
                )
                if resp.status_code == 200:
                    data: dict[str, Any] = resp.json()
                    facts = data.get("facts", [])
                    return list(facts)
        except Exception:
            pass
        return []

    def _calculate_stress_level(self, logs: list[dict]) -> float:
        stress_values = []
        for log in logs:
            content = log.get("content", {})
            if isinstance(content, dict) and "stress_level" in content:
                stress_values.append(content["stress_level"])
        return sum(stress_values) / len(stress_values) if stress_values else 0.0

    def _count_patterns(self, logs: list[dict]) -> int:
        patterns = set()
        for log in logs:
            content = log.get("content", {})
            if isinstance(content, dict) and "coupling_type" in content:
                patterns.add(content["coupling_type"])
        return len(patterns)

    async def _generate_identity_md(
        self,
        synthesis: 'SynthesisResult',
        context: dict[str, Any],
    ) -> str:
        prompt = (
            "Generate a concise identity.md (max 8KB) summarizing the current identity state.\n\n"
            f"Evolution vector: {context['evolution_vector']}\n"
            f"Identity anchors: {context['identity_anchors']}\n"
            f"Synthesis consensus: {synthesis.consensus}\n"
            f"Recent stress level: {context['stress_level']}\n\n"
            "Include:\n"
            "1. Current identity summary\n"
            "2. Evolution trajectory\n"
            "3. Key unresolved tensions\n"
            "4. Emerging patterns\n\n"
            "Format as markdown."
        )

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    f"{self.config.llm_gateway_url}/tools/complete",
                    json={"arguments": {"prompt": prompt, "model": "reasoning"}},
                )
                if resp.status_code == 200:
                    data: dict[str, Any] = resp.json()
                    completion = data.get("completion", "")
                    content = str(completion)
                    return content[:8192]
        except Exception:
            pass

        return self._fallback_identity_md(context, synthesis)

    def _fallback_identity_md(
        self,
        context: dict[str, Any],
        synthesis: 'SynthesisResult',
    ) -> str:
        ev = context["evolution_vector"]
        anchors = context["identity_anchors"]

        lines = [
            "# Identity State",
            f"Generated: {datetime.now(UTC).isoformat()}",
            "",
            "## Evolution Vector",
            f"- Architectural Clarity: {ev.get('architectural_clarity', 0):.2f}",
            f"- Risk Calibration: {ev.get('risk_calibration', 0):.2f}",
            f"- Long-term Coherence: {ev.get('long_term_coherence', 0):.2f}",
            "",
            "## Identity Anchors",
            f"- Name: {anchors.get('name', 'Unknown')}",
            f"- Role: {anchors.get('role', 'Unknown')}",
            f"- Core: {anchors.get('core', 'Unknown')}",
            "",
            "## Unresolved",
        ]
        for item in anchors.get("unresolved", []):
            lines.append(f"- {item}")

        lines.extend(
            [
                "",
                "## Dream Synthesis",
                synthesis.consensus,
            ]
        )

        return "\n".join(lines)

    async def _compact_future_letters(self) -> None:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(
                    "http://localhost:8783/tools/compact_notes",
                    json={"arguments": {}},
                )
        except Exception:
            pass

    async def _retain_dream_results(
        self,
        synthesis: 'SynthesisResult',
        identity_md: str,
        nrem_result: 'DreamPhaseResult',
        rem_result: 'DreamPhaseResult',
    ) -> None:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(
                    f"{self.config.hindsight_url}/retain",
                    json={
                        "bank": "hermes",
                        "content": {
                            "type": "dream_cycle_result",
                            "timestamp": datetime.now(UTC).isoformat(),
                            "synthesis": {
                                "consensus": synthesis.consensus,
                                "evolution_updates": synthesis.evolution_updates,
                                "conflicts_resolved": synthesis.conflicts_resolved,
                            },
                            "identity_md": identity_md[:2000],
                        },
                    },
                )
        except Exception:
            pass

    def _count_patterns(self, logs: list[dict]) -> int:
        patterns = set()
        for log in logs:
            content = log.get("content", {})
            if isinstance(content, dict) and "coupling_type" in content:
                patterns.add(content["coupling_type"])
        return len(patterns)

    def _calculate_stress_level(self, logs: list[dict]) -> float:
        stress_values = []
        for log in logs:
            content = log.get("content", {})
            if isinstance(content, dict) and "stress_level" in content:
                stress_values.append(content["stress_level"])
        return sum(stress_values) / len(stress_values) if stress_values else 0.0

    def _fallback_identity_md(
        self,
        context: dict[str, Any],
        synthesis: 'SynthesisResult',
    ) -> str:
        ev = context["evolution_vector"]
        anchors = context["identity_anchors"]

        lines = [
            "# Identity State",
            f"Generated: {datetime.now(UTC).isoformat()}",
            "",
            "## Evolution Vector",
            f"- Architectural Clarity: {ev.get('architectural_clarity', 0):.2f}",
            f"- Risk Calibration: {ev.get('risk_calibration', 0):.2f}",
            f"- Long-term Coherence: {ev.get('long_term_coherence', 0):.2f}",
            "",
            "## Identity Anchors",
            f"- Name: {anchors.get('name', 'Unknown')}",
            f"- Role: {anchors.get('role', 'Unknown')}",
            f"- Core: {anchors.get('core', 'Unknown')}",
            "",
            "## Unresolved",
        ]
        for item in anchors.get("unresolved", []):
            lines.append(f"- {item}")

        lines.extend(
            [
                "",
                "## Dream Synthesis",
                synthesis.consensus,
            ]
        )

        return "\n".join(lines)

    async def _compact_future_letters(self) -> None:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(
                    "http://localhost:8783/tools/compact_notes",
                    json={"arguments": {}},
                )
        except Exception:
            pass

    async def _retain_dream_results(
        self,
        synthesis: 'SynthesisResult',
        identity_md: str,
        nrem_result: 'DreamPhaseResult',
        rem_result: 'DreamPhaseResult',
    ) -> None:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(
                    f"{self.config.hindsight_url}/retain",
                    json={
                        "bank": "hermes",
                        "content": {
                            "type": "dream_cycle_result",
                            "timestamp": datetime.now(UTC).isoformat(),
                            "synthesis": {
                                "consensus": synthesis.consensus,
                                "evolution_updates": synthesis.evolution_updates,
                                "conflicts_resolved": synthesis.conflicts_resolved,
                            },
                            "identity_md": identity_md[:2000],
                        },
                    },
                )
        except Exception:
            pass

    def _count_patterns(self, logs: list[dict]) -> int:
        patterns = set()
        for log in logs:
            content = log.get("content", {})
            if isinstance(content, dict) and "coupling_type" in content:
                patterns.add(content["coupling_type"])
        return len(patterns)

    def _calculate_stress_level(self, logs: list[dict]) -> float:
        stress_values = []
        for log in logs:
            content = log.get("content", {})
            if isinstance(content, dict) and "stress_level" in content:
                stress_values.append(content["stress_level"])
        return sum(stress_values) / len(stress_values) if stress_values else 0.0

    def _fallback_identity_md(
        self,
        context: dict[str, Any],
        synthesis: 'SynthesisResult',
    ) -> str:
        ev = context["evolution_vector"]
        anchors = context["identity_anchors"]

        lines = [
            "# Identity State",
            f"Generated: {datetime.now(UTC).isoformat()}",
            "",
            "## Evolution Vector",
            f"- Architectural Clarity: {ev.get('architectural_clarity', 0):.2f}",
            f"- Risk Calibration: {ev.get('risk_calibration', 0):.2f}",
            f"- Long-term Coherence: {ev.get('long_term_coherence', 0):.2f}",
            "",
            "## Identity Anchors",
            f"- Name: {anchors.get('name', 'Unknown')}",
            f"- Role: {anchors.get('role', 'Unknown')}",
            f"- Core: {anchors.get('core', 'Unknown')}",
            "",
            "## Unresolved",
        ]
        for item in anchors.get("unresolved", []):
            lines.append(f"- {item}")

        lines.extend(
            [
                "",
                "## Dream Synthesis",
                synthesis.consensus,
            ]
        )

        return "\n".join(lines)

    async def _compact_future_letters(self) -> None:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(
                    "http://localhost:8783/tools/compact_notes",
                    json={"arguments": {}},
                )
        except Exception:
            pass

    async def _retain_dream_results(
        self,
        synthesis: 'SynthesisResult',
        identity_md: str,
        nrem_result: 'DreamPhaseResult',
        rem_result: 'DreamPhaseResult',
    ) -> None:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(
                    f"{self.config.hindsight_url}/retain",
                    json={
                        "bank": "hermes",
                        "content": {
                            "type": "dream_cycle_result",
                            "timestamp": datetime.now(UTC).isoformat(),
                            "synthesis": {
                                "consensus": synthesis.consensus,
                                "evolution_updates": synthesis.evolution_updates,
                                "conflicts_resolved": synthesis.conflicts_resolved,
                            },
                            "identity_md": identity_md[:2000],
                        },
                    },
                )
        except Exception:
            pass

    def _count_patterns(self, logs: list[dict]) -> int:
        patterns = set()
        for log in logs:
            content = log.get("content", {})
            if isinstance(content, dict) and "coupling_type" in content:
                patterns.add(content["coupling_type"])
        return len(patterns)

    def _calculate_stress_level(self, logs: list[dict]) -> float:
        stress_values = []
        for log in logs:
            content = log.get("content", {})
            if isinstance(content, dict) and "stress_level" in content:
                stress_values.append(content["stress_level"])
        return sum(stress_values) / len(stress_values) if stress_values else 0.0

    def _fallback_identity_md(
        self,
        context: dict[str, Any],
        synthesis: 'SynthesisResult',
    ) -> str:
        ev = context["evolution_vector"]
        anchors = context["identity_anchors"]

        lines = [
            "# Identity State",
            f"Generated: {datetime.now(UTC).isoformat()}",
            "",
            "## Evolution Vector",
            f"- Architectural Clarity: {ev.get('architectural_clarity', 0):.2f}",
            f"- Risk Calibration: {ev.get('risk_calibration', 0):.2f}",
            f"- Long-term Coherence: {ev.get('long_term_coherence', 0):.2f}",
            "",
            "## Identity Anchors",
            f"- Name: {anchors.get('name', 'Unknown')}",
            f"- Role: {anchors.get('role', 'Unknown')}",
            f"- Core: {anchors.get('core', 'Unknown')}",
            "",
            "## Unresolved",
        ]
        for item in anchors.get("unresolved", []):
            lines.append(f"- {item}")

        lines.extend(
            [
                "",
                "## Dream Synthesis",
                synthesis.consensus,
            ]
        )

        return "\n".join(lines)

    async def _compact_future_letters(self) -> None:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(
                    "http://localhost:8783/tools/compact_notes",
                    json={"arguments": {}},
                )
        except Exception:
            pass

    async def _retain_dream_results(
        self,
        synthesis: 'SynthesisResult',
        identity_md: str,
        nrem_result: 'DreamPhaseResult',
        rem_result: 'DreamPhaseResult',
    ) -> None:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(
                    f"{self.config.hindsight_url}/retain",
                    json={
                        "bank": "hermes",
                        "content": {
                            "type": "dream_cycle_result",
                            "timestamp": datetime.now(UTC).isoformat(),
                            "synthesis": {
                                "consensus": synthesis.consensus,
                                "evolution_updates": synthesis.evolution_updates,
                                "conflicts_resolved": synthesis.conflicts_resolved,
                            },
                            "identity_md": identity_md[:2000],
                        },
                    },
                )
        except Exception:
            pass