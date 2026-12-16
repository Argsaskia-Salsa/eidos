"""Phase 5.0.3 — PsychometricValidator configuration (single source).

Typed loader for ``services/autonomy-core/config/psychometric.yaml``.
PsychometricValidator is a LIBRARY inside autonomy-core (G1 §1 — not a
prers-service duplication); this config module is its single source of
thresholds, conditional-execution gates (T10.2) and weekly schedule.

Ported from ``coupling_architecture.psychometric_validation``:
- Cronbach alpha / McDonald omega reliability minimums (0.7 / 0.7)
- IRT minimum participants (50) and DIF minimum group size (10) — T10.2
  conditional execution
- Fairness pass cutoff (0.5) and 4/5-rule adverse impact threshold (0.8)
- PRERS-11 dimension names (validated against
  ``eidos_shared.types.PRERS_DIMENSIONS`` — indices are load-bearing)

Conventions: frozen dataclasses, type hints; startup validation raises
:class:`PsychometricConfigError` aggregating every issue.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from eidos_shared.types import PRERS_DIMENSIONS

#: Service-root config directory (``services/autonomy-core/config``).
CONFIG_DIR: Path = Path(__file__).parents[3] / "config"

#: Default location of psychometric.yaml (task 5.0.3).
PSYCHOMETRIC_YAML: Path = CONFIG_DIR / "psychometric.yaml"

#: Cron expression shape: 5 whitespace-separated fields.
_CRON_FIELD_RE = re.compile(r"^\S+\s+\S+\s+\S+\s+\S+\s+\S+$")


class PsychometricConfigError(RuntimeError):
    """Raised when psychometric.yaml is missing, unparseable or invalid.

    Attributes:
        issues: Human-readable validation problems found.
    """

    def __init__(self, issues: list[str]) -> None:
        self.issues = list(issues)
        super().__init__(
            "Psychometric configuration validation failed:\n- " + "\n- ".join(self.issues)
        )


@dataclass(frozen=True)
class PsychometricConfig:
    """Frozen PsychometricValidator configuration (task 5.0.3).

    Field names mirror the YAML sections so the single source stays
    traceable: ``reliability``, ``irt``, ``dif``, ``fairness``, ``schedule``.
    """

    dimensions: tuple[str, ...] = tuple(PRERS_DIMENSIONS)
    cronbach_alpha_min: float = 0.7
    mcdonald_omega_min: float = 0.7
    irt_min_participants: int = 50
    irt_models: tuple[str, ...] = ("1pl", "2pl", "3pl")
    dif_min_group_size: int = 10
    fairness_pass_cutoff: float = 0.5
    fairness_impact_ratio_min: float = 0.8
    schedule_cadence: str = "weekly"
    schedule_cron: str = "0 2 * * 1"
    systemd_timer: str = "psychometric-validation.timer"
    samples_source: str = "prers_baseline_collector"

    @classmethod
    def from_mapping(cls, data: dict[str, Any], *, source: str = "<mapping>") -> PsychometricConfig:
        """Build a validated frozen config from a parsed psychometric.yaml.

        Raises:
            PsychometricConfigError: Aggregating every structural/range problem,
                including any drift from ``eidos_shared.types.PRERS_DIMENSIONS``.
        """
        issues: list[str] = []

        def _unit_float(value: Any, label: str, default: float) -> float:
            if isinstance(value, (int, float)) and not isinstance(value, bool) and 0.0 < float(value) <= 1.0:
                return float(value)
            issues.append(f"{source}: {label} must be in (0, 1], got {value!r}")
            return default

        def _pos_int(value: Any, label: str, default: int) -> int:
            if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
                return value
            issues.append(f"{source}: {label} must be an integer >= 1, got {value!r}")
            return default

        def _section(key: str) -> dict[str, Any]:
            value = data.get(key)
            if isinstance(value, dict):
                return value
            issues.append(f"{source}: missing or non-mapping section '{key}'")
            return {}

        # -- dimensions (single-source check against eidos_shared) ----------
        raw_dims = data.get("dimensions")
        if not isinstance(raw_dims, list) or not raw_dims:
            issues.append(f"{source}: dimensions must be a non-empty list")
            dimensions = tuple(PRERS_DIMENSIONS)
        else:
            dimensions = tuple(str(d) for d in raw_dims)
            if list(dimensions) != list(PRERS_DIMENSIONS):
                issues.append(
                    f"{source}: dimensions must equal eidos_shared.types.PRERS_DIMENSIONS exactly "
                    f"(order is load-bearing); got {list(dimensions)}"
                )

        reliability = _section("reliability")
        irt = _section("irt")
        dif = _section("dif")
        fairness = _section("fairness")
        schedule = _section("schedule")

        cronbach_alpha_min = _unit_float(
            reliability.get("cronbach_alpha_min", 0.7), "reliability.cronbach_alpha_min", 0.7
        )
        mcdonald_omega_min = _unit_float(
            reliability.get("mcdonald_omega_min", 0.7), "reliability.mcdonald_omega_min", 0.7
        )

        irt_min_participants = _pos_int(
            irt.get("min_participants", 50), "irt.min_participants", 50
        )
        irt_models_raw = irt.get("models", ["1pl", "2pl", "3pl"])
        if not isinstance(irt_models_raw, list) or not all(
            isinstance(m, str) and m in ("1pl", "2pl", "3pl") for m in irt_models_raw
        ):
            issues.append(
                f"{source}: irt.models must be a list drawn from ['1pl', '2pl', '3pl'], "
                f"got {irt_models_raw!r}"
            )
            irt_models_raw = ["1pl", "2pl", "3pl"]

        dif_min_group_size = _pos_int(dif.get("min_group_size", 10), "dif.min_group_size", 10)

        fairness_pass_cutoff = _unit_float(
            fairness.get("pass_cutoff", 0.5), "fairness.pass_cutoff", 0.5
        )
        fairness_impact_ratio_min = _unit_float(
            fairness.get("impact_ratio_min", 0.8), "fairness.impact_ratio_min", 0.8
        )

        schedule_cadence = schedule.get("cadence", "weekly")
        if not isinstance(schedule_cadence, str) or schedule_cadence != "weekly":
            issues.append(f"{source}: schedule.cadence must be 'weekly', got {schedule_cadence!r}")
            schedule_cadence = "weekly"

        schedule_cron = schedule.get("cron", "0 2 * * 1")
        if not isinstance(schedule_cron, str) or not _CRON_FIELD_RE.match(schedule_cron):
            issues.append(
                f"{source}: schedule.cron must be a 5-field cron expression, got {schedule_cron!r}"
            )
            schedule_cron = "0 2 * * 1"

        systemd_timer = schedule.get("systemd_timer", "psychometric-validation.timer")
        if not isinstance(systemd_timer, str) or not systemd_timer:
            issues.append(f"{source}: schedule.systemd_timer must be a non-empty string")
            systemd_timer = "psychometric-validation.timer"

        samples_source = schedule.get("samples_source", "prers_baseline_collector")
        if not isinstance(samples_source, str) or not samples_source:
            issues.append(f"{source}: schedule.samples_source must be a non-empty string")
            samples_source = "prers_baseline_collector"

        config = cls(
            dimensions=dimensions,
            cronbach_alpha_min=cronbach_alpha_min,
            mcdonald_omega_min=mcdonald_omega_min,
            irt_min_participants=irt_min_participants,
            irt_models=tuple(str(m) for m in irt_models_raw),
            dif_min_group_size=dif_min_group_size,
            fairness_pass_cutoff=fairness_pass_cutoff,
            fairness_impact_ratio_min=fairness_impact_ratio_min,
            schedule_cadence=schedule_cadence,
            schedule_cron=schedule_cron,
            systemd_timer=str(systemd_timer),
            samples_source=str(samples_source),
        )
        if issues:
            raise PsychometricConfigError(issues)
        return config


def load_psychometric_config(path: Path | None = None) -> PsychometricConfig:
    """Load and validate ``psychometric.yaml`` (task 5.0.3).

    Raises:
        PsychometricConfigError: If the file is missing, unparseable or invalid.
    """
    target = path or PSYCHOMETRIC_YAML
    try:
        if not target.exists():
            raise PsychometricConfigError([f"psychometric config not found: {target}"])
        with target.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        if not isinstance(data, dict):
            raise PsychometricConfigError([f"psychometric config must be a mapping: {target}"])
    except yaml.YAMLError as exc:
        raise PsychometricConfigError([f"psychometric config parse error ({target}): {exc}"]) from exc
    except OSError as exc:
        raise PsychometricConfigError([f"psychometric config unreadable ({target}): {exc}"]) from exc
    return PsychometricConfig.from_mapping(data, source=str(target))


def validate_psychometric_data(data: dict[str, Any], issues: list[str], *, source: str = "psychometric.yaml") -> None:
    """Startup-validation hook used by :meth:`AutonomyConfig.validate_configs`.

    Appends every problem to ``issues`` instead of raising, matching the
    ``_validate_*_data(data, issues)`` convention of ``config/base.py``.
    """
    try:
        PsychometricConfig.from_mapping(data, source=source)
    except PsychometricConfigError as exc:
        issues.extend(exc.issues)
