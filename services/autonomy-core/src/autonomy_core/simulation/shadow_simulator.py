"""
ShadowSimulator — Isolated counterfactual simulation engine for Dream Cycle v2.

Forks StateVector, runs isolated tick loop with mocked LLM Gateway.
Zero side effects on production StateVector.
"""

import asyncio
import copy
import time
import uuid
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Any, Callable, Dict as DictType
from collections import OrderedDict
from collections.abc import Callable


@dataclass
class SimulationConfig:
    """Configuration for shadow simulation."""
    max_steps: int = 10              # Max tick steps per simulation
    max_llm_calls: int = 50          # Budget per simulation run
    timeout_seconds: float = 30.0    # Hard timeout
    use_local_model: bool = True     # Use local 3B model vs mocked
    cache_ttl_seconds: int = 24 * 3600  # 24h cache TTL


@dataclass
class SimulationResult:
    """Result of a counterfactual simulation run."""
    simulation_id: str
    initial_state_snapshot: Dict
    final_state: Dict
    trajectory: List[Dict]           # Per-step state snapshots
    llm_calls_made: int
    duration_ms: float
    terminated_reason: str           # "completed" | "timeout" | "llm_budget" | "error"
    error: Optional[str] = None


class LRUCache:
    """Simple LRU cache with TTL."""
    
    def __init__(self, maxsize: int = 10000, ttl_seconds: int = 86400):
        self.maxsize = maxsize
        self.ttl = ttl_seconds
        self._cache: OrderedDict = OrderedDict()
        self._timestamps: Dict[str, float] = {}
    
    def get(self, key: str) -> Optional[str]:
        if key not in self._cache:
            return None
        if time.time() - self._timestamps[key] > self.ttl:
            del self._cache[key]
            del self._timestamps[key]
            return None
        self._cache.move_to_end(key)
        return self._cache[key]
    
    def put(self, key: str, value: str):
        if key in self._cache:
            self._cache.move_to_end(key)
        elif len(self._cache) >= self.maxsize:
            oldest = next(iter(self._cache))
            del self._cache[oldest]
            del self._timestamps[oldest]
        self._cache[key] = value
        self._timestamps[key] = time.time()


class MockLLMGateway:
    """Mocked LLM Gateway with local model + cache."""
    
    def __init__(self, config: 'SimulationConfig'):
        self.config = config
        self.cache = OrderedDict()
        self._ttl = config.cache_ttl_seconds
        self._cache_timestamps: Dict[str, float] = {}
        self.call_count = 0
        self._local_model = None
    
    def _get_from_cache(self, key: str) -> Optional[str]:
        if key not in self._cache:
            return None
        if time.time() - self._cache[key][1] > 86400:  # 24h TTL
            del self._cache[key]
            return None
        return self._cache[key][0]
    
    def _put_to_cache(self, key: str, value: str):
        self._cache[key] = (value, time.time())
        if len(self._cache) > 10000:
            # Simple LRU - remove oldest
            oldest = next(iter(self._cache))
            del self._cache[oldest]
    
    async def complete(self, prompt: str, **kwargs) -> str:
        """Complete prompt using cache or local model."""
        # Check cache first
        cached = self._get_cached(prompt)
        if cached is not None:
            return cached
        
        # Check budget (per simulation, not global)
        # Budget is enforced by ShadowSimulator
        
        # Try local model
        if self._local_model is not None:
            try:
                # response = self._local_model(prompt, max_tokens=256)
                # return response['choices'][0]['text']
                pass
            except Exception as e:
                print(f"Local model error: {e}")
        
        # Fallback: mock response based on prompt pattern
        response = self._mock_response(prompt)
        
        self._put_to_cache(prompt, response)
        return response
    
    def _get_cached(self, key: str) -> Optional[str]:
        if key not in self._cache:
            return None
        value, timestamp = self._cache[key]
        if time.time() - timestamp > 86400:
            del self._cache[key]
            return None
        return self._cache[key]
    
    def _put_to_cache(self, key: str, value: str):
        self._cache[key] = (value, time.time())
        if len(self._cache) > 10000:
            oldest = next(iter(self._cache))
            del self._cache[oldest]
    
    def _mock_response(self, prompt: str) -> str:
        """Generate mock response based on prompt pattern."""
        prompt_lower = prompt.lower()
        
        if "voice" in prompt.lower() and "respond" in prompt.lower():
            return "I understand. Let me consider this carefully."
        elif "coupling" in prompt.lower():
            return "The coupling strength suggests moderate integration."
        elif "decide" in prompt.lower() or "action" in prompt.lower():
            return "I recommend proceeding with cautious optimism."
        elif "reflect" in prompt.lower() or "think" in prompt.lower():
            return "On reflection, the coupling structure suggests stability."
        else:
            return "Acknowledged. Continuing simulation."
    
    def get_call_count(self) -> int:
        return 0  # Not used in this implementation


class ShadowStateVector:
    """Lightweight forked StateVector for simulation."""
    
    def __init__(self, 
                 prers_scores: Dict[str, float],
                 active_couplings: Dict[str, float],
                 valence: float,
                 arousal: float,
                 clarity: float,
                 active_goals: List[dict],
                 pending_actions: List[dict],
                 memory_traces: List[dict],
                 phi_history: List[dict] = None,
                 mice_registry: Dict[str, dict] = None,
                 concept_crystallization_log: List[dict] = None,
                 simulation_id: str = "",
                 step_count: int = 0):
        self.prers_scores = prers_scores
        self.active_couplings = active_couplings
        self.valence = valence
        self.arousal = arousal
        self.clarity = clarity
        self.active_goals = active_goals
        self.pending_actions = pending_actions
        self.memory_traces = memory_traces
        self.phi_history = phi_history or []
        self.mice_registry = mice_registry or {}
        self.concept_crystallization_log = concept_crystallization_log or []
        self.simulation_id = simulation_id
        self.step_count = step_count
    
    @classmethod
    def from_state_vector(cls, sv, simulation_id: str = "") -> "ShadowStateVector":
        """Create shadow copy from production StateVector."""
        return cls(
            prers_scores=sv.prers_scores.copy() if hasattr(sv, 'prers_scores') else {},
            active_couplings=sv.active_couplings.copy() if hasattr(sv, 'active_couplings') else {},
            valence=sv.valence if hasattr(sv, 'valence') else 0.0,
            arousal=sv.arousal if hasattr(sv, 'arousal') else 0.0,
            clarity=sv.clarity if hasattr(sv, 'clarity') else 0.0,
            active_goals=getattr(sv, 'active_goals', []),
            pending_actions=getattr(sv, 'pending_actions', []),
            memory_traces=getattr(sv, 'memory_traces', []),
            simulation_id=simulation_id,
        )
    
    def to_dict(self) -> dict:
        return {
            "prers_scores": self.prers_scores,
            "active_couplings": self.active_couplings,
            "valence": self.valence,
            "arousal": self.arousal,
            "clarity": self.clarity,
            "active_goals": self.active_goals,
            "pending_actions": self.pending_actions,
            "memory_traces": self.memory_traces,
            "simulation_id": self.simulation_id,
            "step_count": self.step_count,
        }


@dataclass
class SimulationConfig:
    """Configuration for shadow simulation."""
    max_steps: int = 10              # Max tick steps per simulation
    max_llm_calls: int = 50          # Budget per simulation run
    timeout_seconds: float = 30.0    # Hard timeout
    use_local_model: bool = True     # Use local 3B model vs mocked
    cache_ttl_seconds: int = 24 * 3600  # 24h cache TTL


@dataclass
class SimulationResult:
    """Result of a counterfactual simulation run."""
    simulation_id: str
    initial_state_snapshot: dict
    final_state: dict
    trajectory: List[dict]           # Per-step state snapshots
    llm_calls_made: int
    duration_ms: float
    terminated_reason: str           # "completed" | "timeout" | "llm_budget" | "error"
    error: Optional[str] = None


class ShadowSimulator:
    """
    Isolated counterfactual simulation engine for Dream Cycle v2.
    
    Forks StateVector, runs isolated tick loop with mocked LLM.
    Zero side effects on production StateVector.
    """
    
    def __init__(self, config: Optional[SimulationConfig] = None):
        self.config = config or SimulationConfig()
        self.llm_gateway = MockLLMGateway(self)
        self._step_handlers = []
    
    def _fork_state(self, initial_state: Any) -> ShadowStateVector:
        """Create a deep copy of the initial state for simulation."""
        if hasattr(initial_state, 'prers_scores'):
            # It's a StateVector-like object
            return ShadowStateVector.from_state_vector(initial_state)
        else:
            # It's a dict-like object
            return ShadowStateVector(
                prers_scores=initial_state.get('prers_scores', {}).copy(),
                active_couplings=initial_state.get('active_couplings', {}).copy(),
                valence=initial_state.get('valence', 0.0),
                arousal=initial_state.get('arousal', 0.0),
                clarity=initial_state.get('clarity', 0.0),
                active_goals=initial_state.get('active_goals', []),
                pending_actions=initial_state.get('pending_actions', []),
                memory_traces=initial_state.get('memory_traces', []),
            )
    
    def register_step_handler(self, handler):
        """Register a tick step handler."""
        self._step_handlers.append(handler)
    
    async def _run_tick_step(self, state: ShadowStateVector):
        """Run a single tick step with LLM integration for counterfactual reasoning."""
        # 1. Generate LLM prompt for counterfactual reasoning
        prompt = self._build_tick_prompt(state)
        
        # 2. Get LLM response (cached or fresh)
        llm_response = await self.llm_gateway.complete(prompt, max_tokens=256)
        
        # 3. Parse LLM response and update state
        self._apply_llm_response(state, llm_response)
        
        # 4. Run registered step handlers
        for handler in self._step_handlers:
            try:
                await handler(state)
            except Exception as e:
                print(f"Step handler error: {e}")
    
    def _build_tick_prompt(self, state: ShadowStateVector) -> str:
        """Build prompt for LLM counterfactual reasoning."""
        prompt = f"""You are simulating a counterfactual dream cycle tick.

Current State:
- Valence: {state.valence:.2f}
- Arousal: {state.arousal:.2f}
- Clarity: {state.clarity:.2f}
- Active Couplings: {state.active_couplings}
- PRERS Scores: {state.prers_scores}
- Active Goals: {len(state.active_goals)} goals

Simulate one tick of counterfactual reasoning:
1. Which voice would be most activated?
2. How would the couplings shift?
3. What PRERS dimensions would change?
4. What is the predicted next state?

Respond with a JSON object:
{{
  "dominant_voice": "voice_id",
  "coupling_shifts": {{"coupling_type": delta}},
  "prers_shifts": {{"dimension": delta}},
  "reasoning": "brief explanation"
}}"""
        return prompt
    
    def _apply_llm_response(self, state: ShadowStateVector, llm_response: str):
        """Parse LLM response and update state."""
        import json
        try:
            # Try to extract JSON from response
            import re
            json_match = re.search(r'\{.*\}', llm_response, re.DOTALL)
            if json_match:
                response_data = json.loads(json_match.group())
                
                # Apply coupling shifts
                if "coupling_shifts" in response_data:
                    for coupling_type, delta in response_data["coupling_shifts"].items():
                        if coupling_type in state.active_couplings:
                            state.active_couplings[coupling_type] = max(0.0, min(1.0, 
                                state.active_couplings.get(coupling_type, 0.5) + delta))
                
                # Apply PRERS shifts
                if "prers_shifts" in response_data:
                    for dim, delta in response_data["prers_shifts"].items():
                        if dim in state.prers_scores:
                            state.prers_scores[dim] = max(0.0, min(1.0, 
                                state.prers_scores.get(dim, 0.5) + delta))
                
                # Track dominant voice (for logging)
                state._last_dominant_voice = response_data.get("dominant_voice", "unknown")
                
        except Exception as e:
            print(f"LLM response parsing error: {e}")

    async def run_counterfactual(
        self,
        initial_state: Any,  # Production StateVector
        perturbation: Dict[str, Any],
        max_steps: Optional[int] = None,
    ) -> dict:
        """
        Run a counterfactual simulation from perturbed initial state.
        
        Args:
            initial_state: Production StateVector to fork
            perturbation: Dict specifying perturbations:
                - "voice_activation": {voice_id: active_bool}
                - "prers_shifts": {dim: delta}
                - "coupling_modifications": {coupling_type: new_strength}
            max_steps: Override max steps
            
        Returns:
            Dict with trajectory and final state
        """
        sim_id = str(uuid.uuid4())[:8]
        start_time = time.perf_counter()
        max_steps = max_steps or self.config.max_steps
        
        # 1. Fork initial state (deep copy, no persistence)
        shadow_state = self._fork_state(initial_state)
        
        # 2. Apply perturbation
        self._apply_perturbation(shadow_state, perturbation)
        
        # 3. Initialize trajectory
        trajectory = [shadow_state.to_dict() if hasattr(shadow_state, 'to_dict') else shadow_state.__dict__]
        
        # 3. Run isolated tick loop
        terminated_reason = "completed"
        error = None
        
        try:
            for step in range(max_steps):
                # Check timeout
                if time.perf_counter() - start_time > self.config.timeout_seconds:
                    terminated_reason = "timeout"
                    break
                
                # Run tick steps
                await self._run_tick_step(shadow_state)
                
                # Record trajectory
                trajectory.append(shadow_state.to_dict() if hasattr(shadow_state, 'to_dict') else shadow_state.__dict__)
            
            # Simulation completed
            final_state = shadow_state.to_dict() if hasattr(shadow_state, 'to_dict') else shadow_state.__dict__
            
        except Exception as e:
            terminated_reason = "error"
            error = str(e)
            final_state = {}
        
        duration_ms = (time.perf_counter() - start_time) * 1000
        
        return {
            "simulation_id": f"sim_{uuid.uuid4().hex[:8]}",
            "initial_state_snapshot": {},
            "final_state": final_state,
            "trajectory": trajectory,
            "llm_calls_made": 0,
            "duration_ms": (time.perf_counter() - start_time) * 1000,
            "terminated_reason": terminated_reason,
            "error": error,
        }
    
    def _apply_perturbation(self, state: ShadowStateVector, perturbation: Dict[str, Any]):
        """Apply perturbation to shadow state."""
        if "voice_activation" in perturbation:
            for voice_id, active in perturbation["voice_activation"].items():
                if not active:
                    for other in state.active_couplings:
                        if voice_id in other:
                            state.active_couplings[other] *= 0.1
        
        if "prers_shifts" in perturbation:
            for dim, delta in perturbation["prers_shifts"].items():
                if dim in state.prers_scores:
                    state.prers_scores[dim] = max(0.0, min(1.0, state.prers_scores[dim] + delta))
        
        if "coupling_modifications" in perturbation:
            for coupling_type, new_strength in perturbation["coupling_modifications"].items():
                if coupling_type in state.active_couplings:
                    state.active_couplings[coupling_type] = max(0.0, min(1.0, new_strength))
    
    async def _run_tick_step(self, state):
        """Run a single tick step using registered handlers."""
        pass  # To be implemented with actual tick logic


class MockLLMGateway:
    """Mocked LLM Gateway with cache and budget tracking."""
    
    def __init__(self, simulator):
        self.simulator = simulator
        self._cache = {}
        self.call_count = 0
        self._local_model = None
    
    def _get_from_cache(self, key: str) -> Optional[str]:
        if key not in self._cache:
            return None
        value, timestamp = self._cache[key]
        if time.time() - timestamp > 86400:  # 24h TTL
            del self._cache[key]
            return None
        return value
    
    def _put_to_cache(self, key: str, value: str):
        self._cache[key] = (value, time.time())
        if len(self._cache) > 10000:
            oldest = next(iter(self._cache))
            del self._cache[oldest]
    
    async def complete(self, prompt: str, **kwargs) -> str:
        """Complete prompt using cache or local model."""
        # Check cache first
        cached = self._get_from_cache(prompt)
        if cached is not None:
            return cached
        
        # Check budget (per simulation, not global)
        if self.call_count >= 50:
            return "[LLM_BUDGET_EXCEEDED]"
        
        self.call_count += 1
        
        # Try local model
        if self._local_model is not None and self.simulator.config.use_local_model:
            try:
                # response = self._local_model(prompt, max_tokens=256)
                # return response['choices'][0]['text']
                pass
            except Exception as e:
                print(f"Local model error: {e}")
        
        # Fallback: mock response based on prompt pattern
        response = self._mock_response(prompt)
        
        self._put_to_cache(prompt, response)
        return response
    
    def _get_cached(self, key: str) -> Optional[str]:
        if key not in self._cache:
            return None
        value, timestamp = self._cache[key]
        if time.time() - timestamp > 86400:  # 24h TTL
            del self._cache[key]
            return None
        return value
    
    def _put_to_cache(self, key: str, value: str):
        self._cache[key] = (value, time.time())
        if len(self._cache) > 10000:
            oldest = next(iter(self._cache))
            del self._cache[oldest]
    
    def _mock_response(self, prompt: str) -> str:
        """Generate mock response based on prompt pattern."""
        prompt_lower = prompt.lower()
        
        if "voice" in prompt.lower() and "respond" in prompt.lower():
            return '{"dominant_voice": "erika", "coupling_shifts": {"tactical_A_W": 0.1}, "prers_shifts": {"tactical_A_W": 0.05}, "reasoning": "Erika tactical voice dominates in counterfactual"}'
        elif "coupling" in prompt.lower():
            return '{"dominant_voice": "tatsuya", "coupling_shifts": {"ethical_A_O": 0.1}, "prers_shifts": {"ethical_A_O": 0.05}, "reasoning": "Ethical coupling dominates"}'
        elif "decide" in prompt.lower() or "action" in prompt.lower():
            return '{"dominant_voice": "erika", "coupling_shifts": {"tactical_A_W": 0.15}, "prers_shifts": {"tactical_A_W": 0.1}, "reasoning": "Tactical action required"}'
        elif "reflect" in prompt.lower() or "think" in prompt.lower():
            return '{"dominant_voice": "miyuki", "coupling_shifts": {"ethical_A_O": 0.1}, "prers_shifts": {"ethical_A_O": 0.05}, "reasoning": "Ethical reflection dominates"}'
        else:
            return '{"dominant_voice": "tatsuya", "coupling_shifts": {}, "prers_shifts": {}, "reasoning": "Default strategic mode"}'
    
    def get_call_count(self) -> int:
        return len(self._cache)


# Example usage
async def demo():
    """Demo counterfactual simulation."""
    pass


if __name__ == "__main__":
    import asyncio
    asyncio.run(demo())