#!/usr/bin/env python3
"""
TTS Prompt Pack for Coupling Architecture — Harness² Task-Tool-Surface format.

Implements Google's Harness² TTS (Task-Tool-Surface) prompt pack format
adapted for Coupling Architecture's 8-component surface (c1..c8).

TTS separates:
- INV (Invariant): How the agent WORKS universally — tool use, completion, procedure
- DOM (Domain): What the agent KNOWS for specific domain — practitioner knowledge, artifact contracts
"""

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class SurfaceHead:
    """Surface head description for a single component."""
    component_key: str          # c1..c8
    component_name: str         # human-readable name
    inv_description: str        # INV: how agent works for this component
    dom_description: str        # DOM: what agent knows for this component
    inv_levers: list[str]       # INV levers for this component
    dom_levers: list[str]       # DOM levers for this component


# ============================================================================
# CA Surface Component Definitions (c1..c8)
# ============================================================================

# c1: system_prompt — Autonomous tick phases, SOUL.md voice contracts
C1_SYSTEM_PROMPT = SurfaceHead(
    component_key="c1",
    component_name="system_prompt",
    inv_description=(
        "Core autonomous tick loop phases: PERCEIVE → DESIRE → AGENDA → DECIDE/ACT → PERSIST → DREAM. "
        "SOUL.md voice identity contracts for Tatsuya (Strategic_A_W), Miyuki (Ethical_A_O), Erika (Tactical_A_W). "
        "Tick phase orchestration, phase transitions, phase-specific invariants."
    ),
    dom_description=(
        "Domain-specific prompt engineering: how to frame tasks for PaperBench replication, "
        "how to decompose ML paper replication into executable steps, "
        "domain-specific phase customizations (e.g., extended DESIRE for experiment design)."
    ),
    inv_levers=[
        "tick_phase_templates",
        "voice_contract_templates",
        "phase_transition_rules",
        "phase_invariant_assertions",
        "soul_md_voice_definitions",
    ],
    dom_levers=[
        "paperbench_task_decomposition_prompts",
        "ml_replication_phase_guides",
        "domain_specific_phase_extensions",
        "experiment_design_prompt_templates",
    ],
)

# c2: guardrails — Safety validation, EffectGateway, ThreeFilter, safety bounds
C2_GUARDRAILS = SurfaceHead(
    component_key="c2",
    component_name="guardrails",
    inv_description=(
        "Universal safety governance: ThreeFilter (Carroll → Sheckley-1 → Sheckley-2), "
        "EffectGateway policy contracts, approval queue, audit log, fail-closed behavior. "
        "Safety bounds: pitch 5..85, yaw -90..90, speed 10..200, rate_limit 3/s. "
        "Grader leak tripwire: assert_no_grader_verdicts on both context AND harness trees."
    ),
    dom_description=(
        "Domain-specific safety policies: ML training resource limits (GPU memory, compute budget), "
        "experiment safety constraints (gradient clipping thresholds, NaN detection), "
        "artifact validation rules (model checkpoint integrity, metric sanity checks), "
        "PaperBench-specific safety bounds (training time limits, resource quotas)."
    ),
    inv_levers=[
        "three_filter_thresholds",
        "safety_bound_templates",
        "approval_queue_policies",
        "audit_log_formats",
        "grader_leak_tripwire_config",
        "fail_closed_behaviors",
    ],
    dom_levers=[
        "ml_training_safety_policies",
        "experiment_resource_limits",
        "artifact_validation_rules",
        "paperbench_safety_bounds",
        "gradient_clipping_thresholds",
    ],
)

# c3: memory — StateVector, Hindsight, future-letters, temporal store
C3_MEMORY = SurfaceHead(
    component_key="c3",
    component_name="memory",
    inv_description=(
        "Universal memory architecture: StateVector (atomic persistence, watermarks, schema v3), "
        "Hindsight bank (hermes, ~14.9k units, SCORE_NORM_SCALE=1.5, recall/retain), "
        "future-letters (scheduled delivery, cron heartbeat), temporal store. "
        "Atomic persistence, watermarks, schema migration."
    ),
    dom_description=(
        "Domain knowledge representation: ML paper methodology storage, "
        "experiment result caching, hyperparameter history, "
        "model checkpoint metadata, metric trajectory storage, "
        "PaperBench-specific memory schemas (replication artifacts, metric trajectories)."
    ),
    inv_levers=[
        "state_vector_schema_migrations",
        "hindsight_recall_strategies",
        "future_letters_scheduling",
        "watermark_management",
        "atomic_persistence_patterns",
    ],
    dom_levers=[
        "ml_methodology_storage_schemas",
        "experiment_result_caching",
        "hyperparameter_history_format",
        "model_checkpoint_metadata",
        "paperbench_artifact_schemas",
    ],
)

# c4: skills — Reflex scripts, hot-reload via reflexd
C4_SKILLS = SurfaceHead(
    component_key="c4",
    component_name="skills",
    inv_description=(
        "Universal skill architecture: Reflex scripts in ~/.stackchan/reflexes/, "
        "skill validation lessons, hot-reload via reflexd (port 8770). "
        "Hooks: on_event, register, wait_for, reflex.call/sleep/emit. "
        "SDK: reflexd/sdk.py, examples in ~/.stackchan/reflexes/examples/."
    ),
    dom_description=(
        "Domain-specific reflex skills: ML training monitoring reflexes, "
        "experiment automation skills, artifact generation reflexes, "
        "PaperBench-specific skills (replication validation, metric comparison)."
    ),
    inv_levers=[
        "reflex_pattern_templates",
        "hot_reload_configs",
        "hook_signature_definitions",
        "sdk_api_patterns",
        "skill_validation_lessons",
    ],
    dom_levers=[
        "ml_training_monitoring_reflexes",
        "experiment_automation_skills",
        "artifact_generation_reflexes",
        "paperbench_validation_skills",
        "metric_comparison_reflexes",
    ],
)

# c5: tool_guidance — MCP tools (reflexd, f3_control, bodyctl), tool registry
C5_TOOL_GUIDANCE = SurfaceHead(
    component_key="c5",
    component_name="tool_guidance",
    inv_description=(
        "Universal tool architecture: MCP tool definitions and guidance for reflexd (port 8770), "
        "f3_control, bodyctl, Hermes tool executor. "
        "MCP servers: reflexd:8770, gateway:8767, standalone:18771. "
        "Tool categories: reflex, body, simulation, voice. Rate limits: 3/s reflexd, 10/s gateway."
    ),
    dom_description=(
        "Domain-specific tool usage: ML training toolchains (PyTorch, wandb, tensorboard), "
        "experiment orchestration tools, artifact management tools, "
        "PaperBench-specific tool configurations (replication validation, metric extraction)."
    ),
    inv_levers=[
        "mcp_tool_schema_definitions",
        "tool_invocation_patterns",
        "rate_limit_configs",
        "tool_category_definitions",
        "registry_management_patterns",
    ],
    dom_levers=[
        "ml_training_toolchain_configs",
        "experiment_orchestration_tools",
        "artifact_management_tools",
        "paperbench_tool_configs",
        "metric_extraction_tools",
    ],
)

# c6: scripts — Operational scripts (cron, daemon, bodyctl)
C6_SCRIPTS = SurfaceHead(
    component_key="c6",
    component_name="scripts",
    inv_description=(
        "Universal operational scripts: coupling_tick.py (cron), dream_cron.py, "
        "bodyctl.py, daemon.py, deliver_cron.py, full_cycle_test.py. "
        "Cron schedule in systemd/, entry points: __main__.py, coupling_tick.py. "
        "Test commands: make test, make eval-paperbench."
    ),
    dom_description=(
        "Domain-specific operational scripts: ML training launch scripts, "
        "experiment orchestration scripts, replication validation pipelines, "
        "PaperBench-specific cron jobs (daily replication runs, metric collection)."
    ),
    inv_levers=[
        "cron_schedule_templates",
        "daemon_lifecycle_patterns",
        "script_entry_point_templates",
        "test_command_definitions",
        "systemd_service_templates",
    ],
    dom_levers=[
        "ml_training_launch_scripts",
        "experiment_orchestration_pipelines",
        "replication_validation_pipelines",
        "paperbench_cron_jobs",
        "metric_collection_scripts",
    ],
)

# c7: subagents — Bicameral-agent voices (Tatsuya/Miyuki/Erika), VoiceDeliberation
C7_SUBAGENTS = SurfaceHead(
    component_key="c7",
    component_name="subagents",
    inv_description=(
        "Universal multi-agent architecture: Bicameral-agent voices — "
        "Tatsuya (Strategic_A_W), Miyuki (Ethical_A_O), Erika (Tactical_A_W). "
        "VoiceDeliberation: 3 rounds + arbiter, kill-switch (default off), EffectGateway integration. "
        "PRERS dimensions: 11, drift_threshold: 0.05. Voice contracts in SOUL.md."
    ),
    dom_description=(
        "Domain-specific agent voices: ML researcher voice (experiment design), "
        "ML engineer voice (training optimization), ML validator voice (replication fidelity). "
        "PaperBench-specific deliberation protocols (replication strategy debates)."
    ),
    inv_levers=[
        "voice_contract_templates",
        "deliberation_protocol_definitions",
        "arbiter_logic_templates",
        "kill_switch_configs",
        "prers_dimension_mappings",
    ],
    dom_levers=[
        "ml_researcher_voice_definition",
        "ml_engineer_voice_definition",
        "ml_validator_voice_definition",
        "paperbench_deliberation_protocols",
        "replication_strategy_debate_templates",
    ],
)

# c8: plugins/hooks — Hermes skills, cron jobs, agent_channel hooks
C8_PLUGINS = SurfaceHead(
    component_key="c8",
    component_name="plugins",
    inv_description=(
        "Universal plugin architecture: Hermes skills (~/.hermes/skills/), "
        "cron jobs (systemd/), agent_channel hooks (port 8769 HTTP+SSE), "
        "body_bridge plugin (post_gateway_admission, post_llm_call hooks). "
        "Skill dir: ~/.hermes/skills/, plugin dir: ~/.hermes/plugins/."
    ),
    dom_description=(
        "Domain-specific plugins: ML training monitoring skills, "
        "experiment tracking plugins, artifact management hooks, "
        "PaperBench-specific integrations (wandb, tensorboard, MLflow)."
    ),
    inv_levers=[
        "skill_registration_patterns",
        "cron_job_templates",
        "hook_signature_definitions",
        "plugin_lifecycle_management",
        "agent_channel_protocols",
    ],
    dom_levers=[
        "ml_training_monitoring_plugins",
        "experiment_tracking_integrations",
        "artifact_management_hooks",
        "paperbench_mlflow_integration",
        "wandb_tensorboard_plugins",
    ],
)

# ============================================================================
# All Surface Heads Collection
# ============================================================================

ALL_SURFACE_HEADS = [
    C1_SYSTEM_PROMPT,
    C2_GUARDRAILS,
    C3_MEMORY,
    C4_SKILLS,
    C5_TOOL_GUIDANCE,
    C6_SCRIPTS,
    C7_SUBAGENTS,
    C8_PLUGINS,
]

SURFACE_HEADS_BY_KEY = {head.component_key: head for head in ALL_SURFACE_HEADS}


# ============================================================================
# TTS Pack Definitions
# ============================================================================

_TTS_INV = {
    "surface": "invariant",
    "description": (
        "INV PROPOSER: You edit INVARIANT components — how the agent WORKS universally. "
        "Focus: tool invocation patterns, completion criteria, procedural templates, "
        "governance thresholds, budget rules, prioritization formulas. "
        "These apply to ANY task domain."
    ),
    "surface_heads": {
        head.component_key: head.inv_description
        for head in ALL_SURFACE_HEADS
    },
    "levers": {
        head.component_key: head.inv_levers
        for head in ALL_SURFACE_HEADS
    },
}

_TTS_DOM = {
    "surface": "domain",
    "description": (
        "DOM PROPOSER: You edit DOMAIN components — what the agent KNOWS for the specific task domain. "
        "Focus: practitioner knowledge, artifact contracts, domain heuristics, "
        "evaluation protocols, resource management. "
        "These are SPECIFIC to the task domain (e.g., ML paper replication)."
    ),
    "surface_heads": {
        head.component_key: head.dom_description
        for head in ALL_SURFACE_HEADS
    },
    "levers": {
        head.component_key: head.dom_levers
        for head in ALL_SURFACE_HEADS
    },
}

# Component metadata for TTS
_TTS_SURFACE_HEADS = {
    head.component_key: {
        "name": head.component_name,
        "inv": head.inv_description,
        "dom": head.dom_description,
        "inv_levers": head.inv_levers,
        "dom_levers": head.dom_levers,
    }
    for head in ALL_SURFACE_HEADS
}


# ============================================================================
# TTS Prompt Builders
# ============================================================================

def _build_output_format_and_constraints(component_key: str) -> list[str]:
    """Build output format section with constraints for a component."""
    scope_map = {
        "c1": "system_prompt configs, SOUL.md",
        "c2": "guardrails configs, safety bounds",
        "c3": "memory configs, StateVector, Hindsight",
        "c4": "~/.stackchan/reflexes/, skills/",
        "c5": "MCP tool configs, tool registry",
        "c6": "operational scripts (cron, daemon, bodyctl)",
        "c7": "voice contracts in SOUL.md, deliberation protocols",
        "c8": "Hermes skills, cron jobs, agent_channel hooks",
    }
    scope = scope_map.get(component_key, "component configs")

    return [
        "\n## Output Format:",
        "Provide 1-3 harness edits as unified diffs:",
        "```",
        "EDIT 1:",
        "FILE_PATH: path/to/file.py",
        "DIFF:",
        "--- a/path/to/file.py",
        "+++ b/path/to/file.py",
        "@@ -10,7 +10,7 @@",
        "- old_code",
        "+ new_code",
        "RATIONALE: ...",
        "EVIDENCE: {...}",
        "SUCCESS_CRITERIA: [\"measurable criterion 1\", \"measurable criterion 2\"]",
        "```",
        "",
        "CRITICAL CONSTRAINTS:",
        f"- Only edit files within the component scope ({scope})",
        "- Do NOT create new files outside component scope",
        "- Each edit MUST include SUCCESS_CRITERIA with measurable, testable conditions",
        "- EVIDENCE must be a valid JSON object with supporting data",
    ]


def build_inv_prompt(
    task_id: str,
    component_key: str,
    context: dict[str, Any],
    current_harness: dict[str, Any] | None,
    experience_lessons: list[str] | None,
) -> str:
    """Build INV proposer prompt using TTS format."""
    head = SURFACE_HEADS_BY_KEY[component_key]

    parts = [
        _TTS_INV["description"],
        f"\n## Task: {task_id}",
        f"\n## Component: {head.component_key} ({head.component_name})",
        head.inv_description,
        f"\n## Your Levers:",
    ]

    for lever in head.inv_levers:
        parts.append(f"- {lever}")

    if current_harness:
        parts.append(f"\n## Current Harness State:")
        parts.append(str(current_harness))

    if context:
        parts.append(f"\n## Context:")
        parts.append(str(context))

    if experience_lessons:
        parts.append(f"\n## Experience Lessons:")
        for lesson in experience_lessons:
            parts.append(f"- {lesson}")

    parts.extend(_build_output_format_and_constraints(component_key))

    return "\n".join(parts)


def build_dom_prompt(
    task_id: str,
    component_key: str,
    context: dict[str, Any],
    current_harness: dict[str, Any] | None,
    experience_lessons: list[str] | None,
) -> str:
    """Build DOM proposer prompt using TTS format."""
    head = SURFACE_HEADS_BY_KEY[component_key]

    parts = [
        _TTS_DOM["description"],
        f"\n## Task: {task_id}",
        f"\n## Component: {head.component_key} ({head.component_name})",
        head.dom_description,
        f"\n## Your Levers:",
    ]

    for lever in head.dom_levers:
        parts.append(f"- {lever}")

    if current_harness:
        parts.append(f"\n## Current Harness State:")
        parts.append(str(current_harness))

    if context:
        parts.append(f"\n## Context:")
        parts.append(str(context))

    if experience_lessons:
        parts.append(f"\n## Experience Lessons:")
        for lesson in experience_lessons:
            parts.append(f"- {lesson}")

    parts.extend(_build_output_format_and_constraints(component_key))

    return "\n".join(parts)


def get_surface_head(component_key: str) -> SurfaceHead | None:
    """Get surface head by component key."""
    return SURFACE_HEADS_BY_KEY.get(component_key)


def get_all_surface_heads() -> list[SurfaceHead]:
    """Get all surface heads."""
    return ALL_SURFACE_HEADS


def get_tts_inv() -> dict[str, Any]:
    """Get INV TTS pack."""
    return _TTS_INV


def get_tts_dom() -> dict[str, Any]:
    """Get DOM TTS pack."""
    return _TTS_DOM


def get_tts_surface_heads() -> dict[str, Any]:
    """Get TTS surface heads metadata."""
    return _TTS_SURFACE_HEADS


if __name__ == "__main__":
    # Demo
    print("=== TTS INV Pack ===")
    print(_TTS_INV["description"][:200])
    print(f"\nComponents: {list(_TTS_INV['surface_heads'].keys())}")
    print(f"\nINV Levers for c4: {_TTS_INV['levers']['c4']}")

    print("\n=== TTS DOM Pack ===")
    print(_TTS_DOM["description"][:200])
    print(f"\nDOM Levers for c4: {_TTS_DOM['levers']['c4']}")

    print("\n=== Surface Heads ===")
    for head in ALL_SURFACE_HEADS:
        print(f"  {head.component_key}: {head.component_name}")
        print(f"    INV: {head.inv_description[:80]}...")
        print(f"    DOM: {head.dom_description[:80]}...")