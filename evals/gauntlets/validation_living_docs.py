#!/usr/bin/env python3
"""Phase 6.2 living-documentation validator — eidos-adapted migration.

Port of ``coupling_architecture/validation_living_docs.py`` (audit #20,
card t_e773d3cb). The legacy validator checked six per-voice SOUL.md wiki
entity files (``~/wiki/entities/*-shiba-soul.md``), the coupling-arch
``~/.hermes/logs/coupling_log.jsonl`` and a subjectivity report in three
legacy locations. Eidos-native surfaces (Sheckley-1 — adapt, do not port
routines targeting non-eidos layouts):

* **SOUL.md** — the single identity document at
  ``~/.config/eidos/identity/SOUL.md`` (identity SOULManager
  ``DEFAULT_SOUL_PATH``). The six-file wiki-entity layout is a
  coupling-arch artifact and is NOT ported: eidos voices are Python
  modules (``services/identity/voices/``) sharing one SOUL.md. Evolution
  entries are counted with the SOULManager log-entry pattern
  (``- <ISO timestamp> | <content>`` under ``## Evolution Log``).
* **coupling_log.jsonl** — ``~/.config/eidos/coupling_log.jsonl``,
  written by temporal-store reconciliation ALERTS ONLY
  (``temporal_store.reconcile.log_report``, ``temporal-reconcile.timer``
  every 6h). Quiet is healthy: staleness does NOT alert by default
  (opt-in ``alert_on_coupling_stale``); corrupt (non-JSON) lines DO
  alert. The legacy 6h-staleness alert assumed a coupling tick writing
  every cycle — porting it verbatim would fire on a healthy system.
* **subjectivity report** — searched in eidos locations
  (``~/wiki/reports/subjectivity/``, ``~/.hermes/``, ``~/wiki/``). The
  report generator module is routed to card t_db5e4462; a missing report
  alerts honestly (and is expected to alert) until it lands.

Health-score weights (adapted, documented deltas vs legacy):
* soul stale > 7d: -0.2 (kept); zero evolution entries: -0.15 (kept —
  flags "identity consolidation has not landed yet");
* coupling corrupt entries > 0: -0.1 (REPLACES legacy coupling-stale
  -0.2 / zero-entries -0.1: an alert-only log with zero entries is
  healthy, not degraded);
* subjectivity stale > 14d: -0.15 (kept); zero entries: -0.1 (kept).
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: Default SOUL.md location (identity SOULManager ``DEFAULT_SOUL_PATH``).
DEFAULT_SOUL_PATH = Path.home() / ".config" / "eidos" / "identity" / "SOUL.md"

#: Default coupling log (temporal-store ``reconcile.log_report`` writer;
#: ``TemporalStoreConfig.data_dir`` defaults to ``~/.config/eidos``).
DEFAULT_COUPLING_LOG = Path.home() / ".config" / "eidos" / "coupling_log.jsonl"

#: Subjectivity report candidate locations (eidos layout; the generator
#: module is routed to card t_db5e4462).
DEFAULT_SUBJECTIVITY_PATHS = (
    Path.home() / "wiki" / "reports" / "subjectivity" / "subjectivity_report.md",
    Path.home() / ".hermes" / "subjectivity_report.md",
    Path.home() / "wiki" / "subjectivity_report.md",
)

#: SOULManager evolution log entry pattern
#: (``soul_manager._LOG_ENTRY_RE``): ``- <ISO timestamp> | <content>``.
_EVOLUTION_ENTRY_RE = re.compile(
    r"^-\s*(\d{4}-\d{2}-\d{2}T[0-9:.]+(?:[+-]\d{2}:?\d{2}|Z)?)\s*\|\s*(.*)$"
)


@dataclass
class DocumentationMetrics:
    """Metrics for eidos living documentation health."""

    # SOUL.md metrics
    soul_md_size_kb: float = 0.0
    soul_md_last_updated: datetime | None = None
    soul_md_stale_days: float = 0.0
    evolution_log_entries: int = 0

    # coupling_log.jsonl metrics (alert-only log — temporal-store reconcile)
    coupling_log_size_mb: float = 0.0
    coupling_log_entries: int = 0
    coupling_log_corrupt_entries: int = 0
    coupling_log_last_entry: datetime | None = None
    coupling_log_stale_hours: float = 0.0

    # subjectivity report metrics
    subjectivity_report_size_kb: float = 0.0
    subjectivity_report_last_updated: datetime | None = None
    subjectivity_report_stale_days: float = 0.0
    subjectivity_report_entries: int = 0
    subjectivity_report_path: str | None = None

    # Overall health
    overall_health_score: float = 0.0
    alerts: list[str] = field(default_factory=list)


class LivingDocumentationValidator:
    """Validates eidos living documentation: SOUL.md, coupling_log.jsonl,
    subjectivity report.

    Every path is injectable (tests use tmp_path fixtures); defaults
    resolve to the eidos layout at call time. Missing artifacts alert
    honestly — the validator never fabricates health.
    """

    def __init__(
        self,
        soul_path: Path | None = None,
        coupling_log_path: Path | None = None,
        subjectivity_paths: list[Path] | None = None,
        stale_soul_days: int = 7,
        stale_subjectivity_days: int = 14,
        alert_on_coupling_stale: bool = False,
    ):
        self.soul_path = Path(soul_path) if soul_path else DEFAULT_SOUL_PATH
        self.coupling_log_path = (
            Path(coupling_log_path)
            if coupling_log_path
            else DEFAULT_COUPLING_LOG
        )
        self.subjectivity_paths = (
            [Path(p) for p in subjectivity_paths]
            if subjectivity_paths
            else list(DEFAULT_SUBJECTIVITY_PATHS)
        )
        self.stale_soul_days = stale_soul_days
        self.stale_subjectivity_days = stale_subjectivity_days
        self.alert_on_coupling_stale = alert_on_coupling_stale

    def validate(self) -> dict[str, Any]:
        """Run all documentation validation checks."""
        metrics = DocumentationMetrics()

        self._check_soul_md(metrics)
        self._check_coupling_log(metrics)
        self._check_subjectivity_report(metrics)

        metrics.overall_health_score = self._compute_health_score(metrics)
        passed = len(metrics.alerts) == 0 and metrics.overall_health_score >= 0.7

        return {
            "passed": passed,
            "metrics": metrics,
            "alerts": metrics.alerts,
            "health_score": metrics.overall_health_score,
            "timestamp": datetime.now(UTC).isoformat(),
        }

    # -- SOUL.md -------------------------------------------------------------

    def _check_soul_md(self, metrics: DocumentationMetrics) -> None:
        """Check the eidos identity SOUL.md (single document)."""
        soul_file = self.soul_path
        if not soul_file.exists():
            metrics.alerts.append(f"SOUL.md missing: {soul_file}")
            metrics.soul_md_stale_days = 999
            return

        stat = soul_file.stat()
        metrics.soul_md_size_kb = stat.st_size / 1024
        mtime = datetime.fromtimestamp(stat.st_mtime, UTC)
        metrics.soul_md_last_updated = mtime
        days_stale = (datetime.now(UTC) - mtime).days
        metrics.soul_md_stale_days = days_stale

        if days_stale > self.stale_soul_days:
            metrics.alerts.append(
                f"SOUL.md stale: {days_stale} days "
                f"(threshold {self.stale_soul_days})"
            )

        try:
            content = soul_file.read_text(encoding="utf-8", errors="replace")
            metrics.evolution_log_entries = sum(
                1 for line in content.splitlines() if _EVOLUTION_ENTRY_RE.match(line.strip())
            )
        except OSError:
            metrics.evolution_log_entries = 0

    # -- coupling_log.jsonl ---------------------------------------------------

    def _check_coupling_log(self, metrics: DocumentationMetrics) -> None:
        """Check the temporal-store reconciliation log.

        Alert-only semantics: entries appear only when reconciliation
        detects mismatches (``temporal_store.reconcile.log_report``).
        Staleness therefore does NOT alert by default — a quiet log means
        no reconciliation mismatches. Corrupt (non-JSON) lines always
        alert (data integrity).
        """
        coupling_log = self.coupling_log_path
        if not coupling_log.exists():
            metrics.alerts.append(
                f"coupling_log.jsonl not found: {coupling_log} "
                "(verify temporal-reconcile.timer is active — the log "
                "holds reconciliation alerts only)"
            )
            return

        stat = coupling_log.stat()
        metrics.coupling_log_size_mb = stat.st_size / (1024 * 1024)
        metrics.coupling_log_last_entry = datetime.fromtimestamp(stat.st_mtime, UTC)
        metrics.coupling_log_stale_hours = (
            datetime.now(UTC) - metrics.coupling_log_last_entry
        ).total_seconds() / 3600

        if (
            self.alert_on_coupling_stale
            and metrics.coupling_log_stale_hours > 6
        ):
            metrics.alerts.append(
                f"coupling_log.jsonl stale: "
                f"{metrics.coupling_log_stale_hours:.1f}h"
            )

        try:
            for line in coupling_log.read_text(
                encoding="utf-8", errors="replace"
            ).splitlines():
                if not line.strip():
                    continue
                try:
                    json.loads(line)
                    metrics.coupling_log_entries += 1
                except json.JSONDecodeError:
                    metrics.coupling_log_corrupt_entries += 1
        except OSError:
            metrics.coupling_log_entries = 0

        if metrics.coupling_log_corrupt_entries > 0:
            metrics.alerts.append(
                f"coupling_log.jsonl corrupt: "
                f"{metrics.coupling_log_corrupt_entries} non-JSON line(s)"
            )

    # -- subjectivity report ---------------------------------------------------

    def _check_subjectivity_report(self, metrics: DocumentationMetrics) -> None:
        """Check the subjectivity report in eidos candidate locations.

        The generator module is routed to card t_db5e4462; a missing
        report alerts honestly until it lands.
        """
        report_file = None
        for path in self.subjectivity_paths:
            if path.exists():
                report_file = path
                break

        if not report_file:
            metrics.alerts.append(
                "subjectivity_report.md not found in any expected location "
                f"(candidates: {[str(p) for p in self.subjectivity_paths]}; "
                "generator module routed to t_db5e4462)"
            )
            return

        stat = report_file.stat()
        metrics.subjectivity_report_path = str(report_file)
        metrics.subjectivity_report_size_kb = stat.st_size / 1024
        metrics.subjectivity_report_last_updated = datetime.fromtimestamp(
            stat.st_mtime, UTC
        )
        metrics.subjectivity_report_stale_days = (
            datetime.now(UTC) - metrics.subjectivity_report_last_updated
        ).days

        if metrics.subjectivity_report_stale_days > self.stale_subjectivity_days:
            metrics.alerts.append(
                f"subjectivity_report.md stale: "
                f"{metrics.subjectivity_report_stale_days} days "
                f"(threshold {self.stale_subjectivity_days})"
            )

        try:
            content = report_file.read_text(encoding="utf-8", errors="replace")
            metrics.subjectivity_report_entries = len(
                re.findall(r"^## ", content, re.MULTILINE)
            )
        except OSError:
            metrics.subjectivity_report_entries = 0

    # -- health score -----------------------------------------------------------

    def _compute_health_score(self, metrics: DocumentationMetrics) -> float:
        """Compute overall health score [0, 1] (adapted weights — see
        module docstring for the deltas vs the legacy scoring)."""
        score = 1.0

        # SOUL.md checks
        if metrics.soul_md_stale_days > self.stale_soul_days:
            score -= 0.2
        if metrics.evolution_log_entries == 0:
            score -= 0.15

        # coupling_log checks (alert-only log: corrupt entries degrade,
        # zero entries and staleness do NOT — quiet is healthy)
        if metrics.coupling_log_corrupt_entries > 0:
            score -= 0.1

        # subjectivity_report checks
        if metrics.subjectivity_report_stale_days > self.stale_subjectivity_days:
            score -= 0.15
        if metrics.subjectivity_report_entries == 0:
            score -= 0.1

        return max(0.0, score)


def validate_living_documentation(
    soul_path: Path | None = None,
    coupling_log_path: Path | None = None,
    subjectivity_paths: list[Path] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Convenience function to validate eidos living documentation."""
    validator = LivingDocumentationValidator(
        soul_path=soul_path,
        coupling_log_path=coupling_log_path,
        subjectivity_paths=subjectivity_paths,
        **kwargs,
    )
    return validator.validate()


if __name__ == "__main__":
    print("=== Phase 6.2: Living Documentation Validation (eidos) ===")

    result = validate_living_documentation()

    print(f"Overall Passed: {result['passed']}")
    print(f"Health Score: {result['health_score']:.2f}")
    print(f"Alerts: {len(result['alerts'])}")
    for alert in result["alerts"]:
        print(f"  ! {alert}")

    metrics = result["metrics"]
    print(
        f"\nSOUL.md: {metrics.soul_md_size_kb:.1f}KB, "
        f"stale: {metrics.soul_md_stale_days}d, "
        f"evolution entries: {metrics.evolution_log_entries}"
    )
    print(
        f"coupling_log: {metrics.coupling_log_size_mb:.2f}MB, "
        f"entries: {metrics.coupling_log_entries}, "
        f"corrupt: {metrics.coupling_log_corrupt_entries}, "
        f"stale: {metrics.coupling_log_stale_hours:.1f}h "
        "(alert-only log — quiet is healthy)"
    )
    print(
        f"subjectivity_report: entries: {metrics.subjectivity_report_entries}, "
        f"path: {metrics.subjectivity_report_path or 'NOT FOUND'}"
    )