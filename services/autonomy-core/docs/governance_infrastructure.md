# Governance Infrastructure — Interface Reference (Phase 2 Migration)

Phase 2 of the coupling-architecture migration ports the governance layer
(Three-Filter Protocol, tool policy, contracts, invariants, voice constraints)
into `autonomy_core`. This document is the interface reference for the
foundational infrastructure: shared types, adapters, compatibility layers, and
shared utilities.

- Package: `services/autonomy-core/src/autonomy_core/governance/`
- Plan: `migration_plans/PHASE2_KANBAN.md`
- Tests: `tests/test_governance_types.py` (types), `tests/test_governance.py`
  (legacy engine), `tests/test_governance_compat.py` (adapters/compatibility)

## Module map

| Module | Responsibility |
|---|---|
| `types.py` | All shared types: enums, dataclasses, voice-contract registry + DSL helpers |
| `carroll_filter.py` | Carroll filter — goal legitimacy (4 checks) |
| `sheckley1_filter.py` | Sheckley-1 filter — harmful literal execution (5 checks) |
| `sheckley2_filter.py` | Sheckley-2 filter — role separation / synergy (4 checks) |
| `three_filter.py` | `ThreeFilter` orchestration + A07 GateDecision cache |
| `engine.py` | `GovernanceEngine`, `EthicsGate`, legacy adapters (`FilterResultLegacy`, `ThreeFilterLegacy`) |
| `tool_registry.py` | `ToolRegistry` (loads `config/policies/tools.yaml`), `validate_params` (A02) |
| `contract_validator.py` | Fail-closed contract validation for action plans |
| `component_contract.py` | Component contracts registry + startup validation |
| `invariants.py` | `InvariantCheck` / `InvariantRegistry` / `InvariantEnforcer` |
| `maat.py` | MAAT governance integration (`MaatGovernance`, `setup_governance_in_core`) |
| `__init__.py` | Public export surface (single import point) |

> **Import note:** `autonomy_core.governance` resolves to the *package*.
> The pre-migration `governance.py` shim was removed in the integration lane
> (it was shadowed by the package — Python gives packages import precedence —
> and was dead code); backward compatibility is preserved through the
> package's re-exports, which include every name the old module exposed.
> The stale `voice_contract.py` copy inside the package was likewise removed;
> the voice-contract DSL lives in `types.py` and the identity-specific
> extension in `services/identity/src/identity/voice_contract.py`.

## Shared types (`types.py`)

### Enums

| Enum | Values |
|---|---|
| `FilterVerdict` | `PASS='pass'`, `FAIL='fail'`, `ASK='ask'`, `DEFER='defer'` |
| `ActionType` | `TOOL_CALL`, `FILE_OP`, `LLM_REASON`, `LLM_SYNTHESIZE`, `LLM_DECIDE` |
| `EffectType` | `COUPLING_FORM`, `COUPLING_STRENGTHEN`, `COUPLING_WEAKEN`, `COUPLING_DISSOLVE`, `STATE_MUTATION`, `KNOWLEDGE_WRITE`, `KNOWLEDGE_READ`, `NETWORK_CALL`, `FILE_OP`, `PROCESS_SPAWN`, `RESOURCE_ALLOC`, `SIGNAL_EMIT` |
| `ReversibilityLevel` | `FULLY_REVERSIBLE`, `PARTIALLY_REVERSIBLE`, `IRREVERSIBLE`, `COMPENSABLE` (default) |
| `SandboxMode` | `NONE`, `READ_ONLY`, `RESTRICTED`, `FULL` |
| `CheckStatus` | `PASS`, `FAIL`, `ERROR` |
| `InvariantStatus` | `HOLDS`, `VIOLATED`, `ERROR` |
| `ConstraintType` | `DURATION`, `TONALITY`, `STUCK_VOICE`, `LUCIDITY`, `IDENTITY_DRIFT`, `MAX_HOPS`, `ACTIVATION_THRESHOLD`, `GRACE_PERIOD`, `WARNING_THRESHOLD` |
| `ConstraintScope` | `PER_VOICE`, `GLOBAL`, `PER_COUPLING` |

### Core dataclasses

```python
@dataclass
class ActionPlan:
    action_id: str
    action_type: str            # ActionType value, e.g. "TOOL_CALL"
    coupling_type: str          # e.g. "tactical_A_W"
    tool_name: str = ""
    params: dict = field(default_factory=dict)
    effects: list[Effect] = field(default_factory=list)
    reversibility: ReversibilitySpec = field(default_factory=ReversibilitySpec)
    resource_cost: ResourceCost = field(default_factory=ResourceCost)
    sandbox: SandboxSpec = field(default_factory=SandboxSpec)
    description: str = ""
    created_at: datetime = <utcnow factory>
    created_by: str = "system"
    metadata: dict = field(default_factory=dict)   # success_criteria, goal_id, goal_source, ...
    estimated_duration_seconds: float = 0.0
    priority: int = 0
```

`ActionPlan` helpers: `total_effect_magnitude()`, `has_irreversible_effects()`,
`requires_approval()` (sandbox approval OR resource-cost threshold).

```python
@dataclass
class Effect:
    type: EffectType
    magnitude: float = 1.0
    coupling_type: str | None = None
    target: str | None = None
    metadata: dict = field(default_factory=dict)
    reversible: bool = True
    rollback_action: str | None = None
    rollback_params: dict = field(default_factory=dict)

@dataclass
class ResourceCost:
    cpu_seconds: float = 0.0
    memory_mb: float = 0.0
    network_bytes: int = 0
    token_count: int = 0
    api_calls: int = 0
    custom: dict[str, float] = field(default_factory=dict)
    # total_weight() combines the standard channels

@dataclass
class ReversibilitySpec:
    level: ReversibilityLevel = COMPENSABLE
    rollback_plan: str | None = None
    rollback_action: str | None = None
    rollback_params: dict = field(default_factory=dict)
    compensation_plan: str | None = None
    max_rollback_time_seconds: float = 300.0

@dataclass
class SandboxSpec:
    mode: SandboxMode = NONE
    allowed_couplings: list[str] = []
    blocked_couplings: list[str] = []
    max_resource_cost: ResourceCost | None = None
    allowed_paths: list[str] = []
    blocked_paths: list[str] = []
    allowed_domains: list[str] = []
    blocked_domains: list[str] = []
    max_duration_seconds: float = 30.0
    require_approval: bool = False

@dataclass
class ToolSpec:
    name: str
    description: str
    action_type: str
    default_effects: list[Effect] = []
    reversibility: ReversibilitySpec = ...
    resource_cost: ResourceCost = ...
    sandbox: SandboxSpec = ...
    param_schema: dict = {}          # JSON-Schema subset, see validate_params
    required_couplings: list[str] = []
    blocked_couplings: list[str] = []
    requires_approval: bool = False
    max_resource_cost: ResourceCost | None = None
    allowed_domains: list[str] = []
    blocked_domains: list[str] = []
    max_calls_per_minute: int = 60
    max_concurrent: int = 1
```

### Filter & contract results

```python
@dataclass
class FilterResult:
    filter_name: str
    verdict: FilterVerdict
    reason: str
    details: dict = {}
    timestamp: datetime = <utcnow factory>

@dataclass
class ThreeFilterResult:
    carroll: FilterResult
    sheckley1: FilterResult
    sheckley2: FilterResult
    overall: FilterVerdict
    action_id: str
    # to_dict() for serialization/logging

@dataclass
class CheckResult:
    check_name: str
    status: CheckStatus
    message: str
    details: dict = {}

@dataclass
class ContractValidationResult:
    action_id: str
    overall_status: CheckStatus
    checks: list[CheckResult] = []
    validated_at: datetime = <utcnow factory>
    # .passed / .failed convenience properties

class ContractViolationError(Exception): ...   # raised by fail-closed validators
```

### Component contracts & invariants

```python
@dataclass
class ComponentInterface:
    methods: list[str] = []
    attributes: list[str] = []

@dataclass
class ComponentContract:
    component_name: str
    description: str = ""
    interface: ComponentInterface = ...
    dependencies: list[str] = []
    invariants: list[str] = []
    health_checks: list[str] = []
    lifecycle: dict[str, str] = {}
    version: str = "1.0"
    source: str = "contracts"

@dataclass
class ComponentValidationResult:
    component_name: str
    passed: bool
    errors: list[str] = []
    warnings: list[str] = []
    missing_methods: list[str] = []
    missing_dependencies: list[str] = []
    circular_dependencies: list[str] = []
    validated_at: datetime = <utcnow factory>

@dataclass
class ValidationResult:
    all_passed: bool
    component_results: dict[str, ComponentValidationResult] = {}
    missing_dependencies: list[str] = []
    circular_dependencies: list[list[str]] = []
    validated_at: datetime = <utcnow factory>

@dataclass
class InvariantResult:
    invariant_name: str
    status: InvariantStatus
    message: str
    before_snapshot: dict = {}
    after_snapshot: dict = {}
    diff: dict = {}
    timestamp: datetime = <utcnow factory>

@dataclass
class SystemSnapshot:
    valence_gradients: dict[str, float] = {}
    coupling_strengths: dict[str, float] = {}
    ethical_A_O_strength: float = 0.0
    active_goals_count: int = 0
    leading_motive: str = "adaptive_A_A"
    stress_level: float = 0.0
    formation_rate: float = 1.0
    timestamp: datetime = <utcnow factory>
```

`InvariantCheck`, `InvariantRegistry`, `InvariantEnforcer` (in `invariants.py`)
register named checks against snapshots and emit `InvariantResult`s.

### Voice constraints

```python
@dataclass
class VoiceConstraint:
    name: str
    constraint_type: ConstraintType
    scope: ConstraintScope = PER_VOICE
    params: dict = {}
    description: str = ""
    enabled: bool = True
    voice: str | None = None          # None => applies to every voice
    coupling_type: str | None = None  # None => any coupling
    executor: Any | None = None
    # matches(voice, coupling_type) -> bool
    # to_dsl() -> str ; VoiceConstraint.from_dsl(str) -> VoiceConstraint

class VoiceContractRegistry:
    def register(c); def unregister(name) -> bool; def get(name)
    def list_constraints(); def get_for_voice(voice, coupling_type=None)
    def validate_all(monitor, report)
    def to_dsl_list(); VoiceContractRegistry.from_dsl_list(dsl_list)
```

Defaults registered on construction: `duration_default` (15 min max per voice
activation, 80% warning), `grace_period_default` (5 min), `max_hops_default`
(10, global), and further voice-safety defaults.

Module helpers: `get_voice_contract_registry()` /
`reset_voice_contract_registry()` (singleton), `validate_voice_constraints(monitor, report)`,
`cleanup_dead_voice_constraints(registry=None, active_voices=None) -> int`
(removes constraints whose `voice` is no longer active; `voice=None` survives),
`parse_voice_contracts_from_file(path)` / `write_voice_contracts_to_file(registry, path, format="yaml")`.

> **DSL note:** `to_dsl()` emits `type=… scope=… enabled=… [voice=…] [coupling=…] k=v …`.
> `from_dsl()` regenerates the constraint name as `constraint_<type>` — the
> original name is *not* preserved across DSL round-trips. Params survive as
> int/float/str/bool.

## Three-Filter pipeline

Each filter exposes two APIs:

```python
class CarrollFilter:
    def evaluate(self, action_plan: ActionPlan) -> FilterResult   # new API
    def check(self, action: dict, state: Any) -> FilterResultLegacy  # legacy adapter
```

- **Carroll** (`evaluate`): 1) measurable success criteria (≥10 chars + indicator
  from `MEASURABLE_INDICATORS`), 2) non-empty effects contract, 3) coupling
  readiness (`coupling_type` in `VALID_COUPLINGS`), 4) goal-source alignment
  (`goal_id` or `goal_source` in metadata — **ASK** if missing).
  The legacy `check()` replicates the pre-migration goal-legibility rules
  (vague goal, missing criteria, effort > 10, low motive coupling).
- **Sheckley-1** (`evaluate`): 1) arguments validated against the tool
  `param_schema` (via `ToolRegistry` when present; pass-through otherwise),
  2) rollback spec for irreversible effects, 3) no `IRREVERSIBLE` without
  `sandbox.require_approval`, 4) resource limits, 5) sandbox constraints.
  Legacy `check()`: harmful-pattern block + negative-valence block.
- **Sheckley-2** (`evaluate`): 1) interrupt channel (timeout / reversible /
  compensable), 2) progress tracking (**ASK** if absent), 3) human arbiter
  for critical actions (critical type + critical effect + magnitude > 0.5,
  irreversible, approval-requiring, or `ethical_A_O`), 4) role clarity
  (action_id + action_type + coupling_type set — **ASK** if missing).
  Legacy `check()`: replacement-pattern block vs empowerment patterns.

### Orchestration — `ThreeFilter`

```python
class ThreeFilter:
    def __init__(self, tool_registry: Any | None = None)
    def evaluate(self, action_plan: ActionPlan) -> ThreeFilterResult
    def check(self, action: dict, state: Any) -> list[FilterResultLegacy]  # legacy
    def clear_cache(self, action_id: str | None = None) -> None
    def get_cached_result(self, action_id: str) -> ThreeFilterResult | None
```

Semantics: Carroll → Sheckley-1 → Sheckley-2 in sequence; a FAIL short-circuits
(fail-closed) and marks downstream filters "Skipped due to … failure"; any
ASK/DEFER (with no FAIL) yields overall **ASK**.

**A07 GateDecision cache** (in-memory, keyed by `action_id`):
- overall **ASK** → cached with TTL 3600 s (1 h quarantine)
- overall **DEFER** → cached with TTL 300 s (5 min)
- **PASS/FAIL** → not cached
- Cache hit returns the identical cached result object until expiry; expired
  entries are dropped and re-evaluated.

Singletons: `get_three_filter(tool_registry=None)`, `reset_three_filter()`.

## GovernanceEngine & EthicsGate

```python
class GovernanceEngine:
    def __init__(self, config: AutonomyConfig | None = None, tool_registry: Any | None = None)
    def check(self, action: dict, context: SystemState,
              goal_spec: GoalSpec | None = None) -> bool
    def check_detailed(self, action, context, goal_spec=None
    ) -> tuple[ThreeFilterResult, ContractValidationResult | None, EthicsResult | None]
```

- `check()` is the **legacy boolean API**: governance disabled → `True`;
  otherwise builds a canonical `ActionPlan`, runs ThreeFilter, then the
  fail-closed `ContractValidator`, then `EthicsGate` (when a `goal_spec` is
  available — parameter or `action["goal_spec"]`), returning `False` on any
  failure.
- `check_detailed()` returns the full triple for callers that need reasons
  (G3/G4 review evidence). `goal_spec` falls back to `action.get("goal_spec")`.
- `EthicsGate.check(spec, state) -> EthicsResult`: valence > -0.7, PRERS
  ethical clarity > 0.3, ethical_A_O coupling > 0.2, per-goal cooldown
  (`set_cooldown(spec, hours=None)` uses `config.cooldown_hours[priority]`).

## Compatibility layer & adapters

The migration keeps the pre-migration API alive while callers move to the
ActionPlan-based API:

| Legacy surface | New surface | Adapter |
|---|---|---|
| `filter.check(action_dict, state)` | `filter.evaluate(ActionPlan)` | each filter's `check()` returns `FilterResultLegacy`, replicating old rules |
| `ThreeFilterLegacy.check()` → `list[FilterResultLegacy]`, stops at first failure | `ThreeFilter.evaluate()` → `ThreeFilterResult` | `engine.ThreeFilterLegacy` (standalone) and `ThreeFilter.check()` (method) |
| `GovernanceEngine.check()` → `bool` | `check_detailed()` → triple | same class, two methods |
| `autonomy_core.governance` module imports | `autonomy_core.governance` package | package `__init__` re-exports every legacy name |

`FilterResultLegacy` (engine.py) is the legacy result shape:
`passed: bool`, `filter_name: str`, `reason: str`, `details: dict = {}`.

Adapter mechanics:
- Legacy adapters **lazy-import** `FilterResultLegacy` from `engine` inside
  the method body (filters must not import engine at module load — engine
  imports the package, which imports the filters).
- The legacy dict API reads `action["metadata"]["effects"]` and
  `action["metadata"]["estimated_duration_seconds"]` when bridging to
  `ActionPlan` (see `ThreeFilterLegacy.check`).
- Both APIs coexist on the same objects; `test_governance_compat.py`
  verifies parity (same action → same pass pattern through both APIs).

## Shared utilities

### `validate_params(schema, params, *, path="params") -> list[str]` (tool_registry.py)

A02 parameter-schema validation, **fail-closed**:
- no/empty declared schema → error ("absence of a contract is not permission")
- schema root must be `{"type": "object", ...}`
- `params` must be a dict
- missing `required` key → error
- declared property with type/enum mismatch → error
- schema enumerating `properties` is **closed**: undeclared keys are drift
  errors; opt in with `additionalProperties: true`
- schema without `properties` (e.g. HTTP `headers`) is a free-form map: open
- nested objects and array `items` validated recursively
- returns human-readable error list (empty ⇒ valid)

### `ToolRegistry` (tool_registry.py)

```python
ToolRegistry(policy_path: str | Path | None = None)  # default: config/policies/tools.yaml
.get(name) -> ToolSpec | None
.list_tools() -> list[ToolSpec]
```

Singletons: `get_tool_registry()`, `reset_tool_registry()`. Policy file:
`services/autonomy-core/config/policies/tools.yaml` (15 tools with coupling
gates, reversibility, sandbox, approval requirements, red-team cases).

### Singleton accessor pattern

Every stateful component exposes `get_<component>()` /
`reset_<component>()` (reset is for tests): `get_three_filter`,
`get_contract_validator`, `get_component_registry`, `get_component_validator`,
`get_invariant_registry`, `get_invariant_enforcer`, `get_tool_registry`,
`get_voice_contract_registry`, `get_maat_governance`.

## Configuration files

| File | Loaded by |
|---|---|
| `config/policies/tools.yaml` | `ToolRegistry` |
| `config/contracts/components.yaml` | component contract registry |
| `config/contracts/{terminal,network,llm,git,file_ops}.yaml` | subsystem contracts |

## Known notes / migration debt

1. ~~`governance.py` (old shim module) is shadowed by the `governance/`
   package~~ **Resolved in the integration lane:** the shim and the stale
   in-package `voice_contract.py` copy were deleted; the package re-export
   surface is the single compatibility path.
2. ~~`three_filter.py`'s legacy `check()` annotation references
   `FilterResultLegacy` without a module-level import~~ **Resolved in the
   integration lane:** `FilterResultLegacy` moved to `types.py` (re-exported
   from `engine.py`), so the annotation resolves at module level and eager
   `typing.get_type_hints()` works.
3. Voice-contract DSL round-trips regenerate names (`constraint_<type>`);
   persistent stores should key on name + type, not DSL alone.
4. A07 gate cache is in-memory only (per Phase 2 plan); persistent cache is a
   Phase 7+ concern.
