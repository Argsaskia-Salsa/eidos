"""Real PRERS dashboard — Phase 6.3 (6.7).

Replaces the legacy simulation-backed :class:`prers_service.prers.
PRERSDashboard` with a stack built entirely from the Week 6.1/6.2
psychometric modules:

- item administration through :mod:`prers_service.test_battery`
  (canonical 34-item bank, real :class:`prers_service.scoring.PRERSScorer`),
- per-dimension ability θ and SE via EAP quadrature
  (:func:`prers_service.scoring.estimate_theta_eap`), using the committed
  calibration file (Decision 4 schema) when present,
- per-dimension reliability from the real
  :class:`prers_service.reliability.ReliabilityAnalyzer` over the persisted
  session corpus (no placeholder constants),
- empirical percentiles from :class:`NormativeDatabase` (persistent JSONL,
  incremental updates, midrank interpolation — not a normal-CDF stand-in).

All dimensions use the canonical ``PRER-1..PRER-11`` string ids
(``eidos_shared.types.PRERS_DIMENSIONS``, Decision 1).
"""

from __future__ import annotations

import json
import statistics
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from eidos_shared.types import PRERS_DIMENSIONS

from prers_service.calibration import CalibrationFileError, load_calibration
from prers_service.config import PRERSConfig, load_config
from prers_service.items import PRERSItem, default_item_bank_path, get_item_bank
from prers_service.reliability import ReliabilityAnalyzer
from prers_service.scoring import ScoredResponse, estimate_theta_eap
from prers_service.test_battery import (
    SessionFileError,
    TestSession,
    TestSessionRunner,
    load_sessions,
    save_session,
)

#: Version gate for normative JSONL files (mirrors session/calibration files).
NORMS_FILE_VERSION = 1

#: Version gate for the assessment-history JSONL (trend store).
ASSESSMENTS_FILE_VERSION = 1

#: Default cap on retained samples per dimension before compaction.
DEFAULT_MAX_SAMPLES_PER_DIM = 5000


class NormsFileError(ValueError):
    """Raised when a normative JSONL file has a bad header or corrupt record."""


class AssessmentFileError(ValueError):
    """Raised when the assessment-history JSONL is version-incompatible."""


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _validate_dimension(dimension: str) -> str:
    if dimension not in PRERS_DIMENSIONS:
        msg = f"unknown dimension {dimension!r}; expected one of {PRERS_DIMENSIONS}"
        raise ValueError(msg)
    return dimension


class NormativeDatabase:
    """Persistent normative baselines with empirical percentiles (6.7.3).

    Storage is append-only JSONL: a ``{"_version": …}`` header line
    followed by one ``{"dimension", "scores", "timestamp"}`` record per
    :meth:`update` call — incremental updates, never a full recompute.
    Loading version-gates the header and pools scores per dimension.

    When a dimension exceeds ``max_samples_per_dim`` retained samples the
    file is compacted, keeping the newest samples (chronological order).

    :meth:`percentile` interpolates the midrank of ``score`` within the
    pooled empirical samples (``100 × (below + 0.5·equal) / n``), clamped
    naturally to ``[0, 100]``; a dimension with no samples yet returns the
    neutral ``50.0`` (null-tolerant, Decision 4 #3).
    """

    def __init__(
        self,
        path: str | Path,
        max_samples_per_dim: int = DEFAULT_MAX_SAMPLES_PER_DIM,
    ) -> None:
        self.path = Path(path)
        self.max_samples_per_dim = int(max_samples_per_dim)
        if self.max_samples_per_dim < 1:
            msg = f"max_samples_per_dim must be >= 1, got {self.max_samples_per_dim}"
            raise ValueError(msg)
        self._samples: dict[str, list[float]] = {}
        self._load()

    # -- persistence ----------------------------------------------------------

    def _load(self) -> None:
        """Read the JSONL file (if any) into the in-memory sample pool."""
        self._samples = {}
        if not self.path.exists():
            return
        with self.path.open(encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln.strip()]
        if not lines:
            raise NormsFileError(f"{self.path}: empty file, expected a version header")
        try:
            header = json.loads(lines[0])
        except json.JSONDecodeError as exc:
            raise NormsFileError(f"{self.path}: corrupt header line: {exc}") from exc
        if not isinstance(header, dict) or header.get("_version") != NORMS_FILE_VERSION:
            raise NormsFileError(
                f"{self.path}: unsupported norms file version "
                f"{header.get('_version') if isinstance(header, dict) else header!r} "
                f"(expected {NORMS_FILE_VERSION})"
            )
        for lineno, line in enumerate(lines[1:], start=2):
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise NormsFileError(f"{self.path}:{lineno}: corrupt record: {exc}") from exc
            dimension = str(record.get("dimension", ""))
            _validate_dimension(dimension)  # NormsFileError on unknown dim below
            try:
                scores = [float(s) for s in record.get("scores", [])]
            except (TypeError, ValueError) as exc:
                raise NormsFileError(
                    f"{self.path}:{lineno}: invalid scores: {exc}"
                ) from exc
            self._samples.setdefault(dimension, []).extend(scores)
        for dim in self._samples:
            self._samples[dim].sort()

    def _write_header(self, fh: Any) -> None:
        fh.write(json.dumps({"_version": NORMS_FILE_VERSION, "created": _now_iso()}) + "\n")

    def _rewrite(self) -> None:
        """Compact the file: header + one record per retained dimension."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", encoding="utf-8") as fh:
            self._write_header(fh)
            for dim in sorted(self._samples):
                fh.write(
                    json.dumps(
                        {
                            "dimension": dim,
                            "scores": list(self._samples[dim]),
                            "timestamp": _now_iso(),
                            "compacted": True,
                        }
                    )
                    + "\n"
                )

    # -- public API -------------------------------------------------------------

    def update(self, dimension: str, scores: list[float]) -> None:
        """Append one normative sample batch for ``dimension`` (6.7.3).

        Validates the canonical dimension id and that every score lies in
        ``[0, 1]`` with a non-empty batch. Appends a single JSONL record
        (incremental — existing records are untouched); compacts the file
        only when the dimension pool exceeds ``max_samples_per_dim``.
        """
        _validate_dimension(dimension)
        if not scores:
            raise ValueError(f"norm update for {dimension} needs at least one score")
        for s in scores:
            score = float(s)
            if not 0.0 <= score <= 1.0:
                raise ValueError(
                    f"norm scores for {dimension} must lie in [0, 1], got {score}"
                )

        pooled = self._samples.get(dimension, []) + [float(s) for s in scores]
        if len(pooled) > self.max_samples_per_dim:
            # Compaction path: keep only the newest samples, rewrite file.
            pooled.sort()
            self._samples[dimension] = pooled[-self.max_samples_per_dim :]
            self._rewrite()
            return

        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            with self.path.open("w", encoding="utf-8") as fh:
                self._write_header(fh)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {
                        "dimension": dimension,
                        "scores": [float(s) for s in scores],
                        "timestamp": _now_iso(),
                    }
                )
                + "\n"
            )
        self._samples[dimension] = sorted(pooled)

    def samples(self, dimension: str) -> list[float]:
        """Sorted pooled samples for ``dimension`` (empty when unseen)."""
        _validate_dimension(dimension)
        return list(self._samples.get(dimension, []))

    def percentile(self, dimension: str, score: float) -> float:
        """Empirical midrank percentile of ``score`` in ``[0, 100]`` (6.7.3).

        Interpolation rule: ``100 × (n_below + 0.5 · n_equal) / n`` over the
        pooled samples — a genuine empirical percentile, not a normal-CDF
        approximation. No samples for the dimension yet → neutral ``50.0``.
        """
        _validate_dimension(dimension)
        pooled = self._samples.get(dimension, [])
        if not pooled:
            return 50.0
        value = float(score)
        below = sum(1 for v in pooled if v < value)
        equal = sum(1 for v in pooled if v == value)
        return 100.0 * (below + 0.5 * equal) / len(pooled)

    def summary(self, dimension: str) -> dict[str, Any]:
        """Pool statistics: ``n_samples``, ``mean``, ``sd`` (sample stdev)."""
        _validate_dimension(dimension)
        pooled = self._samples.get(dimension, [])
        if not pooled:
            return {"dimension": dimension, "n_samples": 0, "mean": 0.0, "sd": 0.0}
        return {
            "dimension": dimension,
            "n_samples": len(pooled),
            "mean": statistics.fmean(pooled),
            "sd": statistics.stdev(pooled) if len(pooled) > 1 else 0.0,
        }


# =============================================================================
# 6.7.4 — DashboardService: real battery + scorer + IRT + reliability
# =============================================================================


@dataclass
class DimensionAssessment:
    """One canonical PRER dimension in an assessment profile (6.7.4).

    ``theta``/``se_theta`` come from real EAP quadrature
    (:func:`prers_service.scoring.estimate_theta_eap`) over the administered
    items — calibrated parameters when a calibration file exists, committed
    bank parameters otherwise. ``reliability`` is the per-dimension Cronbach
    α from :class:`prers_service.reliability.ReliabilityAnalyzer` over the
    persisted session corpus (6.7.1 — no placeholder constant). ``percentile``
    is the empirical midrank percentile from :class:`NormativeDatabase`.
    """

    dimension: str  # canonical PRER-n id (Decision 1)
    raw_score: float = 0.0
    theta: float = 0.0
    se_theta: float = 0.0
    reliability: float = 0.0
    n_items: int = 0
    n_responses: int = 0
    percentile: float = 0.0
    passed: bool = False
    flagged: bool = False


@dataclass
class PRERProfile:
    """Complete PRERS assessment profile for one agent (canonical ids).

    The Phase-6 profile: dimension keys are the canonical ``PRER-1..PRER-11``
    strings (Decision 1), replacing the legacy enum-keyed
    :class:`prers_service.prers.PRERProfile`. Carries per-dimension θ, SE,
    reliability and percentile plus the session-derived composite/liveness.
    """

    agent_id: str = ""
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    dimension_scores: dict[str, DimensionAssessment] = field(default_factory=dict)
    composite_score: float = 0.0
    liveness_index: float = 0.0
    theta_overall: float = 0.0  # mean of per-dimension θ estimates
    validity_flags: list[str] = field(default_factory=list)
    session_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        """JSON-compatible dict (one JSONL/JSON export record)."""
        payload = asdict(self)
        payload["timestamp"] = self.timestamp.isoformat()
        return payload


class StateResponseAdapter:
    """Deterministic fallback response provider derived from observed state.

    Used by :meth:`DashboardService.assess_agent` when no explicit
    ``response_provider`` is given: each item is answered from the metric
    stems its scoring constraints name, looked up in ``system_state`` first
    and ``coupling_state`` second.  A constraint is answered **only** by its
    named stem key — there is no ``metadata["metric"]`` fallback, so items
    whose stems are absent from state (e.g. PRER1_02's precision/recall)
    are never silently substituted with an unrelated metric.  Metrics absent
    from the state are NOT fabricated — an item with no usable state returns
    ``None``, which the scorer legitimately scores 0.0.  Live interrogation
    should pass an explicit provider (the Week 6.2 fail-closed rule against
    random mocks).
    """

    def __init__(
        self,
        system_state: Mapping[str, Any] | None = None,
        coupling_state: Mapping[str, Any] | None = None,
    ) -> None:
        self._system: dict[str, Any] = dict(system_state or {})
        self._coupling: dict[str, Any] = dict(coupling_state or {})

    def _lookup(self, stem: str) -> Any:
        """Resolve *stem* from system_state, then coupling_state.

        No ``metadata["metric"]`` fallback: a constraint is answered only by
        its own named stem (tightened 2026-12-21, parent t_17a51a92).
        """
        for source in (self._system, self._coupling):
            if stem in source:
                return source[stem]
        return None

    @staticmethod
    def _stem(key: str) -> str | None:
        if key.startswith(("min_", "max_")):
            return key[4:]
        if key.endswith("_range"):
            return "value" if key == "target_range" else key[: -len("_range")]
        return None  # non-constraint keys (expected/valid_options) are skipped

    def __call__(self, item: PRERSItem) -> Any:
        if item.expected_response_type in ("boolean", "categorical", "ordinal"):
            return self._lookup("response")
        metrics: dict[str, Any] = {}
        for key in item.scoring_key:
            stem = self._stem(key)
            if stem is None:
                continue
            value = self._lookup(stem)
            if value is not None:
                metrics[stem] = value
        return metrics if metrics else None


class DashboardService:
    """Real-component PRERS dashboard (6.7.4/6.7.5).

    ``assess_agent`` administers the canonical bank through
    :class:`prers_service.test_battery.TestSessionRunner` (real
    :class:`prers_service.scoring.PRERSScorer`), persists the session to the
    corpus, and computes per-dimension θ/SE (EAP), reliability (real
    :class:`ReliabilityAnalyzer` over the corpus) and empirical percentile
    (:class:`NormativeDatabase`).
    """

    def __init__(
        self,
        config: PRERSConfig | None = None,
        normative_db: NormativeDatabase | None = None,
    ) -> None:
        if config is None:
            # Load from the repo-committed YAML config (single source of truth)
            config_path = Path(__file__).resolve().parents[2] / "config" / "prers.yaml"
            config = load_config(config_path) if config_path.exists() else PRERSConfig()
        self.config = config
        self.norms = (
            normative_db
            if normative_db is not None
            else NormativeDatabase(self.config.normative_db_path)
        )
        self.assessments_path = self.config.data_dir / "assessments.jsonl"
        self._runner = TestSessionRunner(thresholds=self.config.dimension_thresholds)
        self._analyzer = ReliabilityAnalyzer(bootstrap_samples=0)

    # -- item parameters --------------------------------------------------------

    def _calibrated_bank(self) -> list[PRERSItem]:
        """Bank items with calibration-file parameters when available.

        Null-tolerant (Decision 4 #3): a missing or unreadable calibration
        file silently falls back to the committed bank parameters.
        """
        bank = get_item_bank()
        if not self.config.calibration_path.exists():
            return bank
        try:
            cal = load_calibration(self.config.calibration_path)
        except (CalibrationFileError, OSError, ValueError):
            return bank
        calibrated: list[PRERSItem] = []
        for item in bank:
            params = cal.item_parameters.get(item.id)
            if params and params.get("a") is not None:
                calibrated.append(
                    replace(
                        item,
                        a=float(params["a"]),
                        b=float(params.get("b", item.b)),
                        c=float(params.get("c") or item.c),
                    )
                )
            else:
                calibrated.append(item)
        return calibrated

    # -- corpus -------------------------------------------------------------

    def _corpus_responses(self, current: TestSession) -> list[ScoredResponse]:
        """All scored responses in the persisted corpus (current included).

        Falls back to the current session alone when the corpus file is
        unreadable (null-tolerant; reliability degrades to 0.0 then).
        """
        try:
            sessions = load_sessions(self.config.test_battery_path)
        except (SessionFileError, OSError):
            return list(current.responses)
        responses: list[ScoredResponse] = []
        for session in sessions:
            responses.extend(session.responses)
        return responses

    # -- assessment -------------------------------------------------------------

    def assess_agent(
        self,
        agent_id: str,
        system_state: Mapping[str, Any] | None = None,
        coupling_state: Mapping[str, Any] | None = None,
        response_provider: Callable[[PRERSItem], Any] | None = None,
        dimension: str | None = None,
    ) -> PRERProfile:
        """Full PRERS assessment for one agent on real components (6.7.4).

        ``response_provider(item) -> raw response`` interrogates the agent;
        without one, responses are derived deterministically from
        ``system_state``/``coupling_state`` via :class:`StateResponseAdapter`
        (absent metrics score 0 — never fabricated). ``dimension`` narrows
        the battery to one canonical PRER-n (``ValueError`` on typos). The
        session is persisted to ``config.test_battery_path`` and feeds the
        reliability corpus.
        """
        provider = (
            response_provider
            if response_provider is not None
            else StateResponseAdapter(system_state, coupling_state)
        )
        session, result = self._runner.run(
            agent_id,
            provider,
            dimension=dimension,
            metadata={
                "system_state": dict(system_state or {}),
                "coupling_state": dict(coupling_state or {}),
            },
        )
        save_session(session, self.config.test_battery_path)

        corpus = self._corpus_responses(session)
        bank = self._calibrated_bank()
        bank_by_dim: dict[str, list[PRERSItem]] = {}
        for item in bank:
            bank_by_dim.setdefault(str(item.dimension), []).append(item)

        dimension_scores: dict[str, DimensionAssessment] = {}
        for dim, core in result.dimension_scores.items():
            per_item: dict[str, float] = {}
            for r in session.responses:
                if r.dimension == dim and not r.error:
                    per_item[r.item_id] = float(r.score)  # last response wins
            used_items = [i for i in bank_by_dim.get(dim, []) if i.id in per_item]
            used_scores = [per_item[i.id] for i in used_items]
            if used_items:
                theta, se = estimate_theta_eap(
                    used_items, used_scores, model=self.config.irt_model
                )
            else:
                theta, se = 0.0, 1.0  # no scorable responses: prior
            reliability = float(
                self._analyzer
                .analyze(corpus, dimension=dim)
                .dimension_alphas.get(dim, 0.0)
            )
            dimension_scores[dim] = DimensionAssessment(
                dimension=dim,
                raw_score=core.raw_score,
                theta=theta,
                se_theta=se,
                reliability=reliability,
                n_items=core.n_items,
                n_responses=core.n_responses,
                percentile=self.norms.percentile(dim, core.raw_score),
                passed=core.passed,
                flagged=not core.passed,
            )

        thetas = [ds.theta for ds in dimension_scores.values()]
        profile = PRERProfile(
            agent_id=agent_id,
            timestamp=datetime.now(UTC),
            dimension_scores=dimension_scores,
            composite_score=result.composite,
            liveness_index=result.liveness,
            theta_overall=statistics.fmean(thetas) if thetas else 0.0,
            validity_flags=list(result.validity_flags),
            session_id=session.session_id,
        )
        self._append_assessment(profile)
        return profile

    # -- assessment history / trends (6.7.5) ------------------------------------

    def _append_assessment(self, profile: PRERProfile) -> None:
        """Append one profile record to the trend store (versioned JSONL)."""
        path = self.assessments_path
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            with path.open("w", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "_version": ASSESSMENTS_FILE_VERSION,
                            "created": _now_iso(),
                        }
                    )
                    + "\n"
                )
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(profile.to_dict()) + "\n")

    def _load_assessments(self) -> list[dict[str, Any]]:
        """All persisted assessment records, chronological (oldest first)."""
        path = self.assessments_path
        if not path.exists():
            return []
        with path.open(encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln.strip()]
        if not lines:
            return []
        try:
            header = json.loads(lines[0])
        except json.JSONDecodeError as exc:
            raise AssessmentFileError(
                f"{path}: corrupt header line: {exc}"
            ) from exc
        if (
            not isinstance(header, dict)
            or header.get("_version") != ASSESSMENTS_FILE_VERSION
        ):
            raise AssessmentFileError(
                f"{path}: unsupported assessments file version "
                f"{header.get('_version') if isinstance(header, dict) else header!r} "
                f"(expected {ASSESSMENTS_FILE_VERSION})"
            )
        records: list[dict[str, Any]] = []
        for lineno, line in enumerate(lines[1:], start=2):
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise AssessmentFileError(
                    f"{path}:{lineno}: corrupt record: {exc}"
                ) from exc
        return records

    def _compute_coverage(self) -> dict[str, Any]:
        """Compute item-bank coverage against current system state."""
        items_path = Path(self.config.item_bank_path).expanduser()
        repo_bank = default_item_bank_path()
        if not items_path.exists() and repo_bank.is_file():
            # G2 single source of truth: fall back to the repo-committed item
            # bank, same resolution order as get_item_bank(). The config
            # default data dir (~/.config/eidos/prers) is not deployed with
            # an items.jsonl, so without this the card would permanently
            # show the error branch on live systems.
            items_path = repo_bank
        system_state_path = Path("/home/erika/.local/share/eidos/prers_system_state.json")

        if not items_path.exists() or not system_state_path.exists():
            return {
                "total_items": 0,
                "items_with_stems": 0,
                "item_coverage_pct": 0.0,
                "total_required_stems": 0,
                "stems_covered": 0,
                "stem_coverage_pct": 0.0,
                "uncovered_stems": [],
                "passed": False,
                "error": "Missing item bank or system state file",
            }

        # Load item stems
        item_stems: dict[str, set[str]] = {}
        with items_path.open(encoding="utf-8") as f:
            lines = [line for line in f.read().splitlines() if line.strip()]
        for line in lines[1:]:  # skip header
            item = json.loads(line)
            item_id = item["id"]
            scoring_key = item.get("scoring_key", {})
            stems: set[str] = set()
            for key in scoring_key:
                if key.startswith(("min_", "max_")):
                    stems.add(key[4:])
                elif key.endswith("_range"):
                    if key == "target_range":
                        stems.add("value")
                    else:
                        stems.add(key[: -len("_range")])
            if stems:
                item_stems[item_id] = stems

        # Load available stems
        with system_state_path.open(encoding="utf-8") as f:
            data = json.load(f)
        available_stems = set(data.get("metrics", {}).keys())

        # Compute
        total_items = len(item_stems)
        if total_items == 0:
            return {
                "total_items": 0,
                "items_with_stems": 0,
                "item_coverage_pct": 0.0,
                "total_required_stems": 0,
                "stems_covered": 0,
                "stem_coverage_pct": 0.0,
                "uncovered_stems": [],
                "passed": False,
            }

        items_with_stems = 0
        all_required_stems: set[str] = set()
        uncovered_stems: set[str] = set()

        for stems in item_stems.values():
            all_required_stems.update(stems)
            covered = stems & available_stems
            if covered:
                items_with_stems += 1
            uncovered_stems.update(stems - available_stems)

        item_coverage_pct = (items_with_stems / total_items) * 100
        stem_coverage_pct = (
            (len(all_required_stems) - len(uncovered_stems)) / len(all_required_stems) * 100
            if all_required_stems
            else 0.0
        )

        return {
            "total_items": total_items,
            "items_with_stems": items_with_stems,
            "item_coverage_pct": round(item_coverage_pct, 2),
            "total_required_stems": len(all_required_stems),
            "stems_covered": len(all_required_stems) - len(uncovered_stems),
            "stem_coverage_pct": round(stem_coverage_pct, 2),
            "uncovered_stems": sorted(uncovered_stems),
            "passed": stem_coverage_pct >= 60.0,
        }

    def get_dashboard_data(
        self, agent_id: str, n_trends: int = 10
    ) -> dict[str, Any]:
        """Dashboard payload for one agent (6.7.5).

        ``{"status": "ok", "agent_id", "latest", "trends", "norms", "coverage"}`` where
        ``trends`` are the last ``n_trends`` assessment records (chronological,
        persisted across restarts) and ``norms`` the per-dimension normative
        summaries. ``coverage`` is the item-bank coverage against current system state.
        Unknown agent → ``{"status": "no_assessment", ...}``.
        """
        records = [
            r for r in self._load_assessments() if r.get("agent_id") == agent_id
        ]
        if not records:
            return {"status": "no_assessment", "agent_id": agent_id}
        trends = records[-n_trends:] if n_trends > 0 else list(records)
        return {
            "status": "ok",
            "agent_id": agent_id,
            "latest": records[-1],
            "trends": trends,
            "norms": {dim: self.norms.summary(dim) for dim in PRERS_DIMENSIONS},
            "coverage": self._compute_coverage(),
        }

    # -- profile export (6.7.6) ---------------------------------------------------

    def export_profile(self, agent_id: str, format: str = "json") -> str:  # noqa: A002
        """Export the latest profile of ``agent_id`` as ``json``/``csv``/``report``.

        ``json`` — the full profile record, indented. ``csv`` — one row per
        dimension with raw score, θ, SE, reliability, percentile and flags.
        ``report`` — a human-readable PRERS psychometric report. Unknown
        agents raise ``ValueError`` ("no assessment …"); unknown formats
        raise ``ValueError`` ("format …").
        """
        records = [
            r for r in self._load_assessments() if r.get("agent_id") == agent_id
        ]
        if not records:
            raise ValueError(f"no assessment recorded for agent {agent_id!r}")
        latest = records[-1]
        if format == "json":
            return json.dumps(latest, indent=2)
        if format == "csv":
            return self._export_csv(latest)
        if format == "report":
            return self._export_report(latest)
        raise ValueError(
            f"unsupported format {format!r}; expected one of json|csv|report"
        )

    @staticmethod
    def _export_csv(latest: dict[str, Any]) -> str:
        import csv  # noqa: PLC0415
        import io  # noqa: PLC0415

        columns = [
            "dimension", "raw_score", "theta", "se_theta", "reliability",
            "percentile", "n_items", "n_responses", "passed", "flagged",
        ]
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for dim in PRERS_DIMENSIONS:
            ds = latest.get("dimension_scores", {}).get(dim)
            if ds is not None:
                writer.writerow({"dimension": dim, **ds})
        return buf.getvalue()

    @staticmethod
    def _export_report(latest: dict[str, Any]) -> str:
        lines = [
            "PRERS PSYCHOMETRIC REPORT",
            "=" * 40,
            f"Agent:      {latest.get('agent_id', '')}",
            f"Generated:  {latest.get('timestamp', '')}",
            f"Session:    {latest.get('session_id', '')}",
            f"Composite:  {latest.get('composite_score', 0.0):.3f}",
            f"Liveness:   {latest.get('liveness_index', 0.0):.3f}",
            f"Theta:      {latest.get('theta_overall', 0.0):.3f} (overall EAP)",
            "",
            "Dimension  Raw   Theta     SE    Rel   Pctl  Status",
            "-" * 62,
        ]
        for dim in PRERS_DIMENSIONS:
            ds = latest.get("dimension_scores", {}).get(dim)
            if ds is None:
                continue
            status = "PASS" if ds.get("passed") else "FLAGGED"
            lines.append(
                f"{dim:<10} {ds.get('raw_score', 0.0):>6.3f} "
                f"{ds.get('theta', 0.0):>7.3f} {ds.get('se_theta', 0.0):>6.3f} "
                f"{ds.get('reliability', 0.0):>6.3f} {ds.get('percentile', 0.0):>6.1f}  {status}"
            )
        flags = latest.get("validity_flags", [])
        lines.append("")
        if flags:
            lines.append("Validity flags:")
            lines.extend(f"- {flag}" for flag in flags)
        else:
            lines.append("Validity flags: none")
        return "\n".join(lines) + "\n"
