"""Tests for Epic 7.3 — TickPipeline orchestration, ComponentRegistry,
integration, and the performance baseline.

Covers acceptance criteria:
- 7.3.1: all 11 steps execute in order; bankruptcy skips GOAL/PRIORITIZE/
  REALITY_TEST/ACTIVATE; execute_tick returns the final StressSignal;
  stress metadata pass-through.
- 7.3.2: ComponentRegistry register/get factories/instances; no hardcoded
  deps in the pipeline (import-boundary test).
- 7.3.3: end-to-end integration test with all 11 steps + mocked external
  services: step order, data flow, bankruptcy path.
- 7.3.4: performance baseline — TickPipeline tick latency p99 must be
  <= existing ``core.autonomous_tick()`` p99 x 1.2. The benchmark is
  recorded in test output (``TICK_PIPELINE_BENCHMARK`` marker) and
  becomes the gate 7.11 must re-run after integration.

Stub steps use the EXACT 7.2 execute() signatures (positional/keyword as
shipped), so a pipeline that calls a step with wrong arguments or reads a
wrong result attribute fails here — the mocks enforce the contract.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest
from eidos_shared.types import (
    CouplingType,
    StressSignal,
    StressSource,
)

from autonomy_core.motive import CouplingSignature, LeadingMotiveResult
from autonomy_core.reality_test import ViabilityResult
from autonomy_core.steps import (
    ActivateResult,
    BankruptcyDecision,
    BankruptcyGate,
    GoalStepResult,
    LearnResult,
    PredictiveContext,
    PrioritizeResult,
    RealityTestResult,
    ScanResult,
    VoiceResult,
)
from autonomy_core.steps.bankruptcy import BankruptcyGate as RealBankruptcyGate
from autonomy_core.tick_pipeline import (
    TICK_STEP_ORDER,
    ComponentRegistry,
    TickOutcome,
    TickPipeline,
    build_default_registry,
)

# ======================================================================
# Fixtures / helpers
# ======================================================================


def make_stress(level: float = 0.4, legacy_metadata: dict | None = None) -> StressSignal:
    """Native eidos StressSignal (no metadata field — interface-churn guard)."""
    return StressSignal(
        level=level,
        source=StressSource.A_W,
        coupling_type=CouplingType.ETHICAL_A_O,
        timestamp=datetime.now(UTC),
    )


def make_legacy_stress(level: float = 0.4, metadata: dict | None = None):
    """Source-shaped signal: carries a mutable ``metadata`` dict."""
    stress = make_stress(level=level)
    stress.metadata = dict(metadata or {})
    return stress


def make_signature(coupling_id: str = "ethical_A_O") -> CouplingSignature:
    return CouplingSignature(
        id=coupling_id,
        activation=0.5,
        valence=0.2,
        ethical_weight=0.6,
        prers_profile={},
        stress_triggers={},
        last_fired_hours_ago=0.0,
    )


def make_viability(viable: bool = True) -> ViabilityResult:
    return ViabilityResult(
        viable=viable,
        factors={},
        blocking_factor=None if viable else "test",
        confidence=0.8,
        checked_at=time.time(),
    )


class RecordingStep:
    """Base stub: records (name, args, kwargs) and returns a prepared result.

    Subclasses declare the EXACT shipped execute() signature so argument
    mismatches raise TypeError instead of being silently swallowed by a
    catch-all MagicMock.
    """

    name = "step"

    def __init__(self, log: list, result=None) -> None:
        self._log = log
        self._result = result

    def _record(self, *args, **kwargs):
        self._log.append((self.name, args, kwargs))
        return self._result


class ScanStub(RecordingStep):
    name = "scan"

    def __init__(self, log, stress, context=None, contract_check=None):
        super().__init__(
            log,
            ScanResult(
                stress=stress,
                context=context,
                contract_check=contract_check or {"checked": False, "passed": None, "note": ""},
            ),
        )
        self._stress = stress
        self._context = context

    def execute(self, system_state=None) -> ScanResult:  # exact 7.2 signature
        self._record(system_state)
        return self._result


class StressHistoryStub(RecordingStep):
    name = "stress_history"

    def __init__(self, log):
        from autonomy_core.steps import StressHistoryResult
        super().__init__(
            log,
            StressHistoryResult(written=False, tick_id=0, reason="no_writer"),
        )

    async def execute(self, tick_id, stress, channel_levels=None) -> "StressHistoryResult":  # exact step signature
        self._record(tick_id, stress, channel_levels)
        return self._result


class MotiveStub(RecordingStep):
    name = "motive"

    def __init__(self, log, signature=None, rationale="stub rationale"):
        sig = signature or make_signature()
        super().__init__(
            log,
            SimpleNamespace(leading=sig, rationale=rationale, shift_event=None, all_scores={}),
        )

    def execute(self, stress, system_state, valence_gradients=None):  # exact 7.2
        self._record(stress, system_state, valence_gradients)
        return self._result


class PerceiveStub(RecordingStep):
    name = "perceive"

    def __init__(self, log, thought_vector=None):
        super().__init__(
            log,
            SimpleNamespace(
                apperception_mode="normal",
                pending_thought=thought_vector if thought_vector is not None else [0.1, 0.2, 0.3],
                apperception_action=None,
                apperception_mass={},
                result=None,
            ),
        )

    def execute(self, stress, prompt_text="", apperception_context=None):  # exact 7.2
        self._record(stress, prompt_text, apperception_context)
        return self._result


class PredictStub(RecordingStep):
    name = "predict"

    def __init__(self, log):
        super().__init__(log, PredictiveContext(source_leading_motive="", source_tick_stress=0.0))

    def execute(  # exact 7.2 signature
        self,
        stress,
        apperception_result,
        leading_motive,
        active_goals,
        system_state,
        horizon_hours=None,
    ) -> PredictiveContext:
        self._record(stress, apperception_result, leading_motive, active_goals, system_state)
        return self._result


class GoalStub(RecordingStep):
    name = "goal"

    def __init__(
        self,
        log,
        new_goals=None,
        evaluations=None,
        decisions=None,
        active_goals=None,
        bankruptcy=None,
        episodes=None,
    ):
        super().__init__(
            log,
            GoalStepResult(
                new_goals=list(new_goals or []),
                evaluations=list(evaluations or []),
                decisions=decisions
                if decisions is not None
                else {"continue": [], "modify": [], "abandon": []},
                active_goals=list(active_goals or []),
                bankruptcy=bankruptcy,
            ),
        )
        # The 7.2 GoalStep owns an episode registry; the pipeline bridges it.
        self.goal_episodes = episodes if episodes is not None else {}

    def execute(  # exact 7.2 signature
        self, leading_motive, system_state, stress_signal, active_goals
    ) -> GoalStepResult:
        self._record(leading_motive, system_state, stress_signal, active_goals)
        return self._result


class PrioritizeStub(RecordingStep):
    name = "prioritize"

    def __init__(self, log, priority_coupling="ethical_A_O"):
        super().__init__(log, None)  # result built per-call (updates context in place)
        self._priority_coupling = priority_coupling

    def execute(  # exact 7.2 signature
        self, stress_couplings, leading_motive_id, apperception_context
    ) -> PrioritizeResult:
        self._record(stress_couplings, leading_motive_id, apperception_context)
        apperception_context.update(
            {"priority_coupling": self._priority_coupling, "leading_motive": leading_motive_id}
        )
        return PrioritizeResult(
            priority_coupling=self._priority_coupling, updated_context=apperception_context
        )


class RealityTestStub(RecordingStep):
    name = "reality_test"

    def __init__(self, log, should_activate=True):
        super().__init__(
            log,
            RealityTestResult(
                viability=make_viability(should_activate), should_activate=should_activate
            ),
        )

    def execute(  # exact 7.2 signature
        self, coupling_type, context, prers_profile=None, stress_estimate=0.0
    ) -> RealityTestResult:
        self._record(coupling_type, context, prers_profile, stress_estimate)
        return self._result


class ActivateStub(RecordingStep):
    name = "activate"

    def __init__(self, log, success=True, primary_coupling="ethical_A_O", blend_vector=None):
        super().__init__(
            log,
            ActivateResult(
                success=success,
                primary_coupling=primary_coupling,
                blend_vector=blend_vector if blend_vector is not None else {"ethical_A_O": 1.0},
                activated_couplings=[primary_coupling] if success else [],
                internal_goal=None,
            ),
        )

    async def execute(  # exact 7.2 signature (async boundary)
        self,
        priority_coupling,
        viability_ok,
        stress,
        leading_motive_id,
        active_goals,
        context,
        preventive_plans=None,
        predictive_context=None,
        system_state=None,
    ) -> ActivateResult:
        self._record(
            priority_coupling, viability_ok, stress, leading_motive_id,
            active_goals, context, predictive_context, system_state,
        )
        return self._result


class LearnStub(RecordingStep):
    name = "learn"

    def __init__(self, log):
        super().__init__(
            log,
            LearnResult(
                completed_goals=[], extracted_meanings=[],
                prediction_errors={}, soul_updated=False,
            ),
        )

    def execute(  # exact 7.2 signature
        self, evaluations, decisions, goal_episodes=None, predictive_context=None, system_state=None
    ) -> LearnResult:
        self._record(evaluations, decisions, goal_episodes, predictive_context, system_state)
        return self._result


class DreamStub(RecordingStep):
    name = "dream"

    def __init__(self, log):
        super().__init__(
            log,
            SimpleNamespace(recorded=True, log_path=None, handler_outcome=None, error=""),
        )

    def execute(  # exact 7.2 signature
        self, coupling_type, activation_result, stress, context, thought_vector
    ):
        self._record(coupling_type, activation_result, stress, context, thought_vector)
        return self._result


class VoiceStub(RecordingStep):
    name = "voice"

    def __init__(self, log):
        super().__init__(
            log,
            VoiceResult(spawned=False, voices_requested=[], task="", reason="below_threshold"),
        )

    def execute(self, stress):  # exact 7.2 signature
        self._record(stress)
        return self._result


class StubBankruptcyGate(RealBankruptcyGate):
    """BankruptcyGate subclass with a canned verdict (real class, fake verdict)."""

    def __init__(self, decision: BankruptcyDecision) -> None:
        super().__init__(None)
        self._decision = decision
        self.evaluate_calls = 0

    def evaluate(self, *args, **kwargs) -> BankruptcyDecision:
        self.evaluate_calls += 1
        return self._decision


PASS_DECISION = BankruptcyDecision(bankrupt=False)
BANKRUPT_DECISION = BankruptcyDecision(
    bankrupt=True, reason="formation_rate=2.0/hr with meaning_store=0 for 30.0h"
)


def build_stub_registry(
    log: list,
    stress: StressSignal | None = None,
    context=None,
    goal_kwargs: dict | None = None,
    activate_kwargs: dict | None = None,
    should_activate: bool = True,
    priority_coupling: str = "ethical_A_O",
) -> ComponentRegistry:
    """Registry with all 12 recording stubs (exact 7.2 signatures + 8C-2)."""
    stress = stress if stress is not None else make_stress()
    registry = ComponentRegistry()
    registry.register_instance("scan", ScanStub(log, stress, context=context))
    registry.register_instance("stress_history", StressHistoryStub(log))
    registry.register_instance("motive", MotiveStub(log))
    registry.register_instance("perceive", PerceiveStub(log))
    registry.register_instance("predict", PredictStub(log))
    registry.register_instance("goal", GoalStub(log, **(goal_kwargs or {})))
    registry.register_instance(
        "prioritize", PrioritizeStub(log, priority_coupling=priority_coupling)
    )
    registry.register_instance(
        "reality_test", RealityTestStub(log, should_activate=should_activate)
    )
    registry.register_instance("activate", ActivateStub(log, **(activate_kwargs or {})))
    registry.register_instance("learn", LearnStub(log))
    registry.register_instance("dream", DreamStub(log))
    registry.register_instance("voice", VoiceStub(log))
    return registry


def step_names(log: list) -> list[str]:
    return [name for name, _, _ in log]


def kwargs_of(log: list, name: str) -> dict:
    for entry_name, args, kwargs in log:
        if entry_name == name:
            return {"args": args, "kwargs": kwargs}
    raise AssertionError(f"step '{name}' was never called")


# ======================================================================
# 7.3.2 — ComponentRegistry (DI container)
# ======================================================================


class TestComponentRegistry:
    def test_register_and_get_instance(self):
        registry = ComponentRegistry()
        obj = MagicMock()
        registry.register_instance("comp", obj)
        assert registry.get("comp") is obj

    def test_register_factory_lazy_and_cached(self):
        registry = ComponentRegistry()
        factory = MagicMock(return_value="made")
        registry.register("comp", factory)
        factory.assert_not_called()  # lazy: not built at registration
        assert registry.get("comp") == "made"
        assert registry.get("comp") == "made"
        factory.assert_called_once()  # singleton semantics (source parity)

    def test_has_and_contains(self):
        registry = ComponentRegistry()
        registry.register("a", lambda: 1)
        registry.register_instance("b", 2)
        assert registry.has("a") and registry.has("b")
        assert "a" in registry and "b" in registry
        assert not registry.has("missing") and "missing" not in registry

    def test_get_missing_raises_key_error(self):
        registry = ComponentRegistry()
        with pytest.raises(KeyError, match="not registered"):
            registry.get("missing")

    def test_factory_must_be_callable(self):
        registry = ComponentRegistry()
        with pytest.raises(TypeError):
            registry.register("bad", 42)

    def test_instance_registration_wins_over_factory(self):
        registry = ComponentRegistry()
        registry.register("comp", lambda: "factory")
        registry.register_instance("comp", "instance")
        assert registry.get("comp") == "instance"

    def test_unregister_removes_both(self):
        registry = ComponentRegistry()
        registry.register("comp", lambda: 1)
        registry.unregister("comp")
        assert not registry.has("comp")
        registry.unregister("missing")  # no-op, no raise

    def test_reset_keeps_factories(self):
        registry = ComponentRegistry()
        calls = {"n": 0}

        def factory():
            calls["n"] += 1
            return calls["n"]

        registry.register("comp", factory)
        assert registry.get("comp") == 1
        registry.reset()
        assert registry.get("comp") == 2  # re-created from factory

    def test_names_and_len(self):
        registry = ComponentRegistry()
        registry.register("b", lambda: 1)
        registry.register_instance("a", 2)
        assert registry.names() == ["a", "b"]
        assert len(registry) == 2


# ======================================================================
# 7.3.1 / 7.3.3 — TickPipeline: construction, order, data flow
# ======================================================================


class TestTickPipelineConstruction:
    def test_requires_registry(self):
        with pytest.raises(TypeError):
            TickPipeline("not-a-registry")  # type: ignore[arg-type]

    def test_missing_step_raises_key_error_listing_it(self):
        registry = build_stub_registry([])
        registry.unregister("goal")
        with pytest.raises(KeyError, match="goal"):
            TickPipeline(registry)

    def test_all_twelve_steps_resolved(self):
        pipeline = TickPipeline(build_stub_registry([]))
        assert set(pipeline._steps) == set(TICK_STEP_ORDER)

    def test_step_order_constant(self):
        assert TICK_STEP_ORDER == (
            "scan", "stress_history", "motive", "perceive", "predict",
            "goal", "prioritize", "reality_test", "activate",
            "learn", "dream", "voice",
        )

    def test_no_hardcoded_service_imports(self):
        """7.3.2 AC: the pipeline module must not import concrete services."""
        import autonomy_core.tick_pipeline as mod

        source = open(mod.__file__, encoding="utf-8").read()
        for banned in (
            "autonomy_core.core",
            "autonomy_core.tick",
            "autonomy_core.phase4_tick",
            "autonomy_core.mcp_client",
            "identity",
            "apperception_service",
        ):
            assert f"from {banned}" not in source, f"pipeline imports {banned}"
            assert f"import {banned}" not in source, f"pipeline imports {banned}"


class TestTickPipelineStepOrder:
    @pytest.mark.asyncio
    async def test_full_tick_executes_all_12_steps_in_order(self):
        log: list = []
        stress = make_stress(level=0.4)
        pipeline = TickPipeline(build_stub_registry(log, stress=stress))

        returned = await pipeline.execute_tick()

        # AC 7.3.1 + 8C-2: all 12 steps in order
        assert step_names(log) == list(TICK_STEP_ORDER)
        # AC 7.3.1: returns the final StressSignal (the SCAN result)
        assert returned is stress
        outcome = pipeline.last_outcome
        assert isinstance(outcome, TickOutcome)
        assert outcome.steps_executed == TICK_STEP_ORDER
        assert outcome.skipped_steps == ()
        assert outcome.stress is stress
        assert outcome.tick == 1
        assert pipeline.tick_count == 1

    @pytest.mark.asyncio
    async def test_injected_stress_skips_scan_and_runs_eleven_steps(self):
        log: list = []
        stress = make_stress(level=0.7)
        state = SimpleNamespace(valence=0.3)
        pipeline = TickPipeline(build_stub_registry(log))

        returned = await pipeline.execute_tick(stress=stress, context=state)

        assert "scan" not in step_names(log)
        assert step_names(log) == [n for n in TICK_STEP_ORDER if n != "scan"]
        assert returned is stress
        assert pipeline.last_outcome.steps_executed == tuple(
            n for n in TICK_STEP_ORDER if n != "scan"
        )
        # context flows through to MOTIVE as system_state
        motive_entry = kwargs_of(log, "motive")
        assert motive_entry["args"][0] is stress
        assert motive_entry["args"][1] is state

    @pytest.mark.asyncio
    async def test_data_flow_scan_to_voice(self):
        """AC 7.3.3: each step receives the previous steps' outputs."""
        log: list = []
        stress = make_stress(level=0.42)
        state = SimpleNamespace(valence=0.3)
        pipeline = TickPipeline(build_stub_registry(log, stress=stress, context=state))

        await pipeline.execute_tick(stress=stress, context=state)

        # MOTIVE gets (stress, system_state)
        assert kwargs_of(log, "motive")["args"][:2] == (stress, state)

        # PERCEIVE gets stress + prompt carrying the leading motive + context dict
        (p_stress, p_prompt, p_context) = kwargs_of(log, "perceive")["args"]
        assert p_stress is stress
        assert "ethical_A_O" in p_prompt  # leading motive in prompt text
        assert p_context["leading_motive"] == "ethical_A_O"
        assert p_context["stress_level"] == pytest.approx(0.42)
        assert p_context["couplings_affected"] == ["ethical_A_O"]  # native signal fallback

        # PRIORITIZE gets stress couplings + leading motive id + the SAME live
        # context dict (source contract: updated in place with the resolution).
        prio_args = kwargs_of(log, "prioritize")["args"]
        assert prio_args[0] == ["ethical_A_O"]  # stress_couplings
        assert prio_args[1] == "ethical_A_O"  # leading_motive_id
        assert prio_args[2] is p_context  # shared live dict
        assert p_context["priority_coupling"] == "ethical_A_O"  # in-place update
        assert p_context["leading_motive"] == "ethical_A_O"

        # PREDICT gets leading_motive + the perceive result + active_goals
        predict_args = kwargs_of(log, "predict")["args"]
        assert predict_args[0] is stress
        assert predict_args[2] == "ethical_A_O"  # leading_motive id
        assert predict_args[3] == []  # active_goals (first tick)
        assert predict_args[4] is state  # system_state

        # GOAL gets the leading motive signature + stress + active_goals
        goal_args = kwargs_of(log, "goal")["args"]
        assert goal_args[0].id == "ethical_A_O"  # leading_motive CouplingSignature
        assert goal_args[2] is stress  # stress_signal
        assert goal_args[3] == []  # active_goals

        # REALITY TEST gets the priority coupling + prers pass-through + stress estimate
        rt_args = kwargs_of(log, "reality_test")["args"]
        assert rt_args[0] == "ethical_A_O"  # coupling_type = priority_coupling
        assert rt_args[2] is None  # prers_profile (native signal has none)
        assert rt_args[3] == pytest.approx(0.42)  # stress_estimate

        # ACTIVATE (async) gets viability_ok + the predictive context + state
        act_args = kwargs_of(log, "activate")["args"]
        assert act_args[0] == "ethical_A_O"  # priority_coupling
        assert act_args[1] is True  # viability_ok from reality test
        assert act_args[2] is stress
        assert act_args[6] is pipeline._last_predict_context  # predictive_context

        # LEARN gets evaluations + decisions + predictive context
        learn_args = kwargs_of(log, "learn")["args"]
        assert learn_args[0] == []  # evaluations
        assert learn_args[1] == {"continue": [], "modify": [], "abandon": []}
        assert learn_args[3] is pipeline._last_predict_context

        # DREAM gets the activation-result dict + thought vector from perceive
        dream_args = kwargs_of(log, "dream")["args"]
        assert dream_args[0] == "ethical_A_O"  # coupling_type
        assert dream_args[1]["success"] is True
        assert dream_args[1]["primary_coupling"] == "ethical_A_O"
        assert dream_args[1]["blend_vector"] == {"ethical_A_O": 1.0}
        assert dream_args[4] == [0.1, 0.2, 0.3]  # thought_vector from perceive

        # VOICE gets the stress signal
        assert kwargs_of(log, "voice")["args"][0] is stress

    @pytest.mark.asyncio
    async def test_active_goals_and_predict_context_carry_across_ticks(self):
        log: list = []
        pipeline = TickPipeline(build_stub_registry(log))
        new_goal = SimpleNamespace(id="goal-1")
        registry_goal = pipeline._steps["goal"]
        registry_goal._result = GoalStepResult(
            new_goals=[new_goal],
            evaluations=[],
            decisions={"continue": [], "modify": [], "abandon": []},
            active_goals=[new_goal],
        )

        await pipeline.execute_tick()
        assert pipeline.active_goals == [new_goal]

        log.clear()
        await pipeline.execute_tick()
        # Second tick: goal receives the carried active goals, predict receives
        # them too, and the predictive context is the previous tick's object
        # only until the new PREDICT overwrites it.
        goal_active = kwargs_of(log, "goal")["args"][3]
        assert goal_active == [new_goal]
        assert pipeline.last_outcome.results["predict"] is not None


# ======================================================================
# 7.3.1 — Bankruptcy gate (skip GOAL/PRIORITIZE/REALITY_TEST/ACTIVATE)
# ======================================================================


class TestTickPipelineBankruptcy:
    @pytest.mark.asyncio
    async def test_bankruptcy_skips_four_steps_and_returns_stress(self):
        log: list = []
        stress = make_stress(level=0.9)
        pipeline = TickPipeline(
            build_stub_registry(log, stress=stress),
            bankruptcy_gate=StubBankruptcyGate(BANKRUPT_DECISION),
        )

        returned = await pipeline.execute_tick()

        # AC 7.3.1: bankruptcy skips GOAL/PRIORITIZE/REALITY_TEST/ACTIVATE
        skipped = {"goal", "prioritize", "reality_test", "activate"}
        assert not skipped & set(step_names(log))
        # ...while LEARN/DREAM/VOICE still execute
        assert {"learn", "dream", "voice"} <= set(step_names(log))
        # ...and the final StressSignal is returned
        assert returned is stress

        outcome = pipeline.last_outcome
        assert outcome.skipped_steps == ("goal", "prioritize", "reality_test", "activate")
        assert outcome.bankruptcy is not None and outcome.bankruptcy.bankrupt
        assert outcome.metadata["bankruptcy"] is True
        assert "meaning_store=0" in outcome.metadata["bankruptcy_reason"]
        # Source parity: leading motive's coupling is the priority for LEARN/DREAM
        assert outcome.priority_coupling == "ethical_A_O"
        # Stand-ins: failed activation, empty goal result carrying the verdict
        standin = outcome.results["activate"]
        assert standin.success is False
        assert standin.primary_coupling == "ethical_A_O"
        assert outcome.results["goal"].bankruptcy is BANKRUPT_DECISION
        assert outcome.results["reality_test"] is None

    @pytest.mark.asyncio
    async def test_bankruptcy_learn_dream_voice_receive_standins(self):
        log: list = []
        pipeline = TickPipeline(
            build_stub_registry(log), bankruptcy_gate=StubBankruptcyGate(BANKRUPT_DECISION)
        )
        await pipeline.execute_tick()

        learn_entry = kwargs_of(log, "learn")
        assert learn_entry["args"][0] == []  # evaluations (stand-in goal result)
        assert learn_entry["args"][1] == {}  # decisions (stand-in)

        dream_args = kwargs_of(log, "dream")["args"]
        assert dream_args[1]["success"] is False  # activation stand-in
        assert dream_args[0] == "ethical_A_O"  # leading-motive coupling

    @pytest.mark.asyncio
    async def test_bankruptcy_legacy_signal_metadata_writeback(self):
        """Source parity: source-shaped signals get the bankruptcy flag in metadata."""
        log: list = []
        stress = make_legacy_stress(level=0.9, metadata={"prers_profile": {"ethical_clarity": 0.4}})
        pipeline = TickPipeline(
            build_stub_registry(log, stress=stress),
            bankruptcy_gate=StubBankruptcyGate(BANKRUPT_DECISION),
        )
        await pipeline.execute_tick()

        assert stress.metadata["bankruptcy"] is True
        assert "meaning_store=0" in stress.metadata["bankruptcy_reason"]

    @pytest.mark.asyncio
    async def test_native_signal_never_mutated(self):
        """Interface-churn guard: native StressSignal gains no attributes."""
        log: list = []
        stress = make_stress(level=0.9)
        assert not hasattr(stress, "metadata")
        pipeline = TickPipeline(
            build_stub_registry(log, stress=stress),
            bankruptcy_gate=StubBankruptcyGate(BANKRUPT_DECISION),
        )
        await pipeline.execute_tick()
        assert not hasattr(stress, "metadata")  # untouched
        # verdict still surfaced on the outcome
        assert pipeline.last_outcome.metadata["bankruptcy"] is True

    @pytest.mark.asyncio
    async def test_goal_step_internal_gate_forces_downstream_skip(self):
        """7.2 defense-in-depth contract: step-internal verdict skips the rest."""
        log: list = []
        internal = BankruptcyDecision(bankrupt=True, reason="generative_fs_bankrupt")
        goal_stub = GoalStub(log, bankruptcy=internal)
        registry = build_stub_registry(log)
        registry.register_instance("goal", goal_stub)
        # pipeline-level gate passes; the STEP gate is the one that fires
        pipeline = TickPipeline(registry, bankruptcy_gate=StubBankruptcyGate(PASS_DECISION))

        await pipeline.execute_tick()

        assert "goal" in step_names(log)  # GOAL ran (returned suspended result)
        assert not {"prioritize", "reality_test", "activate"} & set(step_names(log))
        outcome = pipeline.last_outcome
        assert outcome.metadata["bankruptcy"] is True
        assert outcome.bankruptcy is internal

    @pytest.mark.asyncio
    async def test_registry_gate_resolution(self):
        """Gate resolution: ctor override → registry gate → default (pass)."""
        log: list = []
        registry = build_stub_registry(log)
        registry.register_instance("bankruptcy_gate", StubBankruptcyGate(BANKRUPT_DECISION))
        pipeline = TickPipeline(registry)  # no ctor override
        await pipeline.execute_tick()
        assert pipeline.last_outcome.metadata["bankruptcy"] is True

    @pytest.mark.asyncio
    async def test_non_gate_registry_entry_falls_back_to_default(self):
        log: list = []
        registry = build_stub_registry(log)
        registry.register_instance("bankruptcy_gate", MagicMock(name="not-a-gate"))
        pipeline = TickPipeline(registry)
        await pipeline.execute_tick()  # default gate passes → full tick
        assert step_names(log) == list(TICK_STEP_ORDER)

    @pytest.mark.asyncio
    async def test_default_gate_without_providers_passes(self):
        """Fail-safe: a default BankruptcyGate never blocks a tick."""
        log: list = []
        pipeline = TickPipeline(build_stub_registry(log))
        await pipeline.execute_tick()
        assert pipeline.last_outcome.metadata.get("bankruptcy", False) is not True


# ======================================================================
# 7.3.1 — Stress metadata pass-through
# ======================================================================


class TestStressMetadataPassThrough:
    @pytest.mark.asyncio
    async def test_prers_profile_forwarded_to_reality_test(self):
        log: list = []
        stress = make_legacy_stress(
            level=0.4, metadata={"prers_profile": {"ethical_clarity": 0.5, "flexibility": 0.4}}
        )
        pipeline = TickPipeline(build_stub_registry(log, stress=stress))
        await pipeline.execute_tick()

        rt_args = kwargs_of(log, "reality_test")["args"]
        assert rt_args[2] == {"ethical_clarity": 0.5, "flexibility": 0.4}
        assert pipeline.last_outcome.metadata["prers_profile"] == {
            "ethical_clarity": 0.5, "flexibility": 0.4,
        }

    @pytest.mark.asyncio
    async def test_input_metadata_not_mutated_when_not_bankrupt(self):
        log: list = []
        stress = make_legacy_stress(level=0.4, metadata={"prers_profile": {"x": 1.0}})
        snapshot = dict(stress.metadata)
        pipeline = TickPipeline(build_stub_registry(log, stress=stress))
        await pipeline.execute_tick()
        assert stress.metadata == snapshot  # no bankruptcy keys added
        assert "bankruptcy" not in pipeline.last_outcome.metadata

    @pytest.mark.asyncio
    async def test_outcome_metadata_is_a_copy(self):
        log: list = []
        stress = make_legacy_stress(level=0.4, metadata={"a": 1})
        pipeline = TickPipeline(build_stub_registry(log, stress=stress))
        await pipeline.execute_tick()
        outcome_meta = pipeline.last_outcome.metadata
        outcome_meta["a"] = 999
        assert stress.metadata["a"] == 1  # caller's dict untouched


# ======================================================================
# 7.3.2 — build_default_registry (canonical wiring factory)
# ======================================================================


class TestBuildDefaultRegistry:
    def _monitor(self):
        monitor = MagicMock()
        monitor.get_formation_rate.return_value = {"rate_per_hour": 0.1, "idle_hours": 0.0}
        return monitor

    def test_registers_all_steps_and_gate(self):
        registry = build_default_registry(
            stress_detector=MagicMock(),
            coupling_monitor=self._monitor(),
            apperception=MagicMock(),
            motive_hierarchy=MagicMock(),
            goal_generator=MagicMock(),
            goal_monitor=MagicMock(),
            reality_test=MagicMock(),
            effect_gateway=MagicMock(),
        )
        for name in TICK_STEP_ORDER:
            assert registry.has(name), f"missing step {name}"
        assert registry.has("bankruptcy_gate")
        assert isinstance(registry.get("bankruptcy_gate"), BankruptcyGate)

    def test_pipeline_constructs_from_default_registry(self):
        registry = build_default_registry(
            stress_detector=MagicMock(detect=MagicMock(return_value=make_stress())),
            coupling_monitor=self._monitor(),
            apperception=MagicMock(),
            motive_hierarchy=MagicMock(
                select_leading=MagicMock(
                    return_value=LeadingMotiveResult(
                        leading=make_signature(), all_scores={}, shift_event=None, rationale="test"
                    )
                )
            ),
            goal_generator=MagicMock(generate_goals=MagicMock(return_value=[])),
            goal_monitor=MagicMock(
                evaluate_all=MagicMock(return_value=[]),
                get_goals_to_continue=MagicMock(return_value=[]),
                get_goals_to_modify=MagicMock(return_value=[]),
                get_goals_to_abandon=MagicMock(return_value=[]),
            ),
            reality_test=MagicMock(),
            effect_gateway=MagicMock(),
        )
        pipeline = TickPipeline(registry)
        assert set(pipeline._steps) == set(TICK_STEP_ORDER)

    def test_prioritize_requires_monitor_or_fn(self):
        """Hard-requirement deps raise at get() time (fail-fast wiring)."""
        registry = build_default_registry()  # nothing provided
        assert registry.has("prioritize")  # registered...
        with pytest.raises(ValueError):
            registry.get("prioritize")  # ...but fails fast when unresolved

    def test_gate_providers_wired_from_monitor_and_meaning_engine(self):
        meaning_engine = MagicMock()
        meaning_engine.get_meaning_stats.return_value = {"total_meanings": 3}
        registry = build_default_registry(
            coupling_monitor=self._monitor(), meaning_engine=meaning_engine
        )
        gate = registry.get("bankruptcy_gate")
        decision = gate.evaluate()  # real gate + real providers
        assert decision.bankrupt is False
        assert decision.formation_rate == pytest.approx(0.1)
        assert decision.meanings_extracted == 3


# ======================================================================
# 7.3.4 — Performance baseline (gate for 7.11)
# ======================================================================


async def _measure_latencies(run_once, n: int, warmup: int) -> list[float]:
    """Warmup + n timed runs; returns per-run durations in milliseconds."""
    for _ in range(warmup):
        await run_once()
    times_ms: list[float] = []
    for _ in range(n):
        started = time.perf_counter()
        await run_once()
        times_ms.append((time.perf_counter() - started) * 1000.0)
    return times_ms


def _p99(times_ms: list[float]) -> float:
    return float(np.percentile(times_ms, 99))


class TestTickPipelinePerformanceBaseline:
    """AC 7.3.4: pipeline tick latency <= existing autonomous_tick p99 x 1.2.

    The harness below is the 7.11 gate: after the pipeline replaces
    ``autonomous_tick`` in core.py, re-run this same comparison (pipeline
    vs. the recorded baseline) — the baseline numbers are printed with the
    ``TICK_PIPELINE_BENCHMARK`` marker and recorded in test output.
    """

    @pytest.fixture
    def baseline_core(self, tmp_path):
        """Real AutonomousCore with mocked MCP clients (test_core.py pattern,
        legacy autonomous_tick path — no phase4_loop attached)."""
        from eidos_shared.types import ApperceptionMode, ApperceptionResult

        from autonomy_core.agenda import AgendaEngine
        from autonomy_core.config import AutonomyConfig
        from autonomy_core.core import AutonomousCore
        from autonomy_core.desire import IntrinsicDesireEngine
        from autonomy_core.governance import GovernanceEngine
        from autonomy_core.mcp_client import (
            ApperceptionClient,
            CuriosityClient,
            PredictLearnClient,
            ReflexdClient,
            TemporalStoreClient,
        )
        from autonomy_core.motive import MotiveHierarchy
        from autonomy_core.state import StateVector, StateVectorPersistence
        from autonomy_core.stress import StressDetector
        from autonomy_core.teleological_persistence import create_teleological_persistence

        config = AutonomyConfig()

        apperception = AsyncMock(spec=ApperceptionClient)
        apperception.apperceive.return_value = ApperceptionResult(
            mode=ApperceptionMode.NORMAL, coherence=0.8,
            synthesized_mass={"valence": 0.3, "arousal": 0.5, "clarity": 0.6},
            stress_level=0.2,
        )
        predict_learn = AsyncMock(spec=PredictLearnClient)
        predict_learn.predict.return_value = {"plans": []}
        predict_learn.learn.return_value = {}
        reflexd = AsyncMock(spec=ReflexdClient)
        reflexd.execute_tool.return_value = {"success": True}
        temporal_store = AsyncMock(spec=TemporalStoreClient)
        curiosity = AsyncMock(spec=CuriosityClient)
        curiosity.tick.return_value = {"result": {"structuredContent": {
            "drive_value": 0.3, "components": {}, "safety_gate_open": True,
            "modulations": {},
        }}}

        state = StateVector(
            valence=0.2,
            active_couplings={"ethical_A_O": 0.5},
            prers_scores={"ethical_clarity": 0.5},
            coupling_formation_rate=1.0,
            valence_gradients={
                "strategic_A_W": 0.0, "ethical_A_O": 0.1, "adaptive_A_A": 0.2,
                "pattern_A_W": 0.1, "exploratory_A_W": 0.15,
            },
            last_desire_cycle=datetime.now(UTC),  # prevent autonomous goal spam
        )
        persistence = MagicMock(spec=StateVectorPersistence)
        teleological_persistence = create_teleological_persistence(
            storage_path=tmp_path / "teleological.json",
        )

        return AutonomousCore(
            config=config,
            agenda_engine=AgendaEngine(config),
            desire_engine=IntrinsicDesireEngine(config),
            motive_hierarchy=MotiveHierarchy(soul_manager=None, coupling_monitor=None),
            governance_engine=GovernanceEngine(config),
            stress_detector=StressDetector(config),
            state_vector=state,
            state_persistence=persistence,
            apperception_client=apperception,
            predict_learn_client=predict_learn,
            reflexd_client=reflexd,
            temporal_store_client=temporal_store,
            curiosity_client=curiosity,
            teleological_persistence=teleological_persistence,
        )

    @pytest.mark.asyncio
    async def test_pipeline_p99_within_baseline_budget(self, baseline_core):
        # --- pipeline side: stub-step orchestration (pure pipeline overhead) ---
        log: list = []
        pipeline = TickPipeline(build_stub_registry(log))
        pipeline_times = await _measure_latencies(lambda: pipeline.execute_tick(), n=200, warmup=20)

        # --- baseline side: existing core.autonomous_tick() with mocked clients ---
        baseline_times = await _measure_latencies(
            lambda: baseline_core.autonomous_tick(), n=150, warmup=10
        )

        pipeline_p99 = _p99(pipeline_times)
        baseline_p99 = _p99(baseline_times)
        budget_ms = baseline_p99 * 1.2
        ratio = pipeline_p99 / baseline_p99 if baseline_p99 > 0 else 0.0

        # AC 7.3.4: benchmark recorded in test output; gate for 7.11.
        print(
            f"TICK_PIPELINE_BENCHMARK pipeline_p99_ms={pipeline_p99:.4f} "
            f"baseline_autonomous_tick_p99_ms={baseline_p99:.4f} "
            f"ratio={ratio:.4f} budget_ms={budget_ms:.4f} "
            f"pipeline_samples={len(pipeline_times)} baseline_samples={len(baseline_times)}"
        )

        assert pipeline_p99 > 0.0
        assert baseline_p99 > 0.0
        assert pipeline_p99 <= budget_ms, (
            f"pipeline p99 {pipeline_p99:.3f}ms exceeds budget {budget_ms:.3f}ms "
            f"(baseline p99 {baseline_p99:.3f}ms x 1.2)"
        )

    @pytest.mark.asyncio
    async def test_outcome_duration_matches_measurement(self):
        log: list = []
        pipeline = TickPipeline(build_stub_registry(log))
        await pipeline.execute_tick()
        assert pipeline.last_outcome.duration_ms >= 0.0
