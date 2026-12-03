"""
LLM Gateway Cost Model Validation for Dream Cycle v2.

Validates that LLM Gateway costs stay within budget (≤$5/day at 50 samples).
Implements cost tracking, budget enforcement, and cost projection.
"""

import time
import json
from dataclasses import dataclass, field
from datetime import datetime, UTC, timedelta
from typing import Dict, List, Optional
from collections import defaultdict
from pathlib import Path
import json


@dataclass
class LLMCallRecord:
    """Record of a single LLM call."""
    timestamp: str
    model: str
    provider: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    cost_usd: float
    latency_ms: float
    endpoint: str
    success: bool
    error: Optional[str] = None


@dataclass
class CostBudget:
    """Cost budget configuration."""
    daily_limit_usd: float = 5.0
    monthly_limit_usd: float = 100.0
    per_call_limit_usd: float = 0.10
    warning_threshold_pct: float = 0.8  # Alert at 80% of budget


@dataclass
class CostReport:
    """Cost report for a period."""
    period_start: str
    period_end: str
    total_calls: int
    total_tokens: int
    total_cost_usd: float
    average_cost_per_call: float
    budget_utilization_pct: float
    calls_by_model: Dict[str, int]
    cost_by_model: Dict[str, float]
    calls_by_endpoint: Dict[str, int]
    errors: int
    success_rate: float
    projected_daily_cost: float
    projected_monthly_cost: float
    budget_status: str  # "OK" | "WARNING" | "EXCEEDED"


class LLMCostTracker:
    """
    Tracks LLM Gateway costs and enforces budget limits.
    
    Features:
    - Per-call cost tracking with token counting
    - Daily/monthly budget enforcement
    - Real-time budget utilization monitoring
    - Cost projection and alerting
    - Persistent storage with rotation
    """
    
    # Model pricing (USD per 1K tokens) - update as needed
    MODEL_PRICING = {
        # OpenRouter models
        "anthropic/claude-3.5-sonnet": {"input": 3.00, "output": 15.00},  # per 1M tokens
        "anthropic/claude-3-haiku": {"input": 0.25, "output": 1.25},
        "openai/gpt-4o": {"input": 2.50, "output": 10.00},
        "openai/gpt-4o-mini": {"input": 0.15, "output": 0.60},
        "google/gemini-pro": {"input": 0.50, "output": 1.50},
        "google/gemini-flash": {"input": 0.075, "output": 0.30},
        "meta-llama/llama-3.1-70b": {"input": 0.90, "output": 0.90},
        "meta-llama/llama-3.1-8b": {"input": 0.10, "output": 0.10},
        # Local models (zero cost)
        "local/llama-3.2-3b": {"input": 0.0, "output": 0.0},
        "local/llama-3.1-8b": {"input": 0.0, "output": 0.0},
        # Fallback
        "default": {"input": 1.00, "output": 2.00},
    }
    
    def __init__(
        self,
        budget: CostBudget | None = None,
        storage_path: str = "/home/erika/.config/eidos/llm_costs.jsonl",
        max_records: int = 100000,
    ):
        self.budget = budget or CostBudget()
        self.storage_path = Path(storage_path)
        self.max_records = max_records
        self.records: List[LLMCallRecord] = []
        self.daily_costs: Dict[str, float] = defaultdict(float)
        self.monthly_costs: Dict[str, float] = defaultdict(float)
        
        # Ensure storage directory exists
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        
        # Load existing records
        self._load_records()
    
    def _load_records(self):
        """Load records from persistent storage."""
        if not self.storage_path.exists():
            return
        
        try:
            with open(self.storage_path, 'r') as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                        record = LLMCallRecord(**record)
                        self.records.append(record)
                        
                        # Update daily/monthly aggregates
                        date = record.timestamp[:10]  # YYYY-MM-DD
                        month = record.timestamp[:7]  # YYYY-MM
                        self.daily_costs[date] += record.cost_usd
                        self.monthly_costs[month] += record.cost_usd
                    except Exception:
                        continue  # Skip malformed lines
        except Exception:
            pass  # Ignore load errors
    
    def record_call(
        self,
        model: str,
        provider: str,
        prompt_tokens: int,
        completion_tokens: int,
        latency_ms: float,
        endpoint: str,
        success: bool = True,
        error: Optional[str] = None,
    ) -> LLMCallRecord:
        """Record an LLM call and its cost."""
        # Calculate cost
        cost_usd = self._calculate_cost(model, prompt_tokens, completion_tokens)
        
        record = LLMCallRecord(
            timestamp=datetime.now(UTC).isoformat(),
            model=model,
            provider=provider,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
            endpoint=endpoint,
            success=success,
            error=error,
        )
        
        # Add to records
        self.records.append(record)
        
        # Update aggregates
        date = datetime.now(UTC).strftime("%Y-%m-%d")
        month = datetime.now(UTC).strftime("%Y-%m")
        self.daily_costs[date] += cost_usd
        self.monthly_costs[datetime.now(UTC).strftime("%Y-%m")] += cost_usd
        
        # Enforce budget
        self._enforce_budget()
        
        # Persist
        self._persist_record(record)
        
        # Rotate if needed
        if len(self.records) > 100000:
            self._rotate_records()
        
        return record
    
    def _calculate_cost(self, model: str, prompt_tokens: int, completion_tokens: int) -> float:
        """Calculate cost in USD for a model call."""
        pricing = self.MODEL_PRICING.get(model, self.MODEL_PRICING["default"])
        input_cost = (prompt_tokens / 1_000_000) * pricing["input"]
        output_cost = (completion_tokens / 1_000_000) * pricing["output"]
        return input_cost + output_cost
    
    def _enforce_budget(self):
        """Enforce budget limits, raise if exceeded."""
        today = datetime.now(UTC).strftime("%Y-%m-%d")
        daily_cost = self.daily_costs.get(today, 0.0)
        
        if daily_cost > self.budget.daily_limit_usd:
            raise BudgetExceededError(
                f"Daily budget exceeded: ${daily_cost:.4f} > ${self.budget.daily_limit_usd:.2f}"
            )
        
        # Warning at threshold
        if daily_cost > self.budget.daily_limit_usd * self.budget.warning_threshold_pct:
            print(f"WARNING: Daily budget at {daily_cost/self.budget.daily_limit_usd*100:.1f}% "
                  f"(${daily_cost:.4f}/${self.budget.daily_limit_usd:.2f})")
        
        # Monthly check
        month = datetime.now(UTC).strftime("%Y-%m")
        monthly_cost = self.monthly_costs.get(month, 0.0)
        if monthly_cost > self.budget.monthly_limit_usd:
            raise BudgetExceededError(
                f"Monthly budget exceeded: ${monthly_cost:.2f} > ${self.budget.monthly_limit_usd:.2f}"
            )
    
    def _persist_record(self, record: LLMCallRecord):
        """Persist record to JSONL file."""
        try:
            with open(self.storage_path, 'a') as f:
                f.write(json.dumps(record.__dict__, default=str) + '\n')
        except Exception as e:
            print(f"Failed to persist LLM call record: {e}")
    
    def _rotate_records(self):
        """Rotate records file if too large."""
        if len(self.records) > self.max_records:
            # Keep last 50k records
            self.records = self.records[-50000:]
            # Rewrite file
            try:
                with open(self.storage_path, 'w') as f:
                    for record in self.records:
                        f.write(json.dumps(record.__dict__, default=str) + '\n')
            except Exception:
                pass
    
    def get_cost_report(self, days: int = 7) -> CostReport:
        """Generate cost report for the last N days."""
        end_date = datetime.now(UTC)
        start_date = end_date - timedelta(days=days)
        
        # Filter records in period
        period_records = [
            r for r in self.records
            if datetime.fromisoformat(r.timestamp.replace('Z', '+00:00')) >= start_date
        ]
        
        if not period_records:
            return CostReport(
                period_start=start_date.isoformat(),
                period_end=end_date.isoformat(),
                total_calls=0,
                total_tokens=0,
                total_cost_usd=0.0,
                average_cost_per_call=0.0,
                budget_utilization_pct=0.0,
                calls_by_model={},
                cost_by_model={},
                calls_by_endpoint={},
                errors=0,
                success_rate=1.0,
                projected_daily_cost=0.0,
                projected_monthly_cost=0.0,
                budget_status="OK",
            )
        
        total_calls = len(period_records)
        total_tokens = sum(r.total_tokens for r in period_records)
        total_cost = sum(r.cost_usd for r in period_records)
        successful = [r for r in period_records if r.success]
        errors = len(period_records) - len(successful)
        
        # By model
        calls_by_model = defaultdict(int)
        cost_by_model = defaultdict(float)
        for r in period_records:
            calls_by_model[r.model] += 1
            cost_by_model[r.model] += r.cost_usd
        
        # By endpoint
        calls_by_endpoint = defaultdict(int)
        for r in period_records:
            calls_by_endpoint[r.endpoint] += 1
        
        avg_cost = total_cost / total_calls if total_calls > 0 else 0
        daily_avg = total_cost / days
        daily_limit = self.budget.daily_limit_usd
        
        # Budget status
        daily_avg_cost = self.daily_costs.get(datetime.now(UTC).strftime("%Y-%m-%d"), 0)
        utilization = (daily_avg_cost / self.budget.daily_limit_usd) * 100 if self.budget.daily_limit_usd > 0 else 0
        
        if daily_avg_cost > self.budget.daily_limit_usd:
            budget_status = "EXCEEDED"
        elif daily_avg_cost > self.budget.daily_limit_usd * self.budget.warning_threshold_pct:
            budget_status = "WARNING"
        else:
            budget_status = "OK"
        
        return CostReport(
            period_start=start_date.isoformat(),
            period_end=end_date.isoformat(),
            total_calls=total_calls,
            total_tokens=total_tokens,
            total_cost_usd=total_cost,
            average_cost_per_call=avg_cost,
            budget_utilization_pct=utilization,
            calls_by_model=dict(calls_by_model),
            cost_by_model=dict(cost_by_model),
            calls_by_endpoint=dict(calls_by_endpoint),
            errors=errors,
            success_rate=len(successful) / total_calls if total_calls > 0 else 1.0,
            projected_daily_cost=daily_avg_cost * (1 / days) * days,  # Same as daily_avg
            projected_monthly_cost=daily_avg_cost * 30,
            budget_status=budget_status,
        )
    
    def get_daily_cost(self, date: str | None = None) -> float:
        """Get cost for a specific date (YYYY-MM-DD)."""
        if date is None:
            date = datetime.now(UTC).strftime("%Y-%m-%d")
        return self.daily_costs.get(date, 0.0)
    
    def get_monthly_cost(self, month: str | None = None) -> float:
        """Get cost for a specific month (YYYY-MM)."""
        if month is None:
            month = datetime.now(UTC).strftime("%Y-%m")
        return self.monthly_costs.get(month, 0.0)
    
    def can_afford_call(self, model: str, estimated_prompt_tokens: int, estimated_completion_tokens: int) -> bool:
        """Check if a call would exceed budget."""
        estimated_cost = self._calculate_cost(model, estimated_prompt_tokens, estimated_completion_tokens)
        today = datetime.now(UTC).strftime("%Y-%m-%d")
        daily_cost = self.daily_costs.get(today, 0.0)
        return (daily_cost + estimated_cost) <= self.budget.daily_limit_usd
    
    def get_budget_status(self) -> Dict:
        """Get current budget status."""
        today = datetime.now(UTC).strftime("%Y-%m-%d")
        month = datetime.now(UTC).strftime("%Y-%m")
        
        daily = self.daily_costs.get(today, 0.0)
        monthly = self.monthly_costs.get(month, 0.0)
        
        return {
            "daily_cost_usd": daily,
            "daily_limit_usd": self.budget.daily_limit_usd,
            "daily_utilization_pct": (daily / self.budget.daily_limit_usd * 100) if self.budget.daily_limit_usd > 0 else 0,
            "monthly_cost_usd": monthly,
            "monthly_limit_usd": self.budget.monthly_limit_usd,
            "monthly_utilization_pct": (monthly / self.budget.monthly_limit_usd * 100) if self.budget.monthly_limit_usd > 0 else 0,
            "warning": daily > self.budget.daily_limit_usd * self.budget.warning_threshold_pct,
            "exceeded": daily > self.budget.daily_limit_usd,
        }


class BudgetExceededError(Exception):
    """Raised when budget is exceeded."""
    pass


# Convenience function for quick cost estimation
def estimate_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """Quick cost estimation without tracker."""
    pricing = LLMCostTracker.MODEL_PRICING.get(model, LLMCostTracker.MODEL_PRICING["default"])
    input_cost = (prompt_tokens / 1_000_000) * pricing["input"]
    output_cost = (completion_tokens / 1_000_000) * pricing["output"]
    return input_cost + output_cost


# Example usage and testing
if __name__ == "__main__":
    # Quick test
    tracker = LLMCostTracker(
        budget=CostBudget(daily_limit_usd=5.0, monthly_limit_usd=100.0),
        storage_path="/tmp/test_llm_costs.jsonl"
    )
    
    # Record some test calls
    tracker.record_call(
        model="anthropic/claude-3.5-sonnet",
        provider="anthropic",
        prompt_tokens=1000,
        completion_tokens=500,
        latency_ms=1500,
        endpoint="openrouter",
        success=True
    )
    
    tracker.record_call(
        model="openai/gpt-4o-mini",
        provider="openai",
        prompt_tokens=500,
        completion_tokens=200,
        latency_ms=800,
        endpoint="openrouter",
        success=True
    )
    
    # Get cost report
    report = tracker.get_cost_report(days=7)
    print(f"Cost Report:")
    print(f"  Total calls: {report.total_calls}")
    print(f"  Total cost: ${report.total_cost_usd:.6f}")
    print(f"  Avg cost/call: ${report.average_cost_per_call:.6f}")
    print(f"  Budget utilization: {report.budget_utilization_pct:.1f}%")
    print(f"  Budget status: {report.budget_status}")
    print(f"  By model: {report.cost_by_model}")
    print(f"  By endpoint: {report.calls_by_endpoint}")
    
    # Test budget status
    status = tracker.get_budget_status()
    print(f"\nBudget status: {status}")
    
    # Test cost estimation
    cost = estimate_cost("anthropic/claude-3.5-sonnet", 1000, 500)
    print(f"\nEstimated cost for 1k prompt + 500 completion (Sonnet): ${cost:.6f}")
    
    cost = estimate_cost("openai/gpt-4o-mini", 1000, 500)
    print(f"Estimated cost for 1k prompt + 500 completion (GPT-4o-mini): ${cost:.6f}")
    
    cost = estimate_cost("local/llama-3.2-3b", 1000, 500)
    print(f"Estimated cost for 1k prompt + 500 completion (local Llama): ${cost:.6f}")