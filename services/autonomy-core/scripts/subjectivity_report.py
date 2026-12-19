#!/usr/bin/env python3
"""Bi-weekly subjectivity metrics report CLI (Phase 8B follow-up, P2).

Migrated from coupling-architecture (audit ``core_modules_audit.md`` #16,
MIGRATE P2): the legacy MODULE ``subjectivity_report.py`` (626 LOC metrics
report) and the legacy SCRIPT ``generate_subjectivity_report.py`` (living-
docs variant) are consolidated here into ONE coherent reporting path, per
the audit's alignment note.

Consolidation decision (t_db5e4462)
-----------------------------------
* **Kept from the module**: the ``SubjectivityReport`` dataclass, the
  JSON + Markdown rendering, the bi-weekly (14-day) window, and the
  ``run_subjectivity_report`` cron convenience (synchronous — eidos scripts
  are sync CLIs; the legacy async wrapper added nothing).
* **Kept from the script**: the ``--days-back`` period concept and the
  "report saved to <path>" cron contract.
* **NOT ported** (documented, deliberate):
  - The script's SOULManager/Hindsight subjective-experience sections
    (valence trajectory, anchor stability, ...). ``SOULManager`` exists only
    in coupling-architecture; Hindsight is a Hermes plugin outside eidos.
    Eidos-native affect tracking lives in the tick pipeline / SystemState,
    not in durable per-voice stores this script could query.
  - The A/B comparison section (teleological-layer experiment framework):
    no eidos equivalent; legacy experiment artifact.
  - ``decision_log`` queries: deprecated in eidos (audit #5 / B6 decision).
    Gate + conflict metrics instead source from the LB-02 durable surfaces:
    the approval queue file (``~/.config/eidos/approvals.json``) and the
    in-process ThreeFilter gate cache.

Data sources (each collector returns an explicit status)
--------------------------------------------------------
=================  ====================================================
Section            Source
=================  ====================================================
gate/refusal       ThreeFilter gate cache (in-process, TTL-bounded) +
                   approval queue file (durable; pending entries =
                   withheld effects awaiting a human decision)
conflicts          Approval queue file outcomes: ``resolution.approved``
                   true → synthesized, false → escalated, absent → pending
coupling topology  ``CouplingMonitor`` snapshot (in-memory; a one-shot
                   cron run sees an empty monitor → degraded, honestly)
PRERS              PRERS baseline state file
                   (``~/.local/share/prers/baseline_state.json``); balance
                   = 1 − (max−min) of the latest sample's dimension scores;
                   goal-source entropy = normalized Shannon entropy over
                   sample ``source`` distribution (documented proxy — the
                   legacy validation_metrics residual, 8B wave 4)
viability          Legacy formula ``1 − min(stress·0.5, 0.5)`` from the
                   coupling monitor's aggregated stress; ``None`` when no
                   stress source exists (never a fabricated 1.0)
dream              ``dream_*.json`` scan of the dream-logs directory
                   (the DREAM step writes these when ``logs_dir`` is set)
=================  ====================================================

Honesty contract (Sheckley-1 anti-Watchbird)
--------------------------------------------
Every section carries a status — ``ok`` / ``degraded`` / ``unavailable`` —
plus a note, rendered in both JSON and Markdown. A degraded source is
surfaced, never silently reported as a real zero. The script is strictly
read-only against system state: it collects and renders; humans (Captain /
Erika) drive decisions from the report (Sheckley-2 synergy).

Usage
-----
::

    python scripts/subjectivity_report.py                 # save JSON+MD
    python scripts/subjectivity_report.py --stdout        # print Markdown
    python scripts/subjectivity_report.py --days-back 7 \
        --output-dir ~/reports/subjectivity

Exit codes: ``0`` report generated (degraded sections included),
``2`` fatal error (output unwritable / unexpected failure).
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import sys
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

REPORT_VERSION = "2.0"

# Default paths (env-overridable; resolved in __init__, never at import).
_ENV_OUTPUT_DIR = "EIDOS_SUBJECTIVITY_DIR"
_ENV_APPROVALS = "EIDOS_APPROVALS_PATH"
_ENV_PRERS_STATE = "EIDOS_PRERS_STATE_PATH"
_ENV_DREAM_LOGS = "EIDOS_DREAM_LOGS_DIR"

_REFUSAL_VERDICTS = {"ask", "defer", "fail"}
_FILTER_NAMES = ("carroll", "sheckley1", "sheckley2")


# --------------------------------------------------------------------------
# Report model
# --------------------------------------------------------------------------


@dataclass
class SubjectivityReport:
    """Bi-weekly subjectivity metrics report (eidos migration).

    Field set mirrors the legacy module where an eidos data source exists;
    fields without a durable eidos source were dropped rather than faked
    (legacy placeholder zeros: held_asks from decision_log, tick_errors,
    valence_stability, prediction_error_rate, evolution_patches).
    ``section_statuses`` carries the per-source honesty contract.
    """

    period_start: datetime
    period_end: datetime
    generated_at: datetime
    days_back: int = 14
    version: str = REPORT_VERSION

    # Gate / refusal (ThreeFilter cache + approval queue)
    total_evaluations: int = 0
    ask_count: int = 0
    refusal_rate: float = 0.0
    refusal_by_reason: dict[str, int] = field(default_factory=dict)
    pending_approvals: int = 0

    # Conflict resolution (approval queue outcomes)
    conflicts_total: int = 0
    conflicts_synthesized: int = 0
    conflicts_escalated: int = 0
    conflicts_pending: int = 0
    conflict_resolution_rate: float = 0.0

    # Coupling topology (in-process CouplingMonitor)
    coupling_events: int = 0
    formations: int = 0
    stress_level: float | None = None
    leading_coupling: str | None = None

    # PRERS (baseline state file)
    prers_sample_count: int = 0
    prers_balance: float = 0.0
    goal_source_entropy: float = 0.0
    prers_latest_scores: dict[str, float] = field(default_factory=dict)

    # Viability (None when no stress source — never fabricated)
    viability_score: float | None = None

    # Dream cycle (dream_*.json scan)
    dream_cycles: int = 0

    # Per-section source status: name -> {"status": str, "note": str}
    section_statuses: dict[str, dict[str, str]] = field(default_factory=dict)

    def to_json(self) -> str:
        """Serialize to JSON (datetimes as ISO strings)."""
        return json.dumps(asdict(self), default=str, indent=2, ensure_ascii=False)

    def to_markdown(self) -> str:
        """Render the human-readable Markdown report with source statuses."""

        def status_of(name: str) -> str:
            entry = self.section_statuses.get(name, {})
            return entry.get("status", "unknown")

        def note_line(name: str) -> list[str]:
            entry = self.section_statuses.get(name, {})
            note = entry.get("note", "")
            return [f"*Source note: {note}*"] if note else []

        def header(title: str, name: str) -> list[str]:
            return [f"## {title}  `[status: {status_of(name)}]`", *note_line(name)]

        lines: list[str] = [
            "# Subjectivity Report",
            f"**Period:** {self.period_start.strftime('%Y-%m-%d')} → "
            f"{self.period_end.strftime('%Y-%m-%d')}",
            f"**Generated:** {self.generated_at.strftime('%Y-%m-%d %H:%M UTC')}",
            f"**Window:** {self.days_back} days  |  **Report version:** {self.version}",
            "",
            "## 📊 Summary",
            f"- **Refusal Rate:** {self.refusal_rate:.1%}",
            f"- **Conflict Resolution Rate:** {self.conflict_resolution_rate:.1%}",
            f"- **PRERS Balance:** {self.prers_balance:.3f}"
            if self.section_statuses.get("prers", {}).get("status") == "ok"
            else "- **PRERS Balance:** n/a (no baseline data)",
            f"- **Viability Score:** "
            + (f"{self.viability_score:.3f}" if self.viability_score is not None else "n/a (stress unknown)"),
            "",
            *header("🛑 Refusal Metrics", "gate"),
            f"- **Total Evaluations:** {self.total_evaluations}",
            f"- **ASK Count:** {self.ask_count}",
            f"- **Pending Approvals:** {self.pending_approvals}",
            f"- **Refusal Rate:** {self.refusal_rate:.1%}",
            "- **Refusal by Reason:**",
        ]
        if self.refusal_by_reason:
            for reason, count in self.refusal_by_reason.items():
                lines.append(f"  - {reason}: {count}")
        else:
            lines.append("  - (none recorded)")
        lines.extend([
            "",
            *header("⚔️ Conflict Resolution", "conflicts"),
            f"- **Resolution Rate:** {self.conflict_resolution_rate:.1%}",
            f"- **Total Conflicts:** {self.conflicts_total}",
            f"- **Synthesized (approved):** {self.conflicts_synthesized}",
            f"- **Escalated (denied):** {self.conflicts_escalated}",
            f"- **Pending (awaiting human):** {self.conflicts_pending}",
            "",
            *header("🔗 Coupling Topology", "coupling"),
            f"- **Tracked Couplings:** {self.coupling_events}",
            f"- **Formations:** {self.formations}",
            f"- **Stress Level:** "
            + (f"{self.stress_level:.3f}" if self.stress_level is not None else "n/a"),
            f"- **Leading Coupling:** {self.leading_coupling or 'n/a'}",
            "",
            *header("🧠 PRERS", "prers"),
            f"- **Baseline Samples (period):** {self.prers_sample_count}",
            f"- **PRERS Balance:** {self.prers_balance:.3f}",
            f"- **Goal-Source Entropy:** {self.goal_source_entropy:.3f}",
            "- **Latest Dimension Scores:** "
            + (json.dumps(self.prers_latest_scores) if self.prers_latest_scores else "n/a"),
            "",
            *header("🏥 Viability Under Load", "viability"),
            f"- **Viability Score:** "
            + (f"{self.viability_score:.3f}" if self.viability_score is not None else "n/a (stress unknown)"),
            "",
            *header("🌙 Dream Cycle", "dream"),
            f"- **Dream Cycles (period):** {self.dream_cycles}",
            "",
            "---",
            "*Generated by eidos autonomy-core scripts/subjectivity_report.py "
            "(migration of coupling-architecture subjectivity_report, audit #16)*",
        ])
        return "\n".join(lines)

    def save(self, path: Path) -> tuple[Path, Path]:
        """Save report as JSON + Markdown siblings; return both paths."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.to_json(), encoding="utf-8")
        md_path = path.with_suffix(".md")
        md_path.write_text(self.to_markdown(), encoding="utf-8")
        logger.info("Subjectivity report saved to %s and %s", path, md_path)
        return path, md_path


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _parse_ts(value: Any) -> datetime | None:
    """Parse an ISO timestamp (``Z`` suffix tolerated); naive ⇒ UTC."""
    if not value:
        return None
    try:
        text = str(value).replace("Z", "+00:00")
        parsed = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _verdict_str(verdict: Any) -> str:
    """Normalize a FilterVerdict (StrEnum) or plain string to its value."""
    return str(verdict)


def _normalized_entropy(counts: dict[str, int]) -> float:
    """Shannon entropy over value counts, normalized to [0, 1].

    ``H = -Σ p·ln(p) / ln(k)`` for ``k > 1`` distinct values; a single
    distinct value yields 0.0 (no diversity signal).
    """
    total = sum(counts.values())
    if total <= 0 or len(counts) <= 1:
        return 0.0
    entropy = 0.0
    for count in counts.values():
        p = count / total
        entropy -= p * math.log(p)
    return entropy / math.log(len(counts))


# --------------------------------------------------------------------------
# Reporter
# --------------------------------------------------------------------------


class SubjectivityReporter:
    """Collects eidos-native sources and builds :class:`SubjectivityReport`.

    All data sources are injectable (dependency-injection port of the legacy
    factory) so tests — and future in-process callers — never touch the real
    filesystem or the live governance singleton. Paths default to the eidos
    conventions and are resolved at construction, with env overrides:

    * approvals: ``$EIDOS_APPROVALS_PATH`` or ``~/.config/eidos/approvals.json``
    * prers state: ``$EIDOS_PRERS_STATE_PATH`` or
      ``~/.local/share/prers/baseline_state.json``
    * dream logs: ``$EIDOS_DREAM_LOGS_DIR`` or ``~/.local/share/eidos/dream_logs``
    * output: ``$EIDOS_SUBJECTIVITY_DIR`` or ``~/.local/share/eidos/subjectivity``
    """

    def __init__(
        self,
        three_filter: Any | None = None,
        approvals_path: Path | None = None,
        prers_state_path: Path | None = None,
        dream_logs_dir: Path | None = None,
        coupling_monitor: Any | None = None,
        output_dir: Path | None = None,
    ) -> None:
        self._three_filter = three_filter
        home = Path.home()
        self.approvals_path = Path(
            os.environ.get(_ENV_APPROVALS) or approvals_path
            or (home / ".config" / "eidos" / "approvals.json")
        )
        self.prers_state_path = Path(
            os.environ.get(_ENV_PRERS_STATE) or prers_state_path
            or (home / ".local" / "share" / "prers" / "baseline_state.json")
        )
        self.dream_logs_dir = Path(
            os.environ.get(_ENV_DREAM_LOGS) or dream_logs_dir
            or (home / ".local" / "share" / "eidos" / "dream_logs")
        )
        self.output_dir = Path(
            os.environ.get(_ENV_OUTPUT_DIR) or output_dir
            or (home / ".local" / "share" / "eidos" / "subjectivity")
        )
        # Explicit arguments win over env defaults (test injection).
        if approvals_path is not None:
            self.approvals_path = Path(approvals_path)
        if prers_state_path is not None:
            self.prers_state_path = Path(prers_state_path)
        if dream_logs_dir is not None:
            self.dream_logs_dir = Path(dream_logs_dir)
        if output_dir is not None:
            self.output_dir = Path(output_dir)
        self.coupling_monitor = coupling_monitor

    # -- source loading -----------------------------------------------------

    def _load_approvals(self) -> tuple[dict[str, dict], str | None]:
        """Load the LB-02 approval queue file. Returns ``(entries, error)``."""
        if not self.approvals_path.exists():
            return {}, "approvals file not found"
        try:
            data = json.loads(self.approvals_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            return {}, f"approvals file unreadable: {exc}"
        if not isinstance(data, dict):
            return {}, "approvals file is not a JSON object"
        return data, None

    def _get_three_filter(self) -> Any | None:
        """Resolve the ThreeFilter instance (injected or governance singleton)."""
        if self._three_filter is not None:
            return self._three_filter
        try:
            from autonomy_core.governance.three_filter import get_three_filter

            return get_three_filter()
        except Exception as exc:  # pragma: no cover — import guard
            logger.warning("ThreeFilter unavailable: %s", exc)
            return None

    # -- collectors ----------------------------------------------------------

    def _collect_gate_metrics(self, start: datetime, end: datetime) -> dict:
        """Refusal/gate metrics: ThreeFilter cache + pending approvals.

        Pending approval-queue entries count as withheld evaluations (an
        effect was held for a human decision). Resolved entries are reported
        in the conflict section instead, so they are excluded here.
        """
        now_epoch = datetime.now(UTC).timestamp()
        cache_pass = cache_fail = cache_ask = cache_defer = 0
        refusal_by_reason: dict[str, int] = {}
        cache_entries = 0

        three_filter = self._get_three_filter()
        if three_filter is not None:
            gate_cache = getattr(three_filter, "_gate_cache", {}) or {}
            for _action_id, (result, expires_at) in gate_cache.items():
                if expires_at <= now_epoch:
                    continue  # TTL-expired entries are not recent signals
                cache_entries += 1
                verdict = _verdict_str(getattr(result, "overall", ""))
                if verdict == "pass":
                    cache_pass += 1
                elif verdict == "fail":
                    cache_fail += 1
                elif verdict == "ask":
                    cache_ask += 1
                elif verdict == "defer":
                    cache_defer += 1
                for filter_name in _FILTER_NAMES:
                    filter_result = getattr(result, filter_name, None)
                    if filter_result is None:
                        continue
                    if _verdict_str(getattr(filter_result, "verdict", "")) in _REFUSAL_VERDICTS:
                        reason = str(getattr(filter_result, "reason", "") or "unspecified")
                        refusal_by_reason[reason] = refusal_by_reason.get(reason, 0) + 1

        entries, load_error = self._load_approvals()
        pending_in_period = 0
        for entry in entries.values():
            requested = _parse_ts(entry.get("requested_at")) if isinstance(entry, dict) else None
            if requested is not None and start <= requested <= end and not entry.get("resolution"):
                pending_in_period += 1

        total_evaluations = cache_pass + cache_fail + cache_ask + cache_defer + pending_in_period
        refusals = cache_ask + cache_defer + cache_fail + pending_in_period
        ask_count = cache_ask + pending_in_period

        if cache_entries == 0 and load_error is not None:
            status = "unavailable"
            note = f"no gate cache entries and {load_error}"
        elif cache_entries == 0 and not entries:
            status = "degraded"
            note = "gate cache empty and approvals file empty"
        else:
            status = "ok"
            note = (
                f"{cache_entries} live gate-cache entries, {len(entries)} queue entries"
                if cache_entries
                else "gate cache empty (one-shot run); approvals file is the durable source"
            )

        return {
            "status": status,
            "note": note,
            "total_evaluations": max(total_evaluations, 0),
            "ask_count": ask_count,
            "refusal_rate": refusals / max(total_evaluations, 1) if total_evaluations else 0.0,
            "refusal_by_reason": refusal_by_reason,
            "pending_approvals": pending_in_period,
        }

    def _collect_conflict_metrics(self, start: datetime, end: datetime) -> dict:
        """Conflict resolution metrics from approval-queue outcomes.

        ``resolution.approved == True`` → synthesized (Captain resolved);
        ``False`` → escalated (denied); no resolution → pending. Resolved
        entries are filtered by ``resolved_at`` (falling back to
        ``requested_at``); pending by ``requested_at``.
        """
        entries, load_error = self._load_approvals()
        if load_error is not None:
            return {
                "status": "unavailable",
                "note": load_error,
                "conflicts_total": 0,
                "conflicts_synthesized": 0,
                "conflicts_escalated": 0,
                "conflicts_pending": 0,
                "conflict_resolution_rate": 0.0,
            }

        synthesized = escalated = pending = 0
        for entry in entries.values():
            if not isinstance(entry, dict):
                continue
            resolution = entry.get("resolution")
            if isinstance(resolution, dict):
                decided_at = _parse_ts(resolution.get("resolved_at")) or _parse_ts(
                    entry.get("requested_at")
                )
                if decided_at is not None and not (start <= decided_at <= end):
                    continue
                if resolution.get("approved"):
                    synthesized += 1
                else:
                    escalated += 1
            else:
                requested = _parse_ts(entry.get("requested_at"))
                if requested is not None and not (start <= requested <= end):
                    continue
                pending += 1

        total = synthesized + escalated + pending
        if not entries:
            status, note = "degraded", "approvals file exists but is empty"
        else:
            status, note = "ok", f"{len(entries)} queue entries in file"
        return {
            "status": status,
            "note": note,
            "conflicts_total": total,
            "conflicts_synthesized": synthesized,
            "conflicts_escalated": escalated,
            "conflicts_pending": pending,
            "conflict_resolution_rate": synthesized / max(total, 1),
        }

    def _collect_prers_metrics(self, start: datetime, end: datetime) -> dict:
        """PRERS metrics from the baseline state file (period-filtered).

        ``prers_balance`` = 1 − (max−min) of the latest in-period sample's
        dimension scores (spread metric, clipped to [0, 1]).
        ``goal_source_entropy`` = normalized Shannon entropy over the
        in-period samples' ``source`` distribution — a documented proxy for
        goal-source diversity (the legacy validation_metrics residual).
        """
        zeros = {
            "status": "unavailable",
            "note": "baseline state file not found",
            "sample_count": 0,
            "prers_balance": 0.0,
            "goal_source_entropy": 0.0,
            "latest_scores": {},
        }
        if not self.prers_state_path.exists():
            return zeros
        try:
            state = json.loads(self.prers_state_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            zeros["note"] = f"baseline state unreadable: {exc}"
            zeros["status"] = "degraded"
            return zeros

        samples = state.get("samples", []) if isinstance(state, dict) else []
        in_period = []
        for sample in samples:
            if not isinstance(sample, dict):
                continue
            ts = _parse_ts(sample.get("timestamp"))
            if ts is None or start <= ts <= end:
                in_period.append((ts, sample))

        if not in_period:
            return {
                "status": "degraded",
                "note": f"baseline file has {len(samples)} samples, none in period",
                "sample_count": 0,
                "prers_balance": 0.0,
                "goal_source_entropy": 0.0,
                "latest_scores": {},
            }

        latest = max(in_period, key=lambda pair: pair[0] or datetime.min.replace(tzinfo=UTC))[1]
        scores = {
            k: float(v)
            for k, v in (latest.get("prers_scores") or {}).items()
            if isinstance(v, (int, float))
        }
        if scores:
            balance = max(0.0, min(1.0, 1.0 - (max(scores.values()) - min(scores.values()))))
        else:
            balance = 0.0

        source_counts: dict[str, int] = {}
        for _ts, sample in in_period:
            source = str(sample.get("source") or "unknown")
            source_counts[source] = source_counts.get(source, 0) + 1

        return {
            "status": "ok",
            "note": f"{len(in_period)} in-period baseline samples",
            "sample_count": len(in_period),
            "prers_balance": balance,
            "goal_source_entropy": _normalized_entropy(source_counts),
            "latest_scores": scores,
        }

    def _collect_dream_metrics(self, start: datetime, end: datetime) -> dict:
        """Count ``dream_*.json`` logs (DREAM step output) within the period."""
        if not self.dream_logs_dir.exists():
            return {
                "status": "degraded",
                "note": f"dream logs dir not found: {self.dream_logs_dir}",
                "dream_cycles": 0,
            }
        cycles = 0
        for log_file in sorted(self.dream_logs_dir.glob("dream_*.json")):
            try:
                data = json.loads(log_file.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            ts = _parse_ts(data.get("timestamp")) if isinstance(data, dict) else None
            if ts is not None and start <= ts <= end:
                cycles += 1
        return {
            "status": "ok" if cycles else "degraded",
            "note": f"{cycles} dream logs in period ({self.dream_logs_dir})",
            "dream_cycles": cycles,
        }

    def _collect_coupling_topology(self) -> dict:
        """Coupling topology from the in-process ``CouplingMonitor``.

        In-memory by design: a one-shot cron run sees an empty monitor and
        the section reports ``degraded`` rather than fabricated zeros.
        """
        if self.coupling_monitor is None:
            return {
                "status": "degraded",
                "note": "no CouplingMonitor injected (one-shot run; monitor is in-memory)",
                "coupling_events": 0,
                "formations": 0,
                "stress_level": None,
                "leading_coupling": None,
            }
        try:
            snapshot = self.coupling_monitor.snapshot()
        except Exception as exc:  # pragma: no cover — defensive
            return {
                "status": "unavailable",
                "note": f"monitor snapshot failed: {exc}",
                "coupling_events": 0,
                "formations": 0,
                "stress_level": None,
                "leading_coupling": None,
            }
        couplings = snapshot.get("couplings", {}) or {}
        formations = sum(
            int(getattr(state, "formation_count", 0) or 0) for state in couplings.values()
        )
        stresses = [
            float(getattr(state, "stress", 0.0) or 0.0) for state in couplings.values()
        ]
        stress_level = max(stresses) if stresses else None
        leading = snapshot.get("leading_coupling_id")
        return {
            "status": "ok" if couplings else "degraded",
            "note": (
                f"{len(couplings)} tracked couplings"
                if couplings
                else "monitor present but empty (in-memory, one-shot run)"
            ),
            "coupling_events": int(snapshot.get("tracked_count", len(couplings))),
            "formations": formations,
            "stress_level": stress_level,
            "leading_coupling": leading,
        }

    # -- report assembly -----------------------------------------------------

    def generate(
        self,
        period_start: datetime | None = None,
        period_end: datetime | None = None,
        days_back: int = 14,
    ) -> SubjectivityReport:
        """Generate the subjectivity report (default window: last 14 days)."""
        if period_end is None:
            period_end = datetime.now(UTC)
        if period_start is None:
            period_start = period_end - timedelta(days=days_back)
        logger.info(
            "Generating subjectivity report for %s → %s",
            period_start.date(),
            period_end.date(),
        )

        gate = self._collect_gate_metrics(period_start, period_end)
        conflicts = self._collect_conflict_metrics(period_start, period_end)
        coupling = self._collect_coupling_topology()
        prers = self._collect_prers_metrics(period_start, period_end)
        dream = self._collect_dream_metrics(period_start, period_end)

        stress = coupling["stress_level"]
        viability = None if stress is None else 1.0 - min(stress * 0.5, 0.5)
        viability_status = {
            "status": "ok" if stress is not None else "degraded",
            "note": (
                "from coupling monitor stress"
                if stress is not None
                else "no stress source available — score not computable (not fabricated)"
            ),
        }

        return SubjectivityReport(
            period_start=period_start,
            period_end=period_end,
            generated_at=datetime.now(UTC),
            days_back=days_back,
            total_evaluations=gate["total_evaluations"],
            ask_count=gate["ask_count"],
            refusal_rate=gate["refusal_rate"],
            refusal_by_reason=gate["refusal_by_reason"],
            pending_approvals=gate["pending_approvals"],
            conflicts_total=conflicts["conflicts_total"],
            conflicts_synthesized=conflicts["conflicts_synthesized"],
            conflicts_escalated=conflicts["conflicts_escalated"],
            conflicts_pending=conflicts["conflicts_pending"],
            conflict_resolution_rate=conflicts["conflict_resolution_rate"],
            coupling_events=coupling["coupling_events"],
            formations=coupling["formations"],
            stress_level=stress,
            leading_coupling=coupling["leading_coupling"],
            prers_sample_count=prers["sample_count"],
            prers_balance=prers["prers_balance"],
            goal_source_entropy=prers["goal_source_entropy"],
            prers_latest_scores=prers["latest_scores"],
            viability_score=viability,
            dream_cycles=dream["dream_cycles"],
            section_statuses={
                "gate": {"status": gate["status"], "note": gate["note"]},
                "conflicts": {"status": conflicts["status"], "note": conflicts["note"]},
                "coupling": {"status": coupling["status"], "note": coupling["note"]},
                "prers": {"status": prers["status"], "note": prers["note"]},
                "dream": {"status": dream["status"], "note": dream["note"]},
                "viability": viability_status,
            },
        )

    def save_report(self, report: SubjectivityReport) -> tuple[Path, Path]:
        """Save the report into ``output_dir`` with a timestamped filename."""
        timestamp = report.generated_at.strftime("%Y%m%d_%H%M%S")
        path = self.output_dir / f"subjectivity_report_{timestamp}.json"
        return report.save(path)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def run_subjectivity_report(
    days_back: int = 14,
    output_dir: Path | None = None,
    **reporter_kwargs: Any,
) -> SubjectivityReport:
    """Cron convenience: generate + save one report, return it (sync).

    Synchronous port of the legacy ``run_biweekly_subjectivity_report``
    async wrapper — eidos scripts are sync CLIs; the asyncio indirection
    carried no I/O benefit here.
    """
    reporter = SubjectivityReporter(output_dir=output_dir, **reporter_kwargs)
    report = reporter.generate(days_back=days_back)
    reporter.save_report(report)
    logger.info(
        "Subjectivity report generated: %s → %s",
        report.period_start.date(),
        report.period_end.date(),
    )
    return report


def main(argv: list[str] | None = None) -> int:
    """CLI entry point. Exit 0 = report generated, 2 = fatal error."""
    parser = argparse.ArgumentParser(
        description="Generate the bi-weekly subjectivity metrics report."
    )
    parser.add_argument(
        "--days-back", type=int, default=14,
        help="reporting window in days (default: 14 = bi-weekly)",
    )
    parser.add_argument(
        "--output-dir", type=Path, default=None,
        help=f"output directory (default: ${_ENV_OUTPUT_DIR} or "
        "~/.local/share/eidos/subjectivity)",
    )
    parser.add_argument(
        "--approvals-path", type=Path, default=None,
        help="LB-02 approval queue file (default: LB-02 convention)",
    )
    parser.add_argument(
        "--prers-state", type=Path, default=None,
        help="PRERS baseline state file (default: prers convention)",
    )
    parser.add_argument(
        "--dream-logs-dir", type=Path, default=None,
        help="dream logs directory (default: DREAM step logs_dir convention)",
    )
    parser.add_argument(
        "--stdout", action="store_true",
        help="print the Markdown report to stdout instead of saving",
    )
    parser.add_argument("--quiet", action="store_true", help="suppress the saved-path line")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
    )

    try:
        reporter = SubjectivityReporter(
            approvals_path=args.approvals_path,
            prers_state_path=args.prers_state,
            dream_logs_dir=args.dream_logs_dir,
            output_dir=args.output_dir,
        )
        report = reporter.generate(days_back=args.days_back)
        if args.stdout:
            print(report.to_markdown())
            return 0
        json_path, md_path = reporter.save_report(report)
        if not args.quiet:
            print(f"Subjectivity report saved to {md_path} (json: {json_path})")
        return 0
    except Exception as exc:
        logger.error("Subjectivity report generation failed: %s", exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())