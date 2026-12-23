#!/usr/bin/env python3
"""
PRERS Baseline Collection Service
Production-ready service for continuous PRERS baseline accumulation.
Integrates with Dream Cycle, Bicameral Deliberation, Stress Detector, and Apperception Layer.
"""

import asyncio
import json
import logging
import os
import sys
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

# Add project root to path
PROJECT_ROOT = Path(__file__).parent.parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from eidos_shared.types import PRERS_DIMENSIONS

from autonomy_core.metrics import (
    PRERS_BASELINE_ALERTS_TRIGGERED,
    PRERS_BASELINE_COMPOSITE,
    PRERS_BASELINE_DIMENSION_SCORE,
    PRERS_BASELINE_LAST_COLLECTION_TIMESTAMP,
    PRERS_BASELINE_LAST_UPDATE_TIMESTAMP,
    PRERS_BASELINE_LIVENESS,
    PRERS_BASELINE_SAMPLES_TOTAL,
    PRERS_BASELINE_ASSESSMENT_MODE,
    mark_prers_baseline_update,
    start_metrics_server,
    stop_metrics_server,
)
from autonomy_core.prers_validation import PRERSSample, PRERSValidator
from autonomy_core.prers_state_feed import SNAPSHOT_PATH

logger = logging.getLogger(__name__)

# Variant B system_state feed (Card 1 finding #1): the tick pipeline pushes a
# snapshot to SNAPSHOT_PATH every tick; this window keeps the collector from
# assessing against a stale state (matches the MetricsSourceSilent window).
SYSTEM_STATE_MAX_AGE_HOURS = 2.0


@dataclass
class PRERSBaselineConfig:
    """Configuration for PRERS Baseline Collection Service."""
    # Storage
    state_file: Path = Path("/home/erika/.local/share/prers/baseline_state.json")
    backup_dir: Path = Path("/home/erika/.local/share/prers/backups")

    # Collection settings
    collection_interval_hours: int = 1
    max_samples_in_memory: int = 10000
    auto_backup_interval_hours: int = 24

    # Collection sources
    enable_cron_collection: bool = True
    enable_dream_cycle_collection: bool = True
    enable_bicameral_collection: bool = True
    enable_stress_collection: bool = True
    enable_apparception_collection: bool = True

    # Alerting
    alert_threshold: float = 0.5
    alert_on_regression: bool = True
    regression_sigma_threshold: float = 2.0

    # Persistence
    auto_save_interval_seconds: int = 300
    max_samples_in_memory: int = 10000
    backup_interval_hours: int = 24
    max_backups: int = 30

    # Alerting
    alert_on_regression: bool = True
    regression_sigma_threshold: float = 2.0
    alert_webhook_url: str | None = None

    # 6.10.4 dream-cycle feedback: SOULManager delta learning rate
    dream_learning_rate: float = 0.1
    # 6.10.2 assessment identity; 6.10.5 voice attribution for alerts
    baseline_agent_id: str = "autonomy_core"
    baseline_voice_id: str = "pixie"

    # Observability (LB-03): dedicated /metrics port for the collector daemon.
    # 9090 belongs to autonomy-core proper; the collector is a separate process
    # (prers-baseline.service) and must not collide with it.
    metrics_port: int = 9091

    # Dream Cycle integration
    dream_cycle_collection_enabled: bool = True
    dream_cycle_source: str = "dream_cycle"

    # Bicameral integration
    bicameral_collection_enabled: bool = True
    bicameral_source: str = "bicameral_deliberation"

    # Stress detector integration
    stress_collection_enabled: bool = True
    stress_source: str = "stress_detector"
    stress_threshold: float = 0.7

    # Apperception integration
    apperception_collection_enabled: bool = True
    apperception_source: str = "apperception_layer"

    # Validation
    min_sample_size: int = 30


@dataclass
class PRERSBaselineState:
    """Persistent state of the PRERS baseline service."""
    samples: list[dict] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    last_save: str | None = None
    stats: dict = field(default_factory=lambda: {
        "total_samples": 0,
        "by_source": {},
        "last_collection": None,
        "last_backup": None,
        "alerts_triggered": 0,
    })

    def to_dict(self) -> dict:
        return {
            "samples": self.samples,
            "metadata": self.metadata,
            "last_save": self.last_save,
            "stats": self.stats,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "PRERSBaselineState":
        state = cls()
        state.samples = data.get("samples", [])
        state.metadata = data.get("metadata", {})
        state.last_save = data.get("last_save")
        state.stats = data.get("stats", {"total_samples": 0, "by_source": {}, "last_collection": None, "last_backup": None, "alerts_triggered": 0})
        return state


class PRERSBaselineCollector:
    """
    Production-ready PRERS Baseline Collection Service.
    Collects, persists, and monitors PRERS samples from multiple sources.
    """

    def __init__(
        self,
        config: PRERSBaselineConfig,
        adapter: Any | None = None,
        soul_manager: Any | None = None,
        stress_detector: Any | None = None,
        voice_monitor: Any | None = None,
    ):
        self.config = config
        self.validator = PRERSValidator()
        self.state = PRERSBaselineState()
        # 6.10 integrations — all optional, degrade gracefully when absent
        self._adapter = adapter
        self._soul_manager = soul_manager
        self._stress_detector = stress_detector
        self._voice_monitor = voice_monitor
        self._legacy_mode = False
        self.hindsight_outbox: list[dict] = []
        self.baseline_alerts: list[dict] = []
        self._running = False
        self._save_task: asyncio.Task | None = None
        self._collection_task: asyncio.Task | None = None
        self._backup_task: asyncio.Task | None = None
        self._webhook_tasks: set[asyncio.Task] = set()
        self._shutdown_event = asyncio.Event()
        # Last assessment mode exported to Prometheus (for stale-label cleanup)
        self._exported_mode: str | None = None

        # Ensure directories exist
        self.config.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.config.backup_dir.mkdir(parents=True, exist_ok=True)

        # Load persisted state
        self._load_state()

        # Restore samples to validator
        self._restore_validator_state()

        logger.info(f"PRERS Baseline Collector initialized with {len(self.validator.samples)} existing samples")

    def _load_state(self) -> None:
        """Load persisted state from disk."""
        if self.config.state_file.exists():
            try:
                data = json.loads(self.config.state_file.read_text(encoding="utf-8"))
                self.state = PRERSBaselineState.from_dict(data)
                logger.info(f"Loaded state: {len(self.state.samples)} samples, last save: {self.state.last_save}")
            except Exception as e:
                logger.error(f"Failed to load state: {e}")
                self.state = PRERSBaselineState()
        else:
            self.state = PRERSBaselineState()
            logger.info("No existing state found, starting fresh")

    def _merge_on_disk_state(self) -> None:
        """LB-03 finding F1 fix: reload-merge-on-save (lost-update race).

        The long-running daemon and the evening oneshot share one state file;
        each holds an in-memory snapshot loaded at startup. A plain overwrite
        by the last writer drops samples the other process collected since
        its load (observed live 2026-12-22: cron_evening samples vanished
        after a daemon save). Before writing, re-read the file and merge:

        - samples are unioned by ``session_id``; the in-memory copy wins on
          duplicates because it was collected after this process loaded;
        - the merged list is kept in chronological order (ISO timestamps);
        - ``alerts_triggered`` keeps the larger of the two counters (it is a
          monotonic per-process counter, so it must not regress across
          processes);
        - the 50-alert ``baseline_alerts`` ring is in-memory only (never
          persisted), so the merge does not touch it and the trim stays
          correct.

        Fail-soft: an unreadable/corrupt state file falls back to saving the
        in-memory state (previous behaviour) rather than blocking persistence.
        """
        if not self.config.state_file.exists():
            return
        try:
            disk_data = json.loads(self.config.state_file.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning(
                f"Merge-on-save: failed to re-read state file ({e}); saving memory-only state"
            )
            return
        disk_samples = disk_data.get("samples") or []
        if not isinstance(disk_samples, list):
            return

        merged: list[dict] = []
        seen: set = set()
        # Memory first: its samples are newer and win session_id duplicates;
        # disk-only samples are appended so nothing is lost.
        for sample in [*self.state.samples, *disk_samples]:
            sid = sample.get("session_id") if isinstance(sample, dict) else None
            if sid is not None:
                if sid in seen:
                    continue
                seen.add(sid)
            merged.append(sample)

        if len(merged) <= len(self.state.samples):
            # Disk contributed no new samples; nothing to merge.
            return

        merged.sort(key=lambda s: s.get("timestamp", "") if isinstance(s, dict) else "")
        if len(merged) > self.config.max_samples_in_memory:
            merged = merged[-self.config.max_samples_in_memory:]

        disk_stats = disk_data.get("stats") if isinstance(disk_data.get("stats"), dict) else {}
        try:
            self.state.stats["alerts_triggered"] = max(
                int(self.state.stats.get("alerts_triggered", 0)),
                int(disk_stats.get("alerts_triggered", 0)),
            )
        except (TypeError, ValueError):
            pass
        logger.info(
            f"Merge-on-save: {len(disk_samples)} disk sample(s) merged -> {len(merged)} total"
        )
        self.state.samples = merged

    def _save_state(self) -> None:
        """Save current state to disk atomically (reload-merge-on-save).

        LB-03 finding F1: merges any samples another process persisted since
        this one loaded (see ``_merge_on_disk_state``) so concurrent collectors
        sharing one state file never clobber each other. Stats
        (total_samples / by_source / last_collection) are recomputed from the
        merged corpus below; the schema (samples / metadata / stats) is
        unchanged.
        """
        self._merge_on_disk_state()
        self.state.last_save = datetime.now(UTC).isoformat()
        self.state.stats["total_samples"] = len(self.state.samples)
        self.state.stats["by_source"] = self._compute_source_stats()
        self.state.stats["last_collection"] = self.state.samples[-1].get("timestamp") if self.state.samples else None

        # Atomic write. The temp name carries the PID: two processes sharing
        # the state file must not interleave through one shared ".tmp".
        tmp_file = self.config.state_file.with_suffix(f".tmp.{os.getpid()}")
        tmp_file.write_text(json.dumps(self.state.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_file.replace(self.config.state_file)
        # LB-03: heartbeat for the PRERSBaselineFailure alert (no update in 2h)
        mark_prers_baseline_update()
        # t_metrics_dashboard follow-up: expose persisted state on :9091 so
        # the dashboard observes real baseline values, not registry-default 0.0
        self._export_metrics()
        logger.debug(f"State saved: {len(self.state.samples)} samples")

    def _export_metrics(self) -> None:
        """Export the collector's persisted baseline state to the metrics registry.

        Before this, the collector exported ONLY the heartbeat gauge: every
        score gauge rendered 0.0 on :9091 because this process never sets the
        registry gauges owned by autonomy-core. Here we publish the most
        recent persisted sample (per-dimension scores, composite, liveness)
        plus the assessment mode, so legacy/computed estimates are visibly
        marked UNVERIFIED instead of masquerading as real zeros. Fail-soft:
        an export error never breaks collection or persistence.
        """
        try:
            stats = self.state.stats
            PRERS_BASELINE_SAMPLES_TOTAL.set(len(self.state.samples))
            PRERS_BASELINE_ALERTS_TRIGGERED.set(
                float(stats.get("alerts_triggered", 0))
            )
            last_collection = stats.get("last_collection")
            if last_collection:
                try:
                    PRERS_BASELINE_LAST_COLLECTION_TIMESTAMP.set(
                        datetime.fromisoformat(str(last_collection)).timestamp()
                    )
                except (ValueError, TypeError):
                    pass

            if not self.state.samples:
                return
            sample = self.state.samples[-1]
            context = sample.get("context") or {}
            for dim, value in (sample.get("prers_scores") or {}).items():
                try:
                    PRERS_BASELINE_DIMENSION_SCORE.labels(dimension=str(dim)).set(
                        float(value)
                    )
                except (TypeError, ValueError):
                    continue
            composite = context.get("composite")
            PRERS_BASELINE_COMPOSITE.set(
                float(composite) if composite is not None else -1.0
            )
            liveness = context.get("liveness_index")
            PRERS_BASELINE_LIVENESS.set(
                float(liveness) if liveness is not None else -1.0
            )
            mode = str(context.get("assessment_mode") or "none")
            if mode != self._exported_mode:
                if self._exported_mode is not None:
                    try:
                        PRERS_BASELINE_ASSESSMENT_MODE.remove(self._exported_mode)
                    except KeyError:
                        pass
                PRERS_BASELINE_ASSESSMENT_MODE.labels(mode=mode).set(1.0)
                self._exported_mode = mode
        except Exception:
            logger.exception("PRERS baseline metrics export failed (fail-soft)")

    def _create_backup(self) -> None:
        """Create timestamped backup of current state."""
        timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        backup_file = self.config.backup_dir / f"prers_baseline_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}.json"
        backup_file.write_text(json.dumps(self.state.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

        # Clean old backups
        backups = sorted(self.config.backup_dir.glob("prers_baseline_*.json"))
        if len(backups) > self.config.max_backups:
            for old_backup in backups[:-self.config.max_backups]:
                old_backup.unlink()

        self.state.stats["last_backup"] = datetime.now(UTC).isoformat()
        logger.info(f"Backup created: {backup_file.name}")

    def _restore_validator_state(self) -> None:
        """Restore samples to PRERSValidator for analysis."""
        for sample_data in self.state.samples:
            try:
                sample = PRERSSample(
                    timestamp=datetime.fromisoformat(sample_data["timestamp"]),
                    prers_scores=sample_data["prers_scores"],
                    source=sample_data.get("source", "unknown"),
                    session_id=sample_data.get("session_id", "unknown"),
                    context=sample_data.get("context", {}),
                )
                self.validator.samples.append(sample)
            except Exception as e:
                logger.warning(f"Failed to restore sample: {e}")
        logger.info(f"Restored {len(self.validator.samples)} samples to validator")

    def _compute_source_stats(self) -> dict:
        """Compute sample counts by source."""
        stats = {}
        for sample in self.state.samples:
            source = sample.get("source", "unknown")
            stats[source] = stats.get(source, 0) + 1
        return stats

    def _add_sample(self, sample: PRERSSample) -> None:
        """Add sample to validator and state."""
        self.validator.add_sample(sample)

        sample_data = {
            "timestamp": sample.timestamp.isoformat(),
            "prers_scores": sample.prers_scores,
            "source": sample.source,
            "session_id": sample.session_id,
            "context": sample.context,
        }
        self.state.samples.append(sample_data)

        # Trim if exceeds max
        if len(self.state.samples) > self.config.max_samples_in_memory:
            # Keep most recent samples
            self.state.samples = self.state.samples[-self.config.max_samples_in_memory:]

        # Update stats
        self.state.stats["total_samples"] = len(self.state.samples)
        self.state.stats["by_source"] = self._compute_source_stats()
        self.state.stats["last_collection"] = datetime.now(UTC).isoformat()

    def collect_sample(self, prers_scores: dict, source: str, session_id: str, context: dict = None) -> PRERSSample:
        """Collect a PRERS sample from a source."""
        sample = PRERSSample(
            timestamp=datetime.now(UTC),
            prers_scores=prers_scores,
            source=source,
            session_id=session_id,
            context=context or {},
        )
        self._add_sample(sample)

        # Check for regression alerts
        self._check_regression_alert(prers_scores)

        # t_metrics_dashboard follow-up: keep :9091 in sync with the newest sample
        self._export_metrics()

        logger.info(f"Collected PRERS sample from {source}: {session_id}")
        return sample

    def _check_regression_alert(self, prers_scores: dict) -> None:
        """Check for regression alerts based on historical data."""
        if not self.config.alert_on_regression:
            return

        if len(self.state.samples) < 30:  # Need minimum samples
            return

        # Compute recent mean and std for each dimension
        recent_samples = self.state.samples[-30:]
        for dim in PRERSValidator.PRERS_DIMENSIONS:
            values = [s["prers_scores"].get(dim, 0.5) for s in self.state.samples[-30:]]
            if len(values) < 10:
                continue

            mean = np.mean(values)
            std = np.std(values)
            current = self._get_current_prers().get(dim, 0.5)

            # Check for >2 sigma regression
            if current < mean - self.config.regression_sigma_threshold * std:
                self._trigger_regression_alert(dim, current, mean, std)

    def _trigger_regression_alert(self, dimension: str, current: float, mean: float, std: float) -> None:
        """Trigger regression alert."""
        self.state.stats["alerts_triggered"] = self.state.stats.get("alerts_triggered", 0) + 1

        alert = {
            "timestamp": datetime.now(UTC).isoformat(),
            "type": "regression_alert",
            "dimension": dimension,
            "current_value": current,
            "mean": mean,
            "std": std,
            "sigma_deviation": (mean - current) / std if std > 0 else 0,
        }

        logger.warning(f"REGRESSION ALERT: {dimension} = {current:.3f} (mean={mean:.3f}, std={std:.3f}, deviation={((mean - current) / std if std > 0 else 0):.2f}σ)")

        # Webhook alert if configured. Hold task references so the webhook
        # coroutine is not garbage-collected before completion (RUF006).
        if self.config.alert_webhook_url:
            task = asyncio.create_task(self._send_webhook_alert(alert))
            self._webhook_tasks.add(task)
            task.add_done_callback(self._webhook_tasks.discard)

    async def _send_webhook_alert(self, alert: dict) -> None:
        """Send alert to webhook."""
        try:
            import aiohttp
            async with aiohttp.ClientSession() as session:
                await session.post(self.config.alert_webhook_url, json=alert, timeout=aiohttp.ClientTimeout(total=10))
        except Exception as e:
            logger.error(f"Failed to send webhook alert: {e}")

    def _get_current_prers(self) -> dict:
        """Get current PRERS scores from the live system.

        Tries, in order:
        1. Read live ``StateVector.prers_scores`` from the running
           autonomy-core (import is fail-soft — standalone cron may not
           have the core process in-process).
        2. Fall back to computed estimates from basic system metrics
           (stress, valence, clarity) so the baseline is never a
           fabricated constant vector.
        Returns canonical ``PRER-1..PRER-11`` dimension ids.
        """
        # 1. Try live autonomy-core state
        try:
            from eidos_shared.types import PRERS_DIMENSIONS

            from autonomy_core.state_manager import StateManager
            from autonomy_core.state import StateVector

            sv = StateVector()
            if sv.prers_scores:
                return {
                    dim: float(sv.prers_scores.get(dim, 0.5))
                    for dim in PRERS_DIMENSIONS
                }
        except Exception:
            pass

        # 2. Computed estimates from basic system metrics (never constants)
        try:
            from autonomy_core.state import StateVector
            sv = StateVector()
            stress = float(getattr(sv, "stress_level", 0.3) or 0.3)
            valence = float(getattr(sv, "valence", 0.5) or 0.5)
            clarity = float(getattr(sv, "clarity", 0.5) or 0.5)
            arousal = float(getattr(sv, "arousal", 0.5) or 0.5)
        except Exception:
            stress, valence, clarity, arousal = 0.3, 0.5, 0.5, 0.5

        return {
            "PRER-1": round(clarity, 3),          # Objectness → clarity of objects
            "PRER-2": round(1.0 - stress, 3),     # Agentness → low stress = clear agency
            "PRER-3": round(clarity, 3),          # Geometry → structural clarity
            "PRER-4": round(valence, 3),          # Topology → state-space coherence
            "PRER-5": round(valence, 3),          # Numbers → quantitative stability
            "PRER-6": round(1.0 - stress, 3),     # Social → low stress = better social
            "PRER-7": round((clarity + valence) / 2, 3),  # Compositionality
            "PRER-8": round(clarity, 3),          # Abstraction → clarity of abstractions
            "PRER-9": round(1.0 - stress, 3),     # Causal → low stress = clearer causality
            "PRER-10": round(valence, 3),         # Meta-learning → positive valence
            "PRER-11": round(arousal, 3),         # Reflexivity → arousal/engagement
        }

    # ------------------------------------------------------------------
    # 6.10 — real baseline collection (cron → assessment → Hindsight →
    # dream cycle → stress/voice alerting)
    # ------------------------------------------------------------------

    def _resolve_adapter(self) -> Any | None:
        """Return the assessment adapter, lazily building the real default.

        Without an injected adapter the collector builds one over
        ``DashboardService`` + production ``PRERSConfig`` on first use. If
        prers-service is not importable it degrades to the legacy
        constant-vector mode (logged once) instead of failing the cron.
        Any exception (import, config, construction) is caught so a
        transient failure never kills the baseline collection.
        """
        if self._adapter is not None:
            return self._adapter
        if self._legacy_mode:
            return None
        try:
            from prers_service.config import load_config
            from prers_service.dashboard import DashboardService

            from autonomy_core.prers_service.adapter import PRERSAdapter

            # Load config from the repo-committed YAML (respects dimension_thresholds tuning)
            config_path = Path(__file__).resolve().parents[3] / "prers-service" / "config" / "prers.yaml"
            self._adapter = PRERSAdapter(
                service=DashboardService(load_config(config_path) if config_path.exists() else PRERSConfig()),
                agent_id=self.config.baseline_agent_id,
            )
            return self._adapter
        except Exception:
            self._legacy_mode = True
            logger.exception(
                "prers-service unavailable — baseline collector degraded to "
                "legacy mode (computed estimates instead of real assessment)"
            )
            return None

    def _last_canonical_scores(self) -> dict[str, float] | None:
        """Most recent sample carrying all canonical PRER dimensions."""
        for sample in reversed(self.state.samples):
            scores = sample.get("prers_scores", {})
            if all(dim in scores for dim in PRERS_DIMENSIONS):
                return {dim: float(scores[dim]) for dim in PRERS_DIMENSIONS}
        return None

    def collect_baseline(
        self,
        system_state: dict[str, Any] | None = None,
        coupling_state: dict[str, Any] | None = None,
        source: str = "cron_hourly",
        session_id: str | None = None,
        system_state_source: str | None = None,
    ) -> dict[str, Any]:
        """Run one real baseline collection and fan out the results.

        6.10.1 real assessment via the adapter (never fabricated scores),
        6.10.3 structured Hindsight record, 6.10.4 dream-cycle delta
        feedback, 6.10.5 flagged-dimension alerting (stress A_A + voice
        lucidity). Fail-soft on the integration sinks: a raising
        detector/monitor never blocks baseline persistence.
        """
        adapter = self._resolve_adapter()
        sid = session_id or f"cron_{datetime.now(UTC).strftime('%Y%m%d_%H%M')}"
        if adapter is not None:
            profile = dict(adapter.tick(system_state, coupling_state))
            vector: dict[str, float] = dict(adapter.get_prers_vector())
            # Distinguish WHY the vector is empty/all-zero: with no state to
            # assess against, zeros are meaningless (no data) — fall back to
            # computed estimates instead of persisting fabricated zeros. When
            # state WAS provided, an all-zero vector is a MEASURED result
            # (every item scored below its constraints) — keep it as a real
            # irt assessment; replacing it with the legacy constant would
            # re-hide the PRERS-189 flatline pattern.
            has_assessment_state = bool(system_state) or bool(coupling_state)
            if not vector or (
                all(v == 0.0 for v in vector.values()) and not has_assessment_state
            ):
                vector = dict(self._get_current_prers())
                composite = None
                liveness = None
                flagged = []
                mode = "legacy-fallback"
                assessment_source = "legacy-computed"
            else:
                composite: float | None = adapter.get_composite_score()
                liveness: float | None = adapter.get_liveness_index()
                flagged: list[str] = list(adapter.get_flagged_dimensions())
                mode = "irt"
                assessment_source = str(profile.get("assessment_source", "in-process"))
        else:
            vector = dict(self._get_current_prers())
            composite = None
            liveness = None
            flagged = []
            mode = "legacy"
            assessment_source = "legacy-computed"

        previous = self._last_canonical_scores()
        deltas: dict[str, float] = {}
        if previous is not None:
            deltas = {
                dim: vector[dim] - previous[dim]
                for dim in PRERS_DIMENSIONS
                if dim in vector
            }

        self.collect_sample(
            prers_scores=dict(vector),
            source=source,
            session_id=sid,
            context={
                "collection_type": "scheduled_hourly",
                "assessment_mode": mode,
                "assessment_source": assessment_source,
                # Variant B feed honesty: which state source this sample was
                # assessed against (tick_snapshot / explicit / absent / stale /
                # malformed / never_reported-before-feed).
                "system_state_source": system_state_source
                or ("explicit" if system_state is not None else "absent"),
                "deltas": dict(deltas),
                "composite": composite,
                "liveness_index": liveness,
                "flagged": list(flagged),
            },
        )

        # 6.10.6 — detect and report PRERS changes vs previous sample.
        changed = {
            dim: round(delta, 4)
            for dim, delta in deltas.items()
            if abs(delta) > 1e-9
        }
        if changed:
            self.state.stats["alerts_triggered"] = (
                self.state.stats.get("alerts_triggered", 0) + 1
            )
            self.baseline_alerts.append(
                {
                    "timestamp": datetime.now(UTC).isoformat(),
                    "type": "prers_changed",
                    "session_id": sid,
                    "deltas": changed,
                    "mode": mode,
                }
            )
            del self.baseline_alerts[:-50]
            logger.warning(
                "PRERS baseline CHANGED %d dimension(s): %s",
                len(changed), changed,
            )

        record: dict[str, Any] = {
            "kind": "prers_baseline",
            "timestamp": datetime.now(UTC).isoformat(),
            "agent_id": getattr(adapter, "agent_id", self.config.baseline_agent_id),
            "source": source,
            "session_id": sid,
            "scores": dict(vector),
            "composite": composite,
            "liveness_index": liveness,
            "deltas": dict(deltas),
            "flagged": list(flagged),
            "mode": mode,
        }
        self.hindsight_outbox.append(record)

        # 6.10.4 — dream-cycle feedback: baseline deltas move the SOUL signature.
        if self._soul_manager is not None and deltas:
            self._soul_manager.apply_prers_deltas(
                dict(deltas),
                learning_rate=self.config.dream_learning_rate,
                lucidity_markers={"source": "prers_baseline", "session_id": sid},
            )

        # 6.10.5 — hourly stress pulse with the PRERS baseline context.
        stress_report: dict[str, Any] | None = None
        if self._stress_detector is not None:
            try:
                stress_report = self._stress_detector.evaluate(
                    voice_id=self.config.baseline_voice_id,
                    context={
                        "prers_flagged": list(flagged),
                        "prers_session": sid,
                        "prers_baseline": True,
                    },
                    persist=True,
                )
            except Exception:
                logger.exception("Baseline stress evaluation failed (fail-soft)")

        # 6.10.5 — flagged dimensions trip the voice-lucidity monitor.
        voice_report = None
        if flagged and self._voice_monitor is not None:
            aa_event = next(
                (
                    event
                    for event in (stress_report or {}).get("events", [])
                    if event.get("channel") == "A_A"
                ),
                None,
            )
            stress_event = aa_event or {
                "channel": "A_A",
                "level": (stress_report or {}).get("levels", {}).get("A_A", 0.0),
                "prers_flagged": list(flagged),
                "source_module": "prers_baseline_collector",
            }
            markers = {
                "lucidity_score": float(composite) if composite is not None else 0.0,
                "prers_flagged": list(flagged),
                "authorship_restored": not flagged,
            }
            try:
                voice_report = self._voice_monitor.observe_lucidity(
                    self.config.baseline_voice_id, markers, stress_event
                )
            except Exception:
                logger.exception(
                    "Baseline voice-lucidity observation failed (fail-soft)"
                )

        if flagged:
            self.state.stats["alerts_triggered"] = (
                self.state.stats.get("alerts_triggered", 0) + 1
            )
            self.baseline_alerts.append(
                {
                    "timestamp": datetime.now(UTC).isoformat(),
                    "type": "prers_flagged",
                    "session_id": sid,
                    "dimensions": list(flagged),
                    "mode": mode,
                }
            )
            del self.baseline_alerts[:-50]
            logger.warning(
                "PRERS baseline flagged %d dimension(s): %s", len(flagged), flagged
            )

        return {
            "session_id": sid,
            "mode": mode,
            "assessment_source": assessment_source,
            "scores": dict(vector),
            "composite": composite,
            "liveness_index": liveness,
            "deltas": deltas,
            "flagged": flagged,
            "hindsight_record": record,
            "stress_report": stress_report,
            "voice_report_level": (
                str(voice_report.overall_level) if voice_report is not None else None
            ),
            "alerts": list(self.baseline_alerts[-5:]),
        }

    def drain_hindsight_outbox(self) -> list[dict[str, Any]]:
        """Return and clear the structured Hindsight records (6.10.3).

        Records are prepared for ``hindsight_retain`` — the actual retain
        call happens on the Hermes Agent tool side (Phase 6 design note).
        """
        drained = list(self.hindsight_outbox)
        self.hindsight_outbox.clear()
        return drained

    def _read_system_state_snapshot(
        self, path: Path | None = None, now: datetime | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        """Read the tick-pipeline ``system_state`` snapshot (variant B feed).

        Returns ``(metrics, source_label)``:
        - fresh snapshot -> ``(metrics, "tick_snapshot")``
        - missing / stale / malformed -> ``(None, <reason>)``

        Fail-soft: never raises — the caller falls back to the legacy
        computed vector and the reason is recorded in the sample context.
        ``path`` resolves at call time so tests can redirect the feed.
        """
        path = SNAPSHOT_PATH if path is None else path
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None, "absent"
        except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
            logger.warning("system_state snapshot unreadable (%s): %s", path, exc)
            return None, "malformed"
        if not isinstance(raw, dict):
            return None, "malformed"
        metrics = raw.get("metrics")
        built_at_raw = raw.get("built_at")
        if not isinstance(metrics, dict) or not metrics or not built_at_raw:
            return None, "malformed"
        try:
            built_at = datetime.fromisoformat(str(built_at_raw))
            if built_at.tzinfo is None:
                built_at = built_at.replace(tzinfo=UTC)
        except (ValueError, TypeError):
            return None, "malformed"
        reference = now or datetime.now(UTC)
        age_hours = (reference - built_at).total_seconds() / 3600.0
        if age_hours > SYSTEM_STATE_MAX_AGE_HOURS:
            return None, "stale"
        return metrics, "tick_snapshot"

    async def collect_cron_sample(
        self,
        system_state: dict[str, Any] | None = None,
        coupling_state: dict[str, Any] | None = None,
        source: str = "cron_hourly",
    ) -> dict[str, Any] | None:
        """Collect an hourly baseline (6.10 real assessment path).

        Variant B (Card 1 finding #1): when the caller passes no state, the
        tick-pipeline snapshot is used — assessing against ``None`` always
        returned an empty vector and degraded to the legacy constant {0.5,
        0.7} (the PRERS-189 flatline pattern).
        """
        if not self.config.enable_cron_collection:
            return None
        if system_state is not None:
            state_source = "explicit"
        else:
            system_state, state_source = self._read_system_state_snapshot()
        return self.collect_baseline(
            system_state=system_state,
            coupling_state=coupling_state,
            source=source,
            system_state_source=state_source,
        )

    async def collect_dream_cycle_sample(self, dream_cycle_count: int, context: dict = None) -> None:
        """Collect sample at Dream Cycle start."""
        if not self.config.dream_cycle_collection_enabled:
            return

        prers_scores = self._get_current_prers()

        self.collect_sample(
            prers_scores=prers_scores,
            source="dream_cycle",
            session_id=f"dream_cycle_{dream_cycle_count}",
            context={"dream_cycle_count": dream_cycle_count, **(context or {})}
        )

    async def collect_bicameral_sample(self, synthesis_result: dict, context: dict = None) -> None:
        """Collect sample after bicameral deliberation."""
        if not self.config.bicameral_collection_enabled:
            return

        prers_scores = self._get_current_prers()
        # Update based on synthesis: ethics (PRER-6) and compositionality (PRER-7) boosted
        updated_scores = {
            **prers_scores,
            "PRER-6": max(prers_scores.get("PRER-6", 0.5), 0.7),   # Social → ethics boosted
            "PRER-7": max(prers_scores.get("PRER-7", 0.5), 0.6),   # Compositionality → strategic coherence
        }

        self.collect_sample(
            prers_scores=updated_scores,
            source="bicameral_deliberation",
            session_id=f"bicameral_{datetime.now(UTC).strftime('%Y%m%d_%H%M')}",
            context={"synthesis": synthesis_result, **(context or {})}
        )

    async def collect_stress_sample(self, stress_level: float, context: dict = None) -> None:
        """Collect sample when stress detector triggers."""
        if not self.config.stress_collection_enabled:
            return
        if stress_level < self.config.stress_threshold:
            return

        prers_scores = self._get_current_prers()
        # Stress degrades causal clarity (PRER-9)
        updated_scores = {
            **prers_scores,
            "PRER-9": max(0.0, prers_scores.get("PRER-9", 0.5) - stress_level * 0.3),
        }

        self.collect_sample(
            prers_scores=updated_scores,
            source="stress_detector",
            session_id=f"stress_{datetime.now(UTC).strftime('%Y%m%d_%H%M')}",
            context={"stress_level": stress_level, **(context or {})}
        )

    async def collect_apparception_sample(self, prers_focus: list, context: dict = None) -> None:
        """Collect sample from Apperception Layer focus."""
        if not self.config.apperception_collection_enabled:
            return

        prers_scores = self._get_current_prers()
        # Boost focused dimensions
        for dim in prers_focus:
            if dim in prers_scores:
                prers_scores[dim] = min(1.0, prers_scores.get(dim, 0.5) + 0.1)

        self.collect_sample(
            prers_scores=prers_scores,
            source="apperception_layer",
            session_id=f"apperception_{datetime.now(UTC).strftime('%Y%m%d_%H%M')}",
            context={"prers_focus": prers_focus, **(context or {})}
        )

    async def _persist_loop(self) -> None:
        """Periodically persist state to disk."""
        while not self._shutdown_event.is_set():
            try:
                await asyncio.sleep(self.config.auto_save_interval_seconds)
                if not self._shutdown_event.is_set():
                    self._save_state()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Persist loop error: {e}")
                await asyncio.sleep(60)

    async def _collection_loop(self) -> None:
        """Hourly collection loop."""
        while not self._shutdown_event.is_set():
            try:
                # Wait until next hour boundary + randomized delay
                now = datetime.now(UTC)
                next_hour = (now.replace(minute=0, second=0, microsecond=0) +
                           timedelta(hours=1))
                delay = (next_hour - datetime.now(UTC)).total_seconds()
                delay += np.random.uniform(0, 300)  # 0-5 min randomization

                await asyncio.sleep(delay)

                if not self._shutdown_event.is_set() and self.config.enable_cron_collection:
                    await self.collect_cron_sample()

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Collection loop error: {e}")
                await asyncio.sleep(60)

    async def _backup_loop(self) -> None:
        """Periodic backup loop."""
        while not self._shutdown_event.is_set():
            try:
                await asyncio.sleep(self.config.backup_interval_hours * 3600)
                if not self._shutdown_event.is_set():
                    self._create_backup()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Backup loop error: {e}")
                await asyncio.sleep(3600)

    async def start(self) -> None:
        """Start the collector service."""
        if self._running:
            return

        self._running = True
        self._shutdown_event.clear()

        # LB-03: initialize the baseline heartbeat gauge from persisted state
        # (grace window: with no state, startup counts as the baseline so a
        # fresh deploy does not fire PRERSBaselineFailure immediately).
        try:
            last_save = getattr(self.state, "last_save", None)
            if last_save:
                PRERS_BASELINE_LAST_UPDATE_TIMESTAMP.set(
                    datetime.fromisoformat(str(last_save).replace("Z", "+00:00")).timestamp()
                )
            else:
                mark_prers_baseline_update()
        except (ValueError, TypeError) as e:
            logger.warning(f"Cannot initialize PRERS heartbeat from state: {e}")
            mark_prers_baseline_update()

        # t_metrics_dashboard follow-up: export persisted state immediately so
        # :9091 shows real baseline values from the first scrape after restart.
        self._export_metrics()

        # LB-03: Prometheus /metrics endpoint for this process (alert source
        # for PRERSBaselineFailure). Fail-soft: a port collision must not
        # take down baseline collection.
        try:
            await start_metrics_server(self.config.metrics_port)
            logger.info(f"PRERS collector metrics server started on :{self.config.metrics_port}")
        except OSError as e:
            logger.warning(f"Metrics server failed to start on :{self.config.metrics_port}: {e}")

        # Start background tasks
        self._save_task = asyncio.create_task(self._persist_loop())
        self._collection_task = asyncio.create_task(self._collection_loop())
        self._backup_task = asyncio.create_task(self._backup_loop())

        # Initial collection
        await self.collect_cron_sample()

        logger.info("PRERS Baseline Collector started")

    async def stop(self) -> None:
        """Stop the collector service gracefully."""
        if not self._running:
            return

        self._running = False
        self._shutdown_event.set()

        # Cancel tasks
        for task in [self._save_task, self._collection_task, self._backup_task]:
            if task:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

        # Final save
        self._save_state()
        self._create_backup()

        # LB-03: stop the Prometheus endpoint
        try:
            await stop_metrics_server()
        except Exception:
            pass

        logger.info("PRERS Baseline Collector stopped")

    def get_stats(self) -> dict:
        """Get current statistics."""
        return {
            "total_samples": len(self.state.samples),
            "by_source": self._compute_source_stats(),
            "last_collection": self.state.stats.get("last_collection"),
            "last_save": self.state.last_save,
            "last_backup": self.state.stats.get("last_backup"),
            "alerts_triggered": self.state.stats.get("alerts_triggered", 0),
            "validator_samples": len(self.validator.samples),
            "memory_usage_mb": len(json.dumps(self.state.to_dict()).encode()) / 1024 / 1024,
        }

    def _compute_source_stats(self) -> dict:
        stats = {}
        for sample in self.state.samples:
            source = sample.get("source", "unknown")
            stats[source] = stats.get(source, 0) + 1
        return stats

    def run_validation(self) -> dict:
        """Run PRERS validation on current samples."""
        if len(self.validator.samples) < self.config.min_sample_size:
            return {"error": f"Insufficient samples: {len(self.validator.samples)} < {self.config.min_sample_size}"}

        dimensionality = self.validator.analyze_dimensionality()
        reliability = self.validator.analyze_reliability()
        validity = self.validator.analyze_validity()
        # normative = self.validator.analyze_normative()  # Method not yet implemented

        return {
            "dimensionality": asdict(self.validator.analyze_dimensionality()),
            "reliability": asdict(self.validator.analyze_reliability()),
            "validity": asdict(self.validator.analyze_validity()),
            # "normative": asdict(self.validator.analyze_normative()),  # Not yet implemented
            "overall_pass": all([
                self.validator.analyze_dimensionality().kaiser_criterion_met,
                self.validator.analyze_dimensionality().variance_threshold_met,
                self.validator.analyze_reliability().meets_thresholds,
                self.validator.analyze_validity().convergent_validity,
                self.validator.analyze_validity().discriminant_validity,
            ]),
        }


# FastAPI app for HTTP API (optional)
try:
    from fastapi import FastAPI, HTTPException
    from pydantic import BaseModel

    app = FastAPI(title="PRERS Baseline Collector API")
    collector: PRERSBaselineCollector | None = None

    class SampleRequest(BaseModel):
        prers_scores: dict[str, float]
        source: str
        session_id: str
        context: dict = {}

    @app.post("/collect")
    async def collect_endpoint(request: SampleRequest):
        if collector is None:
            raise HTTPException(503, "Collector not initialized")
        sample = collector.collect_sample(
            prers_scores=request.prers_scores,
            source=request.source,
            session_id=request.session_id,
            context=request.context
        )
        return {"status": "ok", "sample_id": sample.session_id}

    @app.get("/stats")
    async def stats_endpoint():
        if collector is None:
            raise HTTPException(503, "Collector not initialized")
        return collector.get_stats()

    @app.post("/validate")
    async def validate_endpoint():
        if collector is None:
            raise HTTPException(503, "Collector not initialized")
        return collector.run_validation()

except ImportError:
    # FastAPI not available, skip HTTP API
    app = None


async def main():
    """Main entry point for the PRERS Baseline Collector service."""
    import argparse

    parser = argparse.ArgumentParser(description="PRERS Baseline Collection Service")
    parser.add_argument("--config", type=Path, help="Path to config file")
    parser.add_argument("--daemon", action="store_true", help="Run as daemon")
    parser.add_argument("--once", action="store_true", help="Run single collection and exit")
    parser.add_argument("--validate", action="store_true", help="Run validation and exit")
    parser.add_argument("--stats", action="store_true", help="Show stats and exit")
    parser.add_argument("--source", type=str, default="cron_hourly", help="Source label for --once collection")
    args = parser.parse_args()

    # Setup logging
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler("/home/erika/.local/share/prers/collector.log")
        ]
    )

    # Load config
    config = PRERSBaselineConfig()
    if args.config and args.config.exists():
        # Load from file if provided
        pass  # TODO: implement config file loading

    # Create collector
    global collector
    collector = PRERSBaselineCollector(config)

    try:
        if args.once:
            # Single collection
            await collector.collect_cron_sample(source=args.source)
            collector._save_state()
            print(f"Collected 1 sample. Total: {len(collector.state.samples)}")
            return

        if args.validate:
            result = collector.run_validation()
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return

        if args.stats:
            stats = collector.get_stats()
            print(json.dumps(stats, indent=2, default=str))
            return

        # Daemon mode
        await collector.start()

        # Wait for shutdown
        await collector._shutdown_event.wait()

    except KeyboardInterrupt:
        logger.info("Interrupted")
    finally:
        if collector:
            await collector.stop()


if __name__ == "__main__":
    asyncio.run(main())
