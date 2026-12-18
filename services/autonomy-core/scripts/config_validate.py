#!/usr/bin/env python3
"""Eidos config validation CLI — LB-01 (launch blocker).

Standalone validator for the autonomy-core YAML config set. Integrated as
``ExecStartPre=`` in ``systemd/autonomy-core.service`` so a corrupted config
blocks service startup before the tick loop can act on it (Sheckley-1:
invalid config = undefined behavior; this gate is the anti-Watchbird).

Validated config families (single-source files under ``config/`` plus the
service ``config.yaml``):

    thresholds.yaml        required sections + typed values (Phase 4.1)
    stress_detector.yaml   3-channel thresholds, hierarchy, cooldown
    surfaces.yaml          typed SurfacesConfig (forward-model inputs)
    teleological.yaml      teleological layer mapping
    psychometric.yaml      PsychometricValidator config (Phase 5.0.3)
    prers_mapping.yaml     PRERS dimension mapping per goal source
    policies/tools.yaml    ToolRegistry consumable (names, reversibility, sandbox)
    config.yaml            service settings (AutonomyConfig / pydantic)
    contracts/*.yaml       component contracts + subsystem contracts

Validation logic is NOT duplicated: thresholds/stress/tools validators are
imported from ``autonomy_core.config.base`` (the same functions the service
runs at startup), surfaces/psychometric use their typed loaders. The CLI adds
coverage for teleological/prers_mapping/contracts/config.yaml and a stable
exit-code contract for gates.

Exit codes (task LB-01):
    0  all configs valid
    1  at least one hard error (service must not start)
    2  warnings only (advisory)

Modes:
    (default)  0/1/2 per the contract above
    --strict   warnings promote to exit 1 — CI production gate
    --gate     warnings never block (exit 0) — systemd ExecStartPre mode;
               hard errors still exit 1 and block startup

Usage:
    python scripts/config_validate.py [--config-dir DIR] [--strict|--gate]
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

# --------------------------------------------------------------------------
# Import bootstrap: work both from an installed venv and from a bare checkout
# (ExecStartPre runs with the service venv; tests load this file by path).
# --------------------------------------------------------------------------
_SRC = Path(__file__).resolve().parents[2] / "src"
if _SRC.exists() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from autonomy_core.config.base import (  # noqa: E402
    AutonomyConfig,
    _validate_stress_data,
    _validate_thresholds_data,
    _validate_tools_data,
)
from autonomy_core.config.psychometric import (  # noqa: E402
    validate_psychometric_data,
)
from autonomy_core.config.surfaces import (  # noqa: E402
    SurfaceConfigError,
    SurfacesConfig,
)

DEFAULT_CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"

#: Subsystem contract files (everything in contracts/ except components.yaml).
_SUBSYSTEM_CONTRACTS = ("file_ops", "git", "llm", "network", "terminal")


# ============================================================================
# RESULT TYPES
# ============================================================================


@dataclass
class FileResult:
    """Validation outcome for one config file."""

    label: str
    path: Path
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class ValidationResult:
    """Aggregate outcome over the whole config set."""

    files: list[FileResult] = field(default_factory=list)

    @property
    def errors(self) -> list[str]:
        return [f"{fr.label}: {e}" for fr in self.files for e in fr.errors]

    @property
    def warnings(self) -> list[str]:
        return [f"{fr.label}: {w}" for fr in self.files for w in fr.warnings]

    @property
    def valid(self) -> bool:
        return not self.errors


# ============================================================================
# YAML READ HELPERS (collect issues instead of raising)
# ============================================================================


def _read_yaml(path: Path, fr: FileResult) -> Any | None:
    """Load *path* as YAML, appending parse/shape issues to *fr*."""
    try:
        if not path.exists():
            fr.errors.append(f"config not found: {path}")
            return None
        with path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        return data
    except yaml.YAMLError as exc:
        fr.errors.append(f"YAML parse error: {exc}")
        return None
    except OSError as exc:
        fr.errors.append(f"unreadable: {exc}")
        return None


def _require_mapping(path: Path, fr: FileResult) -> dict[str, Any] | None:
    data = _read_yaml(path, fr)
    if data is None and fr.errors:
        return None
    if not isinstance(data, dict):
        fr.errors.append(f"must be a YAML mapping, got {type(data).__name__}")
        return None
    return data


# ============================================================================
# PER-FILE VALIDATORS
# ============================================================================


def _validate_thresholds(config_dir: Path, result: ValidationResult) -> None:
    fr = FileResult("thresholds", config_dir / "thresholds.yaml")
    data = _require_mapping(fr.path, fr)
    if data is not None:
        _validate_thresholds_data(data, fr.errors)
    result.files.append(fr)


def _validate_stress_detector(config_dir: Path, result: ValidationResult) -> None:
    fr = FileResult("stress_detector", config_dir / "stress_detector.yaml")
    data = _require_mapping(fr.path, fr)
    if data is not None:
        _validate_stress_data(data, fr.errors)
        if "voice_profiles" not in data:
            fr.warnings.append(
                "voice_profiles section absent — voice-profile staleness "
                "detection falls back to fail-soft defaults"
            )
    result.files.append(fr)


def _validate_surfaces(config_dir: Path, result: ValidationResult) -> None:
    fr = FileResult("surfaces", config_dir / "surfaces.yaml")
    try:
        SurfacesConfig.from_yaml(fr.path)
    except FileNotFoundError:
        fr.errors.append(f"config not found: {fr.path}")
    except SurfaceConfigError as exc:
        fr.errors.append(f"surfaces config invalid: {exc}")
    except Exception as exc:  # fail-closed: unexpected shape = error
        fr.errors.append(f"surfaces validation crashed: {type(exc).__name__}: {exc}")
    result.files.append(fr)


def _validate_teleological(config_dir: Path, result: ValidationResult) -> None:
    fr = FileResult("teleological", config_dir / "teleological.yaml")
    data = _require_mapping(fr.path, fr)
    if data is not None and not data:
        fr.warnings.append(
            "teleological.yaml is empty — all thresholds fall back to code "
            "defaults (scheduled_times, atrophy, valence, PRERS-11 baseline)"
        )
    result.files.append(fr)


def _validate_psychometric(config_dir: Path, result: ValidationResult) -> None:
    fr = FileResult("psychometric", config_dir / "psychometric.yaml")
    data = _require_mapping(fr.path, fr)
    if data is not None:
        validate_psychometric_data(data, fr.errors, source=str(fr.path))
    result.files.append(fr)


def _validate_prers_mapping(config_dir: Path, result: ValidationResult) -> None:
    fr = FileResult("prers_mapping", config_dir / "prers_mapping.yaml")
    data = _require_mapping(fr.path, fr)
    if data is not None and not data:
        fr.warnings.append(
            "prers_mapping.yaml is empty — goal sources lose their PRERS "
            "dimension mapping (goal_generator/meaning_engine fail-soft)"
        )
    result.files.append(fr)


def _validate_tool_policies(config_dir: Path, result: ValidationResult) -> None:
    fr = FileResult("tool_policies", config_dir / "policies" / "tools.yaml")
    data = _require_mapping(fr.path, fr)
    if data is not None:
        _validate_tools_data(data, fr.errors)
    result.files.append(fr)


def _validate_service_config(config_dir: Path, result: ValidationResult) -> None:
    """Validate the service config.yaml (pydantic AutonomyConfig)."""
    path = config_dir.parent / "config.yaml"
    fr = FileResult("service_config", path)
    data = _require_mapping(path, fr)
    if data is not None:
        try:
            config = AutonomyConfig(**data)
        except Exception as exc:  # pydantic ValidationError and friends
            detail = getattr(exc, "errors", lambda: None)()
            if detail:
                for item in detail:
                    fr.errors.append(f"config.yaml invalid: {item}")
            else:
                fr.errors.append(f"config.yaml invalid: {type(exc).__name__}: {exc}")
        else:
            tick = getattr(config, "tick_interval", None)
            if isinstance(tick, (int, float)) and tick > 3600:
                fr.warnings.append(
                    f"tick_interval={tick}s is very high — responsiveness "
                    "degrades beyond 3600s"
                )
            port = getattr(config, "metrics_port", None)
            if port == 0:
                fr.warnings.append(
                    "metrics_port=0 (ephemeral) — Prometheus scrape targets "
                    "become unstable in production"
                )
    result.files.append(fr)


def _validate_component_contract(path: Path, fr: FileResult) -> None:
    data = _require_mapping(path, fr)
    if data is None:
        return
    components = data.get("components")
    if not isinstance(components, list):
        fr.errors.append("'components' must be a list")
        return
    for index, comp in enumerate(components):
        if not isinstance(comp, dict):
            fr.errors.append(f"components[{index}] must be a mapping")
            continue
        name = comp.get("component_name")
        if not isinstance(name, str) or not name:
            fr.errors.append(f"components[{index}] missing valid 'component_name'")
        status = comp.get("status")
        if not isinstance(status, str) or not status:
            fr.errors.append(f"components[{index}] ({name}) missing valid 'status'")
        if "description" not in comp:
            fr.errors.append(f"components[{index}] ({name}) missing 'description'")


def _validate_subsystem_contract(path: Path, fr: FileResult) -> None:
    data = _require_mapping(path, fr)
    if data is None:
        return
    subsystem = data.get("subsystem")
    if not isinstance(subsystem, str) or not subsystem:
        fr.errors.append("missing valid 'subsystem'")
    tools = data.get("tools")
    if not isinstance(tools, list) or not tools:
        fr.errors.append("'tools' must be a non-empty list")
    invariants = data.get("invariants")
    if not isinstance(invariants, list):
        fr.errors.append("'invariants' must be a list")
    approval = data.get("approval_required")
    if approval is not None and not isinstance(approval, bool):
        fr.errors.append(f"'approval_required' must be bool, got {approval!r}")


def _validate_contracts(config_dir: Path, result: ValidationResult) -> None:
    contracts_dir = config_dir / "contracts"
    if not contracts_dir.exists():
        fr = FileResult("contract:components", contracts_dir / "components.yaml")
        fr.errors.append(f"contracts directory not found: {contracts_dir}")
        result.files.append(fr)
        return

    components_path = contracts_dir / "components.yaml"
    fr = FileResult("contract:components", components_path)
    _validate_component_contract(components_path, fr)
    result.files.append(fr)

    for name in _SUBSYSTEM_CONTRACTS:
        path = contracts_dir / f"{name}.yaml"
        fr = FileResult(f"contract:{name}", path)
        _validate_subsystem_contract(path, fr)
        result.files.append(fr)


# ============================================================================
# AGGREGATE
# ============================================================================


def validate_config_set(config_dir: Path) -> ValidationResult:
    """Validate the full autonomy-core config set under *config_dir*.

    Never raises for config problems — every issue lands in the result so a
    gate can report all defects in one pass (aggregated, like
    ``AutonomyConfig.validate_configs``).
    """
    result = ValidationResult()
    config_dir = Path(config_dir)
    if not config_dir.exists() or not config_dir.is_dir():
        fr = FileResult("config_dir", config_dir)
        fr.errors.append(f"config directory not found: {config_dir}")
        result.files.append(fr)
        return result

    _validate_thresholds(config_dir, result)
    _validate_stress_detector(config_dir, result)
    _validate_surfaces(config_dir, result)
    _validate_teleological(config_dir, result)
    _validate_psychometric(config_dir, result)
    _validate_prers_mapping(config_dir, result)
    _validate_tool_policies(config_dir, result)
    _validate_service_config(config_dir, result)
    _validate_contracts(config_dir, result)
    return result


# ============================================================================
# CLI
# ============================================================================


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate the eidos autonomy-core config set (LB-01 gate)."
    )
    parser.add_argument(
        "--config-dir",
        type=Path,
        default=DEFAULT_CONFIG_DIR,
        help="Config directory to validate (default: service config/)",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--strict",
        action="store_true",
        help="promote warnings to failures (exit 1) — CI production gate",
    )
    mode.add_argument(
        "--gate",
        action="store_true",
        help="warnings never block (exit 0) — systemd ExecStartPre mode",
    )
    args = parser.parse_args(argv)

    result = validate_config_set(args.config_dir)

    for fr in result.files:
        for error in fr.errors:
            print(f"ERROR  [{fr.label}] {error}")
        for warning in fr.warnings:
            print(f"WARN   [{fr.label}] {warning}")

    n_files = len(result.files)
    if result.errors:
        print(
            f"\nCONFIG VALIDATION FAILED: {len(result.errors)} error(s) "
            f"across {n_files} config file(s)"
        )
        return 1

    if result.warnings:
        print(
            f"\nCONFIG VALID: {len(result.warnings)} warning(s) "
            f"across {n_files} config file(s)"
        )
        if args.strict:
            print("--strict: warnings treated as failures")
            return 1
        if args.gate:
            return 0
        return 2

    print(f"\nCONFIG VALID: {n_files} config file(s), no errors, no warnings")
    return 0


if __name__ == "__main__":
    sys.exit(main())