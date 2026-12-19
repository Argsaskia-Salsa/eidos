"""
SurfaceSpec for Coupling Architecture — Harness² Component Surface (c1..c8).

Maps Harness²'s 8 editable component categories to CA's actual architecture.
Each component defines: file paths, editability, cost model, validation rules.
"""

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class EditCost(Enum):
    """Cost model for component edits (always-on = expensive, on-demand = cheap)."""
    ALWAYS_ON = "always_on"      # Loaded every tick — high validation cost
    ON_DEMAND = "on_demand"      # Loaded when needed — lower validation cost


class ValidationLevel(Enum):
    """Validation strictness for component edits."""
    STRICT = "strict"      # Full ThreeFilter + probe rollout required
    STANDARD = "standard"  # ThreeFilter only
    LIGHT = "light"        # Schema validation only


@dataclass(frozen=True)
class SurfaceComponent:
    """
    Single editable component in CA's harness surface.

    Attributes:
        key: Harness² component key (c1..c8)
        name: Human-readable name
        description: What this component controls
        file_paths: Paths to files implementing this component (relative to appropriate root)
        edit_cost: ALWAYS_ON (expensive validation) or ON_DEMAND (cheaper)
        validation: Validation level for proposed edits
        schema_hints: Optional JSON schema hints for LLM proposer
        depends_on: Other component keys this component depends on
        tags: Searchable tags for experience library indexing
    """
    key: str
    name: str
    description: str
    file_paths: tuple[str, ...]
    edit_cost: EditCost = EditCost.ON_DEMAND
    validation: ValidationLevel = ValidationLevel.STANDARD
    schema_hints: dict[str, Any] = field(default_factory=dict)
    depends_on: tuple[str, ...] = field(default_factory=tuple)
    tags: tuple[str, ...] = field(default_factory=tuple)

    def resolve_paths(self, project_root: Path, coupling_body_root: Path, hermes_root: Path) -> list[Path]:
        """Resolve file paths relative to the appropriate project root."""
        resolved = []
        home_dir = Path.home()
        for p in self.file_paths:
            # Expand ~ to home directory
            if str(p).startswith("~"):
                path = home_dir / p[2:]
                if path.exists():
                    resolved.append(path)
                    continue
                # Still add for visibility even if not found
                resolved.append(path)
                continue

            # Try each root in order
            for root in (project_root, coupling_body_root, hermes_root):
                path = root / p
                if path.exists():
                    resolved.append(path)
                    break
            else:
                # Path not found in any root — still add for visibility
                resolved.append(project_root / p)
        return resolved

    def is_always_on(self) -> bool:
        return self.edit_cost == EditCost.ALWAYS_ON


# ============================================================================
# Project roots
# ============================================================================

PROJECT_ROOT = Path("/home/erika/projects/coupling-architecture")
COUPLING_BODY_ROOT = Path("/home/erika/projects/coupling-body")
HERMES_ROOT = Path("/home/erika/.hermes")


# ============================================================================
# CA_SURFACE — Coupling Architecture's 8-component harness surface
# ============================================================================

CA_SURFACE_COMPONENTS = (
    # c1: system_prompt — Core autonomous loop phases, SOUL.md voice contracts
    SurfaceComponent(
        key="c1",
        name="system_prompt",
        description="Autonomous tick phases (PERCEIVE→DESIRE→AGENDA→DECIDE/ACT→PERSIST→DREAM) and SOUL.md voice identity contracts",
        file_paths=(
            "src/coupling_architecture/autonomous_loop.py",
            "src/coupling_architecture/autonomy.py",
            "SOUL.md",
            "src/coupling_architecture/voice_identity.py",
            "src/coupling_architecture/voice_protocol.py",
        ),
        edit_cost=EditCost.ALWAYS_ON,
        validation=ValidationLevel.STRICT,
        schema_hints={
            "tick_phases": ["PERCEIVE", "DESIRE", "AGENDA", "DECIDE", "ACT", "PERSIST", "DREAM"],
            "voice_contracts": ["Tatsuya", "Miyuki", "Erika"],
            "critical_constants": "autonomous_constants.py",
        },
        depends_on=("c2", "c3"),
        tags=("core", "tick", "voice", "identity"),
    ),

    # c2: guardrails — Safety validator, EffectGateway contracts, ThreeFilter
    SurfaceComponent(
        key="c2",
        name="guardrails",
        description="Safety validation, EffectGateway policy contracts, ThreeFilter governance (Carroll→Sheckley-1→Sheckley-2)",
        file_paths=(
            "src/coupling_architecture/effect_gateway.py",
            "src/coupling_architecture/governance/three_filter.py",
            "src/coupling_architecture/governance/component_contract.py",
            "src/coupling_architecture/governance/invariants.py",
            "src/coupling_architecture/safety_monitor.py",
            "src/coupling_architecture/ethics_gate.py",
        ),
        edit_cost=EditCost.ALWAYS_ON,
        validation=ValidationLevel.STRICT,
        schema_hints={
            "three_filter_stages": ["Carroll", "Sheckley-1", "Sheckley-2"],
            "effect_gateway": ["policy_validation", "approval_queue", "audit_log", "fail_closed"],
            "safety_bounds": ["pitch: 5..85", "yaw: -90..90", "speed: 10..200", "rate_limit: 3/s"],
        },
        depends_on=(),
        tags=("safety", "governance", "validation", "critical"),
    ),

    # c3: memory — StateVector, Hindsight, future-letters, temporal store
    SurfaceComponent(
        key="c3",
        name="memory",
        description="StateVector (atomic persistence, watermarks, schema v3), Hindsight bank (hermes, ~14.9k units), future-letters, temporal store",
        file_paths=(
            "src/coupling_architecture/state_vector.py",
            "src/coupling_architecture/hindsight_integration.py",
            "src/coupling_architecture/future_letters_notes.py",
            "src/coupling_architecture/future_letters_scheduler.py",
            "src/coupling_architecture/temporal_store.py",
            "src/coupling_architecture/teleological_persistence.py",
        ),
        edit_cost=EditCost.ALWAYS_ON,
        validation=ValidationLevel.STANDARD,
        schema_hints={
            "state_vector": ["atomic_persistence", "watermarks", "schema_migration", "schema_v3"],
            "hindsight": ["bank_hermes", "score_norm_scale_1_5", "recall_retain"],
            "future_letters": ["scheduled_delivery", "cron_heartbeat"],
        },
        depends_on=("c2",),
        tags=("persistence", "recall", "long_term", "state"),
    ),

    # c4: skills — Reflex scripts (~/.stackchan/reflexes/), skill validation
    SurfaceComponent(
        key="c4",
        name="skills",
        description="Reflex scripts in ~/.stackchan/reflexes/, skill validation lessons, hot-reload via reflexd",
        file_paths=(
            "~/.stackchan/reflexes/",
            "src/coupling_architecture/skill_validate_lesson.py",
        ),
        edit_cost=EditCost.ON_DEMAND,
        validation=ValidationLevel.STANDARD,
        schema_hints={
            "reflex_dir": "~/.stackchan/reflexes/",
            "examples_dir": "~/.stackchan/reflexes/examples/",
            "hooks": ["on_event", "register", "wait_for", "reflex.call", "reflex.sleep", "reflex.emit"],
            "sdk": "reflexd/sdk.py",
        },
        depends_on=("c2", "c6"),
        tags=("reflex", "hot_reload", "embodiment", "skills"),
    ),

    # c5: tool_guidance — MCP tools (reflexd, f3_control, bodyctl), tool registry
    SurfaceComponent(
        key="c5",
        name="tool_guidance",
        description="MCP tool definitions and guidance: reflexd (port 8770), f3_control, bodyctl, Hermes tool executor",
        file_paths=(
            "src/coupling_architecture/tool_registry.py",
            "src/coupling_architecture/hermes_tool_executor.py",
            "reflexd/reflexd.yaml",
            "reflexd/sdk.py",
        ),
        edit_cost=EditCost.ON_DEMAND,
        validation=ValidationLevel.STANDARD,
        schema_hints={
            "mcp_servers": ["reflexd:8770", "gateway:8767", "standalone:18771"],
            "tool_categories": ["reflex", "body", "simulation", "voice"],
            "rate_limits": "3/s reflexd, 10/s gateway",
        },
        depends_on=("c2", "c4"),
        tags=("mcp", "tools", "api", "integration"),
    ),

    # c6: scripts — coupling_tick.py, dream_cron.py, bodyctl.py, daemon.py
    SurfaceComponent(
        key="c6",
        name="scripts",
        description="Operational scripts: coupling_tick.py (cron), dream_cron.py, bodyctl.py, daemon.py, deliver_cron.py",
        file_paths=(
            "coupling_tick.py",
            "dream_cron.py",
            "tools/bodyctl.py",
            "src/coupling_architecture/daemon.py",
            "deliver_cron.py",
            "full_cycle_test.py",
        ),
        edit_cost=EditCost.ON_DEMAND,
        validation=ValidationLevel.LIGHT,
        schema_hints={
            "cron_schedule": "crontab entries in systemd/",
            "entry_points": ["__main__.py", "coupling_tick.py"],
            "test_commands": ["make test", "make eval-paperbench"],
        },
        depends_on=("c1", "c3"),
        tags=("operations", "cron", "daemon", "scripts"),
    ),

    # c7: subagents — bicameral-agent (Tatsuya/Miyuki/Erika), voice deliberation
    SurfaceComponent(
        key="c7",
        name="subagents",
        description="Bicameral-agent voices: Tatsuya (Strategic_A_W), Miyuki (Ethical_A_O), Erika (Tactical_A_W). VoiceDeliberation 3-round + arbiter.",
        file_paths=(
            "src/coupling_architecture/voice_deliberation.py",
            "src/coupling_architecture/voice_identity.py",
            "src/coupling_architecture/voice_protocol.py",
            "src/coupling_architecture/voice_safety_check.py",
        ),
        edit_cost=EditCost.ON_DEMAND,
        validation=ValidationLevel.STANDARD,
        schema_hints={
            "voices": ["Tatsuya", "Miyuki", "Erika"],
            "deliberation": ["3_rounds", "arbiter", "kill_switch"],
            "prers_dimensions": 11,
            "drift_threshold": 0.05,
        },
        depends_on=("c1", "c2"),
        tags=("bicameral", "voices", "deliberation", "multi_agent"),
    ),

    # c8: plugins/hooks — Hermes skills, cron jobs, agent_channel hooks
    SurfaceComponent(
        key="c8",
        name="plugins",
        description="Hermes skills (~/.hermes/skills/), cron jobs (systemd/), agent_channel hooks (port 8769), body_bridge plugin",
        file_paths=(
            "~/.hermes/skills/",
            "~/.hermes/plugins/body_bridge/",
            "systemd/",
            "cron_health_monitor.py",
        ),
        edit_cost=EditCost.ON_DEMAND,
        validation=ValidationLevel.LIGHT,
        schema_hints={
            "skill_dir": "~/.hermes/skills/",
            "plugin_dir": "~/.hermes/plugins/",
            "agent_channel": "port 8769 (HTTP+SSE)",
            "hooks": ["post_gateway_admission", "post_llm_call"],
        },
        depends_on=("c5", "c6"),
        tags=("hermes", "plugins", "cron", "hooks", "extensibility"),
    ),
)


@dataclass(frozen=True)
class HarnessSurface:
    """
    Complete harness surface specification for Coupling Architecture.

    Provides lookup, validation, and path resolution for all 8 components.
    """
    components: tuple[SurfaceComponent, ...] = CA_SURFACE_COMPONENTS
    project_root: Path = PROJECT_ROOT
    coupling_body_root: Path = COUPLING_BODY_ROOT
    hermes_root: Path = HERMES_ROOT

    def __post_init__(self):
        # Validate all component keys are unique and sequential c1..c8
        keys = [c.key for c in self.components]
        expected = [f"c{i}" for i in range(1, 9)]
        if keys != expected:
            raise ValueError(f"Component keys must be {expected}, got {keys}")

    def get(self, key: str) -> SurfaceComponent | None:
        """Get component by key (c1..c8)."""
        for c in self.components:
            if c.key == key:
                return c
        return None

    def get_by_name(self, name: str) -> SurfaceComponent | None:
        """Get component by name."""
        for c in self.components:
            if c.name == name:
                return c
        return None

    def always_on_components(self) -> list[SurfaceComponent]:
        """Components that are loaded every tick (expensive to validate)."""
        return [c for c in self.components if c.is_always_on()]

    def on_demand_components(self) -> list[SurfaceComponent]:
        """Components loaded on demand (cheaper to validate)."""
        return [c for c in self.components if not c.is_always_on()]

    def resolve_all_paths(self) -> dict[str, list[Path]]:
        """Resolve all file paths for all components across all roots."""
        return {
            c.key: c.resolve_paths(self.project_root, self.coupling_body_root, self.hermes_root)
            for c in self.components
        }

    def validation_order(self) -> list[SurfaceComponent]:
        """
        Components in topological order by dependencies (for validation pipeline).
        """
        visited = set()
        order = []

        def visit(comp: SurfaceComponent):
            if comp.key in visited:
                return
            for dep_key in comp.depends_on:
                dep = self.get(dep_key)
                if dep:
                    visit(dep)
            visited.add(comp.key)
            order.append(comp)

        for c in self.components:
            visit(c)
        return order

    def to_yaml_dict(self) -> dict[str, Any]:
        """Export as YAML-serializable dict for configs/surfaces.yaml."""
        return {
            "coupling_architecture": {
                "name": "coupling_architecture",
                "components": [
                    {
                        "key": c.key,
                        "name": c.name,
                        "description": c.description,
                        "file_paths": list(c.file_paths),
                        "edit_cost": c.edit_cost.value,
                        "validation": c.validation.value,
                        "schema_hints": c.schema_hints,
                        "depends_on": list(c.depends_on),
                        "tags": list(c.tags),
                    }
                    for c in self.components
                ],
            }
        }


# Singleton instance
CA_SURFACE = HarnessSurface()


def get_surface() -> HarnessSurface:
    """Get the CA harness surface singleton."""
    return CA_SURFACE


def validate_surface_integrity() -> list[str]:
    """
    Validate surface integrity: all paths exist, no circular deps, keys sequential.
    Returns list of issues (empty = valid).
    """
    issues = []
    home_dir = Path.home()

    # Check paths exist across all roots
    for c in CA_SURFACE.components:
        for p in c.file_paths:
            found = False
            # Handle ~ paths
            if str(p).startswith("~"):
                if (home_dir / p[2:]).exists():
                    found = True
            else:
                for root in (CA_SURFACE.project_root, CA_SURFACE.coupling_body_root, CA_SURFACE.hermes_root):
                    if (root / p).exists():
                        found = True
                        break
            if not found:
                issues.append(f"[{c.key}] Missing path: {p}")

    # Check circular dependencies (simple check)
    for c in CA_SURFACE.components:
        for dep_key in c.depends_on:
            if dep_key == c.key:
                issues.append(f"[{c.key}] Self-dependency on {dep_key}")

    # Check validation order works
    try:
        CA_SURFACE.validation_order()
    except Exception as e:
        issues.append(f"Validation order failed: {e}")

    return issues


if __name__ == "__main__":
    # Quick validation when run directly
    print("=== CA Harness Surface (c1..c8) ===")
    for c in CA_SURFACE.components:
        print(f"\n{c.key}: {c.name} ({c.edit_cost.value})")
        print(f"  {c.description}")
        print(f"  Files: {len(c.file_paths)} paths")
        print(f"  Validation: {c.validation.value}")
        print(f"  Depends on: {c.depends_on or 'none'}")
        print(f"  Tags: {c.tags}")

    print("\n=== Path Resolution Check ===")
    for c in CA_SURFACE.components:
        paths = c.resolve_paths(CA_SURFACE.project_root, CA_SURFACE.coupling_body_root, CA_SURFACE.hermes_root)
        existing = [str(p) for p in paths if p.exists()]
        missing = [str(p) for p in paths if not p.exists()]
        if existing:
            print(f"  [{c.key}] ✓ {len(existing)} found")
        if missing:
            print(f"  [{c.key}] ✗ {len(missing)} missing: {missing[:3]}{'...' if len(missing) > 3 else ''}")

    print("\n=== Integrity Check ===")
    issues = validate_surface_integrity()
    if issues:
        for issue in issues:
            print(f"  ⚠ {issue}")
    else:
        print("  ✓ All checks passed")

    print(f"\n=== Always-on components: {[c.key for c in CA_SURFACE.always_on_components()]}")
    print(f"=== On-demand components: {[c.key for c in CA_SURFACE.on_demand_components()]}")
    print(f"=== Validation order: {[c.key for c in CA_SURFACE.validation_order()]}")