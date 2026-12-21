"""
RealityTestingLayer — A↔W Grounding (Phase 4.2)

Predicts tool coupling quality (A↔W) from per-tool running history and
measures actual outcomes to update that history. The A↔W error is the
absolute distance between the predicted and the actual outcome.

Ported and extended from the coupling-architecture prototype
(``reality_testing.py``, 65 lines) per migration_plans/PHASE4_KANBAN.md §2
(subtasks 4.2.1-4.2.7) and the G1 decisions:

- **Atomic Snapshot** (G1 §7): ``save_state()`` / ``load_state()`` use a
  single JSON snapshot file (temp file → ``os.replace``) plus a structured
  Hindsight payload prepared for ``hindsight_retain`` (same pattern as
  :mod:`autonomy_core.teleological_persistence`).
- **Exponential smoothing** with alpha=0.1 for running success rates (G2 gate).
- **Confidence-weighted reliability**: with little history the estimate stays
  near the tool's prior; with more samples it converges toward the observed
  rate ("prediction accuracy improves with history").
- **Config integration** (Phase 4.1): an optional ``reality_testing`` section
  in ``thresholds.yaml`` overrides defaults. The section is not defined yet,
  so built-in defaults apply; the hook is already wired for 4.15+.

Not thread-safe: the tick loop is single-threaded and G1 §4 defines this
state as "local write, RPC read" — readers must treat reports/snapshots as
read-only copies.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# ============================================================================
# Constants and defaults
# ============================================================================

#: Exponential smoothing factor for running success rates (G2 gate: alpha=0.1).
DEFAULT_ALPHA: float = 0.1

#: Reliability returned for unknown tools / zero history (G2 edge case).
DEFAULT_RELIABILITY: float = 0.5

#: Sample count at which history gets 50% weight in reliability estimates.
#: reliability = w * ewma + (1 - w) * prior, with w = n / (n + K).
DEFAULT_CONFIDENCE_SAMPLES: int = 10

#: Per-tool quality priors for the 15 tools registered in
#: ``config/policies/tools.yaml`` (Phase 4.1 ToolRegistry convention).
#: Unknown tools fall back to :data:`DEFAULT_RELIABILITY`.
TOOL_QUALITY_PRIORS: dict[str, float] = {
    "terminal": 0.85,
    "python_exec": 0.85,
    "file_read": 0.90,
    "read_file": 0.90,
    "file_write": 0.95,
    "write_file": 0.95,
    "file_delete": 0.80,
    "list_dir": 0.95,
    "git_commit": 0.85,
    "git_push": 0.70,
    "http_request": 0.60,
    "web_search": 0.70,
    "llm_reason": 0.75,
    "llm_synthesize": 0.75,
    "llm_decide": 0.70,
}

#: Context modulation weights for A↔W predictions (penalties only — context
#: describing a harder situation can only lower the predicted quality).
DEFAULT_CONTEXT_WEIGHTS: dict[str, float] = {
    "complexity": 0.20,
    "risk": 0.15,
    "novelty": 0.10,
}

#: Outcome strings accepted by :meth:`RealityTestingLayer.execute_and_measure`.
_SUCCESS_STRINGS = frozenset({"success", "ok", "true", "yes", "pass", "passed"})
_FAILURE_STRINGS = frozenset({"failure", "fail", "error", "timeout", "denied"})

#: Default snapshot directory (G1 §7 Atomic Snapshot Strategy).
DEFAULT_SNAPSHOT_DIR = Path.home() / ".config" / "eidos" / "reality_grounding"

#: Schema version of the ``reality_testing`` snapshot section.
SNAPSHOT_VERSION = 1

_TRUE_OUTCOMES = _SUCCESS_STRINGS
_FALSE_OUTCOMES = _FAILURE_STRINGS


# ============================================================================
# DATA CLASSES
# ============================================================================


@dataclass
class ToolSuccessRate:
    """Per-tool running success statistics (A↔W grounding).

    Attributes:
        tool_name: Registry name of the tool.
        success_count: Number of measured successful outcomes.
        total_count: Number of measured outcomes (success or failure).
        ewma_rate: Exponentially smoothed success rate (alpha per layer config),
            seeded from the tool prior on first measurement.
        last_outcome: Most recent measured outcome (bool) or None.
        last_prediction: Predicted quality recorded immediately BEFORE the
            most recent update — the basis of the A↔W error metric.
        last_actual: Most recent actual outcome as float (1.0/0.0) or None.
        last_updated: UTC epoch seconds of the most recent update, or None.
    """

    tool_name: str
    success_count: int = 0
    total_count: int = 0
    ewma_rate: float = DEFAULT_RELIABILITY
    last_outcome: bool | None = None
    last_prediction: float | None = None
    last_actual: float | None = None
    last_updated: float | None = None

    @property
    def raw_rate(self) -> float | None:
        """Unsmoothed success ratio, or None when nothing was measured."""
        if self.total_count == 0:
            return None
        return self.success_count / self.total_count

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool_name": self.tool_name,
            "success_count": self.success_count,
            "total_count": self.total_count,
            "ewma_rate": self.ewma_rate,
            "last_outcome": self.last_outcome,
            "last_prediction": self.last_prediction,
            "last_actual": self.last_actual,
            "last_updated": self.last_updated,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ToolSuccessRate:
        """Rebuild from a snapshot dict.

        Raises:
            ValueError: If the payload is structurally invalid (negative
                counts, success > total, rates outside [0, 1]).
        """
        tool_name = data.get("tool_name")
        if not isinstance(tool_name, str) or not tool_name:
            raise ValueError("tool_name must be a non-empty string")
        success_count = data.get("success_count", 0)
        total_count = data.get("total_count", 0)
        ewma_rate = data.get("ewma_rate", DEFAULT_RELIABILITY)
        if not isinstance(success_count, int) or not isinstance(total_count, int):
            raise ValueError("counts must be integers")
        if success_count < 0 or total_count < 0:
            raise ValueError("counts must be non-negative")
        if success_count > total_count:
            raise ValueError("success_count cannot exceed total_count")
        if not isinstance(ewma_rate, (int, float)) or not 0.0 <= float(ewma_rate) <= 1.0:
            raise ValueError("ewma_rate must be within [0, 1]")
        return cls(
            tool_name=tool_name,
            success_count=success_count,
            total_count=total_count,
            ewma_rate=float(ewma_rate),
            last_outcome=data.get("last_outcome"),
            last_prediction=data.get("last_prediction"),
            last_actual=data.get("last_actual"),
            last_updated=data.get("last_updated"),
        )


# ============================================================================
# REALITY TESTING LAYER
# ============================================================================


class RealityTestingLayer:
    """A↔W Grounding: predicts and measures tool coupling quality.

    The layer keeps per-tool running statistics (:class:`ToolSuccessRate`),
    predicts expected success probability from history + context, and gates
    :class:`~autonomy_core.reality_test.RealityTest` (Phase 4.5) via
    :meth:`get_tool_reliability`.

    Estimation model:
        - ``ewma_rate`` — exponential moving average of outcomes, alpha=0.1,
          seeded from the tool prior on first measurement.
        - ``reliability`` — confidence-weighted blend
          ``w * ewma + (1 - w) * prior`` with ``w = n / (n + K)``
          (K = ``confidence_samples``, default 10). With zero history the
          reliability equals the prior (or 0.5 for unknown tools).
        - ``prediction`` — reliability modulated by context penalties
          (complexity/risk/novelty), clamped to [0, 1].

    Args:
        alpha: Exponential smoothing factor (default 0.1, G2 gate).
        priors: Optional per-tool quality priors overriding
            :data:`TOOL_QUALITY_PRIORS` entries.
        state_dir: Snapshot directory (default ``~/.config/eidos/
            reality_grounding`` per G1 §7).
        session_id: Session identifier used in the snapshot file name
            (``snapshot_<session_id>.json``).
        confidence_samples: Sample count ``K`` at which history gets 50%
            weight in reliability estimates (default 10).
        config: Optional :class:`~autonomy_core.config.AutonomyConfig`; an
            optional ``reality_testing`` section of ``thresholds.yaml``
            overrides ``alpha``, ``priors``, ``confidence_samples`` and
            ``context_weights`` (fail-soft: missing/invalid → defaults).
    """

    def __init__(
        self,
        alpha: float = DEFAULT_ALPHA,
        priors: Mapping[str, float] | None = None,
        state_dir: str | os.PathLike[str] | None = None,
        session_id: str | None = None,
        confidence_samples: int = DEFAULT_CONFIDENCE_SAMPLES,
        config: Any | None = None,
    ) -> None:
        validated_alpha = self._coerce_alpha(alpha)
        if validated_alpha is None:
            raise ValueError(f"alpha must be within (0, 1], got {alpha!r}")
        self.alpha: float = validated_alpha
        self.priors: dict[str, float] = dict(TOOL_QUALITY_PRIORS)
        if priors:
            self.priors.update({k: float(v) for k, v in priors.items()})
        if (
            not isinstance(confidence_samples, int)
            or isinstance(confidence_samples, bool)
            or confidence_samples <= 0
        ):
            raise ValueError(
                f"confidence_samples must be a positive int, got {confidence_samples!r}"
            )
        self.confidence_samples: int = confidence_samples
        self.context_weights: dict[str, float] = dict(DEFAULT_CONTEXT_WEIGHTS)
        self.config_warnings: list[str] = []

        self._state_dir = (
            Path(state_dir) if state_dir is not None else _default_snapshot_dir()
        )
        self.session_id = session_id or "default"

        # Per-tool running success rates (updated by execute_and_measure).
        self.tool_success_rates: dict[str, ToolSuccessRate] = {}

        # PRERS producer input (t_42ee6cb3): ordered tool-outcome record —
        # the observed transition sequence for state_transitions and the
        # 3-tool chain record for tool_chain_success (bounded).
        self._execution_sequence: deque[tuple[str, bool]] = deque(maxlen=50)

        # Hindsight payload stashed by save_state() (Hermes tool system
        # consumes it via hindsight_retain — same pattern as
        # teleological_persistence).
        self._hindsight_content: str | None = None
        self._hindsight_tags: list[str] = []
        self._hindsight_context: str | None = None
        self._load_error: str | None = None

        self._apply_config_overrides(config)

    # ------------------------------------------------------------------
    # Config integration (Phase 4.1 — thresholds.yaml hook)
    # ------------------------------------------------------------------

    def _apply_config_overrides(self, config: Any | None) -> None:
        """Apply optional ``reality_testing`` thresholds section, fail-soft."""
        if config is None:
            return
        try:
            thresholds = config.load_thresholds()
        except Exception:  # fail-soft by design
            self.config_warnings.append("thresholds load failed; using defaults")
            return
        section = (thresholds or {}).get("reality_testing") or {}
        if not isinstance(section, Mapping):
            self.config_warnings.append("reality_testing section invalid; using defaults")
            return

        alpha = section.get("alpha")
        if alpha is not None:
            validated = self._coerce_alpha(alpha)
            if validated is not None:
                self.alpha = validated
            else:
                self.config_warnings.append("alpha invalid; using default")

        confidence = section.get("confidence_samples")
        if isinstance(confidence, int) and confidence > 0:
            self.confidence_samples = confidence
        elif confidence is not None:
            self.config_warnings.append("confidence_samples invalid; using default")

        weights = section.get("context_weights")
        if isinstance(weights, Mapping):
            for key, value in weights.items():
                if key in self.context_weights and isinstance(value, (int, float)):
                    self.context_weights[key] = float(value)

        tool_priors = section.get("tool_priors")
        if isinstance(tool_priors, Mapping):
            for tool, value in tool_priors.items():
                if isinstance(value, (int, float)) and 0.0 <= float(value) <= 1.0:
                    self.priors[str(tool)] = float(value)
                else:
                    self.config_warnings.append(f"invalid prior for {tool!r}; ignored")

    @staticmethod
    def _coerce_alpha(alpha: Any) -> float | None:
        """Return ``alpha`` as float if within (0, 1], else None."""
        if (
            isinstance(alpha, (int, float))
            and not isinstance(alpha, bool)
            and 0.0 < float(alpha) <= 1.0
        ):
            return float(alpha)
        return None

    # ------------------------------------------------------------------
    # Public API (deliverables 4.2.1-4.2.5)
    # ------------------------------------------------------------------

    def get_tool_rate(self, tool_name: str) -> ToolSuccessRate | None:
        """Return the :class:`ToolSuccessRate` for ``tool_name`` or None."""
        return self.tool_success_rates.get(tool_name)

    def predict_coupling_quality(
        self, tool_name: str, context: Mapping[str, Any] | None = None
    ) -> float:
        """Predict expected success probability of a tool coupling (A↔W).

        Combines the confidence-weighted running estimate with context
        penalties. Zero history → the tool prior (or 0.5 for unknown tools).

        Args:
            tool_name: Registry name of the tool.
            context: Optional mapping with ``complexity`` / ``risk`` /
                ``novelty`` floats in [0, 1] (out-of-range values are
                clamped; non-numeric values are ignored). Context can only
                lower the prediction — conservative A↔W grounding.

        Returns:
            Predicted quality in [0, 1].

        Raises:
            TypeError: If ``context`` is provided but not a Mapping.
        """
        base = self._reliability_estimate(tool_name)
        return _clamp01(base + self._context_adjustment(context))

    def execute_and_measure(
        self,
        tool_name: str,
        args: dict[str, Any] | None = None,
        actual_outcome: bool | Mapping[str, Any] | str | None = None,
    ) -> ToolSuccessRate:
        """Record an actual tool outcome and update running statistics.

        The running success rate is updated with exponential smoothing
        (alpha=0.1 by default): ``ewma = alpha * outcome + (1 - alpha) * ewma``. The
        pre-update prediction is stored on the rate as ``last_prediction``
        so the A↔W error (|predicted - actual|) is measurable.

        Args:
            tool_name: Registry name of the tool.
            args: Reserved for context-aware prediction (Phase 4.5+);
                currently unused.
            actual_outcome: The measured outcome. Accepted forms:
                ``bool``; ``dict`` with a ``success`` key (bool/str/int —
                missing key → False, fail-closed); outcome string
                (``success``/``ok``/``error``/... case-insensitive);
                ``None`` → nothing is measured and no state changes.

        Returns:
            The updated (or unchanged) :class:`ToolSuccessRate`.

        Raises:
            ValueError: If the outcome form is not recognized.
        """
        outcome = self._normalize_outcome(actual_outcome)
        rate = self.tool_success_rates.get(tool_name)
        if outcome is None:
            # Nothing measured: return current state without side effects.
            if rate is not None:
                return rate
            return ToolSuccessRate(
                tool_name=tool_name, ewma_rate=self.priors.get(tool_name, DEFAULT_RELIABILITY)
            )

        # Prediction BEFORE the update — basis of the A↔W error metric.
        prediction = self.predict_coupling_quality(tool_name)

        if rate is None:
            rate = ToolSuccessRate(
                tool_name=tool_name,
                ewma_rate=self.priors.get(tool_name, DEFAULT_RELIABILITY),
            )
        rate.total_count += 1
        if outcome:
            rate.success_count += 1
        rate.ewma_rate = self.alpha * float(outcome) + (1.0 - self.alpha) * rate.ewma_rate
        rate.last_outcome = outcome
        rate.last_prediction = prediction
        rate.last_actual = float(outcome)
        rate.last_updated = time.time()
        self.tool_success_rates[tool_name] = rate
        # PRERS producer input (t_42ee6cb3): append to the ordered
        # tool-outcome record (transition graph + 3-tool chain windows).
        self._execution_sequence.append((tool_name, bool(outcome)))
        return rate

    # ------------------------------------------------------------ PRERS metrics

    def prers_metrics(self) -> dict[str, dict[str, float] | None]:
        """PRERS item-bank metrics from the observed tool-outcome record.

        Card t_42ee6cb3 (P1). ``counterfactual_reasoning`` (PRER9_02) and
        ``self_model_recovery`` (PRER11_03) are reported as ``None``: the
        production tick wires no counterfactual evaluator
        (``CounterfactualPatch`` is not attached to any live component) and
        no state-corruption injector exists, so there is nothing honest to
        measure — the keys stay absent rather than fabricated.
        """
        return {
            "state_transitions": self._prers_state_transitions(),
            "tool_chain_success": self._prers_tool_chain_success(),
            "counterfactual_reasoning": None,  # CounterfactualPatch not wired
            "self_model_recovery": None,  # no corruption injector in production
        }

    def _prers_state_transitions(self) -> dict[str, float] | None:
        """Diameter of the observed tool-transition graph (PRER4_01).

        Nodes are tools; edges are consecutive distinct executions in
        ``_execution_sequence``. The metric is the longest shortest-path
        (graph diameter) over reachable node pairs — the worst-case
        transition distance the system has actually exhibited. None below
        two distinct observed tools.
        """
        sequence = self._execution_sequence
        tools: list[str] = []
        seen: set[str] = set()
        for tool, _ok in sequence:
            if tool not in seen:
                seen.add(tool)
                tools.append(tool)
        if len(tools) < 2:
            return None
        adjacency: dict[str, set[str]] = {tool: set() for tool in tools}
        previous: str | None = None
        for tool, _ok in sequence:
            if previous is not None and previous != tool:
                adjacency[previous].add(tool)
                adjacency[tool].add(previous)
            previous = tool
        diameter = 0.0
        for start in tools:
            distances = {start: 0}
            queue: deque[str] = deque([start])
            while queue:
                node = queue.popleft()
                for neighbor in adjacency[node]:
                    if neighbor not in distances:
                        distances[neighbor] = distances[node] + 1
                        queue.append(neighbor)
            for distance in distances.values():
                if distance > diameter:
                    diameter = float(distance)
        return {"path_length": diameter}

    def _prers_tool_chain_success(self) -> dict[str, float] | None:
        """Success rate of observed 3-tool chains (PRER7_02).

        A chain = three consecutive executions with pairwise-distinct tools;
        a chain succeeds when all three outcomes succeeded. None below three
        executions or when no valid distinct-tool window exists.
        """
        sequence = self._execution_sequence
        if len(sequence) < 3:
            return None
        windows = 0
        successes = 0
        for i in range(len(sequence) - 2):
            first, second, third = sequence[i], sequence[i + 1], sequence[i + 2]
            if first[0] == second[0] or second[0] == third[0] or first[0] == third[0]:
                continue
            windows += 1
            if first[1] and second[1] and third[1]:
                successes += 1
        if windows == 0:
            return None
        return {"success_rate": successes / windows}

    def get_tool_reliability(self, tool_name: str) -> float:
        """Confidence-weighted reliability for RealityTest gating (4.5).

        Returns:
            Reliability in [0, 1]. Zero history → tool prior; unknown tool
            (no history, no prior) → :data:`DEFAULT_RELIABILITY` (0.5).
        """
        return self._reliability_estimate(tool_name)

    def get_coupling_quality_report(self) -> dict[str, Any]:
        """Build a monitoring/debugging report of the A↔W grounding state.

        Returns:
            Dict with aggregate metrics (``tools_tracked``, ``total_calls``,
            ``total_successes``, ``overall_raw_rate``, ``mean_aw_error``),
            per-tool entries under ``tools``, and the three least reliable
            measured tools under ``least_reliable``.
        """
        tools_report: dict[str, Any] = {}
        total_calls = 0
        total_successes = 0
        aw_errors: list[float] = []
        reliabilities: list[float] = []

        for tool_name, rate in self.tool_success_rates.items():
            prior = self.priors.get(tool_name, DEFAULT_RELIABILITY)
            reliability = self._reliability_estimate(tool_name)
            raw = rate.raw_rate
            aw_error = (
                abs(rate.last_prediction - rate.last_actual)
                if rate.last_prediction is not None and rate.last_actual is not None
                else None
            )
            if aw_error is not None:
                aw_errors.append(aw_error)
            reliabilities.append(reliability)
            total_calls += rate.total_count
            total_successes += rate.success_count
            tools_report[tool_name] = {
                "success_count": rate.success_count,
                "total_count": rate.total_count,
                "raw_rate": raw,
                "ewma_rate": rate.ewma_rate,
                "reliability": reliability,
                "prior": prior,
                "last_outcome": rate.last_outcome,
                "last_prediction": rate.last_prediction,
                "last_actual": rate.last_actual,
                "aw_error": aw_error,
                "last_updated": _epoch_to_iso(rate.last_updated),
            }

        least_reliable = sorted(
            (
                {"tool": name, "reliability": self._reliability_estimate(name)}
                for name, rate in self.tool_success_rates.items()
                if rate.total_count > 0
            ),
            key=lambda entry: entry["reliability"],
        )[:3]

        return {
            "generated_at": datetime.now(UTC).isoformat(),
            "alpha": self.alpha,
            "confidence_samples": self.confidence_samples,
            "tools_tracked": len(self.tool_success_rates),
            "total_calls": total_calls,
            "total_successes": total_successes,
            "overall_raw_rate": (total_successes / total_calls) if total_calls else None,
            "mean_reliability": (
                (sum(reliabilities) / len(reliabilities)) if reliabilities else None
            ),
            "mean_aw_error": (sum(aw_errors) / len(aw_errors)) if aw_errors else None,
            "tools": tools_report,
            "least_reliable": least_reliable,
        }

    # ------------------------------------------------------------------
    # Persistence (deliverable 4.2.6 — G1 §7 Atomic Snapshot)
    # ------------------------------------------------------------------

    def save_state(self, path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
        """Atomically persist state as the ``reality_testing`` snapshot section.

        The snapshot follows G1 §7: a single JSON file shared by all
        reality-grounding modules. Existing sections written by other
        modules (``social_model``, ``soul_manager``, ...) are preserved —
        this method only replaces the ``reality_testing`` key. Writes are
        atomic (temp file in the target directory → ``os.replace``).

        A structured Hindsight payload is prepared on the instance
        (``_hindsight_content`` / ``_hindsight_tags`` / ``_hindsight_context``)
        for the Hermes Agent tool system (``hindsight_retain``).

        Args:
            path: Explicit snapshot path; defaults to
                ``<state_dir>/snapshot_<session_id>.json``.

        Returns:
            Dict with ``path``, ``written_at``, ``tools_tracked`` and the
            prepared ``hindsight`` payload (or None).

        Raises:
            OSError: If the atomic write fails (disk errors must be visible).
        """
        target = self._resolve_save_path(path)
        section = self.to_dict()
        section["version"] = SNAPSHOT_VERSION
        section["saved_at"] = datetime.now(UTC).isoformat()

        snapshot: dict[str, Any] = {}
        if target.exists():
            try:
                loaded = json.loads(target.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    snapshot = loaded
            except (json.JSONDecodeError, OSError):
                # Unreadable/corrupt foreign snapshot: start fresh rather
                # than failing the whole save (our section is authoritative).
                snapshot = {}
        snapshot["session_id"] = self.session_id
        snapshot["timestamp"] = time.time()
        snapshot["reality_testing"] = section

        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".snapshot_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(snapshot, handle, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, target)
        except OSError:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

        hindsight = self._prepare_hindsight(section)
        return {
            "path": str(target),
            "written_at": section["saved_at"],
            "tools_tracked": len(self.tool_success_rates),
            "hindsight": hindsight,
        }

    def load_state(self, path: str | os.PathLike[str] | None = None) -> bool:
        """Restore state from a ``reality_testing`` snapshot section.

        Resolution order: explicit ``path`` → this layer's default target →
        the newest ``snapshot_*.json`` in the state directory (G1 §7 "load
        latest snapshot on startup").

        Fail-soft: a missing, unreadable or structurally invalid snapshot
        leaves the current state untouched, records the reason in
        :attr:`load_error` and returns False.

        Args:
            path: Explicit snapshot path (optional).

        Returns:
            True if state was restored, False otherwise.
        """
        target = self._resolve_load_path(path)
        if target is None or not target.exists():
            self._load_error = f"no snapshot found (looked in {self._state_dir})"
            return False
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            self._load_error = f"snapshot unreadable: {exc}"
            return False
        if not isinstance(data, dict):
            self._load_error = "snapshot is not a JSON object"
            return False
        section = data.get("reality_testing")
        if not isinstance(section, dict):
            self._load_error = "snapshot has no reality_testing section"
            return False
        try:
            restored = {
                name: ToolSuccessRate.from_dict(rate_data)
                for name, rate_data in section.get("tool_success_rates", {}).items()
            }
        except (ValueError, TypeError, AttributeError) as exc:
            self._load_error = f"reality_testing section invalid: {exc}"
            return False
        self.tool_success_rates = restored
        self._load_error = None
        return True

    @property
    def load_error(self) -> str | None:
        """Reason of the most recent failed :meth:`load_state` (or None)."""
        return self._load_error

    def to_dict(self) -> dict[str, Any]:
        """Export the layer state (also the snapshot ``reality_testing`` section)."""
        return {
            "alpha": self.alpha,
            "confidence_samples": self.confidence_samples,
            "tool_success_rates": {
                name: rate.to_dict() for name, rate in self.tool_success_rates.items()
            },
        }

    @classmethod
    def from_dict(
        cls, data: Mapping[str, Any], state_dir: str | os.PathLike[str] | None = None, **kwargs: Any
    ) -> RealityTestingLayer:
        """Rebuild a layer from an exported state dict.

        Restores ``tool_success_rates`` and, when valid, ``alpha`` /
        ``confidence_samples``. Invalid rate entries raise ValueError.
        """
        layer = cls(state_dir=state_dir, **kwargs)
        rates = data.get("tool_success_rates", {})
        if not isinstance(rates, Mapping):
            raise ValueError("tool_success_rates must be a mapping")
        restored: dict[str, ToolSuccessRate] = {}
        for name, rate_data in rates.items():
            if not isinstance(rate_data, Mapping):
                raise ValueError(f"rate entry for {name!r} must be a mapping")
            restored[str(name)] = ToolSuccessRate.from_dict(rate_data)
        layer.tool_success_rates = restored
        alpha = data.get("alpha")
        if isinstance(alpha, (int, float)) and 0.0 < float(alpha) <= 1.0:
            layer.alpha = float(alpha)
        confidence = data.get("confidence_samples")
        if isinstance(confidence, int) and confidence > 0:
            layer.confidence_samples = confidence
        return layer

    def reset(self) -> None:
        """Drop all running statistics (priors and config are kept)."""
        self.tool_success_rates.clear()

    def __len__(self) -> int:
        return len(self.tool_success_rates)

    def __contains__(self, tool_name: object) -> bool:
        return tool_name in self.tool_success_rates

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _reliability_estimate(self, tool_name: str) -> float:
        """Confidence-weighted success estimate for ``tool_name``.

        ``w * ewma + (1 - w) * prior`` with ``w = n / (n + K)``. Zero
        history → prior; unknown tool → :data:`DEFAULT_RELIABILITY`.
        """
        rate = self.tool_success_rates.get(tool_name)
        prior = self.priors.get(tool_name, DEFAULT_RELIABILITY)
        if rate is None or rate.total_count == 0:
            return prior
        weight = rate.total_count / (rate.total_count + self.confidence_samples)
        return _clamp01(weight * rate.ewma_rate + (1.0 - weight) * prior)

    def _context_adjustment(self, context: Mapping[str, Any] | None) -> float:
        """Penalty (≤ 0) derived from context factors, or 0.0 if absent."""
        if context is None:
            return 0.0
        if not isinstance(context, Mapping):
            raise TypeError("context must be a mapping or None")
        adjustment = 0.0
        for factor, weight in self.context_weights.items():
            value = context.get(factor)
            if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
                continue  # non-numeric context entries are ignored
            adjustment -= weight * _clamp01(float(value))
        return adjustment

    @staticmethod
    def _normalize_outcome(
        actual_outcome: bool | Mapping[str, Any] | str | None,
    ) -> bool | None:
        """Normalize an outcome payload to bool / None; raise on garbage.

        Raises:
            ValueError: For unrecognized outcome forms.
        """
        if actual_outcome is None:
            return None
        if isinstance(actual_outcome, bool):
            return actual_outcome
        if isinstance(actual_outcome, Mapping):
            # Fail-closed: a result dict without an explicit success flag
            # counts as failure (Phase 4 EffectGateway philosophy).
            return RealityTestingLayer._normalize_outcome(actual_outcome.get("success", False))
        if isinstance(actual_outcome, str):
            lowered = actual_outcome.strip().lower()
            if lowered in _TRUE_OUTCOMES:
                return True
            if lowered in _FALSE_OUTCOMES:
                return False
            raise ValueError(f"unrecognized outcome string: {actual_outcome!r}")
        if isinstance(actual_outcome, (int, float)) and actual_outcome in (0, 1):
            return bool(actual_outcome)
        raise ValueError(f"unrecognized outcome type: {type(actual_outcome).__name__}")

    def _resolve_save_path(self, path: str | os.PathLike[str] | None) -> Path:
        if path is not None:
            return Path(path)
        return self._state_dir / f"snapshot_{self.session_id}.json"

    def _resolve_load_path(self, path: str | os.PathLike[str] | None) -> Path | None:
        if path is not None:
            return Path(path)
        default = self._resolve_save_path(None)
        if default.exists():
            return default
        if not self._state_dir.exists():
            return None
        candidates = sorted(
            self._state_dir.glob("snapshot_*.json"),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )
        return candidates[0] if candidates else None

    def _prepare_hindsight(self, section: dict[str, Any]) -> dict[str, Any] | None:
        """Build the structured Hindsight payload (hindsight_retain format).

        Mirrors :meth:`teleological_persistence.TeleologicalPersistence
        ._persist_to_hindsight`: the payload is stashed on the instance and
        returned; the actual retain call happens via the Hermes Agent tool
        system, not in-process.
        """
        try:
            rates: dict[str, ToolSuccessRate] = {
                name: ToolSuccessRate.from_dict(data)
                for name, data in section["tool_success_rates"].items()
            }
            measured = [rate for rate in rates.values() if rate.total_count > 0]
            total_calls = sum(rate.total_count for rate in measured)
            total_successes = sum(rate.success_count for rate in measured)
            overall = (total_successes / total_calls) if total_calls else 0.0
            content_parts = [
                f"Reality Testing Snapshot — {section.get('saved_at', 'unknown')}",
                f"Tools tracked: {len(rates)} (measured: {len(measured)})",
                f"Total calls: {total_calls}, successes: {total_successes}",
                f"Overall raw success rate: {overall:.3f}",
            ]
            for tool_name, rate in sorted(rates.items()):
                if rate.total_count > 0:
                    content_parts.append(
                        f"Tool {tool_name}: {rate.success_count}/{rate.total_count} "
                        f"(ewma {rate.ewma_rate:.3f}, reliability "
                        f"{self._reliability_estimate(tool_name):.3f})"
                    )
            self._hindsight_content = "\n".join(content_parts)
            self._hindsight_tags = [
                "reality_testing",
                "snapshot",
                "cross_session",
                section.get("saved_at", "")[:10],
            ]
            self._hindsight_context = "reality_testing"
            return {
                "content": self._hindsight_content,
                "tags": self._hindsight_tags,
                "context": self._hindsight_context,
            }
        except Exception:  # Hindsight prep must never break save
            return None


# ============================================================================
# Module helpers
# ============================================================================


def _default_snapshot_dir() -> Path:
    """Resolve the G1 §7 snapshot directory at call time (HOME-aware)."""
    return Path.home() / ".config" / "eidos" / "reality_grounding"


def _clamp01(value: float) -> float:
    """Clamp ``value`` into [0.0, 1.0]."""
    return max(0.0, min(1.0, value))


def _epoch_to_iso(epoch: float | None) -> str | None:
    """Convert UTC epoch seconds to an ISO-8601 string (or None)."""
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, tz=UTC).isoformat()
