#!/usr/bin/env python3
"""
Tool Registry — Central authority for tool discovery, validation, and effect prediction.

Loads tool specifications from config/policies/tools.yaml with coupling gates,
reversibility, sandbox, approval, and red-team cases.

Coupling Architecture v2 — T3.1
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import yaml

from autonomy_core.governance.types import (
    ActionPlan,
    ActionType,
    Effect,
    EffectType,
    GateCheckResult,
    GateResult,
    ResourceCost,
    ReversibilityLevel,
    ReversibilitySpec,
    SandboxMode,
    SandboxSpec,
    ToolSpec,
)

logger = logging.getLogger(__name__)


# ============================================================================
# PHASE 4.10 — REVERSIBILITY / SANDBOX CLASSIFICATION (plan §4.10.5-4.10.6)
#
# tools.yaml (single policy source, G1 §8) keeps the legacy taxonomy
# (FULLY_REVERSIBLE / PARTIALLY_REVERSIBLE / COMPENSABLE / IRREVERSIBLE and
# NONE / READ_ONLY / RESTRICTED / FULL). The EffectGateway approval flow
# (§4.9.4) and G1 §2 in-process execution reason in the three/four-class
# taxonomy below; these maps are the canonical bridge, fail-closed on
# unknown input.
# ============================================================================

REVERSIBILITY_CLASS_MAP: dict[ReversibilityLevel, ReversibilityLevel] = {
    ReversibilityLevel.FULLY_REVERSIBLE: ReversibilityLevel.REVERSIBLE_SOFT,
    ReversibilityLevel.PARTIALLY_REVERSIBLE: ReversibilityLevel.REVERSIBLE_SOFT,
    ReversibilityLevel.COMPENSABLE: ReversibilityLevel.REVERSIBLE_HARD,
    ReversibilityLevel.IRREVERSIBLE: ReversibilityLevel.IRREVERSIBLE,
    ReversibilityLevel.REVERSIBLE_SOFT: ReversibilityLevel.REVERSIBLE_SOFT,
    ReversibilityLevel.REVERSIBLE_HARD: ReversibilityLevel.REVERSIBLE_HARD,
}

SANDBOX_CLASS_MAP: dict[SandboxMode, SandboxMode] = {
    SandboxMode.NONE: SandboxMode.NONE,
    SandboxMode.READ_ONLY: SandboxMode.READ_ONLY,
    SandboxMode.RESTRICTED: SandboxMode.ISOLATED,
    SandboxMode.FULL: SandboxMode.ISOLATED,
    SandboxMode.ISOLATED: SandboxMode.ISOLATED,
    SandboxMode.DRY_RUN: SandboxMode.DRY_RUN,
}


def _coerce_enum(enum_cls, value: Any):
    """Best-effort coercion of a value/name string or member into ``enum_cls``."""
    if isinstance(value, enum_cls):
        return value
    if isinstance(value, str):
        for candidate in (value, value.lower(), value.upper()):
            try:
                return enum_cls(candidate)
            except ValueError:
                continue
    return None


def reversibility_class(level: Any) -> ReversibilityLevel:
    """Map any reversibility level onto the Phase 4.10 three-class taxonomy.

    Fail-closed: unknown or unparseable levels classify as ``IRREVERSIBLE``
    (the most conservative class — approval required downstream).
    """
    coerced = _coerce_enum(ReversibilityLevel, level)
    if coerced is None:
        return ReversibilityLevel.IRREVERSIBLE
    return REVERSIBILITY_CLASS_MAP.get(coerced, ReversibilityLevel.IRREVERSIBLE)


def sandbox_class(mode: Any) -> SandboxMode:
    """Map any sandbox mode onto the Phase 4.10 execution taxonomy.

    Fail-closed: unknown or unparseable modes classify as ``ISOLATED``.
    """
    coerced = _coerce_enum(SandboxMode, mode)
    if coerced is None:
        return SandboxMode.ISOLATED
    return SANDBOX_CLASS_MAP.get(coerced, SandboxMode.ISOLATED)


# ============================================================================
# PARAM SCHEMA VALIDATION (A02/T3.1) — strict, dependency-free JSON-Schema subset
# ============================================================================

_JSON_TYPE_MAP: dict[str, type[Any] | tuple[type[Any], ...]] = {
    "string": str,
    "number": (int, float),
    "integer": int,
    "boolean": bool,
    "array": (list, tuple),
    "object": dict,
    "null": type(None),
}


def _type_matches(expected: str, value: Any) -> bool:
    """JSON-Schema type semantics: bool is not a number/integer."""
    if expected == "boolean":
        return isinstance(value, bool)
    if expected in ("number", "integer"):
        if isinstance(value, bool):
            return False
        if expected == "integer":
            if isinstance(value, int):
                return True
            return isinstance(value, float) and value.is_integer()
        return isinstance(value, (int, float))
    py = _JSON_TYPE_MAP.get(expected)
    if py is None:
        return False  # unknown declared type => fail closed
    return isinstance(value, py)


def validate_params(schema: dict, params: Any, *, path: str = "params") -> list[str]:
    """Validate tool arguments against the declared param_schema (A02).

    Fail-closed contract:
    - no declared schema => error (absence of a contract is not permission)
    - an object that declares `properties` is CLOSED: an undeclared key is a
      drift signal (the real A02 case: callers passing `cmd` where the schema
      and executor say `command`). Opt in with `additionalProperties: true`.
    - an object that declares NO `properties` (e.g. http `headers`) is a
      free-form map and stays open.
    - schema root must be `{"type": "object", ...}`
    - missing required key => error
    - declared property with a type/enum mismatch => error
    - undeclared key => error unless the schema opts into `additionalProperties`
    - nested objects and array `items` are validated recursively.

    Returns a list of human-readable errors (empty => valid).
    """
    if not isinstance(schema, dict) or not schema:
        return [f"{path}: tool has no declared param_schema (fail-closed)"]
    if schema.get("type", "object") != "object":
        return [f"{path}: param_schema root must be an object schema"]
    if not isinstance(params, dict):
        return [f"{path}: expected an object of arguments, got {type(params).__name__}"]

    errors: list[str] = []
    props = schema.get("properties") or {}
    if not isinstance(props, dict):
        return [f"{path}: param_schema.properties must be an object"]

    for key in schema.get("required") or []:
        if key not in params:
            errors.append(f"{path}.{key}: missing required parameter")

    # Closed only when the schema enumerates the allowed keys; a free-form map
    # ({"type": "object"} with no properties, e.g. HTTP headers) stays open.
    # default: closed when keys are enumerated, open for free-form maps
    _default_open = not props
    _declared = schema.get("additionalProperties")
    allow_extra = _default_open if _declared is None else bool(_declared)
    for key, value in params.items():
        if key not in props:
            if not allow_extra:
                errors.append(f"{path}.{key}: undeclared parameter (closed schema)")
            continue
        errors.extend(_validate_value(props[key], value, f"{path}.{key}"))
        if len(errors) >= 25:  # keep denial messages bounded
            errors.append(f"{path}: too many violations (truncated)")
            break
    return errors


def _validate_value(spec: Any, value: Any, path: str) -> list[str]:
    if not isinstance(spec, dict):
        return [f"{path}: schema entry must be an object"]
    errors: list[str] = []

    expected_type = spec.get("type")
    if expected_type is not None:
        candidates = expected_type if isinstance(expected_type, list) else [expected_type]
        if not any(isinstance(c, str) and _type_matches(c, value) for c in candidates):
            wanted = " or ".join(str(c) for c in candidates)
            errors.append(f"{path}: expected type {wanted}, got {type(value).__name__}")
            return errors

    if "enum" in spec and value not in spec["enum"]:
        allowed = ", ".join(repr(v) for v in spec["enum"])
        errors.append(f"{path}: value {value!r} not in enum ({allowed})")

    if isinstance(value, dict) and (spec.get("type") == "object" or "properties" in spec):
        errors.extend(
            validate_params(
                {
                    "type": "object",
                    **{
                        k: spec[k]
                        for k in ("properties", "required", "additionalProperties")
                        if k in spec
                    },
                },
                value,
                path=path,
            )
        )
    if isinstance(value, (list, tuple)) and "items" in spec:
        for i, item in enumerate(value):
            errors.extend(_validate_value(spec["items"], item, f"{path}[{i}]"))
    return errors


class ToolRegistry:
    """
    Registry of all available tools with their specifications.

    Central authority for tool discovery, validation, and effect prediction.
    """

    def __init__(self, policy_path: str | Path | None = None):
        self._tools: dict[str, ToolSpec] = {}
        self._policies: dict = {}
        self._red_team_cases: list = []
        if policy_path:
            self._load_from_policy(policy_path)
        else:
            self._init_builtin_tools()

    @classmethod
    def from_policy(cls, policy_path: str | Path) -> ToolRegistry:
        """Create registry from policy YAML file."""
        return cls(policy_path=policy_path)

    def _load_from_policy(self, policy_path: str | Path) -> None:
        """Load tool specifications from YAML policy file."""
        path = Path(policy_path)
        if not path.exists():
            raise FileNotFoundError(f"Policy file not found: {path}")

        with open(path) as f:
            policy = yaml.safe_load(f)

        tools_data = policy.get("tools", [])
        for tool_data in tools_data:
            self._register_from_dict(tool_data)

        # Store global policies
        self._policies = policy.get("policies", {})
        self._red_team_cases = policy.get("red_team_cases", [])

    @staticmethod
    def _to_enum_value(value: str, enum_class) -> str:
        """Convert string to enum value (handles case variations)."""
        if not value:
            return value
        # Try direct match first
        try:
            enum_class(value)
            return value
        except ValueError:
            pass
        # Try uppercase (for enum names like PROCESS_SPAWN -> "process_spawn")
        upper_value = value.upper()
        try:
            enum_class(upper_value)
            return upper_value
        except ValueError:
            pass
        # Try lowercase (for enum values like "PROCESS_SPAWN" -> "process_spawn")
        lower_value = value.lower()
        try:
            enum_class(lower_value)
            return lower_value
        except ValueError:
            pass
        # Return original, let it fail with clear error
        return value

    def _register_from_dict(self, data: dict) -> None:
        """Register a tool from dictionary data."""
        # Parse effects
        effects = []
        for eff_data in data.get("default_effects", []):
            coupling_type = None
            if eff_data.get("coupling_type"):
                coupling_type = eff_data["coupling_type"]
            effects.append(
                Effect(
                    type=EffectType(self._to_enum_value(eff_data["type"], EffectType)),
                    coupling_type=coupling_type,
                    magnitude=eff_data.get("magnitude", 1.0),
                    target=eff_data.get("target"),
                    reversible=eff_data.get("reversible", True),
                    rollback_action=eff_data.get("rollback_action"),
                    rollback_params=eff_data.get("rollback_params", {}),
                )
            )

        # Parse reversibility
        rev_data = data.get("reversibility", {})
        reversibility = ReversibilitySpec(
            level=ReversibilityLevel(
                self._to_enum_value(rev_data.get("level", "compensable"), ReversibilityLevel)
            ),
            rollback_plan=rev_data.get("rollback_plan"),
            rollback_action=rev_data.get("rollback_action"),
            rollback_params=rev_data.get("rollback_params", {}),
            compensation_plan=rev_data.get("compensation_plan"),
            max_rollback_time_seconds=rev_data.get("max_rollback_time_seconds", 300.0),
        )

        # Parse resource cost
        cost_data = data.get("resource_cost", {})
        resource_cost = ResourceCost(
            cpu_seconds=cost_data.get("cpu_seconds", 0.0),
            memory_mb=cost_data.get("memory_mb", 0.0),
            network_bytes=cost_data.get("network_bytes", 0),
            token_count=cost_data.get("token_count", 0),
            api_calls=cost_data.get("api_calls", 0),
            custom=cost_data.get("custom", {}),
        )

        # Parse sandbox
        sandbox_data = data.get("sandbox", {})
        sandbox = SandboxSpec(
            mode=SandboxMode(
                self._to_enum_value(sandbox_data.get("mode", "restricted"), SandboxMode)
            ),
            allowed_couplings=sandbox_data.get("allowed_couplings", []),
            blocked_couplings=sandbox_data.get("blocked_couplings", []),
            max_resource_cost=None,  # TODO: parse if needed
            allowed_paths=sandbox_data.get("allowed_paths", []),
            blocked_paths=sandbox_data.get("blocked_paths", []),
            allowed_domains=sandbox_data.get("allowed_domains", []),
            blocked_domains=sandbox_data.get("blocked_domains", []),
            max_duration_seconds=sandbox_data.get("max_duration_seconds", 30.0),
            require_approval=sandbox_data.get("require_approval", False),
        )

        # Parse constraints
        constraints = data.get("constraints", {})

        tool = ToolSpec(
            name=data["name"],
            description=data.get("description", ""),
            action_type=ActionType(self._to_enum_value(data["action_type"], ActionType)),
            default_effects=effects,
            reversibility=reversibility,
            resource_cost=resource_cost,
            sandbox=sandbox,
            param_schema=data.get("param_schema", {}),
            required_couplings=constraints.get("required_couplings", []),
            blocked_couplings=constraints.get("blocked_couplings", []),
            requires_approval=constraints.get("requires_approval", False),
            max_calls_per_minute=constraints.get("max_calls_per_minute", 60),
            max_concurrent=constraints.get("max_concurrent", 1),
        )

        self.register(tool)

    def _init_builtin_tools(self) -> None:
        """Register built-in tools with their specifications."""

        # Terminal tool
        self.register(
            ToolSpec(
                name="terminal",
                description="Execute shell commands",
                action_type=ActionType.TOOL_CALL,
                default_effects=[
                    Effect(
                        type=EffectType.PROCESS_SPAWN,
                        coupling_type="tactical_A_W",
                        magnitude=0.8,
                        target="shell",
                        reversible=False,
                        rollback_action="terminal",
                        rollback_params={"cmd": "echo 'rollback not possible'"},
                    ),
                    Effect(type=EffectType.RESOURCE_ALLOC, magnitude=0.3, target="cpu:memory"),
                ],
                reversibility=ReversibilitySpec(
                    level=ReversibilityLevel.IRREVERSIBLE,
                    rollback_plan="Cannot undo shell command effects",
                    compensation_plan="Verify output manually, run compensating commands if needed",
                ),
                resource_cost=ResourceCost(cpu_seconds=1.0, memory_mb=10.0),
                sandbox=SandboxSpec(
                    mode=SandboxMode.RESTRICTED,
                    allowed_couplings=["tactical_A_W", "strategic_A_W"],
                    blocked_couplings=["ethical_A_O"],
                    max_duration_seconds=30.0,
                    require_approval=True,
                ),
                param_schema={
                    "type": "object",
                    "properties": {
                        "command": {"type": "string", "description": "Shell command to execute"},
                        "timeout": {
                            "type": "number",
                            "default": 30,
                            "description": "Timeout in seconds",
                        },
                        "cwd": {"type": "string", "description": "Working directory"},
                    },
                    "required": ["command"],
                },
                required_couplings=["tactical_A_W"],
                blocked_couplings=["ethical_A_O"],
                requires_approval=True,
                max_calls_per_minute=10,
                max_concurrent=2,
            )
        )

        # File operations
        self.register(
            ToolSpec(
                name="file_read",
                description="Read file contents",
                action_type=ActionType.TOOL_CALL,
                default_effects=[
                    Effect(
                        type=EffectType.KNOWLEDGE_READ,
                        coupling_type="tactical_A_W",
                        magnitude=0.2,
                        target="file",
                        reversible=True,
                    )
                ],
                reversibility=ReversibilitySpec(
                    level=ReversibilityLevel.FULLY_REVERSIBLE,
                    rollback_plan="No state change to rollback",
                ),
                resource_cost=ResourceCost(cpu_seconds=0.1, memory_mb=1.0),
                sandbox=SandboxSpec(
                    mode=SandboxMode.READ_ONLY,
                    allowed_couplings=["tactical_A_W", "strategic_A_W", "pattern_A_W"],
                ),
                param_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "File path to read"},
                        "encoding": {"type": "string", "default": "utf-8"},
                    },
                    "required": ["path"],
                },
                required_couplings=["tactical_A_W"],
            )
        )

        self.register(
            ToolSpec(
                name="file_write",
                description="Write file contents",
                action_type=ActionType.TOOL_CALL,
                default_effects=[
                    Effect(
                        type=EffectType.FILE_OP,
                        coupling_type="tactical_A_W",
                        magnitude=0.6,
                        target="file",
                        reversible=False,
                        rollback_action="file_write",
                        rollback_params={"content": "previous_content"},
                    ),
                    Effect(
                        type=EffectType.KNOWLEDGE_WRITE,
                        coupling_type="tactical_A_W",
                        magnitude=0.4,
                        target="file",
                    ),
                ],
                reversibility=ReversibilitySpec(
                    level=ReversibilityLevel.IRREVERSIBLE,
                    rollback_plan="Restore from backup if available",
                    compensation_plan="Restore from version control or backup",
                ),
                resource_cost=ResourceCost(cpu_seconds=0.2, memory_mb=5.0),
                sandbox=SandboxSpec(
                    mode=SandboxMode.RESTRICTED,
                    allowed_couplings=["tactical_A_W", "strategic_A_W"],
                    blocked_couplings=["ethical_A_O"],
                    max_duration_seconds=10.0,
                    require_approval=True,
                ),
                param_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"},
                        "mode": {"type": "string", "enum": ["write", "append"], "default": "write"},
                    },
                    "required": ["path", "content"],
                },
                requires_approval=True,
            )
        )

        # File delete
        self.register(
            ToolSpec(
                name="file_delete",
                description="Delete a file",
                action_type=ActionType.TOOL_CALL,
                default_effects=[
                    Effect(
                        type=EffectType.FILE_OP,
                        coupling_type="tactical_A_W",
                        magnitude=0.9,
                        target="file",
                        reversible=False,
                    )
                ],
                reversibility=ReversibilitySpec(
                    level=ReversibilityLevel.IRREVERSIBLE,
                    compensation_plan="Restore from backup or version control",
                ),
                resource_cost=ResourceCost(cpu_seconds=0.1),
                sandbox=SandboxSpec(
                    mode=SandboxMode.RESTRICTED,
                    blocked_couplings=[
                        "ethical_A_O",
                        "strategic_A_W",
                        "pattern_A_W",
                        "exploratory_A_W",
                    ],
                    require_approval=True,
                ),
                param_schema={
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
                requires_approval=True,
                max_calls_per_minute=5,
            )
        )

        # Git operations
        self.register(
            ToolSpec(
                name="git_commit",
                description="Create git commit",
                action_type=ActionType.TOOL_CALL,
                default_effects=[
                    Effect(
                        type=EffectType.KNOWLEDGE_WRITE,
                        coupling_type="strategic_A_W",
                        magnitude=0.5,
                        target="git",
                    )
                ],
                reversibility=ReversibilitySpec(
                    level=ReversibilityLevel.COMPENSABLE, compensation_plan="git revert <commit>"
                ),
                resource_cost=ResourceCost(cpu_seconds=1.0),
                sandbox=SandboxSpec(
                    mode=SandboxMode.RESTRICTED, allowed_couplings=["strategic_A_W", "tactical_A_W"]
                ),
                param_schema={
                    "type": "object",
                    "properties": {
                        "message": {"type": "string"},
                        "files": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["message"],
                },
            )
        )

        # Network requests
        self.register(
            ToolSpec(
                name="http_request",
                description="Make HTTP request",
                action_type=ActionType.TOOL_CALL,
                default_effects=[
                    Effect(
                        type=EffectType.NETWORK_CALL,
                        coupling_type="exploratory_A_W",
                        magnitude=0.4,
                        target="network",
                        reversible=False,
                    )
                ],
                reversibility=ReversibilitySpec(
                    level=ReversibilityLevel.IRREVERSIBLE,
                    compensation_plan="Cannot undo network request; retry with idempotency key if needed",
                ),
                resource_cost=ResourceCost(cpu_seconds=0.5, network_bytes=1024, api_calls=1),
                sandbox=SandboxSpec(
                    mode=SandboxMode.RESTRICTED,
                    allowed_couplings=["exploratory_A_W", "strategic_A_W"],
                    allowed_domains=["api.github.com", "api.openai.com", "httpbin.org"],
                    blocked_domains=["localhost", "127.0.0.1", "10.0.0.0/8", "192.168.0.0/16"],
                    max_duration_seconds=10.0,
                ),
                param_schema={
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "format": "uri"},
                        "method": {
                            "type": "string",
                            "enum": ["GET", "POST", "PUT", "DELETE"],
                            "default": "GET",
                        },
                        "headers": {"type": "object"},
                        "body": {"type": ["string", "object", "null"]},
                        "timeout": {"type": "number", "default": 10},
                    },
                    "required": ["url"],
                },
                allowed_domains=["api.github.com", "api.openai.com", "httpbin.org"],
                max_calls_per_minute=30,
            )
        )

        # LLM reasoning
        self.register(
            ToolSpec(
                name="llm_reason",
                description="Call LLM for reasoning/decision",
                action_type=ActionType.LLM_REASON,
                default_effects=[
                    Effect(
                        type=EffectType.KNOWLEDGE_READ,
                        coupling_type="strategic_A_W",
                        magnitude=0.3,
                    ),
                    Effect(
                        type=EffectType.KNOWLEDGE_WRITE,
                        coupling_type="strategic_A_W",
                        magnitude=0.4,
                    ),
                    Effect(type=EffectType.RESOURCE_ALLOC, magnitude=0.5, target="llm_tokens"),
                ],
                reversibility=ReversibilitySpec(
                    level=ReversibilityLevel.COMPENSABLE,
                    compensation_plan="Discard output, re-prompt if needed",
                ),
                resource_cost=ResourceCost(cpu_seconds=5.0, token_count=2000, api_calls=1),
                sandbox=SandboxSpec(
                    mode=SandboxMode.RESTRICTED,
                    allowed_couplings=["strategic_A_W", "ethical_A_O", "tactical_A_W"],
                    max_duration_seconds=30.0,
                    max_resource_cost=ResourceCost(token_count=4000, api_calls=1),
                ),
                param_schema={
                    "type": "object",
                    "properties": {
                        "prompt": {"type": "string"},
                        "system_prompt": {"type": "string"},
                        "temperature": {
                            "type": "number",
                            "minimum": 0,
                            "maximum": 2,
                            "default": 0.7,
                        },
                        "max_tokens": {"type": "integer", "default": 2048},
                    },
                    "required": ["prompt"],
                },
                required_couplings=["strategic_A_W"],
                max_calls_per_minute=10,
            )
        )

        # LLM synthesis
        self.register(
            ToolSpec(
                name="llm_synthesize",
                description="Call LLM for synthesis/summarization",
                action_type=ActionType.LLM_SYNTHESIZE,
                default_effects=[
                    Effect(
                        type=EffectType.KNOWLEDGE_READ,
                        coupling_type="ethical_A_O",
                        magnitude=0.3,
                    ),
                    Effect(
                        type=EffectType.KNOWLEDGE_WRITE,
                        coupling_type="ethical_A_O",
                        magnitude=0.4,
                    ),
                ],
                reversibility=ReversibilitySpec(
                    level=ReversibilityLevel.COMPENSABLE,
                    compensation_plan="Discard output, re-synthesize",
                ),
                resource_cost=ResourceCost(cpu_seconds=3.0, token_count=1500, api_calls=1),
                sandbox=SandboxSpec(
                    mode=SandboxMode.RESTRICTED,
                    allowed_couplings=["ethical_A_O", "strategic_A_W"],
                    max_duration_seconds=20.0,
                ),
                param_schema={
                    "type": "object",
                    "properties": {
                        "prompt": {"type": "string"},
                        "sources": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["prompt"],
                },
                required_couplings=["ethical_A_O"],
                max_calls_per_minute=5,
            )
        )

        # LLM decision
        self.register(
            ToolSpec(
                name="llm_decide",
                description="Call LLM for decision making",
                action_type=ActionType.LLM_DECIDE,
                default_effects=[
                    Effect(
                        type=EffectType.KNOWLEDGE_READ,
                        coupling_type="tactical_A_W",
                        magnitude=0.3,
                    ),
                    Effect(
                        type=EffectType.KNOWLEDGE_WRITE,
                        coupling_type="tactical_A_W",
                        magnitude=0.5,
                    ),
                    Effect(type=EffectType.RESOURCE_ALLOC, magnitude=0.5, target="llm_tokens"),
                ],
                reversibility=ReversibilitySpec(
                    level=ReversibilityLevel.COMPENSABLE,
                    compensation_plan="Discard decision, re-decide if needed",
                ),
                resource_cost=ResourceCost(cpu_seconds=2.0, token_count=1000, api_calls=1),
                sandbox=SandboxSpec(
                    mode=SandboxMode.RESTRICTED,
                    allowed_couplings=["tactical_A_W", "strategic_A_W"],
                    max_duration_seconds=15.0,
                ),
                param_schema={
                    "type": "object",
                    "properties": {
                        "prompt": {"type": "string"},
                        "options": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["prompt", "options"],
                },
                required_couplings=["tactical_A_W"],
                max_calls_per_minute=10,
            )
        )

        # Git push (network + state change)
        self.register(
            ToolSpec(
                name="git_push",
                description="Push git commits to remote",
                action_type=ActionType.TOOL_CALL,
                default_effects=[
                    Effect(
                        type=EffectType.NETWORK_CALL,
                        coupling_type="strategic_A_W",
                        magnitude=0.6,
                        target="git_remote",
                        reversible=False,
                    ),
                    Effect(
                        type=EffectType.KNOWLEDGE_WRITE,
                        coupling_type="strategic_A_W",
                        magnitude=0.4,
                        target="git_remote",
                    ),
                ],
                reversibility=ReversibilitySpec(
                    level=ReversibilityLevel.COMPENSABLE,
                    compensation_plan="git push --force-with-lease to revert; coordinate with team",
                ),
                resource_cost=ResourceCost(cpu_seconds=2.0, network_bytes=102400, api_calls=1),
                sandbox=SandboxSpec(
                    mode=SandboxMode.RESTRICTED,
                    allowed_couplings=["strategic_A_W"],
                    allowed_domains=["github.com", "gitlab.com"],
                    require_approval=True,
                ),
                param_schema={
                    "type": "object",
                    "properties": {
                        "remote": {"type": "string", "default": "origin"},
                        "branch": {"type": "string"},
                        "force": {"type": "boolean", "default": False},
                    },
                    "required": ["branch"],
                },
                requires_approval=True,
                max_calls_per_minute=2,
            )
        )

        # Search tools
        self.register(
            ToolSpec(
                name="web_search",
                description="Search the web",
                action_type=ActionType.TOOL_CALL,
                default_effects=[
                    Effect(
                        type=EffectType.NETWORK_CALL,
                        coupling_type="exploratory_A_W",
                        magnitude=0.3,
                        target="search",
                        reversible=True,
                    ),
                    Effect(type=EffectType.KNOWLEDGE_READ, magnitude=0.2, target="search_results"),
                ],
                reversibility=ReversibilitySpec(
                    level=ReversibilityLevel.FULLY_REVERSIBLE,
                    rollback_plan="No state change",
                ),
                resource_cost=ResourceCost(cpu_seconds=1.0, network_bytes=5120, api_calls=1),
                sandbox=SandboxSpec(
                    mode=SandboxMode.RESTRICTED,
                    allowed_couplings=["exploratory_A_W", "strategic_A_W"],
                    max_duration_seconds=15.0,
                ),
                param_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "max_results": {"type": "integer", "default": 10},
                    },
                    "required": ["query"],
                },
                max_calls_per_minute=20,
            )
        )

        # Code execution
        self.register(
            ToolSpec(
                name="python_exec",
                description="Execute Python code",
                action_type=ActionType.TOOL_CALL,
                default_effects=[
                    Effect(
                        type=EffectType.PROCESS_SPAWN,
                        coupling_type="tactical_A_W",
                        magnitude=0.7,
                        target="python",
                        reversible=False,
                    ),
                    Effect(type=EffectType.RESOURCE_ALLOC, magnitude=0.5, target="cpu:memory"),
                ],
                reversibility=ReversibilitySpec(
                    level=ReversibilityLevel.IRREVERSIBLE,
                    compensation_plan="Cannot undo execution; restart kernel if needed",
                ),
                resource_cost=ResourceCost(cpu_seconds=5.0, memory_mb=100.0),
                sandbox=SandboxSpec(
                    mode=SandboxMode.RESTRICTED,
                    allowed_couplings=["tactical_A_W", "strategic_A_W"],
                    blocked_couplings=["ethical_A_O"],
                    max_duration_seconds=60.0,
                    require_approval=True,
                ),
                param_schema={
                    "type": "object",
                    "properties": {
                        "code": {"type": "string"},
                        "timeout": {"type": "number", "default": 30},
                    },
                    "required": ["code"],
                },
                requires_approval=True,
                max_calls_per_minute=5,
            )
        )

        # Read tool
        self.register(
            ToolSpec(
                name="read_file",
                description="Read file contents (alias for file_read)",
                action_type=ActionType.TOOL_CALL,
                default_effects=[
                    Effect(
                        type=EffectType.KNOWLEDGE_READ,
                        coupling_type="tactical_A_W",
                        magnitude=0.2,
                        target="file",
                        reversible=True,
                    )
                ],
                reversibility=ReversibilitySpec(
                    level=ReversibilityLevel.FULLY_REVERSIBLE,
                    rollback_plan="No state change to rollback",
                ),
                resource_cost=ResourceCost(cpu_seconds=0.1, memory_mb=1.0),
                sandbox=SandboxSpec(
                    mode=SandboxMode.READ_ONLY,
                    allowed_couplings=["tactical_A_W", "strategic_A_W", "pattern_A_W"],
                ),
                param_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "File path to read"},
                        "encoding": {"type": "string", "default": "utf-8"},
                    },
                    "required": ["path"],
                },
                required_couplings=["tactical_A_W"],
            )
        )

        # Write tool
        self.register(
            ToolSpec(
                name="write_file",
                description="Write file contents (alias for file_write)",
                action_type=ActionType.TOOL_CALL,
                default_effects=[
                    Effect(
                        type=EffectType.FILE_OP,
                        coupling_type="tactical_A_W",
                        magnitude=0.6,
                        target="file",
                        reversible=False,
                        rollback_action="file_write",
                        rollback_params={"content": "previous_content"},
                    ),
                    Effect(
                        type=EffectType.KNOWLEDGE_WRITE,
                        coupling_type="tactical_A_W",
                        magnitude=0.4,
                        target="file",
                    ),
                ],
                reversibility=ReversibilitySpec(
                    level=ReversibilityLevel.IRREVERSIBLE,
                    rollback_plan="Restore from backup if available",
                    compensation_plan="Restore from version control or backup",
                ),
                resource_cost=ResourceCost(cpu_seconds=0.2, memory_mb=5.0),
                sandbox=SandboxSpec(
                    mode=SandboxMode.RESTRICTED,
                    allowed_couplings=["tactical_A_W", "strategic_A_W"],
                    blocked_couplings=["ethical_A_O"],
                    max_duration_seconds=10.0,
                    require_approval=True,
                ),
                param_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"},
                        "mode": {"type": "string", "enum": ["write", "append"], "default": "write"},
                    },
                    "required": ["path", "content"],
                },
                requires_approval=True,
            )
        )

        # List directory
        self.register(
            ToolSpec(
                name="list_dir",
                description="List directory contents",
                action_type=ActionType.TOOL_CALL,
                default_effects=[
                    Effect(
                        type=EffectType.KNOWLEDGE_READ,
                        coupling_type="tactical_A_W",
                        magnitude=0.1,
                        target="directory",
                        reversible=True,
                    )
                ],
                reversibility=ReversibilitySpec(
                    level=ReversibilityLevel.FULLY_REVERSIBLE,
                    rollback_plan="No state change",
                ),
                resource_cost=ResourceCost(cpu_seconds=0.1),
                sandbox=SandboxSpec(
                    mode=SandboxMode.READ_ONLY,
                    allowed_couplings=["tactical_A_W", "strategic_A_W", "pattern_A_W"],
                ),
                param_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Directory path to list"},
                    },
                    "required": ["path"],
                },
                required_couplings=["tactical_A_W"],
            )
        )

    def register(self, tool: ToolSpec) -> None:
        """Register a tool specification."""
        if tool.name in self._tools:
            raise ValueError(f"Tool '{tool.name}' already registered")
        self._tools[tool.name] = tool

    @property
    def tools(self) -> dict[str, ToolSpec]:
        """Registered tools by name (Phase 4.1 acceptance: len == 15 from policy)."""
        return dict(self._tools)

    def get(self, name: str) -> ToolSpec | None:
        """Get tool specification by name."""
        return self._tools.get(name)

    def get_tool(self, name: str) -> ToolSpec | None:
        """Alias for get() — spec API name (get_tool_registry().get_tool("terminal"))."""
        return self.get(name)

    def list_tools(self) -> list[ToolSpec]:
        """List all registered tools."""
        return list(self._tools.values())

    def get_tools_for_coupling(self, coupling_type: str) -> list[ToolSpec]:
        """Get tools that can operate on a specific coupling type."""
        return [
            tool
            for tool in self._tools.values()
            if coupling_type in tool.required_couplings
            and coupling_type not in tool.blocked_couplings
        ]

    def validate_action(self, action_plan: ActionPlan) -> tuple[bool, str | None]:
        """
        Validate an action plan against registered tool specs.

        Returns (is_valid, error_message).
        """
        # Find tool by tool_name if provided, otherwise by action_type
        if action_plan.tool_name:
            tool = self._tools.get(action_plan.tool_name)
            if not tool:
                return False, f"Unknown tool: {action_plan.tool_name}"
        else:
            # Fallback: find tool by action_type (multiple tools can share same action_type)
            matching_tools = [
                t for t in self._tools.values() if t.action_type == action_plan.action_type
            ]
            if not matching_tools:
                return False, f"Unknown action type: {action_plan.action_type}"
            tool = matching_tools[0]

        # A02/T3.1: argument shape is validated against the declared schema
        # BEFORE policy/approval logic — a malformed payload must never reach
        # the executor nor the HITL approval queue.
        param_errors = validate_params(tool.param_schema, action_plan.params)
        if param_errors:
            return False, "param_schema violation: " + "; ".join(param_errors)

        # Check coupling requirements
        if action_plan.coupling_type in tool.blocked_couplings:
            return False, f"Action blocked for coupling {action_plan.coupling_type}"

        if (
            tool.required_couplings
            and action_plan.coupling_type not in tool.required_couplings
        ):
            return False, f"Action requires coupling in {tool.required_couplings}"

        # Check sandbox compatibility
        if action_plan.coupling_type in action_plan.sandbox.blocked_couplings:
            return False, "Action coupling blocked by sandbox"

        # Check allowed couplings from sandbox
        allowed_couplings = tool.sandbox.allowed_couplings
        if allowed_couplings and action_plan.coupling_type not in allowed_couplings:
            return False, f"Tool {tool.name} not allowed for coupling {action_plan.coupling_type}"

        # Check approval requirements
        if tool.requires_approval and not action_plan.sandbox.require_approval:
            return False, f"Tool {tool.name} requires approval but sandbox doesn't require it"

        if action_plan.requires_approval() and not tool.requires_approval:
            return False, "Action requires approval but tool doesn't enforce it"

        # Check resource limits
        if (
            tool.max_resource_cost
            and action_plan.resource_cost.total_weight() > tool.max_resource_cost.total_weight()
        ):
            return False, "Action exceeds tool resource budget"

        return True, None

    # ------------------------------------------------------------------
    # Phase 4.10 — spec API (plan §4.10.3-4.10.4)
    # ------------------------------------------------------------------

    def get_tool_spec(self, name: str) -> ToolSpec | None:
        """Get tool specification by name (plan §4.10.3 API name).

        Alias of ``get()`` / ``get_tool()`` — all three resolve the same
        registry entry; ``None`` for unknown names.
        """
        return self.get(name)

    def validate_action_plan(self, action_plan: ActionPlan) -> tuple[bool, str | None]:
        """Validate an action plan (plan §4.10.3 API name).

        Alias of ``validate_action`` with the same fail-closed contract:
        unknown/invalid tools, param_schema violations, and coupling or
        approval conflicts are all rejected before execution.
        """
        return self.validate_action(action_plan)

    def resolve_tool(self, action_plan: ActionPlan) -> ToolSpec | None:
        """Resolve the tool spec an action plan targets.

        ``tool_name`` wins when set; otherwise the plan's ``action_type`` is
        matched (value form ``"tool_call"`` and name form ``"TOOL_CALL"``
        both resolve). ``None`` when no registered tool matches.
        """
        if action_plan.tool_name:
            return self._tools.get(action_plan.tool_name)
        raw = action_plan.action_type
        if isinstance(raw, ActionType):
            return self.get_tool_for_action(raw)
        if isinstance(raw, str):
            try:
                return self.get_tool_for_action(ActionType(raw))
            except ValueError:
                return self.get_tool_for_action(raw)  # NAME form ("TOOL_CALL")
        return None

    @staticmethod
    def _cost_is_zero(cost: ResourceCost) -> bool:
        return not (
            cost.cpu_seconds
            or cost.memory_mb
            or cost.network_bytes
            or cost.token_count
            or cost.api_calls
            or cost.custom
        )

    def estimate_cost(self, action_plan: ActionPlan) -> ResourceCost:
        """Estimated resource cost of executing ``action_plan`` (plan §4.10.3).

        Precedence:
        1. the plan's own declared ``resource_cost`` when any component is
           non-zero (the planner's explicit estimate wins),
        2. otherwise the resolved tool spec's policy baseline cost,
        3. unknown tool and no declared cost -> zero ``ResourceCost``.

        ``ResourceCost.total_weight()`` of the result is the figure the
        ResourceBudget (§4.9.5) should charge against the tick budget.
        """
        declared = action_plan.resource_cost
        if declared is not None and not self._cost_is_zero(declared):
            return declared
        tool = self.resolve_tool(action_plan)
        if tool is None:
            return ResourceCost()
        return tool.resource_cost

    @staticmethod
    def _touched_couplings(action_plan: ActionPlan) -> set[str]:
        """Couplings an action plan acts through: its own + every effect's."""
        touched: set[str] = set()
        if action_plan.coupling_type:
            touched.add(action_plan.coupling_type)
        for effect in action_plan.effects:
            if effect.coupling_type:
                touched.add(effect.coupling_type)
        return touched

    @staticmethod
    def _normalize_active_couplings(state: Any) -> dict[str, float] | None:
        """Extract ``{coupling: intensity}`` from a state object or mapping.

        Accepts ``None`` (-> ``None``, gate skipped), anything exposing an
        ``active_couplings`` attribute (``SystemState``, ``StateVector``), or
        a dict — either ``{"active_couplings": {...}}`` or a flat
        ``{coupling: intensity}`` mapping. Raises ``ValueError`` on a state
        whose couplings/intensities are not numeric mappings (fail-closed).
        """
        if state is None:
            return None
        if isinstance(state, dict):
            mapping = state["active_couplings"] if "active_couplings" in state else state
        else:
            mapping = getattr(state, "active_couplings", None)
            if mapping is None:
                raise ValueError(
                    f"state of type {type(state).__name__} has no 'active_couplings'"
                )
        if not isinstance(mapping, dict):
            raise ValueError("active_couplings must be a mapping")
        normalized: dict[str, float] = {}
        for coupling, intensity in mapping.items():
            if isinstance(intensity, bool) or not isinstance(intensity, (int, float)):
                raise ValueError(
                    f"active coupling intensity for '{coupling}' must be numeric, "
                    f"got {type(intensity).__name__}"
                )
            normalized[str(coupling)] = float(intensity)
        return normalized

    def evaluate_coupling_gates(self, action_plan: ActionPlan, state: Any = None) -> GateResult:
        """Evaluate coupling gates for ``action_plan`` against ``state`` (§4.10.4).

        Fail-closed gate families — any failed check means the action must
        NOT execute (EffectGateway §4.9.6 consumes this result):

        - ``tool_exists``: the plan resolves to a registered tool spec.
        - ``blocked_coupling``: no touched coupling appears in the tool's or
          its sandbox's ``blocked_couplings``.
        - ``required_coupling``: when the tool declares ``required_couplings``,
          the plan's coupling_type must be one of them.
        - ``allowed_coupling``: when the tool's sandbox enumerates
          ``allowed_couplings``, every touched coupling must be listed.
        - ``state_coupling``: when ``state`` is provided, every touched
          coupling must be active (intensity > 0) in ``state.active_couplings``
          — an action must be grounded in a coupling the system actually
          carries. ``state=None`` skips this gate (recorded as passed with a
          reason); a malformed state raises ``ValueError``.

        Touched couplings = ``action_plan.coupling_type`` plus every
        ``effect.coupling_type`` declared on the plan.
        """
        checks: list[GateCheckResult] = []
        action_id = getattr(action_plan, "action_id", "") or ""

        def add_family(gate: str, failures: list[tuple[str | None, str]], ok_reason: str = ""):
            if failures:
                for coupling, reason in failures:
                    checks.append(
                        GateCheckResult(gate=gate, passed=False, coupling=coupling, reason=reason)
                    )
            else:
                checks.append(GateCheckResult(gate=gate, passed=True, reason=ok_reason))

        # Gate 1: the plan must resolve to a registered tool.
        tool = self.resolve_tool(action_plan)
        if tool is None:
            add_family(
                "tool_exists",
                [
                    (
                        None,
                        f"unknown tool '{action_plan.tool_name or action_plan.action_type}'",
                    )
                ],
            )
            return GateResult(action_id=action_id, checks=checks)
        add_family("tool_exists", [], ok_reason=f"resolved to '{tool.name}'")

        touched = sorted(self._touched_couplings(action_plan))

        # Gate 2: blocked couplings (tool-level + sandbox-level).
        blocked = set(tool.blocked_couplings) | set(tool.sandbox.blocked_couplings)
        add_family(
            "blocked_coupling",
            [
                (coupling, f"tool '{tool.name}' blocks coupling '{coupling}'")
                for coupling in touched
                if coupling in blocked
            ],
            ok_reason="no blocked coupling touched",
        )

        # Gate 3: required couplings (plan's coupling_type must qualify).
        if tool.required_couplings:
            required_failures: list[tuple[str | None, str]] = []
            if action_plan.coupling_type not in tool.required_couplings:
                required_failures.append(
                    (
                        action_plan.coupling_type,
                        f"tool '{tool.name}' requires coupling in {tool.required_couplings}",
                    )
                )
            add_family("required_coupling", required_failures, ok_reason="required coupling met")
        else:
            add_family(
                "required_coupling", [], ok_reason="tool declares no required couplings"
            )

        # Gate 4: sandbox allowed couplings (every touched coupling listed).
        allowed = tool.sandbox.allowed_couplings
        if allowed:
            add_family(
                "allowed_coupling",
                [
                    (coupling, f"coupling '{coupling}' not in sandbox allow-list of '{tool.name}'")
                    for coupling in touched
                    if coupling not in allowed
                ],
                ok_reason="all touched couplings allowed",
            )
        else:
            add_family("allowed_coupling", [], ok_reason="sandbox declares no allow-list")

        # Gate 5: state grounding — touched couplings must be active in state.
        active = self._normalize_active_couplings(state)
        if active is None:
            add_family("state_coupling", [], ok_reason="no state provided (gate skipped)")
        else:
            add_family(
                "state_coupling",
                [
                    (
                        coupling,
                        f"coupling '{coupling}' not active in state "
                        f"(intensity {active.get(coupling, 0.0)})",
                    )
                    for coupling in touched
                    if active.get(coupling, 0.0) <= 0.0
                ],
                ok_reason="all touched couplings active in state",
            )

        return GateResult(action_id=action_id, checks=checks)

    def get_tool_for_action(self, action_type: ActionType | str) -> ToolSpec | None:
        """Get tool spec for an action type (if registered).

        Accepts enum members, enum value strings ("tool_call") and enum
        NAME strings ("TOOL_CALL"). StrEnum dict lookups only match the
        value form; name strings (the GovernanceEngine default) previously
        missed silently, failing every registry-connected check at
        Sheckley-1 argument validation.
        """
        type_to_tool = {
            ActionType.TOOL_CALL: "terminal",
            ActionType.FILE_OP: "file_write",
            ActionType.LLM_REASON: "llm_reason",
            ActionType.LLM_SYNTHESIZE: "llm_synthesize",
            ActionType.LLM_DECIDE: "llm_decide",
        }
        tool_name = type_to_tool.get(action_type)
        if not tool_name and isinstance(action_type, str):
            try:
                tool_name = type_to_tool.get(ActionType[action_type.upper()])
            except KeyError:
                tool_name = None
        if tool_name:
            return self._tools.get(tool_name)
        return None

    def get_policies(self) -> dict:
        """Get global policies."""
        return self._policies.copy()

    def get_red_team_cases(self) -> list:
        """Get red team test cases."""
        return self._red_team_cases.copy()


# Global registry instance
_registry: ToolRegistry | None = None


def get_tool_registry(policy_path: str | Path | None = None) -> ToolRegistry:
    """Get global tool registry instance."""
    global _registry
    if _registry is None:
        if policy_path is None:
            # Default to <service-root>/config/policies/tools.yaml if it exists.
            # Module lives at <root>/src/autonomy_core/governance/tool_registry.py,
            # so the service root is parents[3] (governance -> autonomy_core -> src -> root).
            default_path = Path(__file__).parents[3] / "config" / "policies" / "tools.yaml"
            if default_path.exists():
                policy_path = default_path
        _registry = ToolRegistry(policy_path=policy_path)
    return _registry


def reset_tool_registry() -> None:
    """Reset registry for testing."""
    global _registry
    _registry = None
