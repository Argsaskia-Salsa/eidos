"""Psychometric validation suite (Phase 6.12 — 6.12.1/6.12.2).

Full validation pipeline over a persisted session corpus:

1. :func:`prers_service.test_battery.load_sessions` — intake;
2. :class:`prers_service.reliability.ReliabilityAnalyzer` — CTT α/ω/SEM;
3. :func:`prers_service.calibration.calibrate_from_sessions` — MML-EM IRT
   calibration + population norms;
4. per-dimension reliability over the canonical ``PRER-1..PRER-11`` ids;
5. gate against the validation thresholds (6.12.4).

The suite is null-tolerant in the Week 6.2 fail-closed spirit: metrics that
cannot be computed from the corpus are reported as ``None`` with a warning —
never fabricated. An empty/unreadable corpus raises ``ValueError`` (the CLI
maps that to exit code 2, distinct from a gate failure).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from eidos_shared.types import PRERS_DIMENSIONS

from prers_service.calibration import calibrate_from_sessions
from prers_service.config import PRERSConfig
from prers_service.items import get_item_bank
from prers_service.reliability import ReliabilityAnalyzer
from prers_service.test_battery import SessionFileError, load_sessions


@dataclass(frozen=True)
class ValidationThresholds:
    """Regression-gate thresholds (6.12.4).

    ``sem_per_item_max`` applies to the measurement error per item on the
    0–1 score scale (``SEM_total / n_items``): the raw analyzer SEM lives in
    total-score units (over 34 items a 0.15 bound there would be meaningless),
    so the gate normalizes before comparing. ``dif_effect_size_max`` is in
    Mantel-Haenszel/logistic logits; ``icc_min`` is the two-way random-effects
    test-retest ICC.
    """

    cronbach_alpha_min: float = 0.7
    mcdonald_omega_min: float = 0.7
    sem_per_item_max: float = 0.15
    dif_effect_size_max: float = 0.2
    icc_min: float = 0.7


@dataclass
class DimensionValidation:
    """Per-dimension reliability verdict for one canonical PRER id."""

    dimension: str
    alpha: float | None = None
    omega: float | None = None
    n_items: int = 0
    passed: bool = False


@dataclass
class ValidationReport:
    """Machine-readable outcome of :meth:`ValidationSuite.run_full_validation`."""

    generated_at: str
    sessions_path: str
    n_sessions: int
    n_responses: int
    n_agents: int
    reliability: dict[str, Any] | None = None
    calibration: dict[str, Any] | None = None
    dif: dict[str, Any] | None = None
    icc: float | None = None
    norms: dict[str, Any] | None = None
    dimensions: dict[str, DimensionValidation] = field(default_factory=dict)
    violations: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    passed: bool = False

    def to_dict(self) -> dict[str, Any]:
        """JSON-compatible payload (one export record)."""
        payload = asdict(self)
        return payload


def check_gate(
    report: ValidationReport,
    thresholds: ValidationThresholds | None = None,
) -> list[str]:
    """Regression gate (6.12.4): violation strings for every failed bound.

    Required metrics (overall α, ω, per-item SEM) fail the gate when
    unavailable or out of bounds. DIF and ICC are conditional: checked only
    when computable from the corpus (missing → warnings, not violations).
    An empty violation list means the corpus validates.
    """
    th = thresholds if thresholds is not None else ValidationThresholds()
    violations: list[str] = []

    rel = report.reliability
    if rel is None:
        violations.append("reliability: not computable from corpus")
    else:
        alpha = rel.get("cronbach_alpha")
        if alpha is None or alpha < th.cronbach_alpha_min:
            violations.append(
                f"cronbach_alpha {alpha} < {th.cronbach_alpha_min}"
            )
        omega = rel.get("mcdonald_omega")
        if omega is None or omega < th.mcdonald_omega_min:
            violations.append(
                f"mcdonald_omega {omega} < {th.mcdonald_omega_min}"
            )
        sem_pi = rel.get("sem_per_item")
        if sem_pi is None or sem_pi > th.sem_per_item_max:
            violations.append(
                f"sem_per_item {sem_pi} > {th.sem_per_item_max}"
            )

    dif = report.dif
    if dif is not None and dif.get("max_effect_size") is not None:
        if dif["max_effect_size"] >= th.dif_effect_size_max:
            violations.append(
                f"dif max effect size {dif['max_effect_size']:.3f} logits"
                f" >= {th.dif_effect_size_max}"
            )

    if report.icc is not None and report.icc < th.icc_min:
        violations.append(f"icc {report.icc:.3f} < {th.icc_min}")

    return violations


class ValidationSuite:
    """Runs the full psychometric validation pipeline over a session corpus."""

    def __init__(
        self,
        config: PRERSConfig | None = None,
        thresholds: ValidationThresholds | None = None,
        seed: int | None = None,
        dif_group: str | None = None,
    ) -> None:
        self.config = config if config is not None else PRERSConfig()
        self.thresholds = (
            thresholds if thresholds is not None else ValidationThresholds()
        )
        self.dif_group = dif_group
        self._analyzer = ReliabilityAnalyzer(bootstrap_samples=0, seed=seed)

    # -- intake ---------------------------------------------------------------

    def _load_corpus(self, sessions_path: str | Path) -> list[Any]:
        path = Path(sessions_path)
        try:
            sessions = load_sessions(path)
        except (SessionFileError, OSError, ValueError) as exc:
            msg = f"unreadable corpus {path}: {exc}"
            raise ValueError(msg) from exc
        responses = [r for s in sessions for r in s.responses]
        if not sessions or not responses:
            msg = f"empty corpus {path}: no sessions or responses to validate"
            raise ValueError(msg)
        return sessions

    # -- conditional sections ---------------------------------------------------

    def _derive_dif_groups(self, sessions: list[Any]) -> dict[str, str] | None:
        """agent_id → label map from ``metadata[dif_group]`` (6.5.6 convention:
        exactly two distinct labels; anything else disables DIF)."""
        if self.dif_group is None:
            return None
        groups: dict[str, str] = {}
        for s in sessions:
            label = s.metadata.get(self.dif_group)
            if label is not None:
                groups[s.agent_id] = str(label)
        if len(set(groups.values())) < 2:
            return None
        return groups

    def _dif_section(
        self, rel: Any, groups: dict[str, str] | None
    ) -> tuple[dict[str, Any] | None, str | None]:
        """DIF payload or ``(None, warning)`` — never fabricated."""
        if rel.dif_results is None:
            if self.dif_group is None:
                msg = "dif: not computed (no dif_group given)"
            else:
                msg = (
                    f"dif: no session metadata carries two distinct"
                    f" {self.dif_group!r} labels"
                )
            return None, msg
        results = [asdict(r) for r in rel.dif_results.values()]
        max_effect = max(
            (abs(float(r["effect_size"])) for r in results), default=None
        )
        return (
            {
                "groups": dict(groups or {}),
                "results": results,
                "max_effect_size": max_effect,
            },
            None,
        )

    def _icc_section(self, sessions: list[Any]) -> tuple[float | None, str | None]:
        """Test-retest ICC(2,1) across agents with >=2 sessions, or
        ``(None, warning)``. Agents are matched by first/last session
        (chronological), mirroring the reliability CLI convention."""
        by_agent: dict[str, list[Any]] = {}
        for s in sessions:
            by_agent.setdefault(s.agent_id, []).append(s)
        repeats = [
            sorted(ss, key=lambda s: s.start_time)
            for ss in by_agent.values()
            if len(ss) >= 2
        ]
        if len(repeats) < 2:
            return (
                None,
                "icc: fewer than 2 agents have repeat sessions"
                " (test-retest ICC not computable)",
            )
        t1 = [r for ss in repeats for r in ss[0].responses]
        t2 = [r for ss in repeats for r in ss[-1].responses]
        return self._analyzer.test_retest_icc(t1, t2), None

    # -- pipeline ---------------------------------------------------------------

    def run_full_validation(self, sessions_path: str | Path) -> ValidationReport:
        """Calibration + reliability + DIF + norms over the corpus (6.12.2).

        Raises ``ValueError`` for an empty/unreadable corpus; the gate outcome
        lands in ``report.violations`` / ``report.passed``.
        """
        sessions = self._load_corpus(sessions_path)
        responses = [r for s in sessions for r in s.responses]
        agents = {s.agent_id for s in sessions}

        groups = self._derive_dif_groups(sessions)
        rel = self._analyzer.analyze(responses, groups=groups)
        cal = calibrate_from_sessions(
            sessions,
            model=self.config.irt_model,
            max_iterations=self.config.irt_max_iterations,
            convergence_threshold=self.config.irt_convergence_threshold,
        )

        item_counts: dict[str, int] = {}
        for item in get_item_bank():
            dim = str(item.dimension)
            item_counts[dim] = item_counts.get(dim, 0) + 1

        dimensions: dict[str, DimensionValidation] = {}
        for dim in PRERS_DIMENSIONS:
            alpha = rel.dimension_alphas.get(dim)
            omega = rel.dimension_omegas.get(dim)
            dimensions[dim] = DimensionValidation(
                dimension=dim,
                alpha=alpha,
                omega=omega,
                n_items=item_counts.get(dim, 0),
                passed=(
                    alpha is not None
                    and alpha >= self.config.cronbach_alpha_threshold
                ),
            )

        n_items = len({r.item_id for r in responses})
        sem_per_item = (
            rel.standard_error_measurement / n_items if n_items else None
        )
        dif_section, dif_warning = self._dif_section(rel, groups)
        icc, icc_warning = self._icc_section(sessions)
        warnings = [w for w in (dif_warning, icc_warning) if w is not None]
        report = ValidationReport(
            generated_at=datetime.now(UTC).isoformat(),
            sessions_path=str(sessions_path),
            n_sessions=len(sessions),
            n_responses=len(responses),
            n_agents=len(agents),
            reliability={
                "cronbach_alpha": rel.cronbach_alpha,
                "alpha_ci": rel.alpha_ci,
                "mcdonald_omega": rel.mcdonald_omega,
                "sem": rel.standard_error_measurement,
                "sem_per_item": sem_per_item,
                "n_items": n_items,
                "item_total_correlations": rel.item_total_correlations,
            },
            calibration={
                "model": cal.model,
                "n_sessions": cal.n_sessions,
                "n_items": len(cal.item_parameters),
                "converged": cal.converged,
                "iterations": cal.iterations,
                "log_likelihood": cal.log_likelihood,
                "max_gradient": cal.max_gradient,
            },
            norms=asdict(cal.population_norms),
            dimensions=dimensions,
            dif=dif_section,
            icc=icc,
            warnings=warnings,
        )
        report.violations = check_gate(report, self.thresholds)
        report.passed = not report.violations
        return report


# ---------------------------------------------------------------------------
# 6.12.3 — report generation
# ---------------------------------------------------------------------------


def _fmt(value: Any, digits: int = 3) -> str:
    """Human-readable float formatting (``None`` → ``n/a``)."""
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def generate_validation_report(
    report: ValidationReport,
    output_path: str | Path,
) -> dict[str, str]:
    """Write human-readable (``.md``) + machine-readable (``.json``) reports.

    ``output_path`` is the base path (extension-less): ``<base>.md`` and
    ``<base>.json`` are created, parent dirs included. Returns both paths.
    """
    base = Path(output_path)
    base.parent.mkdir(parents=True, exist_ok=True)
    json_path = Path(f"{base}.json")
    md_path = Path(f"{base}.md")

    json_path.write_text(
        json.dumps(report.to_dict(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    verdict = "PASSED" if report.passed else "FAILED"
    rel = report.reliability or {}
    cal = report.calibration or {}
    norms = report.norms or {}
    lines = [
        "# PRERS Psychometric Validation Report",
        "",
        f"- **Generated:** {report.generated_at}",
        f"- **Corpus:** `{report.sessions_path}`",
        f"- **Sessions / responses / agents:** {report.n_sessions} / "
        f"{report.n_responses} / {report.n_agents}",
        f"- **Gate verdict:** {verdict}",
        "- **Thresholds:** α ≥ 0.7, ω ≥ 0.7, SEM/item ≤ 0.15, "
        "DIF < 0.2 logits, ICC ≥ 0.7",
        "",
        "## Reliability",
        "",
        f"- cronbach_alpha: {_fmt(rel.get('cronbach_alpha'))}",
        f"- mcdonald_omega: {_fmt(rel.get('mcdonald_omega'))}",
        f"- sem (total scale): {_fmt(rel.get('sem'))}",
        f"- sem_per_item (gate scale): {_fmt(rel.get('sem_per_item'))}",
        f"- n_items: {_fmt(rel.get('n_items'), 0)}",
        "",
        "## IRT Calibration",
        "",
        f"- model: {_fmt(cal.get('model'))}",
        f"- converged: {_fmt(cal.get('converged'))}",
        f"- iterations: {_fmt(cal.get('iterations'), 0)}",
        f"- log_likelihood: {_fmt(cal.get('log_likelihood'))}",
        f"- max_gradient: {_fmt(cal.get('max_gradient'))}",
        "",
        "## Norms",
        "",
        f"- mean_theta: {_fmt(norms.get('mean_theta'))}",
        f"- sd_theta: {_fmt(norms.get('sd_theta'))}",
        "",
        "## Differential Item Functioning",
        "",
    ]
    if report.dif is not None:
        lines.append(
            f"- max effect size: {_fmt(report.dif.get('max_effect_size'))} logits"
        )
        lines.append(f"- items analyzed: {len(report.dif.get('results', []))}")
    else:
        lines.append("- not computed (see warnings)")
    lines += [
        "",
        "## Test-retest ICC",
        "",
        f"- ICC(2,1): {_fmt(report.icc)}",
        "",
        "## Per-dimension reliability",
        "",
        "| dimension | alpha | omega | items | passed |",
        "|-----------|-------|-------|-------|--------|",
    ]
    for dim in sorted(report.dimensions, key=lambda d: int(d.split("-")[1])):
        dv = report.dimensions[dim]
        lines.append(
            f"| {dv.dimension} | {_fmt(dv.alpha)} | {_fmt(dv.omega)} | "
            f"{dv.n_items} | {'yes' if dv.passed else 'no'} |"
        )
    lines += ["", "## Violations", ""]
    if report.violations:
        lines += [f"- {v}" for v in report.violations]
    else:
        lines.append("- none")
    lines += ["", "## Warnings", ""]
    if report.warnings:
        lines += [f"- {w}" for w in report.warnings]
    else:
        lines.append("- none")
    lines.append("")

    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"markdown": str(md_path), "json": str(json_path)}


# ---------------------------------------------------------------------------
# 6.12.5 — CI gate CLI
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    """Psychometric validation CLI (6.12.5).

    ``python -m prers_service.validation --sessions <path>
    [--dif-group KEY] [--output BASE] [--fail-on-regression]``

    Prints the full report JSON to stdout (CI-friendly). Exit codes:
    ``0`` validated (or plain report mode), ``1`` regression gate failed
    under ``--fail-on-regression``, ``2`` corpus/file error.
    """
    parser = argparse.ArgumentParser(
        prog="python -m prers_service.validation",
        description="Full psychometric validation over a PRERS session corpus.",
    )
    parser.add_argument(
        "--sessions", required=True, help="session JSONL corpus path"
    )
    parser.add_argument(
        "--dif-group",
        default=None,
        help="session metadata key whose values define the two DIF groups",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="report base path (writes <base>.md + <base>.json)",
    )
    parser.add_argument(
        "--fail-on-regression",
        action="store_true",
        help="exit 1 when the validation gate fails",
    )
    args = parser.parse_args(argv)

    suite = ValidationSuite(dif_group=args.dif_group)
    try:
        report = suite.run_full_validation(args.sessions)
    except ValueError as exc:  # noqa: TRY200 — CLI boundary conversion
        print(f"validation: {exc}", file=sys.stderr)  # noqa: T201
        return 2

    if args.output:
        generate_validation_report(report, Path(args.output))

    print(json.dumps(report.to_dict(), indent=2))  # noqa: T201 — CLI stdout
    if args.fail_on_regression and not report.passed:
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())