# Captain Decision #2 — Governance Module Migration

**Status:** ✅ DELIVERED — 2026-12-19
**Decision source:** `01-captain-decisions.md` @ `2f92b14`, signed off 2026-12-18 22:20 EET (card `t_00b40575`)
**Implementation card:** `t_29656bcd`
**Executed by:** Pixie (Exploratory_A_W)
**Protocol:** Three-Filter on every step; Sheckley-1 verify-before-port gate run FIRST

---

## Decision

**Decision #2 = MIGRATE** `contract_loader.py` + `composition_validator.py` from
`coupling-architecture/src/coupling_architecture/governance/` into eidos
`services/autonomy-core`. The decision explicitly did **not** confirm replacing
AutonomyConfig or ContractValidator — the mandate was to migrate the *missing
pieces*.

Source paths in the card (`/home/erika/projects/tmp/coupling-architecture/governance/`)
were wrong; the real location is `src/coupling_architecture/governance/`. Both
trees (`projects/coupling-architecture/` and `projects/tmp/coupling-architecture/`)
are byte-identical for both files (`diff -q` clean).

---

## Sheckley-1 gate — what eidos already covered

The gate was run before any code was written. Result: **six capabilities were
already covered and were NOT re-migrated.**

| Legacy capability | eidos owner | Verdict |
|---|---|---|
| YAML contract loading (component-keyed) | `ComponentContractRegistry` (`governance/types.py`) loads `config/contracts/components.yaml` | COVERED |
| Component startup validation — methods, deps, circular deps, health checks | `ComponentContractValidator.validate_all()` | COVERED |
| Per-ActionPlan fail-closed enforcement (8 builtin checks) | `ContractValidator` (`governance/contract_validator.py`, Epic 7.10) | COVERED |
| Subsystem contract YAML *structural* validation | `scripts/config_validate.py` (LB-01, `3e64a1f`) | COVERED (shape only) |
| Voice contracts / ethical floor / tactical bounds | `voice_contract.py` + `validate_voice_contracts()` | COVERED |
| Invariant registry / enforcer | `governance/invariants.py` | COVERED |

AutonomyConfig does not touch contract *semantics*: it is pydantic service
settings plus the 14-YAML structural pass. So "replacement not confirmed"
resolves cleanly — AutonomyConfig covers config **shape**, not contract
**composition**. No replacement was attempted.

### Corroborating evidence for the gap

The five subsystem contract YAMLs (`config/contracts/{terminal,git,llm,network,file_ops}.yaml`,
declaring 33 distinct invariants) were validated structurally by LB-01 but
**loaded by no runtime code** — a grep for `contracts/` across `src/`, `scripts/`
and `tests/` returned only `config_validate.py`. An orphaned config family.

---

## Delivered

| File | Content |
|---|---|
| `src/autonomy_core/governance/action_contract.py` | `ActionContract`, `ActionContractRegistry`, `ActionContractBuilder`, `BUILTIN_BASE_CHECKS` + globals |
| `src/autonomy_core/governance/composition_validator.py` | `CompositionValidator`, `CompositionIssue`, `CompositionReport`, issue/severity enums + globals |
| `src/autonomy_core/governance/engine.py` | `GovernanceEngine.validate_composition()` |
| `scripts/validate_composition.py` | CLI gate — `--contracts-dir`, `--json`, `--critical-invariant`, `--strict`, `--gate` |
| `tests/test_action_contract.py` | registry / matching / compatibility / builder tests |
| `tests/test_composition_validator.py` | composition check tests + engine hook |
| `tests/test_validate_composition_cli.py` | CLI exit-code contract tests |

**Tests: 106 new, all green.** Module naming: `contract_loader.py` →
`action_contract.py` (avoids collision with the existing `contract_validator.py`
/ `component_contract.py` and states what the module holds);
`composition_validator.py` kept its name.

---

## Design decisions

- **D1 — module names.** See above.
- **D2 — contracts directory.** Default `<service-root>/config/contracts`, the
  *existing* family. A loader pointed at an empty directory would be an empty
  ritual (Carroll filter); this one consumes real eidos data on first run.
- **D3 — dual-schema ingest, no duplication.** Files with a `pattern:` key use
  the legacy action-contract schema; files with a `subsystem:` key are the
  existing eidos subsystem contracts, mapped via documented field correspondence
  (`tools` → match pattern, `invariants` → invariants, `resource_limits` →
  limits, `approval_required` → `approval.requires_human`, `coupling_gates` →
  coupling gates, `health_checks` → health checks). `components.yaml` is skipped
  — `ComponentContractRegistry` owns it. **No new YAML duplicating existing
  data**, which would create a second source of truth and violate the LB-01
  single-source principle.
- **D4 — critical invariants are opt-in.** `DEFAULT_CRITICAL_INVARIANTS` is an
  empty frozenset. The eidos ethical floor is enforced in code by
  `VoiceContractSet` / `validate_voice_contracts()`, not by the YAML contract
  set; defaulting to a non-empty set would fail the gate on every run and train
  operators to ignore it. Operators declare coverage via
  `--critical-invariant` or the constructor. The legacy module's hard-coded
  coupling-architecture names (`never_weaken_ethical_A_O`, `valence_floor`, …)
  were **not** ported.
- **D5 — conflicts scoped to co-applicable contracts.** Conflict checks run only
  over *pattern-compatible* pairs. The legacy version compared every pair, so
  unrelated subsystems with legitimately different limits produced quadratic
  false-positive noise.
- **D6 — no startup auto-wire.** `validate_composition()` is exposed on
  `GovernanceEngine` and as a CLI, but is deliberately **not** called from
  `validate_startup()`: wiring a design-time gate into boot changes service
  startup behaviour, and Decision #2 did not ask for that. Promote it to an
  `ExecStartPre` gate once the contract set is clean.

---

## Legacy defects found and fixed (not copied)

Eleven defects were identified in the reference implementation. Porting them
verbatim would have made the migrated code dead-on-arrival or actively harmful.

| # | Defect | Impact | Fix |
|---|---|---|---|
| 1 | `_contract_depends_on` read `contract.coupling_type` — a field `ActionContract` does not have | `AttributeError`; the circular-dependency check never ran | Pattern-compatibility check instead |
| 2 | `_find_cycles` appended one issue per rotation of the same cycle | Duplicate findings | Tarjan SCC — one issue per cycle |
| 3 | `_check_check_consistency` re-listed the registry inside a nested loop | O(n²) redundant work | Single pass, name→contract map |
| 4 | Hard-coded `critical_invariants` with coupling-architecture names | Legacy invariants fossilised into eidos | Opt-in, operator-declared (D4) |
| 5 | `matches()` called `.value` on `action_type`/`coupling_type`; eidos `ActionPlan` carries plain `str` | `AttributeError` on every match | Direct string comparison |
| 6 | Builtin fallback invented check names and hard-coded `max_tokens=4000` / `max_cpu_seconds=300` | Checks with no implementation; invented limits | Only checks `ContractValidator` implements; limits taken from the plan |
| 7 | Limit merging used a bare `min()` | `TypeError` on non-numeric limits | Type-guarded `_merge_limit` |
| 8 | `_check_resource_approval_conflicts` compared **every** pair | O(n²) false-positive noise | Pattern-compatibility scoping (D5) |
| 9 | `validate_contract_pair` called **four** methods that are never defined (`_check_pre_post_chain`, `_check_invariant_conflict`, `_check_resource_conflict`, `_check_approval_conflict`) | `AttributeError` unconditionally — the whole pair API was dead | All four implemented |
| 10 | Unknown pattern keys were silently ignored | A typo'd key made a contract match *every* action | Unknown keys fail closed |
| 11 | `_contract_depends_on` tested **both** directions in one predicate | Every producer/consumer pair became a false two-node cycle | Dependency is directional |

Defects #1, #5, #9 and #11 each independently made a documented feature unusable.
None of the four code paths had ever executed successfully.

---

## Real findings surfaced in eidos

Running the migrated validator over the live `config/contracts/` family
immediately surfaced two **genuine** composition defects:

1. **`git_push` is claimed by two subsystems with conflicting approval rules.**
   `git.yaml` declares `approval_required: true`; `network.yaml` lists `git_push`
   among its tools with `approval_required: false`. The same tool is therefore
   governed by contradictory contracts depending on which subsystem path an
   action takes. **ERROR-severity.**
2. **`git_push` concurrency disagrees.** `git.yaml` `max_concurrent: 2` vs
   `network.yaml` `max_concurrent: 5`. **WARNING-severity.**

Both are configuration-policy questions, not code questions, and were therefore
**not** changed unilaterally (Sheckley-1: approval policy is a driver decision).
Routed as a follow-up card.

Two apparent findings were investigated and rejected as false positives from
applying action-contract checks to subsystem-schema contracts:

- *check_consistency* fired on all five subsystems because they share an empty
  pre/post signature. Fixed: contracts with no condition signature are skipped.
- *invariant_coverage* demanded `voice_ethical_floor` from YAML subsystem
  contracts that enforce subsystem invariants, while the voice floor is enforced
  in code. Fixed by D4 (coverage is opt-in).

After both fixes the live set reports exactly the two genuine findings above.

---

## Usage

```bash
cd services/autonomy-core

# Human-readable gate
python scripts/validate_composition.py

# CI / systemd
python scripts/validate_composition.py --strict   # warnings block
python scripts/validate_composition.py --gate     # warnings advisory, errors block

# Machine-readable
python scripts/validate_composition.py --json

# Operator-declared coverage
python scripts/validate_composition.py --critical-invariant voice_ethical_floor
```

Exit codes mirror `config_validate.py`: `0` valid, `1` ERROR-severity issue,
`2` warnings only or contracts directory missing.

---

## Out of scope / follow-up

- **Resolving the `git_push` approval + concurrency conflict** — policy decision,
  routed as a follow-up card.
- **Promoting the CLI to an `ExecStartPre` gate** — deferred until the contract
  set is clean (D6).
- **Runtime consumption of action contracts** — the registry and builder are
  delivered and tested, but no tick-loop call site wires `build_action_contract()`
  into enforcement yet. `ContractValidator` remains the enforcement authority;
  wiring the builder in is a separate integration decision.