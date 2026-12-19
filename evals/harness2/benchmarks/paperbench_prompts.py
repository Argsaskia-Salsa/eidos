"""
PaperBench BenchPrompts for CA — Harness² benchmark prompt definitions.

Defines work, inv_levers, dom_levers, yardstick, deliverable_word, domain_guidance,
and TTS surface head descriptions for INV/DOM proposers.
"""

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class BenchPrompts:
    """
    Benchmark-specific prompts for Harness² proposers.
    
    Mirrors Harness²'s BenchPrompts structure.
    """
    # Task description
    work: str
    
    # What the INV proposer can edit (levers)
    inv_levers: list[str]
    
    # What the DOM proposer can edit (levers)
    dom_levers: list[str]
    
    # Evaluation yardstick (for Selector)
    yardstick: str
    
    # Deliverable word (what we're selecting over)
    deliverable_word: str
    
    # Domain-specific guidance
    domain_guidance: str = ""
    
    # TTS surface descriptions
    surface_head_inv: str = ""
    surface_head_dom: str = ""


# PaperBench-specific BenchPrompts for CA
PAPERBENCH_PROMPTS = BenchPrompts(
    work=(
        "Improve the Coupling Architecture autonomous agent's performance on PaperBench tasks. "
        "PaperBench evaluates AI agents on replicating ML paper results (9 tasks: arch_001-007, int_001-002). "
        "The agent uses a 6-phase tick loop (PERCEIVE→DESIRE→AGENDA→DECIDE/ACT→PERSIST→DREAM) "
        "with ThreeFilter governance, StateVector persistence, Hindsight memory, and bicameral voices."
    ),
    inv_levers=[
        "tool_use_patterns",      # How the agent invokes MCP tools (reflexd, f3_control, bodyctl)
        "completion_heuristics",  # When to consider a task/goal complete
        "procedure_templates",    # Standard procedures for common task types
        "three_filter_thresholds", # Carroll/Sheckley measurable criteria thresholds
        "budget_allocation",      # Token/time budget distribution across tick phases
        "agenda_prioritization",  # Priority formula weights (deadline, intensity, coupling, feasibility, user_value)
    ],
    dom_levers=[
        "ml_replication_knowledge",    # Practitioner knowledge for ML paper replication
        "experiment_design_patterns",  # How to design replication experiments
        "artifact_contracts",          # Expected outputs: models, metrics, logs, configs
        "debugging_heuristics",        # Domain-specific debugging for ML training
        "evaluation_protocols",        # How to validate replication fidelity
        "compute_resource_management", # GPU/memory management for training runs
    ],
    yardstick=(
        "Coverage → Correctness → Fidelity → Internal Consistency → Operational Fitness → Finish. "
        "Length and polish are not merits. Blind selection over deliverables (not harnesses)."
    ),
    deliverable_word="replication_artifact",
    domain_guidance=(
        "PaperBench tasks require: (1) Understanding paper methodology, "
        "(2) Setting up experiment environment, (3) Running training/evaluation, "
        "(4) Comparing metrics to paper claims, (5) Producing reproducible artifacts. "
        "The agent must balance exploration (reading paper/code) with execution (running experiments)."
    ),
    surface_head_inv=(
        "INV PROPOSER: You edit INVARIANT components — how the agent WORKS universally. "
        "Focus: tool invocation patterns, completion criteria, procedural templates, "
        "governance thresholds, budget rules, prioritization formulas. "
        "These apply to ANY task domain."
    ),
    surface_head_dom=(
        "DOM PROPOSER: You edit DOMAIN components — what the agent KNOWS for PaperBench. "
        "Focus: ML replication knowledge, experiment design, artifact specifications, "
        "debugging heuristics, evaluation protocols, resource management. "
        "These are SPECIFIC to ML paper replication."
    ),
)


def get_paperbench_prompts() -> BenchPrompts:
    """Get PaperBench prompts."""
    return PAPERBENCH_PROMPTS


if __name__ == "__main__":
    prompts = get_paperbench_prompts()
    print(f"Work: {prompts.work[:100]}...")
    print(f"INV Levers ({len(prompts.inv_levers)}): {prompts.inv_levers}")
    print(f"DOM Levers ({len(prompts.dom_levers)}): {prompts.dom_levers}")
    print(f"Deliverable: {prompts.deliverable_word}")