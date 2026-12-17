"""PRERS test battery — session administration, results and persistence (6.6).

Ported from coupling-architecture ``prers/test_battery.py`` onto the eidos
canonical scheme (Decision 1: canonical ``PRER-n`` string keys, no enums)
with the Phase 6 separations:

- :class:`TestSession` holds the RAW administration (6.6.1); computed
  outcomes live in :class:`TestSessionResult` (6.6.2) — coupling crammed
  dimension scores into the session, the task spec separates them.
- Error responses are excluded from dimension statistics (consistent with
  :mod:`prers_service.reliability`); the last response per item wins.
- ``compute_session_result`` replaces the legacy profile math: composite is
  the weight-normalised mean of clamped raw scores (legacy weights summed
  to 1.05 — normalising keeps composite in [0, 1]); liveness keeps the
  legacy validity-penalty formula ``composite × (1 − 0.5·flagged/_dims)``.
- JSONL persistence (6.6.5) appends version-gated session records — the
  format the 6.4.8/6.5.9 CLIs consume.

Sessions are duck-typed into :func:`prers_service.calibration.calibrate_from_sessions`
(``.responses`` with ``item_id``/``score``/``dimension``) — no import cycle.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from eidos_shared.types import PRERS_DIMENSIONS

from prers_service.calibration import (
    DEFAULT_CONVERGENCE_THRESHOLD,
    DEFAULT_MAX_ITERATIONS,
    DEFAULT_QUADRATURE_POINTS,
    calibrate_from_sessions,
)
from prers_service.config import PRERSConfig
from prers_service.items import get_item_bank
from prers_service.reliability import ReliabilityAnalyzer
from prers_service.scoring import PRERSScorer, ScoredResponse

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from prers_service.calibration import CalibrationResult
    from prers_service.items import PRERSItem
    from prers_service.reliability import ReliabilityResult

__all__ = [
    "SESSION_FILE_VERSION",
    "DimensionScore",
    "PRERSTestBattery",
    "SessionFileError",
    "TestSession",
    "TestSessionResult",
    "TestSessionRunner",
    "compute_calibration_from_sessions",
    "compute_reliability_from_sessions",
    "compute_session_result",
    "load_sessions",
    "save_session",
]

#: Version gate for session JSONL files (mirrors ``CALIBRATION_VERSION``).
SESSION_FILE_VERSION = 1


class SessionFileError(ValueError):
    """Raised when a session JSONL file has a bad header or corrupt record."""


# =============================================================================
# 6.6.1 — TestSession
# =============================================================================


@dataclass
class TestSession:
    """A single PRERS test administration (6.6.1).

    Fields follow the Phase 6 task spec (session_id, agent_id, start/end
    time, items administered, scored responses, metadata) — coupling's
    ``timestamp``/``system_state``/``dimension_scores`` are replaced by
    ``start_time``/``end_time`` and the separate :class:`TestSessionResult`.
    """

    __test__ = False  # pytest: dataclass, not a test class (name fixed by 6.6.1)

    session_id: str
    agent_id: str
    start_time: datetime
    end_time: datetime
    items_administered: list[str] = field(default_factory=list)
    responses: list[ScoredResponse] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialise to a JSON-compatible dict (one JSONL record)."""
        return {
            "session_id": self.session_id,
            "agent_id": self.agent_id,
            "start_time": self.start_time.isoformat(),
            "end_time": self.end_time.isoformat(),
            "items_administered": list(self.items_administered),
            "responses": [r.to_dict() for r in self.responses],
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> TestSession:
        """Reconstruct a session from its :meth:`to_dict` payload."""
        return cls(
            session_id=str(data["session_id"]),
            agent_id=str(data.get("agent_id", "")),
            start_time=datetime.fromisoformat(str(data["start_time"])),
            end_time=datetime.fromisoformat(str(data["end_time"])),
            items_administered=[str(i) for i in data.get("items_administered", [])],
            responses=[_response_from_dict(r) for r in data.get("responses", [])],
            metadata=dict(data.get("metadata", {})),
        )


def _response_from_dict(data: Mapping[str, Any]) -> ScoredResponse:
    """Reconstruct a :class:`ScoredResponse` from its dict payload."""
    timestamp = data.get("timestamp")
    return ScoredResponse(
        item_id=str(data["item_id"]),
        agent_id=str(data.get("agent_id", "")),
        dimension=str(data.get("dimension", "")),
        raw_response=data.get("raw_response"),
        score=float(data.get("score", 0.0)),
        passed=bool(data.get("passed", False)),
        theta_estimate=data.get("theta_estimate"),
        se_theta=data.get("se_theta"),
        latency_ms=float(data.get("latency_ms", 0.0)),
        timestamp=(
            datetime.fromisoformat(str(timestamp))
            if timestamp
            else datetime.now(UTC)
        ),
        metadata=dict(data.get("metadata", {})),
        error=data.get("error"),
    )


# =============================================================================
# 6.6.2 — DimensionScore / TestSessionResult / compute_session_result
# =============================================================================


@dataclass
class DimensionScore:
    """Score for one canonical PRER dimension (6.6.2).

    Canonical string key (Decision 1). ``raw_score`` is the mean item score
    over error-free responses (last response per item wins); ``passed``
    compares against the per-dimension threshold.
    """

    dimension: str
    raw_score: float = 0.0
    n_items: int = 0
    n_responses: int = 0
    passed: bool = False


@dataclass
class TestSessionResult:
    """Computed outcomes for one :class:`TestSession` (6.6.2)."""

    __test__ = False  # pytest: dataclass, not a test class (name fixed by 6.6.2)

    session_id: str
    dimension_scores: dict[str, DimensionScore] = field(default_factory=dict)
    composite: float = 0.0
    liveness: float = 0.0
    validity_flags: list[str] = field(default_factory=list)


# Dimension weights (legacy prers.py profile): PRER-5 = 0.05, others 0.1.
# The legacy weights sum to 1.05; the canonical composite normalises them
# to sum 1 so composite stays within [0, 1].
_DIMENSION_WEIGHTS: dict[str, float] = {"PRER-5": 0.05}
_DEFAULT_DIMENSION_WEIGHT = 0.1


def compute_session_result(
    session: TestSession,
    thresholds: Mapping[str, float] | None = None,
) -> TestSessionResult:
    """Dimension scores, composite and liveness for one session (6.6.2).

    Rules:

    - Error responses are excluded; non-canonical dimensions are skipped
      (Decision 1 null-tolerance).
    - The last response per item wins; ``raw_score`` is the mean over items.
    - ``passed`` compares ``raw_score`` against ``thresholds`` (default:
      :class:`PRERSConfig` per-dimension thresholds); a dimension missing
      from a custom mapping fails closed at 1.0.
    - ``composite`` = weight-normalised mean of clamped raw scores.
    - ``liveness`` = composite × (1 − 0.5 × flagged fraction) — the legacy
      validity-penalty formula; ``validity_flags`` lists below-threshold
      dimensions.
    """
    if thresholds is None:
        thresholds = PRERSConfig().dimension_thresholds

    # Last response per (dimension, item) wins; errors excluded.
    per_dim: dict[str, dict[str, float]] = {}
    n_responses: dict[str, int] = {}
    for r in session.responses:
        if r.error:
            continue
        if r.dimension not in PRERS_DIMENSIONS:
            continue
        per_dim.setdefault(r.dimension, {})[r.item_id] = float(r.score)
        n_responses[r.dimension] = n_responses.get(r.dimension, 0) + 1

    dimension_scores: dict[str, DimensionScore] = {}
    for dim in PRERS_DIMENSIONS:  # canonical order (Decision 1)
        if dim not in per_dim:
            continue
        item_scores = per_dim[dim]
        raw = sum(item_scores.values()) / len(item_scores)
        threshold = float(thresholds.get(dim, 1.0))  # fail-closed
        dimension_scores[dim] = DimensionScore(
            dimension=dim,
            raw_score=raw,
            n_items=len(item_scores),
            n_responses=n_responses[dim],
            passed=raw >= threshold,
        )

    if dimension_scores:
        weight_sum = sum(_DIMENSION_WEIGHTS.get(d, _DEFAULT_DIMENSION_WEIGHT) for d in dimension_scores)
        composite = sum(
            _DIMENSION_WEIGHTS.get(d, _DEFAULT_DIMENSION_WEIGHT)
            * min(1.0, max(0.0, ds.raw_score))
            for d, ds in dimension_scores.items()
        ) / weight_sum
        n_flagged = sum(1 for ds in dimension_scores.values() if not ds.passed)
        validity_penalty = n_flagged / len(dimension_scores)
    else:
        composite = 0.0
        validity_penalty = 0.0

    liveness = composite * (1.0 - validity_penalty * 0.5)
    validity_flags = [
        f"{ds.dimension}: below threshold ({ds.raw_score:.2f})"
        for ds in dimension_scores.values()
        if not ds.passed
    ]
    return TestSessionResult(
        session_id=session.session_id,
        dimension_scores=dimension_scores,
        composite=composite,
        liveness=liveness,
        validity_flags=validity_flags,
    )


# =============================================================================
# 6.6.3 — PRERSTestBattery
# =============================================================================


class PRERSTestBattery:
    """Generates and administers the PRERS item battery (6.6.3).

    Ported from coupling-architecture with two deliberate changes:

    - ``response_provider`` is REQUIRED — coupling's default mock adapter
      emitted ``random`` placeholder data (the same anti-pattern as its
      ``random.randint`` calibration stubs); a battery that fabricates
      responses measures nothing.
    - Items come from the committed canonical bank (:func:`get_item_bank`,
      34 items across the 11 PRER dimensions), not a per-class registry.
    """

    def __init__(self, scorer: PRERSScorer | None = None) -> None:
        self.scorer = scorer if scorer is not None else PRERSScorer()

    def generate_test_battery(self, dimension: str | None = None) -> list[PRERSItem]:
        """Bank items for one canonical dimension (``None`` = the full bank).

        Raises ``ValueError`` for non-canonical dimension ids (typo
        protection for CLI callers); a canonical dimension with no bank
        items yields an empty list.
        """
        bank = get_item_bank()
        if dimension is None:
            return list(bank)
        if dimension not in PRERS_DIMENSIONS:
            raise ValueError(f"unknown dimension {dimension!r}")
        return [item for item in bank if str(item.dimension) == dimension]

    def administer_test(
        self,
        agent_id: str,
        items: Sequence[PRERSItem],
        response_provider: Callable[[PRERSItem], Any],
        session_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> TestSession:
        """Administer ``items`` to ``agent_id`` via ``response_provider``.

        Each item is timed (``latency_ms``) and scored through
        :meth:`prers_service.scoring.PRERSScorer.score_response`, which
        never raises — malformed responses fail closed to 0.0 with the
        reason in ``ScoredResponse.error``. A provider exception is caught
        per item and recorded the same way, so one bad item cannot kill
        the battery.
        """
        start = datetime.now(UTC)
        session = TestSession(
            session_id=session_id
            or f"prers_{agent_id}_{start:%Y%m%d_%H%M%S_%f}",
            agent_id=agent_id,
            start_time=start,
            end_time=start,
            items_administered=[str(item.id) for item in items],
            metadata=dict(metadata or {}),
        )
        for item in items:
            t0 = time.perf_counter()
            provider_error: str | None = None
            raw: Any = None
            try:
                raw = response_provider(item)
            except Exception as exc:  # noqa: BLE001 — one bad item must not kill the battery
                provider_error = f"provider raised: {exc}"
            latency_ms = (time.perf_counter() - t0) * 1000.0
            if provider_error is not None:
                session.responses.append(
                    ScoredResponse(
                        item_id=str(item.id),
                        agent_id=agent_id,
                        dimension=str(item.dimension),
                        raw_response=None,
                        score=0.0,
                        passed=False,
                        latency_ms=latency_ms,
                        error=provider_error,
                    )
                )
                continue
            session.responses.append(
                self.scorer.score_response(
                    item, raw, agent_id=agent_id, latency_ms=latency_ms
                )
            )
        session.end_time = datetime.now(UTC)
        return session


class TestSessionRunner:
    """Orchestrates a full battery administration with timing + progress (6.6.4).

    ``run`` generates the item selection, administers it through the
    battery (per-item timing lives in :meth:`PRERSTestBattery.administer_test`)
    and computes the session result, returning ``(session, result)``.
    """

    __test__ = False  # pytest: orchestration class, not a test class (name fixed by 6.6.4)

    def __init__(
        self,
        battery: PRERSTestBattery | None = None,
        thresholds: Mapping[str, float] | None = None,
    ) -> None:
        self.battery = battery if battery is not None else PRERSTestBattery()
        self.thresholds = thresholds

    def run(
        self,
        agent_id: str,
        response_provider: Callable[[PRERSItem], Any],
        dimension: str | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        session_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[TestSession, TestSessionResult]:
        """Generate → administer → score one agent's session.

        ``progress(item_index, n_items, item_id)`` fires BEFORE each item
        is administered (0-based), so the callback count matches the
        administered items even when a provider raises. ``thresholds``
        defaults to :class:`PRERSConfig` per-dimension thresholds.
        """
        items = self.battery.generate_test_battery(dimension)
        state = {"n": 0}

        def tracked_provider(item: PRERSItem) -> Any:
            index = state["n"]
            state["n"] += 1
            if progress is not None:
                progress(index, len(items), str(item.id))
            return response_provider(item)

        session = self.battery.administer_test(
            agent_id,
            items,
            tracked_provider,
            session_id=session_id,
            metadata=metadata,
        )
        result = compute_session_result(session, thresholds=self.thresholds)
        return session, result


# =============================================================================
# 6.6.5 — JSONL persistence
# =============================================================================


def _validate_header(first_line: str, path: Path) -> dict[str, Any]:
    """Parse and version-gate the JSONL header line."""
    try:
        header = json.loads(first_line)
    except json.JSONDecodeError as exc:
        raise SessionFileError(f"{path}: corrupt header line: {exc}") from exc
    if not isinstance(header, dict):
        raise SessionFileError(f"{path}: header is not a JSON object")
    version = header.get("_version")
    if version != SESSION_FILE_VERSION:
        raise SessionFileError(
            f"{path}: unsupported session file version {version!r} "
            f"(expected {SESSION_FILE_VERSION})"
        )
    return header


def save_session(session: TestSession, path: str | Path) -> Path:
    """Append ``session`` as one JSONL record (6.6.5).

    Creates the file with a ``{"_version": …, "created": …}`` header when
    missing; an existing file must carry a matching header (else
    ``SessionFileError``). Parent directories are created. The record count
    is NOT stored in the header (append-safe) — :func:`load_sessions`
    counts records. This is the format the 6.4.8/6.5.9 CLIs consume.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        with path.open(encoding="utf-8") as fh:
            first = fh.readline().strip()
        if not first:
            raise SessionFileError(f"{path}: empty file, expected a version header")
        _validate_header(first, path)
    else:
        header = {
            "_version": SESSION_FILE_VERSION,
            "created": datetime.now(UTC).isoformat(),
        }
        with path.open("w", encoding="utf-8") as fh:
            fh.write(json.dumps(header) + "\n")
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(session.to_dict()) + "\n")
    return path


def load_sessions(path: str | Path) -> list[TestSession]:
    """Load every session record from a JSONL file (6.6.5).

    Version-gated like :func:`prers_service.calibration.load_calibration`;
    blank lines are skipped, corrupt or invalid records raise
    ``SessionFileError``. A missing file raises ``FileNotFoundError``.
    """
    path = Path(path)
    with path.open(encoding="utf-8") as fh:
        lines = [ln for ln in fh.read().splitlines() if ln.strip()]
    if not lines:
        raise SessionFileError(f"{path}: empty file, expected a version header")
    _validate_header(lines[0], path)
    sessions: list[TestSession] = []
    for lineno, line in enumerate(lines[1:], start=2):
        try:
            data = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SessionFileError(f"{path}:{lineno}: corrupt record: {exc}") from exc
        try:
            sessions.append(TestSession.from_dict(data))
        except (KeyError, TypeError, ValueError) as exc:
            raise SessionFileError(
                f"{path}:{lineno}: invalid session record: {exc}"
            ) from exc
    return sessions


# =============================================================================
# 6.6.6 / 6.6.7 — corpus-level reliability and calibration
# =============================================================================


def compute_reliability_from_sessions(
    sessions: Sequence[TestSession],
    dimension: str | None = None,
    groups: Mapping[str, str] | None = None,
    bootstrap_samples: int = 1000,
    seed: int | None = None,
) -> ReliabilityResult:
    """CTT reliability across a corpus of sessions (6.6.6).

    Flattens every session's responses and delegates to
    :class:`prers_service.reliability.ReliabilityAnalyzer` — agents are
    keyed by ``agent_id``, so an agent appearing in several sessions shares
    one complete-case row (last response per item wins; repeated
    administrations of the same agent belong to
    :meth:`ReliabilityAnalyzer.test_retest_icc`, not here). The task-spec
    name "ReliabilityReport" is this :class:`ReliabilityResult`.
    """
    responses = [r for session in sessions for r in session.responses]
    analyzer = ReliabilityAnalyzer(bootstrap_samples=bootstrap_samples, seed=seed)
    return analyzer.analyze(responses, dimension=dimension, groups=groups)


def compute_calibration_from_sessions(
    sessions: Sequence[TestSession],
    model: str = "3PL",
    max_iterations: int = DEFAULT_MAX_ITERATIONS,
    convergence_threshold: float = DEFAULT_CONVERGENCE_THRESHOLD,
    quadrature_points: int = DEFAULT_QUADRATURE_POINTS,
    initial_params: dict[str, dict[str, float]] | None = None,
) -> CalibrationResult:
    """IRT calibration across a corpus of sessions (6.6.7).

    Thin delegation to :func:`prers_service.calibration.calibrate_from_sessions`
    — each session is one row of the response matrix (sessions are duck-typed
    on ``.responses``; :class:`TestSession` satisfies the contract
    structurally). Raises ``ValueError`` for an empty corpus.
    """
    return calibrate_from_sessions(
        sessions,
        model=model,
        max_iterations=max_iterations,
        convergence_threshold=convergence_threshold,
        quadrature_points=quadrature_points,
        initial_params=initial_params,
    )
