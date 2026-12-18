"""
FreeEnergyMetric — variational free energy for model evaluation (Phase 4.14).

Ported in spirit from the coupling-architecture prototype
(``CouplingMonitor.compute_free_energy`` in ``coupling_monitor.py``) and
re-grounded for the Phase 4 reality grounding stack per
``migration_plans/PHASE4_KANBAN.md`` §14 (4.14.1):

    F = error_weight * prediction_error^2 * precision - entropy

Variational reading — ``F = E_q[log q(s) - log p(s,o)] = complexity -
accuracy`` — is realized as:

* ``surprise``   — the precision-weighted squared prediction error
  (``free_energy.error_weight`` * ε² * precision): the accuracy-loss term
  (a negative log-likelihood stand-in). Higher error or higher precision on
  that error raises free energy.
* ``complexity`` — the coupling entropy baseline (thresholds.yaml
  ``coupling_entropy``): a posterior-spread allowance. When
  ``free_energy.entropy_subtract`` is true it enters F with a negative
  sign, so high-entropy (exploratory) couplings carry a lower free-energy
  penalty for the same error — mirroring the coupling_precision /
  coupling_entropy philosophy (protective couplings: high precision + low
  entropy; exploratory couplings: low precision + high entropy).

With ``entropy_subtract`` true, ``F = surprise - complexity``; with it
false, ``F = surprise`` (the entropy baseline is still reported for
diagnostics). Lower F = better model fit for the coupling.

Constants and per-coupling baselines come from thresholds.yaml (G1 §1):
``free_energy.error_weight`` (default 0.5), ``free_energy.entropy_subtract``
(default true), ``coupling_precision`` and ``coupling_entropy`` sections.
The module-level ``DEFAULT_COUPLING_PRECISION`` / ``DEFAULT_COUPLING_ENTROPY``
maps mirror thresholds.yaml so the metric works config-free; a drift test
fails if they diverge from the YAML.

Config hook (Phase 4.1 — thresholds.yaml, fail-soft): a duck-typed
``config.load_thresholds()`` is consulted at construction; values in the
``free_energy`` / ``coupling_precision`` / ``coupling_entropy`` sections
override the constructor defaults when present and valid (repo pattern —
4.5/4.12/4.13); missing or invalid values fall back per-key with a warning
in :attr:`config_warnings`.

Consumers:

* **4.15 Tick Integration** — PREDICT/LEARN steps evaluate the world model
  via :meth:`evaluate_model` (per-coupling free energies from stress or
  prediction errors).
* **4.11 CounterfactualPatch** — ranks alternative plans by the free-energy
  delta they induce (action-level ranking uses
  :class:`~autonomy_core.expected_free_energy.ExpectedFreeEnergy`; this
  metric scores coupling-level model fit).

Affordance-outcome evaluation (Phase 7.7 — Epic 7.7.2):
:meth:`evaluate_channel_outcome` scores an executed affordance/coupling by
comparing predicted vs measured valence/arousal/clarity (Anokhin's
acceptor-of-results feedback): per-channel deviations are pooled as one
RMS prediction error and grounded through :meth:`compute` with the
coupling's precision/entropy baselines. Role separation (Sheckley-2):
action-level policy selection stays with
``ExpectedFreeEnergy.select_coupling`` (pre-execution G-minimization);
this metric scores model fit after execution.

No cross-service imports (ADR 003): the module is self-contained and the
config object is duck-typed.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

# ----------------------------------------------------------------------
# Formula constants (thresholds.yaml ``free_energy`` section defaults)
# ----------------------------------------------------------------------
DEFAULT_ERROR_WEIGHT: float = 0.5  # 0.5 * error^2 * precision
DEFAULT_ENTROPY_SUBTRACT: bool = True  # subtract the entropy allowance
DEFAULT_PRECISION: float = 1.0  # unknown-coupling fallback (prototype)
DEFAULT_ENTROPY: float = 0.5  # unknown-coupling fallback (prototype)
STRESS_SCALE: float = 1.2  # prototype: pred_error = min(1, stress * 1.2)

# Per-coupling baselines mirroring thresholds.yaml (coupling_precision /
# coupling_entropy sections). Kept in sync by a drift test.
DEFAULT_COUPLING_PRECISION: dict[str, float] = {
    "ethical_A_O": 2.0,
    "strategic_A_W": 1.0,
    "tactical_A_W": 1.0,
    "pattern_A_W": 0.8,
    "exploratory_A_W": 0.5,
    "meta_A_W": 1.2,
    "reflexive_A_O": 1.5,
    "corrective_A_W": 1.0,
    "adaptive_A_A": 0.8,
    "continual_A_W": 0.7,
    "reflexive_A_W": 1.0,
}
DEFAULT_COUPLING_ENTROPY: dict[str, float] = {
    "ethical_A_O": 0.3,
    "strategic_A_W": 0.5,
    "tactical_A_W": 0.4,
    "pattern_A_W": 0.5,
    "exploratory_A_W": 0.7,
    "meta_A_W": 0.6,
    "reflexive_A_O": 0.4,
    "corrective_A_W": 0.5,
    "adaptive_A_A": 0.6,
    "continual_A_W": 0.8,
    "reflexive_A_W": 0.5,
}

# Outcome channels for affordance-outcome evaluation (Phase 7.7), aligned
# with ``expected_free_energy.CHANNELS``. Kept local: this module stays
# self-contained (no import edge → no cycle risk). A drift test guards
# the alignment.
OUTCOME_CHANNELS: tuple[str, ...] = ("valence", "arousal", "clarity")


@dataclass(frozen=True)
class FreeEnergyResult:
    """Decomposition of one variational free energy evaluation.

    Attributes:
        free_energy: F — ``surprise - complexity`` when ``entropy_subtract``
            is true, else ``surprise``. Lower = better model fit.
        surprise: ``error_weight * error**2 * precision`` (accuracy loss).
        complexity: the entropy allowance used (0.0 when no coupling and no
            explicit entropy; the coupling baseline otherwise).
        precision: precision weight applied (>= 0).
        error: prediction error squared-input (>= 0 after stress clamping).
        coupling: coupling name the evaluation is grounded on, if any.
    """

    free_energy: float
    surprise: float
    complexity: float
    precision: float
    error: float
    coupling: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "free_energy": self.free_energy,
            "surprise": self.surprise,
            "complexity": self.complexity,
            "precision": self.precision,
            "error": self.error,
            "coupling": self.coupling,
        }


@dataclass(frozen=True)
class ModelEvaluation:
    """Aggregate free-energy evaluation of a world model (4.15 LEARN hook).

    Attributes:
        per_coupling: coupling name → :class:`FreeEnergyResult`.
        total_free_energy: sum of per-coupling free energies.
        mean_free_energy: mean over couplings (0.0 when none).
        max_free_energy / min_free_energy: extremes (0.0 when none).
        best_coupling: coupling with the lowest F (ties → alphabetical).
        worst_coupling: coupling with the highest F (ties → alphabetical).
        acceptable: ``mean_free_energy <= acceptance_threshold`` when a
            threshold was given, else None (also None for an empty model).
        n_couplings: number of couplings evaluated.
    """

    per_coupling: dict[str, FreeEnergyResult]
    total_free_energy: float
    mean_free_energy: float
    max_free_energy: float
    min_free_energy: float
    best_coupling: str | None
    worst_coupling: str | None
    acceptable: bool | None
    n_couplings: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "per_coupling": {k: v.to_dict() for k, v in self.per_coupling.items()},
            "total_free_energy": self.total_free_energy,
            "mean_free_energy": self.mean_free_energy,
            "max_free_energy": self.max_free_energy,
            "min_free_energy": self.min_free_energy,
            "best_coupling": self.best_coupling,
            "worst_coupling": self.worst_coupling,
            "acceptable": self.acceptable,
            "n_couplings": self.n_couplings,
        }


class FreeEnergyMetric:
    """Variational free energy (surprise + complexity) for model evaluation.

    Args:
        error_weight: multiplier on the precision-weighted squared error
            (thresholds.yaml ``free_energy.error_weight``, default 0.5).
            Must be > 0.
        entropy_subtract: subtract the coupling entropy allowance from F
            (thresholds.yaml ``free_energy.entropy_subtract``, default True).
        coupling_precision: optional per-coupling precision overrides,
            merged over :data:`DEFAULT_COUPLING_PRECISION`.
        coupling_entropy: optional per-coupling entropy overrides, merged
            over :data:`DEFAULT_COUPLING_ENTROPY`.
        config: duck-typed config exposing ``load_thresholds()``; the
            ``free_energy`` / ``coupling_precision`` / ``coupling_entropy``
            sections override the constructor values when present (fail-soft,
            per-key warnings in :attr:`config_warnings`).

    Raises:
        ValueError: on non-numeric or out-of-range constructor arguments.
    """

    def __init__(
        self,
        error_weight: float = DEFAULT_ERROR_WEIGHT,
        entropy_subtract: bool = DEFAULT_ENTROPY_SUBTRACT,
        coupling_precision: Mapping[str, float] | None = None,
        coupling_entropy: Mapping[str, float] | None = None,
        config: Any | None = None,
    ) -> None:
        self.error_weight: float = self._validated_error_weight(error_weight)
        self.entropy_subtract: bool = bool(entropy_subtract)
        self.coupling_precision: dict[str, float] = self._validated_coupling_map(
            "coupling_precision", coupling_precision, DEFAULT_COUPLING_PRECISION
        )
        self.coupling_entropy: dict[str, float] = self._validated_coupling_map(
            "coupling_entropy", coupling_entropy, DEFAULT_COUPLING_ENTROPY
        )

        #: Warnings accumulated while applying config overrides (fail-soft).
        self.config_warnings: list[str] = []
        self._load_error: str | None = None

        self._apply_config_overrides(config)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def coupling_names(self) -> tuple[str, ...]:
        """Sorted names of all couplings with a known baseline."""
        return tuple(
            sorted(set(self.coupling_precision) | set(self.coupling_entropy))
        )

    def compute(
        self,
        error: float,
        precision: float | None = None,
        entropy: float | None = None,
        coupling: str | None = None,
    ) -> FreeEnergyResult:
        """Compute one variational free energy evaluation.

        Args:
            error: prediction error ε (squared internally; sign is
                irrelevant). Must be numeric.
            precision: explicit precision weight; when None, resolved from
                the coupling baseline (unknown coupling → 1.0) or 1.0 when
                no coupling is given. Must be >= 0 when given.
            entropy: explicit entropy allowance; when None, resolved from
                the coupling baseline (unknown coupling → 0.5) or 0.0 when
                no coupling is given. Must be >= 0 when given.
            coupling: coupling name grounding the precision/entropy lookup.

        Returns:
            :class:`FreeEnergyResult` with the surprise/complexity/F split.

        Raises:
            ValueError: on non-numeric inputs or negative precision/entropy.
        """
        error_value = self._validated_number("error", error)
        if precision is not None:
            precision_value = self._validated_non_negative("precision", precision)
        elif coupling is not None:
            precision_value = self.coupling_precision.get(coupling, DEFAULT_PRECISION)
        else:
            precision_value = DEFAULT_PRECISION
        if entropy is not None:
            entropy_value = self._validated_non_negative("entropy", entropy)
        elif coupling is not None:
            entropy_value = self.coupling_entropy.get(coupling, DEFAULT_ENTROPY)
        else:
            entropy_value = 0.0

        surprise = self.error_weight * error_value**2 * precision_value
        free_energy = surprise - entropy_value if self.entropy_subtract else surprise
        return FreeEnergyResult(
            free_energy=float(free_energy),
            surprise=float(surprise),
            complexity=float(entropy_value),
            precision=float(precision_value),
            error=float(error_value),
            coupling=coupling,
        )

    def compute_coupling_free_energies(
        self,
        stress_level: float,
        couplings_affected: Any | None = None,
    ) -> dict[str, float]:
        """Per-coupling free energies from a stress signal (prototype port).

        ``pred_error = min(1.0, stress_level * STRESS_SCALE)`` (clamped to
        >= 0), then ``F = error_weight * pred_error**2 * precision -
        entropy`` per coupling using the coupling baselines.

        Args:
            stress_level: aggregate stress signal level (numeric; negative
                values clamp to a zero error).
            couplings_affected: iterable of coupling names to score. None or
                empty → all known couplings (prototype falsy semantics).
                Unknown names are scored with the fallback baselines
                (precision 1.0, entropy 0.5).

        Returns:
            Mapping coupling name → free energy F.

        Raises:
            ValueError: on non-numeric stress_level or non-string names.
        """
        stress_value = self._validated_number("stress_level", stress_level)
        pred_error = min(1.0, max(0.0, stress_value * STRESS_SCALE))

        if couplings_affected is None:
            names: list[str] = list(self.coupling_names)
        else:
            try:
                items = list(couplings_affected)
            except TypeError as exc:
                raise ValueError(
                    f"couplings_affected must be an iterable of names, got {couplings_affected!r}"
                ) from exc
            for item in items:
                if not isinstance(item, str):
                    raise ValueError(
                        f"couplings_affected entries must be strings, got {item!r}"
                    )
            names = items if items else list(self.coupling_names)

        return {
            name: self.compute(error=pred_error, coupling=name).free_energy
            for name in names
        }

    def evaluate_model(
        self,
        prediction_errors: Mapping[str, float],
        acceptance_threshold: float | None = None,
    ) -> ModelEvaluation:
        """Evaluate a world model from per-coupling prediction errors.

        Args:
            prediction_errors: mapping coupling name → prediction error ε.
            acceptance_threshold: optional mean-F ceiling; when given,
                ``acceptable = mean_free_energy <= acceptance_threshold``.

        Returns:
            :class:`ModelEvaluation` with per-coupling results and
            aggregates. An empty mapping yields zero aggregates,
            ``best_coupling``/``worst_coupling``/``acceptable`` = None.

        Raises:
            ValueError: on a non-mapping input, non-string keys, non-numeric
                values, or a non-numeric threshold.
        """
        if not isinstance(prediction_errors, Mapping):
            raise ValueError(
                f"prediction_errors must be a mapping, got {type(prediction_errors).__name__}"
            )
        if acceptance_threshold is not None:
            acceptance_threshold = self._validated_number(
                "acceptance_threshold", acceptance_threshold
            )

        per_coupling: dict[str, FreeEnergyResult] = {}
        for name, value in prediction_errors.items():
            if not isinstance(name, str):
                raise ValueError(
                    f"prediction_errors keys must be coupling names (str), got {name!r}"
                )
            per_coupling[name] = self.compute(
                error=self._validated_number(f"prediction_errors[{name!r}]", value),
                coupling=name,
            )

        if not per_coupling:
            return ModelEvaluation(
                per_coupling={},
                total_free_energy=0.0,
                mean_free_energy=0.0,
                max_free_energy=0.0,
                min_free_energy=0.0,
                best_coupling=None,
                worst_coupling=None,
                acceptable=None,
                n_couplings=0,
            )

        values = {name: res.free_energy for name, res in per_coupling.items()}
        ordered = sorted(values)  # deterministic tie-breaks
        total = sum(values.values())
        mean = total / len(values)
        best = min(ordered, key=lambda n: values[n])
        worst = max(ordered, key=lambda n: values[n])
        acceptable = (
            None if acceptance_threshold is None else bool(mean <= acceptance_threshold)
        )
        return ModelEvaluation(
            per_coupling=per_coupling,
            total_free_energy=float(total),
            mean_free_energy=float(mean),
            max_free_energy=float(values[worst]),
            min_free_energy=float(values[best]),
            best_coupling=best,
            worst_coupling=worst,
            acceptable=acceptable,
            n_couplings=len(values),
        )

    def evaluate_channel_outcome(
        self,
        predicted_outcome: Mapping[str, float],
        measured_outcome: Mapping[str, float],
        coupling: str | None = None,
    ) -> FreeEnergyResult:
        """Variational free energy of an executed affordance's outcome.

        Phase 7.7 (Epic 7.7.2) — affordance-evaluation integration: pools
        the per-channel deviations between a predicted outcome and the
        measured outcome (Anokhin's acceptor-of-results feedback; e.g. an
        ``OutcomeRecord`` field mapping or an ActivateStep post-action
        measurement) into one RMS prediction error, then scores it through
        :meth:`compute` with the coupling's precision/entropy baselines::

            error = sqrt(mean(deviation**2))   over shared outcome channels
            F     = error_weight * error**2 * precision - entropy
                  = error_weight * mean(deviation**2) * precision - entropy

        Args:
            predicted_outcome: predicted per-channel values (mapping with
                :data:`OUTCOME_CHANNELS` keys; extra keys ignored).
            measured_outcome: measured per-channel values (mapping).
            coupling: coupling name grounding the precision/entropy lookup
                (None → fallback baselines, as in :meth:`compute`).

        Returns:
            :class:`FreeEnergyResult` (``error`` is the pooled RMS error).

        Raises:
            ValueError: on non-mapping inputs, non-string keys,
                non-numeric values, or when no outcome channel is shared
                between the two mappings (explicit failure — an empty
                evaluation would masquerade as a perfect fit).
        """
        predicted = self._validated_channel_map("predicted_outcome", predicted_outcome)
        measured = self._validated_channel_map("measured_outcome", measured_outcome)
        shared = [ch for ch in OUTCOME_CHANNELS if ch in predicted and ch in measured]
        if not shared:
            raise ValueError(
                "predicted_outcome and measured_outcome share no outcome "
                f"channels ({', '.join(OUTCOME_CHANNELS)})"
            )
        deviations = [predicted[ch] - measured[ch] for ch in shared]
        rms_error = (sum(d * d for d in deviations) / len(deviations)) ** 0.5
        return self.compute(error=rms_error, coupling=coupling)

    # ------------------------------------------------------------------
    # Config integration (Phase 4.1 — thresholds.yaml hook, fail-soft)
    # ------------------------------------------------------------------

    def _apply_config_overrides(self, config: Any | None) -> None:
        """Apply optional thresholds.yaml sections, fail-soft per key."""
        if config is None:
            return
        try:
            thresholds = config.load_thresholds()
        except Exception:  # fail-soft by design
            self.config_warnings.append("thresholds load failed; using defaults")
            self._load_error = "thresholds load failed"
            return

        section = (thresholds or {}).get("free_energy")
        if isinstance(section, Mapping):
            weight = section.get("error_weight")
            if weight is not None:
                if self._is_positive_number(weight):
                    self.error_weight = float(weight)
                else:
                    self.config_warnings.append(
                        "free_energy.error_weight invalid; using default"
                    )
            subtract = section.get("entropy_subtract")
            if subtract is not None:
                if isinstance(subtract, bool):
                    self.entropy_subtract = subtract
                else:
                    self.config_warnings.append(
                        "free_energy.entropy_subtract invalid; using default"
                    )
        elif section is not None:
            self.config_warnings.append("free_energy section invalid; using defaults")

        self._merge_coupling_section("coupling_precision", thresholds, self.coupling_precision)
        self._merge_coupling_section("coupling_entropy", thresholds, self.coupling_entropy)

    def _merge_coupling_section(
        self,
        section_name: str,
        thresholds: Any,
        target: dict[str, float],
    ) -> None:
        """Merge a coupling precision/entropy section into ``target``, fail-soft."""
        section = (thresholds or {}).get(section_name)
        if section is None:
            return
        if not isinstance(section, Mapping):
            self.config_warnings.append(f"{section_name} section invalid; using defaults")
            return
        for key, value in section.items():
            if not isinstance(key, str):
                self.config_warnings.append(
                    f"{section_name}: non-string key {key!r} ignored"
                )
                continue
            if self._is_non_negative_number(value):
                target[key] = float(value)
            else:
                self.config_warnings.append(
                    f"{section_name}.{key} invalid; using default"
                )

    # ------------------------------------------------------------------
    # Validation helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _is_positive_number(value: Any) -> bool:
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and float(value) > 0.0
        )

    @staticmethod
    def _is_non_negative_number(value: Any) -> bool:
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and float(value) >= 0.0
        )

    @classmethod
    def _validated_error_weight(cls, value: Any) -> float:
        if not cls._is_positive_number(value):
            raise ValueError(f"error_weight must be a positive number, got {value!r}")
        return float(value)

    @classmethod
    def _validated_number(cls, name: str, value: Any) -> float:
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise ValueError(f"{name} must be numeric, got {value!r}")
        return float(value)

    @classmethod
    def _validated_non_negative(cls, name: str, value: Any) -> float:
        number = cls._validated_number(name, value)
        if number < 0.0:
            raise ValueError(f"{name} must be >= 0, got {value!r}")
        return number

    @staticmethod
    def _validated_channel_map(name: str, outcome: Any) -> dict[str, float]:
        """Validate a channel-outcome mapping (Phase 7.7 affordance eval)."""
        if not isinstance(outcome, Mapping):
            raise ValueError(
                f"{name} must be a mapping, got {type(outcome).__name__}"
            )
        converted: dict[str, float] = {}
        for key, value in outcome.items():
            if not isinstance(key, str):
                raise ValueError(f"{name} keys must be strings, got {key!r}")
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                raise ValueError(f"{name}[{key!r}] must be numeric, got {value!r}")
            converted[key] = float(value)
        return converted

    @classmethod
    def _validated_coupling_map(
        cls,
        name: str,
        override: Mapping[str, float] | None,
        defaults: Mapping[str, float],
    ) -> dict[str, float]:
        merged = dict(defaults)
        if override is None:
            return merged
        if not isinstance(override, Mapping):
            raise ValueError(f"{name} must be a mapping, got {type(override).__name__}")
        for key, value in override.items():
            if not isinstance(key, str):
                raise ValueError(f"{name} keys must be strings, got {key!r}")
            if not cls._is_non_negative_number(value):
                raise ValueError(f"{name}.{key} must be a number >= 0, got {value!r}")
            merged[key] = float(value)
        return merged
