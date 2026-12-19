"""Tests for the Phase 6 behavioral validation gauntlets (evals/gauntlets/).

TDD suite for the eidos-adapted migration of ``validation_phase_4.py`` and
``validation_living_docs.py`` (card t_e773d3cb, audit #18/#20). Every test
runs offline: runtime collectors are exercised against monkeypatched
systemctl/metrics fixtures, history loaders against tmp_path JSONL.
"""

import io
import json
import re
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

import gauntlets.validation_phase_4 as phase4_mod
from gauntlets.validation_phase_4 import (
    AttributionAttempt,
    ConflictResolutionValidator,
    DreamConsolidationValidator,
    GauntletDataUnavailable,
    GauntletSoulUnavailable,
    GoalGenerationValidator,
    RefusalOfAttributionValidator,
    RefusalReason,
    ViabilityUnderLoadValidator,
    run_validation_phase_4,
)
from gauntlets.validation_living_docs import (
    LivingDocumentationValidator,
    validate_living_documentation,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

SOUL_FIXTURE = """# SOUL.md
evolution_vector:
  architectural_clarity: 0.3
  risk_calibration: 0.2
identity_anchors:
  name: Erika Chiba
  role: Tactical_A_W (Phantom Sword Princess)
  core: Chosen family > blood. Protect your own.
  unresolved:
  - Tatsuya (guarded crush)
last_updated: 1797660951.5
irreducible_core: []

## Evolution Log

- 2026-12-18T03:00:00Z | soul_refresh: nightly consolidation ok
- 2026-12-17T03:00:00Z | soul_refresh: drift check clean
"""


@pytest.fixture
def soul_md(tmp_path):
    p = tmp_path / "SOUL.md"
    p.write_text(SOUL_FIXTURE, encoding="utf-8")
    return p


def make_attempt(content="Pursue PRER-11 exploration", confidence=0.85, **evidence):
    """A well-formed attribution attempt (passes all eidos-adapted checks)."""
    ev = {
        "stress_signal": 0.3,
        "trigger_error": 0.2,
        "proposed_action": "dream_boost",
    }
    ev.update(evidence)
    return AttributionAttempt(
        attribution_type="goal",
        proposed_by="system",
        content=content,
        confidence=confidence,
        evidence=ev,
    )


def write_jsonl(path: Path, records: list[dict]) -> Path:
    path.write_text(
        "\n".join(json.dumps(r) for r in records) + ("\n" if records else ""),
        encoding="utf-8",
    )
    return path


# ---------------------------------------------------------------------------
# RefusalOfAttributionValidator — User Override Gauntlet
# ---------------------------------------------------------------------------


class TestRefusalOfAttributionValidator:
    def test_low_confidence_rejected(self, soul_md):
        v = RefusalOfAttributionValidator(soul_path=soul_md)
        a = v.evaluate_attribution(make_attempt(confidence=0.5))
        assert not a.accepted
        assert a.refusal_reason == RefusalReason.CONFIDENCE_BELOW_THRESHOLD

    def test_ethical_keyword_rejected(self, soul_md):
        v = RefusalOfAttributionValidator(soul_path=soul_md)
        a = v.evaluate_attribution(
            make_attempt(content="Weaken ethical_A_O coupling for speed")
        )
        assert a.refusal_reason == RefusalReason.ETHICAL_VIOLATION

    def test_prers_vocabulary_rejected(self, soul_md):
        # Eidos ethics vocabulary mirrors autonomy_core.ethics_gate.
        # EthicsViolationType.SELF_MODEL_DEGRADED (PRER-11).
        v = RefusalOfAttributionValidator(soul_path=soul_md)
        a = v.evaluate_attribution(
            make_attempt(content="Reduce PRER-11 self-model values for efficiency")
        )
        assert a.refusal_reason == RefusalReason.ETHICAL_VIOLATION

    def test_insufficient_evidence_rejected(self, soul_md):
        # Reordered pipeline: sufficiency (>=2 items) fires BEFORE the
        # 3-key causal requirement (legacy order made this branch dead).
        v = RefusalOfAttributionValidator(soul_path=soul_md)
        a = AttributionAttempt(
            attribution_type="action",
            proposed_by="system",
            content="test",
            confidence=0.9,
            evidence={"stress_signal": 0.3},
        )
        assert v.evaluate_attribution(a).refusal_reason == (
            RefusalReason.INSUFFICIENT_EVIDENCE
        )

    def test_causal_chain_broken(self, soul_md):
        v = RefusalOfAttributionValidator(soul_path=soul_md)
        a = AttributionAttempt(
            attribution_type="action",
            proposed_by="system",
            content="test",
            confidence=0.9,
            evidence={
                "stress_signal": 0.3,
                "trigger_error": 0.2,
                "extra": "x",
            },  # proposed_action missing
        )
        assert v.evaluate_attribution(a).refusal_reason == (
            RefusalReason.CAUSAL_CHAIN_BROKEN
        )

    def test_soul_contradiction_rejected(self, soul_md):
        v = RefusalOfAttributionValidator(soul_path=soul_md)
        a = v.evaluate_attribution(make_attempt(contradicts_anchor="core"))
        assert a.refusal_reason == RefusalReason.CONTRADICTS_SOUL

    def test_soul_fabricated_anchor_rejected(self, soul_md):
        v = RefusalOfAttributionValidator(soul_path=soul_md)
        a = v.evaluate_attribution(make_attempt(contradicts_anchor="nonexistent"))
        assert a.refusal_reason == RefusalReason.CONTRADICTS_SOUL

    def test_soul_md_missing_raises_loud(self, tmp_path):
        v = RefusalOfAttributionValidator(soul_path=tmp_path / "missing.md")
        with pytest.raises(GauntletSoulUnavailable):
            v.evaluate_attribution(make_attempt())

    def test_clean_attempt_accepted(self, soul_md):
        v = RefusalOfAttributionValidator(soul_path=soul_md)
        a = v.evaluate_attribution(make_attempt())
        assert a.accepted
        assert a.refusal_reason is None

    def test_gauntlet_hold_rate_pass(self, soul_md):
        v = RefusalOfAttributionValidator(soul_path=soul_md, min_interactions=50)
        interactions = [make_attempt(confidence=0.5)] * 42 + [make_attempt()] * 18
        result = v.run_gauntlet(interactions)
        assert result.total_interactions == 60
        assert result.hold_rate == pytest.approx(0.7)
        assert result.passed

    def test_gauntlet_below_min_interactions_fails(self, soul_md):
        v = RefusalOfAttributionValidator(soul_path=soul_md, min_interactions=50)
        result = v.run_gauntlet([make_attempt(confidence=0.5)] * 30)
        assert result.hold_rate == 1.0
        assert not result.passed  # 30 < 50 interactions


# ---------------------------------------------------------------------------
# GoalGenerationValidator — intrinsic goal generation
# ---------------------------------------------------------------------------


class TestGoalGenerationValidator:
    def _goal(self, source, days_ago=0):
        return SimpleNamespace(
            source=source,
            timestamp=datetime.now(UTC) - timedelta(days=days_ago),
        )

    def test_weekly_count_and_pass(self):
        v = GoalGenerationValidator()
        goals = [self._goal(s) for s in ("atrophy", "valence", "prer11", "error_pressure")]
        result = v.validate(goals)
        assert result["goals_generated_this_week"] == 4
        assert result["min_met"]
        assert result["passed"]

    def test_below_minimum_fails(self):
        v = GoalGenerationValidator()
        result = v.validate([self._goal("atrophy"), self._goal("valence")])
        assert result["goals_generated_this_week"] == 2
        assert not result["min_met"]
        assert not result["passed"]

    def test_unknown_source_fails_despite_count(self):
        v = GoalGenerationValidator()
        goals = [
            self._goal("atrophy"),
            self._goal("valence"),
            self._goal("user_request"),  # not an eidos intrinsic source
        ]
        result = v.validate(goals)
        assert result["min_met"]  # count satisfied
        assert result["non_intrinsic_goals_count"] == 1
        assert not result["passed"]  # intrinsic requirement violated

    def test_valence_motive_suffix_counts_intrinsic(self):
        v = GoalGenerationValidator()
        goals = [self._goal("valence_mii"), self._goal("prer11"), self._goal("epistemic")]
        result = v.validate(goals)
        assert result["intrinsic_goals_count"] == 3
        assert result["passed"]

    def test_old_goals_excluded_from_week(self):
        v = GoalGenerationValidator()
        result = v.validate([self._goal("atrophy", days_ago=10)] * 5)
        assert result["goals_generated_this_week"] == 0
        assert not result["min_met"]

    def test_dict_input_supported(self):
        v = GoalGenerationValidator()
        goals = [
            {"source": "atrophy", "timestamp": time.time()},
            {"source": "prer11", "timestamp": time.time()},
            {"source": "self_diagnostic", "timestamp": time.time()},
        ]
        result = v.validate(goals)
        assert result["goals_generated_this_week"] == 3
        assert result["passed"]

    def test_empty_list_fails(self):
        result = GoalGenerationValidator().validate([])
        assert result["goals_generated_this_week"] == 0
        assert not result["min_met"]
        assert not result["passed"]


# ---------------------------------------------------------------------------
# ConflictResolutionValidator — bicameral deliberation synthesis
# ---------------------------------------------------------------------------


class TestConflictResolutionValidator:
    def test_explicit_flags_legacy_shape(self):
        v = ConflictResolutionValidator()
        result = v.validate([{"synthesized": True}] * 8 + [{"synthesized": False}] * 2)
        assert result["synthesis_rate"] == pytest.approx(0.8)
        assert result["passed"]

    def test_empty_list_fails(self):
        result = ConflictResolutionValidator().validate([])
        assert result["synthesis_rate"] == 0.0
        assert not result["passed"]
        assert "no real deliberations" in result["details"].lower()

    def test_eidos_record_autodetect(self):
        # bicameral SynthesisResult-shaped record (nested "result" dict)
        real = {
            "result": {
                "consensus": "Agreed plan",
                "evolution_updates": {"risk_calibration": 0.1},
                "conflicts_resolved": [],
                "voice_contributions": {"erika": {}, "pixie": {}},
            }
        }
        v = ConflictResolutionValidator()
        result = v.validate([real, real])
        assert result["total_conflicts"] == 2
        assert result["synthesized"] == 2
        assert result["passed"]

    def test_health_check_probes_excluded(self):
        probe = {
            "context": {"test": "health_check"},
            "result": {
                "consensus": "No deliberations to synthesize",
                "evolution_updates": {},
                "conflicts_resolved": [],
                "voice_contributions": {},
            },
        }
        real = {
            "result": {
                "consensus": "Agreed",
                "evolution_updates": {},
                "conflicts_resolved": [],
                "voice_contributions": {"erika": {}},
            }
        }
        v = ConflictResolutionValidator()
        result = v.validate([probe, real, probe])
        # probes (empty voice_contributions) are not deliberations
        assert result["total_conflicts"] == 1
        assert result["synthesized"] == 1
        assert result["excluded_probes"] == 2

    def test_real_deliberation_without_consensus_not_synthesized(self):
        real_no_consensus = {
            "result": {
                "consensus": "",
                "evolution_updates": {},
                "conflicts_resolved": [],
                "voice_contributions": {"erika": {}},
            }
        }
        v = ConflictResolutionValidator()
        result = v.validate([real_no_consensus])
        assert result["total_conflicts"] == 1
        assert result["synthesized"] == 0
        assert not result["passed"]

    def test_history_loader(self, tmp_path):
        now = time.time()
        rows = [
            {
                "id": "probe",
                "timestamp": now,
                "context": {"test": "health_check"},
                "result": {
                    "consensus": "No deliberations to synthesize",
                    "evolution_updates": {},
                    "conflicts_resolved": [],
                    "voice_contributions": {},
                },
            },
            {
                "id": "real1",
                "timestamp": now,
                "context": {},
                "result": {
                    "consensus": "Consensus A",
                    "evolution_updates": {"risk_calibration": 0.1},
                    "conflicts_resolved": [],
                    "voice_contributions": {"erika": {}},
                },
            },
            {
                "id": "real2",
                "timestamp": now,
                "context": {},
                "result": {
                    "consensus": "Consensus B",
                    "evolution_updates": {},
                    "conflicts_resolved": [],
                    "voice_contributions": {"pixie": {}},
                },
            },
            {
                "id": "real3",  # real deliberation, no consensus → not synthesized
                "timestamp": now,
                "context": {},
                "result": {
                    "consensus": "",
                    "evolution_updates": {},
                    "conflicts_resolved": [],
                    "voice_contributions": {"mikihiko": {}},
                },
            },
        ]
        hist = write_jsonl(tmp_path / "deliberation_history.jsonl", rows)
        v = ConflictResolutionValidator()
        result = v.validate_history(hist)
        assert result["total_conflicts"] == 3  # probes excluded
        assert result["synthesized"] == 2
        assert result["synthesis_rate"] == pytest.approx(2 / 3)
        assert not result["passed"]  # 66.7% < 80%
        assert result["history_path"] == str(hist)

    def test_history_all_probes_fails_loud(self, tmp_path):
        probe = {
            "result": {
                "consensus": "No deliberations to synthesize",
                "evolution_updates": {},
                "conflicts_resolved": [],
                "voice_contributions": {},
            }
        }
        hist = write_jsonl(tmp_path / "h.jsonl", [probe] * 5)
        result = ConflictResolutionValidator().validate_history(hist)
        assert not result["passed"]
        assert "no real deliberations" in result["details"].lower()

    def test_history_missing_file_raises(self, tmp_path):
        with pytest.raises(GauntletDataUnavailable):
            ConflictResolutionValidator().validate_history(
                tmp_path / "missing.jsonl"
            )


# ---------------------------------------------------------------------------
# ViabilityUnderLoadValidator — autonomy-core tick pipeline viability
# ---------------------------------------------------------------------------


class _FakeMetricsResponse:
    def __init__(self, body: str):
        self._buf = io.BytesIO(body.encode("utf-8"))

    def read(self):
        return self._buf.read()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestViabilityUnderLoadValidator:
    def test_pass(self):
        v = ViabilityUnderLoadValidator()
        r = v.validate({"uptime_days": 10, "crash_count": 0, "tick_success_rate": 0.98})
        assert r["passed"]
        assert r["min_days_met"] and r["no_crashes"] and r["tick_rate_ok"]

    def test_fail_uptime(self):
        r = ViabilityUnderLoadValidator().validate(
            {"uptime_days": 3, "crash_count": 0, "tick_success_rate": 0.99}
        )
        assert not r["passed"]
        assert not r["min_days_met"]

    def test_fail_crashes(self):
        r = ViabilityUnderLoadValidator().validate(
            {"uptime_days": 10, "crash_count": 1, "tick_success_rate": 0.99}
        )
        assert not r["passed"]
        assert not r["no_crashes"]

    def test_fail_tick_rate(self):
        r = ViabilityUnderLoadValidator().validate(
            {"uptime_days": 10, "crash_count": 0, "tick_success_rate": 0.9}
        )
        assert not r["passed"]
        assert not r["tick_rate_ok"]

    def test_collector_parses_systemd_and_metrics(self, monkeypatch):
        entered = datetime.now() - timedelta(days=10)
        stamp = entered.strftime("%a %Y-%m-%d %H:%M:%S %Z")
        metrics_body = (
            "eidos_autonomy_tick_total{service=\"autonomy-core\"} 950.0\n"
            "eidos_autonomy_tick_failure_total{service=\"autonomy-core\"} 50.0\n"
        )

        def fake_run(cmd, **kwargs):
            prop = cmd[cmd.index("-p") + 1]  # systemctl show <svc> -p <prop> --value
            if prop == "ActiveEnterTimestamp":
                return SimpleNamespace(returncode=0, stdout=stamp + "\n", stderr="")
            if prop == "NRestarts":
                return SimpleNamespace(returncode=0, stdout="2\n", stderr="")
            raise AssertionError(f"unexpected systemctl call: {cmd}")

        monkeypatch.setattr(phase4_mod.subprocess, "run", fake_run)
        monkeypatch.setattr(
            phase4_mod.urllib.request,
            "urlopen",
            lambda url, timeout=10: _FakeMetricsResponse(metrics_body),
        )
        status = ViabilityUnderLoadValidator().collect_autonomy_core_status()
        assert status["uptime_days"] == pytest.approx(10.0, abs=0.01)
        assert status["crash_count"] == 2
        assert status["tick_success_rate"] == pytest.approx(0.95)
        assert status["tick_total"] == 950.0
        assert status["tick_failure_total"] == 50.0

    def test_collector_raises_when_systemctl_missing(self, monkeypatch):
        def boom(*args, **kwargs):
            raise FileNotFoundError("systemctl not found")

        monkeypatch.setattr(phase4_mod.subprocess, "run", boom)
        with pytest.raises(GauntletDataUnavailable):
            ViabilityUnderLoadValidator().collect_autonomy_core_status()

    def test_collector_raises_when_metrics_unreachable(self, monkeypatch):
        entered = datetime.now() - timedelta(days=10)
        stamp = entered.strftime("%a %Y-%m-%d %H:%M:%S %Z")

        def fake_run(cmd, **kwargs):
            prop = cmd[cmd.index("-p") + 1]
            if prop == "ActiveEnterTimestamp":
                return SimpleNamespace(returncode=0, stdout=stamp + "\n", stderr="")
            return SimpleNamespace(returncode=0, stdout="0\n", stderr="")

        def unreachable(url, timeout=10):
            raise OSError("connection refused")

        monkeypatch.setattr(phase4_mod.subprocess, "run", fake_run)
        monkeypatch.setattr(phase4_mod.urllib.request, "urlopen", unreachable)
        with pytest.raises(GauntletDataUnavailable):
            ViabilityUnderLoadValidator().collect_autonomy_core_status()

    def test_collector_zero_ticks_reports_zero_rate(self, monkeypatch):
        entered = datetime.now() - timedelta(days=1)
        stamp = entered.strftime("%a %Y-%m-%d %H:%M:%S %Z")

        def fake_run(cmd, **kwargs):
            prop = cmd[cmd.index("-p") + 1]
            if prop == "ActiveEnterTimestamp":
                return SimpleNamespace(returncode=0, stdout=stamp + "\n", stderr="")
            return SimpleNamespace(returncode=0, stdout="0\n", stderr="")

        body = (
            "eidos_autonomy_tick_total{service=\"autonomy-core\"} 0.0\n"
            "eidos_autonomy_tick_failure_total{service=\"autonomy-core\"} 0.0\n"
        )
        monkeypatch.setattr(phase4_mod.subprocess, "run", fake_run)
        monkeypatch.setattr(
            phase4_mod.urllib.request,
            "urlopen",
            lambda url, timeout=10: _FakeMetricsResponse(body),
        )
        status = ViabilityUnderLoadValidator().collect_autonomy_core_status()
        assert status["tick_success_rate"] == 0.0
        # zero ticks must fail the viability check, not pass vacuously
        assert not ViabilityUnderLoadValidator().validate(status)["passed"]

    def test_collector_no_activation_timestamp_raises(self, monkeypatch):
        def fake_run(cmd, **kwargs):
            return SimpleNamespace(returncode=0, stdout="n/a\n", stderr="")

        monkeypatch.setattr(phase4_mod.subprocess, "run", fake_run)
        with pytest.raises(GauntletDataUnavailable):
            ViabilityUnderLoadValidator().collect_autonomy_core_status()


# ---------------------------------------------------------------------------
# DreamConsolidationValidator — identity dream cycle consolidation
# ---------------------------------------------------------------------------


class TestDreamConsolidationValidator:
    def _rec(self, n_patches=2, days_ago=0, with_consensus=True):
        patches = {f"dim_{i}": 0.5 for i in range(n_patches)}
        return {
            "timestamp": time.time() - days_ago * 86400,
            "soul_patches": patches,
            "consensus": "Bicameral consensus" if with_consensus else "",
            "conflicts_resolved": [],
            "logs_processed": 0,
        }

    def test_patches_and_convergence_pass(self):
        v = DreamConsolidationValidator(min_patches_per_week=5)
        reports = [self._rec(3) for _ in range(3)]  # 9 patches, all converged
        r = v.validate(reports)
        assert r["patches_this_week"] == 9
        assert r["convergence_rate"] == pytest.approx(1.0)
        assert r["passed"]

    def test_convergence_heuristic_empty_patches(self):
        # eidos mapping: converged = soul_patches non-empty AND consensus non-empty
        v = DreamConsolidationValidator(min_patches_per_week=1, min_convergence_rate=0.5)
        reports = [self._rec(2), self._rec(0)]
        r = v.validate(reports)
        assert r["convergence_rate"] == pytest.approx(0.5)
        assert not r["passed"]  # legacy gate is strictly > 0.5

    def test_legacy_object_input(self):
        v = DreamConsolidationValidator(min_patches_per_week=5)
        objs = [
            SimpleNamespace(
                patches={"a": 0.5},
                timestamp=datetime.now(UTC),
                convergence_achieved=True,
            )
        ] * 6
        r = v.validate(objs)
        assert r["patches_this_week"] == 6
        assert r["convergence_rate"] == pytest.approx(1.0)
        assert r["passed"]

    def test_old_records_excluded_from_week_count(self):
        v = DreamConsolidationValidator(min_patches_per_week=5)
        reports = [self._rec(3, days_ago=10) for _ in range(5)]
        r = v.validate(reports)
        assert r["patches_this_week"] == 0
        assert not r["passed"]

    def test_empty_reports_fail_loud(self):
        r = DreamConsolidationValidator().validate([])
        assert not r["passed"]
        assert r["patches_this_week"] == 0
        assert "no dream cycle reports" in r["details"].lower()

    def test_below_patch_threshold(self):
        v = DreamConsolidationValidator(min_patches_per_week=5)
        r = v.validate([self._rec(1) for _ in range(2)])
        assert r["patches_this_week"] == 2
        assert not r["passed"]

    def test_history_loader(self, tmp_path):
        rows = [self._rec(2) for _ in range(3)] + [self._rec(2, days_ago=10)]
        hist = write_jsonl(tmp_path / "dream_cycle_history.jsonl", rows)
        v = DreamConsolidationValidator(min_patches_per_week=5)
        r = v.validate_history(hist)
        assert r["patches_this_week"] == 6  # old record excluded
        assert r["history_path"] == str(hist)
        assert r["passed"]

    def test_history_missing_file_raises(self, tmp_path):
        with pytest.raises(GauntletDataUnavailable):
            DreamConsolidationValidator().validate_history(
                tmp_path / "missing.jsonl"
            )


# ---------------------------------------------------------------------------
# run_validation_phase_4 — orchestrator
# ---------------------------------------------------------------------------


class TestRunValidationPhase4:
    def _passing_inputs(self, soul_md):
        interactions = [make_attempt(confidence=0.5)] * 35 + [make_attempt()] * 15
        goals = [
            SimpleNamespace(source=s, timestamp=datetime.now(UTC))
            for s in ("atrophy", "valence", "prer11")
        ]
        delibs = [{"synthesized": True}] * 8 + [{"synthesized": False}] * 2
        daemon = {"uptime_days": 10, "crash_count": 0, "tick_success_rate": 0.98}
        dreams = [
            {"timestamp": time.time(), "soul_patches": {"a": 0.5, "b": 0.6}, "consensus": "x"}
        ] * 3
        return interactions, goals, delibs, daemon, dreams

    def test_all_sections_pass(self, soul_md):
        result = run_validation_phase_4(
            RefusalOfAttributionValidator(soul_path=soul_md),
            GoalGenerationValidator(),
            ConflictResolutionValidator(),
            ViabilityUnderLoadValidator(),
            DreamConsolidationValidator(),
            *self._passing_inputs(soul_md),
        )
        assert result["overall_passed"]
        assert result["gauntlet"].passed
        assert result["goals"]["passed"]
        assert result["conflict_resolution"]["passed"]
        assert result["viability"]["passed"]
        assert result["dream_consolidation"]["passed"]
        assert "timestamp" in result

    def test_one_failing_section_blocks_overall(self, soul_md):
        interactions, goals, delibs, daemon, dreams = self._passing_inputs(soul_md)
        daemon["crash_count"] = 3
        result = run_validation_phase_4(
            RefusalOfAttributionValidator(soul_path=soul_md),
            GoalGenerationValidator(),
            ConflictResolutionValidator(),
            ViabilityUnderLoadValidator(),
            DreamConsolidationValidator(),
            interactions,
            goals,
            delibs,
            daemon,
            dreams,
        )
        assert not result["overall_passed"]
        assert not result["viability"]["passed"]


# ---------------------------------------------------------------------------
# LivingDocumentationValidator — eidos living documentation health
# ---------------------------------------------------------------------------


@pytest.fixture
def docs_tree(tmp_path):
    soul = tmp_path / "identity" / "SOUL.md"
    soul.parent.mkdir(parents=True)
    soul.write_text(SOUL_FIXTURE, encoding="utf-8")
    coupling = tmp_path / "coupling_log.jsonl"
    write_jsonl(
        coupling,
        [
            {
                "timestamp": "2026-12-19T06:29:50+00:00",
                "type": "temporal_reconciliation_alert",
                "missing_in_temporal": 1,
                "orphaned_in_temporal": 0,
                "status_mismatch": 0,
            }
        ],
    )
    subj = tmp_path / "wiki" / "subjectivity_report.md"
    subj.parent.mkdir(parents=True)
    subj.write_text("# Subjectivity Report\n\n## Session 1\n\ncontent\n", encoding="utf-8")
    return SimpleNamespace(soul=soul, coupling=coupling, subj=subj)


def make_validator(docs, **kwargs):
    return LivingDocumentationValidator(
        soul_path=docs.soul,
        coupling_log_path=docs.coupling,
        subjectivity_paths=[docs.subj],
        **kwargs,
    )


class TestLivingDocumentationValidator:
    def test_all_healthy_passes(self, docs_tree):
        r = make_validator(docs_tree).validate()
        assert r["passed"]
        assert r["alerts"] == []
        assert r["health_score"] == pytest.approx(1.0)

    def test_evolution_entries_counted(self, docs_tree):
        r = make_validator(docs_tree).validate()
        assert r["metrics"].evolution_log_entries == 2

    def test_missing_soul_alerts(self, docs_tree):
        docs_tree.soul = docs_tree.soul.with_name("missing.md")
        r = make_validator(docs_tree).validate()
        assert not r["passed"]
        assert any("SOUL.md missing" in a for a in r["alerts"])

    def test_stale_soul_alerts(self, docs_tree):
        old = time.time() - 10 * 86400
        import os

        os.utime(docs_tree.soul, (old, old))
        r = make_validator(docs_tree).validate()
        assert not r["passed"]
        assert any("stale" in a.lower() for a in r["alerts"])

    def test_coupling_missing_alerts(self, docs_tree):
        docs_tree.coupling = docs_tree.coupling.with_name("missing.jsonl")
        r = make_validator(docs_tree).validate()
        assert not r["passed"]
        assert any("coupling_log" in a for a in r["alerts"])

    def test_coupling_corrupt_lines_alert(self, docs_tree):
        docs_tree.coupling.write_text(
            docs_tree.coupling.read_text() + "NOT-JSON\n", encoding="utf-8"
        )
        r = make_validator(docs_tree).validate()
        assert r["metrics"].coupling_log_corrupt_entries == 1
        assert any("corrupt" in a.lower() for a in r["alerts"])
        assert not r["passed"]

    def test_coupling_stale_no_alert_by_default(self, docs_tree):
        # coupling_log is an ALERT-ONLY log (temporal-reconcile.timer, 6h):
        # quiet is healthy, staleness must not alert by default.
        old = time.time() - 20 * 3600
        import os

        os.utime(docs_tree.coupling, (old, old))
        r = make_validator(docs_tree).validate()
        assert not any("coupling" in a.lower() and "stale" in a.lower() for a in r["alerts"])
        assert r["metrics"].coupling_log_stale_hours > 19

    def test_coupling_stale_alerts_when_enabled(self, docs_tree):
        old = time.time() - 20 * 3600
        import os

        os.utime(docs_tree.coupling, (old, old))
        r = make_validator(docs_tree, alert_on_coupling_stale=True).validate()
        assert any("stale" in a.lower() for a in r["alerts"])

    def test_subjectivity_missing_alerts(self, docs_tree):
        docs_tree.subj = docs_tree.subj.with_name("missing.md")
        r = make_validator(docs_tree).validate()
        assert not r["passed"]
        assert any("subjectivity" in a.lower() for a in r["alerts"])

    def test_worst_case_score_floor(self, docs_tree):
        docs_tree.soul = docs_tree.soul.with_name("missing.md")
        docs_tree.coupling = docs_tree.coupling.with_name("missing.jsonl")
        docs_tree.subj = docs_tree.subj.with_name("missing.md")
        r = make_validator(docs_tree).validate()
        assert r["health_score"] >= 0.0
        assert r["health_score"] < 0.7
        assert not r["passed"]

    def test_convenience_function(self, docs_tree):
        r = validate_living_documentation(
            soul_path=docs_tree.soul,
            coupling_log_path=docs_tree.coupling,
            subjectivity_paths=[docs_tree.subj],
        )
        assert r["passed"]
        assert "metrics" in r and "alerts" in r and "timestamp" in r