"""Unit tests for ActivateStep (Epic 7.2.8) — EFE + EffectGateway."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from autonomy_core.steps import ActivateResult, ActivateStep


class TestActivateStepViabilityGate:
    @pytest.mark.asyncio
    async def test_non_viable_skips_activation(self):
        """G1 §3: reality-test failure → no execution."""
        step = ActivateStep(effect_gateway=AsyncMock())

        result = await step.execute(
            priority_coupling="strategic_A_W",
            viability_ok=False,
            stress=None,
            leading_motive_id="m",
            active_goals=[],
            context={},
        )

        assert result.success is False
        assert result.primary_coupling is None
        assert result.activated_couplings == []

    @pytest.mark.asyncio
    async def test_no_execution_seam_is_fail_closed(self):
        """No gateway/activate_fn/factory → success False, no effect executed."""
        step = ActivateStep()

        result = await step.execute(
            priority_coupling="strategic_A_W",
            viability_ok=True,
            stress=None,
            leading_motive_id="m",
            active_goals=[],
            context={},
        )

        assert result.success is False
        assert result.execution is None or result.execution.get("error")


class TestActivateStepEffectGateway:
    @staticmethod
    def _fallback_efe() -> MagicMock:
        """EFE mock that yields no selection → PRIORITIZE coupling preserved."""
        efe = MagicMock()
        efe.select_coupling.side_effect = AttributeError("no affordance path")
        efe.rank_candidates.return_value = []
        return efe

    @pytest.mark.asyncio
    async def test_execution_routes_through_gateway(self):
        """Acceptance 7.2.8: EffectGateway integration (single path, G1 §3)."""
        gateway = AsyncMock()
        exec_result = SimpleNamespace(
            executed=True, status="executed", to_dict=lambda: {"status": "executed"}
        )
        gateway.execute.return_value = exec_result
        step = ActivateStep(effect_gateway=gateway, efe=self._fallback_efe())

        result = await step.execute(
            priority_coupling="strategic_A_W",
            viability_ok=True,
            stress=None,
            leading_motive_id="m",
            active_goals=[],
            context={},
        )

        gateway.execute.assert_called_once()
        action_plan = gateway.execute.call_args[0][0]
        assert action_plan.action_type == "coupling_activation"
        assert action_plan.params["coupling_type"] == "strategic_A_W"
        assert result.success is True
        assert result.primary_coupling == "strategic_A_W"
        assert result.execution["status"] == "executed"

    @pytest.mark.asyncio
    async def test_gateway_exception_reported_not_raised(self):
        gateway = AsyncMock()
        gateway.execute.side_effect = RuntimeError("gateway down")
        step = ActivateStep(effect_gateway=gateway, efe=self._fallback_efe())

        result = await step.execute(
            priority_coupling="m", viability_ok=True, stress=None,
            leading_motive_id="m", active_goals=[], context={},
        )

        assert result.success is False
        assert "gateway down" in str(result.execution.get("error", ""))

    @pytest.mark.asyncio
    async def test_activate_fn_seam_used_when_no_gateway(self):
        activate_fn = MagicMock(return_value={"success": True, "mode": "fn"})
        step = ActivateStep(activate_fn=activate_fn, efe=self._fallback_efe())

        result = await step.execute(
            priority_coupling="pattern_A_W", viability_ok=True, stress=None,
            leading_motive_id="m", active_goals=[], context={"k": 1},
        )

        activate_fn.assert_called_once_with(coupling_type="pattern_A_W", context={"k": 1})
        assert result.success is True


class TestActivateStepFreeEnergy:
    @pytest.mark.asyncio
    async def test_affordance_g_selection_when_space_present(self):
        """7.7 EFE.select_coupling path (acceptance: G-minimization)."""
        selection = SimpleNamespace(
            chosen_coupling="ethical_A_O",
            blend_vector={"ethical_A_O": 0.9},
            breakdown=SimpleNamespace(G=1.2, risk=0.5, ambiguity=0.7),
            n_candidates=3,
        )
        efe = MagicMock()
        efe.select_coupling.return_value = selection
        affordance_space = object()
        system_state = SimpleNamespace(
            affordance_space=affordance_space, rhythmic_state=None, neuromodulator=None
        )
        step = ActivateStep(efe=efe, activate_fn=lambda **kw: {"success": True})

        result = await step.execute(
            priority_coupling="strategic_A_W",
            viability_ok=True,
            stress=SimpleNamespace(level=0.1),
            leading_motive_id="m",
            active_goals=[],
            context={},
            system_state=system_state,
        )

        efe.select_coupling.assert_called_once()
        args = efe.select_coupling.call_args
        assert args[0][0] is affordance_space  # positional affordance space
        assert result.primary_coupling == "ethical_A_O"
        assert result.g_minimization["mode"] == "affordance"
        assert result.g_minimization["G"] == 1.2
        assert result.blend_vector == {"ethical_A_O": 0.9}

    @pytest.mark.asyncio
    async def test_ranked_candidates_fallback(self):
        efe = MagicMock()
        efe.select_coupling.side_effect = AttributeError("no affordance space")
        efe.rank_candidates.side_effect = None

        # rank_candidates returns a ranked pool with the best first
        efe.rank_candidates.return_value = [
            {"coupling": "exploratory_A_W", "free_energy": SimpleNamespace(G=0.9, risk=0.4, ambiguity=0.5)},
            {"coupling": "strategic_A_W", "free_energy": SimpleNamespace(G=1.4, risk=0.8, ambiguity=0.6)},
        ]
        step = ActivateStep(
            efe=efe,
            activate_fn=lambda **kw: {"success": True},
            coupling_monitor=MagicMock(
                get_formation_rate=MagicMock(return_value={"rate_per_hour": 1.0})
            ),
        )

        result = await step.execute(
            priority_coupling="strategic_A_W",
            viability_ok=True,
            stress=SimpleNamespace(level=0.2),
            leading_motive_id="m",
            active_goals=[],
            context={},
        )

        assert result.primary_coupling == "exploratory_A_W"
        assert result.g_minimization["mode"] == "ranked"

    @pytest.mark.asyncio
    async def test_efe_failure_falls_back_to_priority(self):
        efe = MagicMock()
        efe.select_coupling.side_effect = RuntimeError("efe broken")
        efe.rank_candidates.side_effect = RuntimeError("efe broken")
        step = ActivateStep(
            efe=efe, activate_fn=lambda **kw: {"success": True}
        )

        result = await step.execute(
            priority_coupling="strategic_A_W",
            viability_ok=True,
            stress=SimpleNamespace(level=0.5),
            leading_motive_id="m",
            active_goals=[],
            context={},
            system_state=SimpleNamespace(affordance_space=object()),
        )

        assert result.primary_coupling == "strategic_A_W"
        assert result.g_minimization["mode"] == "fallback"


class TestActivateStepBlendAndPlans:
    def test_build_blend_vector_normalizes(self):
        goals = [
            SimpleNamespace(source="intrinsic_desire"),
            SimpleNamespace(source="valence"),
        ]
        step = ActivateStep()
        blend = step._build_blend_vector(goals, {"primary_coupling": "exploratory_A_W"})
        assert sum(blend["weights"].values()) == pytest.approx(1.0)
        assert blend["primary_coupling"] == "exploratory_A_W"

    def test_preventive_plan_match_replaces_coupling(self):
        plans = [
            {
                "title": "valence recovery",
                "plan_data": {"candidate": {"coupling": "ethical_A_O"}},
            }
        ]
        match = ActivateStep._match_preventive_plan("ethical_A_O", plans, None)
        assert match is not None and match["title"] == "valence recovery"
        assert ActivateStep._match_preventive_plan("strategic_A_W", plans, None) is None

    @pytest.mark.asyncio
    async def test_mayumi_meta_review_fail_soft(self):
        review = MagicMock(side_effect=RuntimeError("meta down"))
        step = ActivateStep(activate_fn=lambda **kw: {"success": True}, mayumi_meta_review_fn=review)

        result = await step.execute(
            priority_coupling="m", viability_ok=True, stress=None,
            leading_motive_id="m", active_goals=[], context={},
        )

        assert result.success is True  # review failure never breaks activation

    @pytest.mark.asyncio
    async def test_internal_goal_when_no_active_goals(self):
        step = ActivateStep(activate_fn=lambda **kw: {"success": True})

        result = await step.execute(
            priority_coupling="m", viability_ok=True, stress=None,
            leading_motive_id="m", active_goals=[], context={},
        )

        assert result.internal_goal == {"type": "exploratory_A_W", "context": {}}

    def test_candidate_generation_family(self):
        step = ActivateStep(
            coupling_monitor=MagicMock(
                get_formation_rate=MagicMock(return_value={"rate_per_hour": 0.2})
            )
        )
        candidates = step._generate_action_candidates(
            stress=SimpleNamespace(level=0.5),
            active_goals=[],
            system_state=SimpleNamespace(valence_gradients={"ethical_A_O": -0.5}),
        )
        types = {c["type"] for c in candidates}
        assert "valence_recovery" in types  # avg valence < -0.2
        assert "atrophy_prevention" in types  # formation rate < 0.5
        assert "exploration" in types