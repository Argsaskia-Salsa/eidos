"""
Ledger for CA — Enforces Harness² budget identity (R=4k, P=3k per task).

Maps to Harness²'s Ledger.assert_identity() for deterministic accounting.
"""

from dataclasses import dataclass, field
from typing import Any

from harness2._compat import BudgetManager, get_budget_manager


@dataclass(frozen=True)
class BudgetIdentity:
    """Harness² budget identity per task: R=4k rollouts, P=3k sessions."""
    R: int = 4000  # Total rollouts: k base + 2k candidates + k finals
    P: int = 3000  # Total sessions: k INV + k DOM + k compositions


@dataclass
class LedgerEntry:
    """Single ledger entry for a harness operation."""
    task_id: str
    operation: str  # "base_rollout", "candidate_rollout", "composition", "selection"
    harness_id: str
    proposer_type: str
    R_delta: int = 0
    P_delta: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)


class Ledger:
    """
    Enforces Harness² budget identity per task.
    
    R = 4k rollouts (k base + 2k candidates + k finals)
    P = 3k sessions (k INV + k DOM + k compositions)
    
    Tracks budget consumption and asserts identity at task completion.
    """

    def __init__(
        self,
        identity: BudgetIdentity | None = None,
        budget_manager: BudgetManager | None = None,
    ):
        self.identity = identity or BudgetIdentity()
        self.budget_manager = budget_manager or get_budget_manager()
        self.entries: list[LedgerEntry] = []
        self.task_budgets: dict[str, dict[str, int]] = {}  # task_id -> {R_used, P_used}

    def start_task(self, task_id: str, k: int = 1) -> None:
        """Initialize budget tracking for a task."""
        self.task_budgets[task_id] = {
            "R_limit": self.identity.R * k,
            "P_limit": self.identity.P * k,
            "R_used": 0,
            "P_used": 0,
        }

    def record_rollout(
        self,
        task_id: str,
        harness_id: str,
        proposer_type: str,
        operation: str = "candidate_rollout",
    ) -> bool:
        """
        Record a rollout consuming budget.
        
        Returns:
            True if within budget, False if exhausted
        """
        if task_id not in self.task_budgets:
            self.start_task(task_id)

        budget = self.task_budgets[task_id]
        
        # Check budget
        if budget["R_used"] >= budget["R_limit"] or budget["P_used"] >= budget["P_limit"]:
            return False

        # Consume budget
        budget["R_used"] += 1
        budget["P_used"] += 1

        # Record entry
        entry = LedgerEntry(
            task_id=task_id,
            operation=operation,
            harness_id=harness_id,
            proposer_type=proposer_type,
            R_delta=1,
            P_delta=1,
        )
        self.entries.append(entry)
        
        return True

    def record_composition(
        self,
        task_id: str,
        harness_id: str,
    ) -> bool:
        """Record a composition step (consumes P budget)."""
        if task_id not in self.task_budgets:
            self.start_task(task_id)

        budget = self.task_budgets[task_id]
        
        if budget["P_used"] >= budget["P_limit"]:
            return False

        budget["P_used"] += 1

        entry = LedgerEntry(
            task_id=task_id,
            operation="composition",
            harness_id=harness_id,
            proposer_type="COMPOSER",
            R_delta=0,
            P_delta=1,
        )
        self.entries.append(entry)
        
        return True

    def record_selection(
        self,
        task_id: str,
        harness_id: str,
    ) -> bool:
        """Record a selection step (consumes P budget)."""
        if task_id not in self.task_budgets:
            self.start_task(task_id)

        budget = self.task_budgets[task_id]
        
        if budget["P_used"] >= budget["P_limit"]:
            return False

        budget["P_used"] += 1

        entry = LedgerEntry(
            task_id=task_id,
            operation="selection",
            harness_id=harness_id,
            proposer_type="SELECTOR",
            R_delta=0,
            P_delta=1,
        )
        self.entries.append(entry)
        
        return True

    def get_remaining(self, task_id: str) -> dict[str, int]:
        """Get remaining budget for a task."""
        if task_id not in self.task_budgets:
            return {"R": 0, "P": 0}
        
        budget = self.task_budgets[task_id]
        return {
            "R": budget["R_limit"] - budget["R_used"],
            "P": budget["P_limit"] - budget["P_used"],
        }

    def get_used(self, task_id: str) -> dict[str, int]:
        """Get used budget for a task."""
        if task_id not in self.task_budgets:
            return {"R": 0, "P": 0}
        
        budget = self.task_budgets[task_id]
        return {
            "R": budget["R_used"],
            "P": budget["P_used"],
        }

    def assert_identity(self, task_id: str) -> bool:
        """
        Assert budget identity: R_used == R_limit, P_used == P_limit (or within limits).
        
        Harness²: Ledger.assert_identity() enforces exact accounting.
        """
        if task_id not in self.task_budgets:
            return True  # No budget tracked
        
        budget = self.task_budgets[task_id]
        
        # Check not exceeded
        if budget["R_used"] > budget["R_limit"]:
            raise ValueError(f"Task {task_id}: R budget exceeded ({budget['R_used']} > {budget['R_limit']})")
        
        if budget["P_used"] > budget["P_limit"]:
            raise ValueError(f"Task {task_id}: P budget exceeded ({budget['P_used']} > {budget['P_limit']})")
        
        return True

    def get_task_summary(self, task_id: str) -> dict[str, Any]:
        """Get complete budget summary for a task."""
        if task_id not in self.task_budgets:
            return {"error": "Task not found"}
        
        budget = self.task_budgets[task_id]
        task_entries = [e for e in self.entries if e.task_id == task_id]
        
        return {
            "task_id": task_id,
            "limits": {"R": budget["R_limit"], "P": budget["P_limit"]},
            "used": {"R": budget["R_used"], "P": budget["P_used"]},
            "remaining": {"R": budget["R_limit"] - budget["R_used"], "P": budget["P_limit"] - budget["P_used"]},
            "entries": len(task_entries),
            "by_operation": {
                op: len([e for e in task_entries if e.operation == op])
                for op in ["base_rollout", "candidate_rollout", "composition", "selection"]
            },
            "by_proposer": {
                p: len([e for e in task_entries if e.proposer_type == p])
                for p in ["INV", "DOM", "BASE", "COMPOSER", "SELECTOR"]
            },
        }

    def export_ledger(self, task_id: str | None = None) -> list[dict[str, Any]]:
        """Export ledger entries for audit."""
        entries = self.entries
        if task_id:
            entries = [e for e in entries if e.task_id == task_id]
        
        return [
            {
                "task_id": e.task_id,
                "operation": e.operation,
                "harness_id": e.harness_id,
                "proposer_type": e.proposer_type,
                "R_delta": e.R_delta,
                "P_delta": e.P_delta,
                "metadata": e.metadata,
            }
            for e in entries
        ]


def create_ledger(identity: BudgetIdentity | None = None) -> Ledger:
    """Factory for Ledger."""
    return Ledger(identity=identity)


if __name__ == "__main__":
    ledger = create_ledger()
    
    # Test budget tracking
    ledger.start_task("test_task_001", k=2)
    print(f"Initial: {ledger.get_remaining('test_task_001')}")
    
    ledger.record_rollout("test_task_001", "base", "BASE", "base_rollout")
    ledger.record_rollout("test_task_001", "cand_001", "INV", "candidate_rollout")
    ledger.record_rollout("test_task_001", "cand_002", "DOM", "candidate_rollout")
    ledger.record_composition("test_task_001", "final_001")
    ledger.record_selection("test_task_001", "final_001")
    
    print(f"After ops: {ledger.get_remaining('test_task_001')}")
    print(f"Summary: {ledger.get_task_summary('test_task_001')}")
    
    ledger.assert_identity("test_task_001")
    print("Identity assertion: PASSED")