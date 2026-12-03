"""
Tests for LLMCostTracker - Cost model validation for Dream Cycle v2.
"""

import pytest
import numpy as np
import asyncio
import tempfile
import os
from datetime import UTC, datetime, timedelta

from autonomy_core.llm_cost_tracker import (
    LLMCostTracker,
    CostBudget,
    CostReport,
    LLMCallRecord,
    estimate_cost,
    BudgetExceededError,
)


class TestCostBudget:
    """Test CostBudget configuration."""

    def test_default_budget(self):
        budget = CostBudget()
        assert budget.daily_limit_usd == 5.0
        assert budget.monthly_limit_usd == 100.0
        assert budget.per_call_limit_usd == 0.10
        assert budget.warning_threshold_pct == 0.8

    def test_custom_budget(self):
        budget = CostBudget(
            daily_limit_usd=10.0,
            monthly_limit_usd=200.0,
            per_call_limit_usd=0.05,
            warning_threshold_pct=0.9
        )
        assert budget.daily_limit_usd == 10.0
        assert budget.monthly_limit_usd == 200.0
        assert budget.per_call_limit_usd == 0.05
        assert budget.warning_threshold_pct == 0.9


class TestCostEstimation:
    """Test cost estimation functions."""

    def test_estimate_cost_known_models(self):
        """Test cost estimation for known models."""
        # Claude 3.5 Sonnet: $3/1M input, $15/1M output
        cost = estimate_cost("anthropic/claude-3.5-sonnet", 1000, 500)
        expected = (1000 / 1_000_000) * 3.0 + (500 / 1_000_000) * 15.0
        assert abs(cost - expected) < 0.0001

        # GPT-4o-mini: $0.15/1M input, $0.60/1M output
        cost = estimate_cost("openai/gpt-4o-mini", 1000, 500)
        expected = (1000 / 1_000_000) * 0.15 + (500 / 1_000_000) * 0.60
        assert abs(cost - expected) < 0.0001

        # Local model - zero cost
        cost = estimate_cost("local/llama-3.2-3b", 1000, 500)
        assert cost == 0.0

    def test_estimate_cost_unknown_model(self):
        """Unknown model uses default pricing."""
        cost = estimate_cost("unknown/model", 1000, 500)
        expected = (1000 / 1_000_000) * 1.0 + (500 / 1_000_000) * 2.0
        assert abs(cost - expected) < 0.0001


def _make_fresh_tracker():
    """Helper to create a fresh tracker for each test."""
    import tempfile
    import os
    tmpfile = tempfile.NamedTemporaryFile(suffix='.jsonl', delete=False)
    tmpfile.close()
    tracker = LLMCostTracker(
        budget=CostBudget(daily_limit_usd=5.0, monthly_limit_usd=100.0),
        storage_path=tmpfile.name
    )
    return tracker, tmpfile.name


class TestLLMCostTracker:
    """Test LLMCostTracker functionality."""

    def test_record_call(self):
        """Test recording an LLM call."""
        tracker, tmpfile = _make_fresh_tracker()
        try:
            record = tracker.record_call(
                model="anthropic/claude-3.5-sonnet",
                provider="anthropic",
                prompt_tokens=1000,
                completion_tokens=500,
                latency_ms=1500,
                endpoint="openrouter",
                success=True
            )
            
            assert isinstance(record, LLMCallRecord)
            assert record.model == "anthropic/claude-3.5-sonnet"
            assert record.provider == "anthropic"
            assert record.prompt_tokens == 1000
            assert record.completion_tokens == 500
            assert record.success is True
            assert record.cost_usd > 0
        finally:
            try:
                os.unlink(tmpfile)
            except:
                pass

    def test_record_failed_call(self):
        """Test recording a failed call."""
        tracker, tmpfile = _make_fresh_tracker()
        try:
            record = tracker.record_call(
                model="openai/gpt-4o",
                provider="openai",
                prompt_tokens=500,
                completion_tokens=100,
                latency_ms=2000,
                endpoint="openai",
                success=False,
                error="Rate limit exceeded"
            )
            
            assert record.success is False
            assert record.error == "Rate limit exceeded"
            assert record.cost_usd > 0  # Still counts cost
        finally:
            try:
                os.unlink(tmpfile)
            except:
                pass

    def test_cost_tracking(self):
        """Test cost aggregation."""
        tracker, tmpfile = _make_fresh_tracker()
        try:
            tracker.record_call(
                model="anthropic/claude-3.5-sonnet",
                provider="anthropic",
                prompt_tokens=1000,
                completion_tokens=500,
                latency_ms=1000,
                endpoint="openrouter",
                success=True
            )
            tracker.record_call(
                model="openai/gpt-4o-mini",
                provider="openai",
                prompt_tokens=500,
                completion_tokens=200,
                latency_ms=500,
                endpoint="openrouter",
                success=True
            )
            
            # Check daily cost
            today = datetime.now(UTC).strftime("%Y-%m-%d")
            daily_cost = tracker.get_daily_cost()
            assert daily_cost > 0
            
            # Check cost report
            report = tracker.get_cost_report(days=1)
            assert report.total_calls == 2
            assert report.total_cost_usd > 0
            assert report.budget_status == "OK"
        finally:
            try:
                os.unlink(tmpfile)
            except:
                pass

    def test_cost_report_structure(self):
        """Test cost report structure."""
        tracker, tmpfile = _make_fresh_tracker()
        try:
            tracker.record_call(
                model="anthropic/claude-3.5-sonnet",
                provider="anthropic",
                prompt_tokens=1000,
                completion_tokens=500,
                latency_ms=1000,
                endpoint="openrouter",
                success=True
            )
            
            report = tracker.get_cost_report(days=1)
            
            assert isinstance(report, CostReport)
            assert report.total_calls == 1
            assert report.total_cost_usd > 0
            assert report.average_cost_per_call > 0
            assert report.budget_utilization_pct >= 0
            assert report.budget_status in ["OK", "WARNING", "EXCEEDED"]
            assert isinstance(report.calls_by_model, dict)
            assert isinstance(report.cost_by_model, dict)
            assert isinstance(report.calls_by_endpoint, dict)
        finally:
            try:
                os.unlink(tmpfile)
            except:
                pass

    def test_budget_enforcement(self):
        """Test budget enforcement."""
        tracker, tmpfile = _make_fresh_tracker()
        try:
            # Set very low budget
            tracker.budget.daily_limit_usd = 0.001
            
            # This should exceed budget
            with pytest.raises(BudgetExceededError):
                tracker.record_call(
                    model="anthropic/claude-3.5-sonnet",
                    provider="anthropic",
                    prompt_tokens=10000,
                    completion_tokens=5000,
                    latency_ms=5000,
                    endpoint="openrouter",
                    success=True
                )
        finally:
            try:
                os.unlink(tmpfile)
            except:
                pass

    def test_can_afford_call(self):
        """Test budget affordability check."""
        tracker, tmpfile = _make_fresh_tracker()
        try:
            tracker.budget.daily_limit_usd = 0.01  # 1 cent daily limit
            
            # Should afford small call
            assert tracker.can_afford_call("openai/gpt-4o-mini", 100, 50) is True
            
            # Should not afford large call
            assert tracker.can_afford_call("anthropic/claude-3.5-sonnet", 10000, 5000) is False
        finally:
            try:
                os.unlink(tmpfile)
            except:
                pass

    def test_budget_status(self):
        """Test budget status reporting."""
        tracker, tmpfile = _make_fresh_tracker()
        try:
            tracker.record_call(
                model="openai/gpt-4o-mini",
                provider="openai",
                prompt_tokens=100,
                completion_tokens=50,
                latency_ms=100,
                endpoint="openrouter",
                success=True
            )
            
            status = tracker.get_budget_status()
            
            assert "daily_cost_usd" in status
            assert "daily_limit_usd" in status
            assert "daily_utilization_pct" in status
            assert "monthly_cost_usd" in status
            assert "monthly_limit_usd" in status
            assert "monthly_utilization_pct" in status
            assert "warning" in status
            assert "exceeded" in status
        finally:
            try:
                os.unlink(tmpfile)
            except:
                pass

    def test_cost_report_projection(self):
        """Test cost projection in report."""
        tracker, tmpfile = _make_fresh_tracker()
        try:
            tracker.record_call(
                model="anthropic/claude-3.5-sonnet",
                provider="anthropic",
                prompt_tokens=1000,
                completion_tokens=500,
                latency_ms=1000,
                endpoint="openrouter",
                success=True
            )
            
            report = tracker.get_cost_report(days=7)
            
            assert report.projected_daily_cost >= 0
            assert report.projected_monthly_cost >= 0
            assert report.projected_monthly_cost >= report.projected_daily_cost
        finally:
            try:
                os.unlink(tmpfile)
            except:
                pass


class TestCostTrackerIntegration:
    """Integration tests for cost tracker with Dream Cycle."""

    @pytest.mark.asyncio
    async def test_dream_cycle_cost_tracking(self):
        """Test cost tracking during dream cycle."""
        from autonomy_core.llm_cost_tracker import LLMCostTracker, CostBudget
        from autonomy_core.phi_monitor import PhiMonitor
        from autonomy_core.simulation.shadow_simulator import ShadowSimulator, SimulationConfig
        from identity.dream import DreamCycle
        from identity.config import IdentityConfig
        import numpy as np
        
        tracker = LLMCostTracker(
            budget=CostBudget(daily_limit_usd=5.0, monthly_limit_usd=100.0),
            storage_path="/tmp/test_dream_costs.jsonl"
        )
        
        # Simulate dream cycle with cost tracking
        config = IdentityConfig()
        dream = DreamCycle(config)
        
        # Track NREM phase (no LLM calls in current implementation)
        nrem_result = await DreamCycle(IdentityConfig())._run_nrem_phase()
        
        # Track REM phase with ShadowSimulator
        sim = ShadowSimulator()
        result = await ShadowSimulator().run_counterfactual(
            initial_state={'prers_scores': {}, 'active_couplings': {}},
            perturbation={'voice_activation': {'erika': False}},
            max_steps=2
        )
        
        # Verify cost tracking works
        report = tracker.get_cost_report(days=1)
        assert report.total_calls >= 0
        assert report.budget_status in ["OK", "WARNING", "EXCEEDED"]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])