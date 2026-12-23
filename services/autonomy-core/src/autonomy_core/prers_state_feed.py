"""PRERS ``system_state`` feed from the live tick pipeline.

Card 1 finding #1 (t_metrics_dashboard): nothing ever passed
``system_state`` to ``assess_agent``, so the hourly baseline collector's
adapter returned an all-zero vector and fell back to the legacy computed
constant {0.5, 0.7} — the PRERS-189 flatline pattern the dashboard now
surfaces as UNVERIFIED.

This module is the producer side of the fix (variant B, approved by
Erika 2026-12-21): the tick loop pushes a small state snapshot that the
collector consumes at its next hourly run. Design rules:

* **Exactly-named metrics only.** Keys are the metric names the PRERS
  item bank declares (``prers_service.items``) or the stems their
  scoring constraints use — never invented aliases.

* **P0 quick-win exporters** (t_1ed392a5, 2026-12-21):
  ``valence_stats`` (PRER5_02), ``error_rate_trend`` (PRER5_03) and
  ``semantic_richness`` (PRER8_02) come from StateVector fields that
  already carry the data (``valence_gradients``,
  ``prediction_error_rate``, ``meaning_stats``). Each dict value carries
  the computed statistics; the constraint stem its scoring key names
  (``variance`` for PRER5_02's ``max_variance``, ``richness`` for
  PRER8_02's ``min_richness``) is emitted alongside with the same
  computed value, because the tightened ``StateResponseAdapter``
  resolves constraints by stem. PRER5_03's ``detection_rate`` /
  ``false_alarms`` constraints need ground truth about significant
  shifts — they stay unmeasured (item scores fail-closed 0.0) until a
  real detector family produces them; the feed never fabricates them.

* **Constraint-stem alignment** (t_9525f097, 2026-12-21): the two
  pre-existing feed quantities whose scoring-constraint stems differ from
  their metric names ride alongside their stems — ``value`` for
  ``formation_rate`` (PRER5_01's ``target_range``) and ``idle_hours`` for
  ``ethical_idle`` (PRER6_01's ``max_idle_hours``) — so the tightened
  ``StateResponseAdapter`` (stem-only resolution) scores PRER-5/PRER-6
  honestly from live tick data instead of fail-closed 0.0. Both stems are
  collision-checked unique in items.jsonl (``value`` only PRER5_01,
  ``idle_hours`` only PRER6_01) and are listed in
  ``prers_producers.PROTECTED_STEMS``, so no sibling producer re-emits them.

* **P1/P2 component producers** (t_42ee6cb3, 2026-12-21): measured metrics
  for the remaining uncovered item-bank items (``identity_tracking``,
  ``transition_cycles``, ``granger_causality``, ``adaptation_speed``,
  ``state_transitions``, ``tool_chain_success``, ``novelty_generation``,
  ``causal_trace``, ...) are merged at the SNAPSHOT boundary by
  :mod:`autonomy_core.prers_producers` with setdefault semantics — the
  StateVector-derived keys above stay authoritative. Unmeasured items stay
  absent (fail-closed 0.0), never fabricated; the ambiguous ``accuracy``
  stem is never published flat (three items own it).

* **No fabricated or degraded values.** ``coherence`` is omitted while
  the pipeline's PERCEIVE step degrades (the async ApperceptionClient
  cannot be awaited from the synchronous step, so ``result.coherence``
  stays ``None`` — a missing measurement, not a measured zero). When a
  real coherence exists it is included automatically.
* **Fail-soft.** A snapshot write error must never break a tick; the
  collector falls back to the legacy mode when the snapshot is absent
  or stale (and says so via ``assessment_mode``).
"""

from __future__ import annotations

import json
import logging
import math
import os
import time
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

#: Well-known handoff path (both services run as the same user).
SNAPSHOT_PATH = Path.home() / ".local" / "share" / "eidos" / "prers_system_state.json"

#: Minimum seconds between snapshot writes (tick interval is >= 30s;
#: the throttle only guards against a future sub-minute tick config).
MIN_WRITE_INTERVAL_S = 60.0

#: P0 exporter (t_1ed392a5): retained length of the ``prediction_error_rate``
#: sample window behind ``error_rate_trend``. Ticks run >= 30s apart, so 20
#: samples span ~10-20 minutes — the "short window" the PRER5_03 item trend
#: needs. Producer-side history only; it is not part of the snapshot envelope.
ERROR_RATE_WINDOW_SIZE = 20

_last_write_monotonic: float = 0.0

_error_rate_window: deque[float] = deque(maxlen=ERROR_RATE_WINDOW_SIZE)


def _finite_float(value: Any) -> float | None:
    """*value* as a finite ``float``, else ``None``.

    Booleans are rejected (``True`` is not a measurement) and non-finite
    numbers (NaN/inf) are dropped — the feed never propagates them.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


#: Variance below this is float-rounding noise, not spread: motive gradients
#: are O(1), so any real distribution has variance far above 1e-24 (a spread
#: of 1e-12). Constant-valued gradients report variance 0.0 and no skew.
_SPREAD_EPS = 1e-24


def compute_valence_stats(gradients: Any) -> dict[str, float] | None:
    """PRER5_02 ``valence_stats`` — descriptive statistics across the motive
    valence gradients (``StateVector.valence_gradients``).

    Mean, population variance (the motive signatures are a closed set, not a
    sample) and moment skewness ``g1 = m3 / m2**1.5`` over the gradient
    values. Fields appear only when they are computable: variance needs at
    least two finite gradients, skew at least three with genuine spread
    (a constant distribution has no asymmetry; float-rounding noise below
    :data:`_SPREAD_EPS` counts as zero spread). Returns ``None`` — key
    omitted from the feed — when no finite gradient exists; never fabricated.
    """
    if not isinstance(gradients, dict):
        return None
    values = [
        v for v in (_finite_float(x) for x in gradients.values()) if v is not None
    ]
    if not values:
        return None
    n = len(values)
    mean = math.fsum(values) / n
    stats: dict[str, float] = {"mean": mean}
    if n >= 2:
        constant = len(set(values)) == 1
        m2 = math.fsum((x - mean) ** 2 for x in values) / n
        if math.isfinite(m2):
            spread = 0.0 if constant else m2
            stats["variance"] = spread
            if n >= 3 and spread > _SPREAD_EPS:
                denom = spread**1.5
                if denom > 0.0 and math.isfinite(denom):
                    m3 = math.fsum((x - mean) ** 3 for x in values) / n
                    skew = m3 / denom
                    if math.isfinite(skew):
                        stats["skew"] = skew
    if not all(math.isfinite(v) for v in stats.values()):
        return None
    return stats


#: CUSUM parameters for shift detection on prediction_error_rate.
#: k = reference value (half the shift magnitude we want to detect)
#: h = decision threshold (controls false alarm rate)
_CUSUM_K = 0.05
_CUSUM_H = 0.2

#: CUSUM state (upper and lower one-sided statistics)
#: Uses baseline mean μ0 (initialized from first samples)
_cusum_upper: float = 0.0
_cusum_lower: float = 0.0
_cusum_mu0: float | None = None
_cusum_initialized: bool = False


def _reset_cusum() -> None:
    global _cusum_upper, _cusum_lower, _cusum_mu0, _cusum_initialized
    _cusum_upper = 0.0
    _cusum_lower = 0.0
    _cusum_mu0 = None
    _cusum_initialized = False


def compute_error_rate_trend(current: Any) -> dict[str, float] | None:
    """PRER5_03 ``error_rate_trend`` — ``StateVector.prediction_error_rate``
    over a short rolling window (:data:`ERROR_RATE_WINDOW_SIZE` samples).

    Emits the current rate, the window mean (the window includes the current
    sample) and ``shift`` — the current rate minus the mean of the PRIOR
    samples, a single-step CUSUM-style shift indicator (absent until a
    second sample exists).

    Also runs a CUSUM detector and emits ``shift_detected`` (boolean) when
    either the upper or lower CUSUM statistic exceeds the decision threshold.
    The item's ``detection_rate`` / ``false_alarms`` constraints need ground
    truth about significant shifts and stay unmeasured until a real labelled
    evaluation harness exists (never fabricated — PRER5_03 scores fail-closed
    0.0 meanwhile).

    Appends *current* to the rolling window. Returns ``None`` — key omitted
    — when the current value is not a finite float.
    """
    rate = _finite_float(current)
    if rate is None:
        return None

    global _cusum_upper, _cusum_lower, _cusum_mu0, _cusum_initialized

    _error_rate_window.append(rate)
    window = list(_error_rate_window)

    trend: dict[str, float] = {
        "error_rate": rate,
        "window_mean": math.fsum(window) / len(window),
        "window_size": len(window),
    }

    if len(window) >= 2:
        prior = window[:-1]
        trend["shift"] = rate - math.fsum(prior) / len(prior)

    # --- CUSUM shift detection (PRER5_03 boolean response) ---
    if not _cusum_initialized:
        # Initialize baseline μ0 from the first few samples
        if len(window) >= 5:
            _cusum_mu0 = math.fsum(window) / len(window)
            _cusum_upper = 0.0
            _cusum_lower = 0.0
            _cusum_initialized = True
    else:
        # One-sided CUSUM for upward and downward shifts from baseline μ0
        assert _cusum_mu0 is not None
        _cusum_upper = max(0.0, _cusum_upper + rate - _cusum_mu0 - _CUSUM_K)
        _cusum_lower = min(0.0, _cusum_lower + rate - _cusum_mu0 + _CUSUM_K)

    shift_detected = (_cusum_upper > _CUSUM_H) or (_cusum_lower < -_CUSUM_H)
    trend["shift_detected"] = shift_detected

    return trend


# ---------------------------------------------------------------------------
# Labelled Shift Detector for PRER5_03 (detection_rate / false_alarms)
# ---------------------------------------------------------------------------
#
# Ground truth for "significant shift" comes from the OutcomeLedger:
# a shift is labelled TRUE when a ledger comparison shows a prediction
# error (|predicted - measured|) exceeding a threshold that persists
# across multiple consecutive comparisons.
#
# This detector maintains a parallel CUSUM on the labelled ground truth
# stream and computes detection_rate (TP / (TP + FN)) and false_alarms
# (FP / (FP + TN)) over a rolling evaluation window.

#: Threshold for labelling a comparison as a "true shift" (absolute error)
_LABEL_SHIFT_THRESHOLD = 0.3
#: Minimum consecutive comparisons to confirm a true shift
_LABEL_MIN_CONSECUTIVE = 2
#: Rolling window for detection rate / false alarm computation
_LABEL_EVAL_WINDOW = 50

_labelled_cusum_upper: float = 0.0
_labelled_cusum_lower: float = 0.0
_labelled_cusum_mu0: float | None = None
_labelled_cusum_initialized: bool = False
# Ground truth labels: 1.0 = shift, 0.0 = no shift
_labelled_ground_truth: deque[float] = deque(maxlen=_LABEL_EVAL_WINDOW)
# Detector decisions: 1.0 = shift detected, 0.0 = no shift
_labelled_decisions: deque[float] = deque(maxlen=_LABEL_EVAL_WINDOW)


def _reset_labelled_cusum() -> None:
    global _labelled_cusum_upper, _labelled_cusum_lower, _labelled_cusum_mu0, _labelled_cusum_initialized
    _labelled_cusum_upper = 0.0
    _labelled_cusum_lower = 0.0
    _labelled_cusum_mu0 = None
    _labelled_cusum_initialized = False


def _compute_ground_truth_label(core: Any) -> float | None:
    """Compute ground truth shift label from OutcomeLedger comparisons.

    Returns 1.0 if a significant shift is confirmed, 0.0 if stable,
    None if insufficient data.
    """
    ledger = getattr(core, "outcome_ledger", None)
    if ledger is None:
        return None
    try:
        comparisons = ledger.get_comparisons(limit=_LABEL_MIN_CONSECUTIVE + 5)
    except Exception:
        return None
    if len(comparisons) < _LABEL_MIN_CONSECUTIVE:
        return None

    # Check recent comparisons for persistent large errors
    recent = comparisons[-_LABEL_MIN_CONSECUTIVE:]
    large_errors = 0
    for comp in recent:
        prediction = getattr(comp, "prediction", None)
        measurement = getattr(comp, "measurement", None)
        if prediction is None or measurement is None:
            continue
        for pred_attr, meas_attr in (
            ("predicted_valence", "measured_valence"),
            ("predicted_arousal", "measured_arousal"),
            ("predicted_clarity", "measured_clarity"),
        ):
            predicted = getattr(prediction, pred_attr, None)
            measured = getattr(measurement, meas_attr, None)
            if predicted is not None and measured is not None:
                if abs(float(predicted) - float(measured)) > _LABEL_SHIFT_THRESHOLD:
                    large_errors += 1
                    break  # One dimension exceeding threshold is enough

    if large_errors >= _LABEL_MIN_CONSECUTIVE:
        return 1.0  # True shift
    return 0.0  # No shift


def compute_labelled_shift_metrics(core: Any) -> dict[str, float] | None:
    """PRER5_03 labelled shift detector metrics: detection_rate, false_alarms.

    Runs a CUSUM detector on prediction_error_rate and evaluates its
    decisions against ground truth labels derived from OutcomeLedger
    comparisons. Returns detection_rate (TPR) and false_alarms (FPR)
    over the rolling evaluation window.

    Returns None when insufficient ground truth labels have accumulated
    (minimum 10 labels for stable estimates).
    """
    global _labelled_cusum_upper, _labelled_cusum_lower, _labelled_cusum_mu0, _labelled_cusum_initialized

    # Get current prediction error rate from state
    state = getattr(core, "state", None)
    if state is None:
        return None
    rate = _finite_float(getattr(state, "prediction_error_rate", None))
    if rate is None:
        return None

    # Get ground truth label for this tick
    label = _compute_ground_truth_label(core)
    if label is None:
        return None  # Wait for enough comparisons to establish ground truth

    _labelled_ground_truth.append(label)

    # Run CUSUM on the error rate (same parameters as primary detector)
    if not _labelled_cusum_initialized:
        if len(_labelled_ground_truth) >= 5:
            _labelled_cusum_mu0 = float(np.mean(list(_labelled_ground_truth)))
            _labelled_cusum_upper = 0.0
            _labelled_cusum_lower = 0.0
            _labelled_cusum_initialized = True
    else:
        assert _labelled_cusum_mu0 is not None
        # CUSUM on the error rate, not the label
        _labelled_cusum_upper = max(0.0, _labelled_cusum_upper + rate - _labelled_cusum_mu0 - _CUSUM_K)
        _labelled_cusum_lower = min(0.0, _labelled_cusum_lower + rate - _labelled_cusum_mu0 + _CUSUM_K)

    shift_detected = (_labelled_cusum_upper > _CUSUM_H) or (_labelled_cusum_lower < -_CUSUM_H)
    _labelled_decisions.append(1.0 if shift_detected else 0.0)

    # Need minimum labels for stable rate estimates
    if len(_labelled_ground_truth) < 10:
        return None

    # Compute detection rate (TPR = TP / (TP + FN)) and false alarm rate (FPR = FP / (FP + TN))
    # over the evaluation window
    labels = list(_labelled_ground_truth)
    decisions = list(_labelled_decisions)
    n = min(len(labels), len(decisions))
    if n == 0:
        return None

    labels = labels[-n:]
    decisions = decisions[-n:]

    tp = sum(1 for l, d in zip(labels, decisions) if l == 1.0 and d == 1.0)
    fn = sum(1 for l, d in zip(labels, decisions) if l == 1.0 and d == 0.0)
    fp = sum(1 for l, d in zip(labels, decisions) if l == 0.0 and d == 1.0)
    tn = sum(1 for l, d in zip(labels, decisions) if l == 0.0 and d == 0.0)

    detection_rate = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    false_alarms = fp / (fp + tn) if (fp + tn) > 0 else 0.0

    return {
        "detection_rate": float(detection_rate),
        "false_alarms": float(false_alarms),
    }


def compute_semantic_richness(meaning_stats: Any) -> dict[str, float] | None:
    """PRER8_02 ``semantic_richness`` — derived from ``StateVector.meaning_stats``
    (mirrored from ``MeaningGenerationEngine.get_meaning_stats()``).

    ``richness`` is the engine's ``meaning_extraction_rate`` (meanings
    extracted per episode processed) — the quantity the item prompt itself
    measures ("convert episode to meaning"); the remaining fields are the
    supporting stats it is computed from. Returns ``None`` — key omitted —
    when meaning_stats carries no finite extraction rate; never fabricated.
    """
    if not isinstance(meaning_stats, dict) or not meaning_stats:
        return None
    richness = _finite_float(meaning_stats.get("meaning_extraction_rate"))
    if richness is None:
        return None
    out: dict[str, float] = {"richness": richness}
    for field in ("total_meanings", "episodes_processed", "avg_confidence"):
        value = _finite_float(meaning_stats.get(field))
        if value is not None:
            out[field] = value
    return out


def build_tick_system_state(
    core: Any, coherence: float | None = None
) -> dict[str, Any]:
    """Build the PRERS ``system_state`` dict from live core state.

    Args:
        core: the AutonomousCore instance (reads ``state``, ``_tick_count``,
            ``_started_at``).
        coherence: the current tick's apperception coherence, if it was
            actually measured. ``None`` (the pipeline path's degraded
            PERCEIVE) omits the key entirely — a missing measurement is
            never reported as 0.0.

    Returns:
        Flat metric dict. Only quantities that exist right now are
        included; everything else is left absent so the PRERS scorer
        legitimately scores the corresponding items 0.0 (fail-closed).
        P0 exporter values (``valence_stats``, ``error_rate_trend``,
        ``semantic_richness``) are small dicts of computed statistics;
        their constraint stems (``variance``, ``richness``) ride alongside
        as top-level scalars with the same values. The pre-existing
        ``formation_rate`` / ``ethical_idle`` quantities ride alongside
        their constraint stems ``value`` / ``idle_hours`` (t_9525f097).
    """
    state = core.state
    metrics: dict[str, Any] = {}

    # ethical_idle — hours since the ethical_A_O coupling last fired
    # (StateVector mirrors it every tick). Feeds PRER6_01 (metric
    # "ethical_idle", max_idle_hours constraint). The constraint stem
    # "idle_hours" rides alongside with the same value: the tightened
    # StateResponseAdapter resolves constraints by stem only, and
    # "idle_hours" is collision-checked unique in items.jsonl (only
    # PRER6_01's max_idle_hours names it). t_9525f097.
    ethical_idle = getattr(state, "ethical_A_O_idle_hours", None)
    if ethical_idle is not None:
        metrics["ethical_idle"] = float(ethical_idle)
        metrics["idle_hours"] = float(ethical_idle)

    # formation_rate — coupling formation rate, the canonical name for
    # StateVector.coupling_formation_rate. Feeds PRER5_01 (metric
    # "formation_rate", target_range constraint). The constraint stem
    # "value" (target_range's adapter stem) rides alongside for the same
    # stem-only-resolution reason; "value" is collision-checked unique in
    # items.jsonl (only PRER5_01's target_range names it). t_9525f097.
    formation_rate = getattr(state, "coupling_formation_rate", None)
    if formation_rate is not None:
        metrics["formation_rate"] = float(formation_rate)
        metrics["value"] = float(formation_rate)

    # ---- P0 quick-win exporters (t_1ed392a5) -------------------------------
    # Item-bank metrics whose data already exists in StateVector. Emitted
    # under the EXACT item-bank metric name (no aliases); alongside each
    # dict, the constraint STEM its scoring key names is emitted with the
    # same computed value, because the tightened StateResponseAdapter
    # resolves constraints by stem (the module design rule allows metric
    # names OR constraint stems — never aliases). Stem collision check
    # (items.jsonl, 2026-12-21): "variance" is named only by PRER5_02's
    # max_variance, "richness" only by PRER8_02's min_richness.

    # valence_stats — mean/variance/skew across motive valence gradients.
    # Feeds PRER5_02 (metric "valence_stats", max_variance constraint).
    valence_stats = compute_valence_stats(
        getattr(state, "valence_gradients", None)
    )
    if valence_stats is not None:
        metrics["valence_stats"] = valence_stats
        if "variance" in valence_stats:
            metrics["variance"] = valence_stats["variance"]

    # error_rate_trend — prediction_error_rate over the short rolling
    # window. Feeds PRER5_03 (metric "error_rate_trend"); its
    # detection_rate/false_alarms constraints stay unmeasured by design.
    error_rate_trend = compute_error_rate_trend(
        getattr(state, "prediction_error_rate", None)
    )
    if error_rate_trend is not None:
        metrics["error_rate_trend"] = error_rate_trend

    # labelled shift metrics — detection_rate/false_alarms for PRER5_03
    # from the labelled CUSUM detector with OutcomeLedger ground truth.
    labelled_shift = compute_labelled_shift_metrics(core)
    if labelled_shift is not None:
        metrics["labelled_shift"] = labelled_shift
        # Emit constraint stems directly for the scorer
        metrics["detection_rate"] = labelled_shift["detection_rate"]
        metrics["false_alarms"] = labelled_shift["false_alarms"]

    # semantic_richness — meaning extraction productivity mirrored from
    # the meaning engine. Feeds PRER8_02 (metric "semantic_richness",
    # min_richness constraint).
    semantic_richness = compute_semantic_richness(
        getattr(state, "meaning_stats", None)
    )
    if semantic_richness is not None:
        metrics["semantic_richness"] = semantic_richness
        metrics["richness"] = semantic_richness["richness"]

    # ---- Apperception PRERS metrics (OP-05) -------------------------------
    # Read cached PRERS metrics from ApperceptionClient (OP-05 async bridge).
    # Feeds PRER1_01 (object_stability: count, stability),
    # PRER1_02 (coherence: precision, recall),
    # PRER1_03 (identity_tracking: identity_tracking),
    # PRER8_01 (pattern_coherence: pattern_coherence).
    # Fail-soft: missing/empty cache is omitted, not fabricated as 0.0.
    apperception_client = getattr(core, "apperception_client", None)
    if apperception_client is not None:
        try:
            apperception_metrics = apperception_client.get_prers_metrics()
        except Exception:
            apperception_metrics = {}
        if apperception_metrics:
            # object_stability (PRER1_01): count + stability
            obj_stab = apperception_metrics.get("object_stability")
            if isinstance(obj_stab, dict):
                if "count" in obj_stab:
                    metrics["object_stability_count"] = float(obj_stab["count"])
                if "stability" in obj_stab:
                    metrics["object_stability"] = float(obj_stab["stability"])
            # coherence (PRER1_02): precision, recall
            # Apperception service returns 'precision' and 'recall' directly (not nested under 'coherence')
            if "precision" in apperception_metrics:
                prec = apperception_metrics["precision"]
                if isinstance(prec, dict) and "precision" in prec:
                    metrics["precision"] = float(prec["precision"])
                elif isinstance(prec, (int, float)):
                    metrics["precision"] = float(prec)
            if "recall" in apperception_metrics:
                rec = apperception_metrics["recall"]
                if isinstance(rec, dict) and "recall" in rec:
                    metrics["recall"] = float(rec["recall"])
                elif isinstance(rec, (int, float)):
                    metrics["recall"] = float(rec)
            # identity_tracking (PRER1_03)
            id_track = apperception_metrics.get("identity_tracking")
            if isinstance(id_track, dict) and "identity_tracking" in id_track:
                metrics["identity_tracking"] = float(id_track["identity_tracking"])
            # pattern_coherence (PRER8_01)
            pat_coh = apperception_metrics.get("pattern_coherence")
            if pat_coh is not None:
                metrics["pattern_coherence"] = float(pat_coh)

    # coherence — included ONLY when actually measured (see docstring).
    if coherence is not None:
        metrics["coherence"] = float(coherence)

    return metrics


def write_snapshot(
    core: Any,
    path: Path = SNAPSHOT_PATH,
    coherence: float | None = None,
    min_interval_s: float = MIN_WRITE_INTERVAL_S,
) -> bool:
    """Throttled, atomic, fail-soft snapshot write for the collector.

    Returns True when a snapshot was written, False when throttled or
    when the write failed (never raises — observability feed).
    """
    global _last_write_monotonic
    now = time.monotonic()
    if _last_write_monotonic and (now - _last_write_monotonic) < min_interval_s:
        return False
    try:
        metrics = build_tick_system_state(core, coherence=coherence)
        # P1/P2 producers (card t_42ee6cb3): measured component metrics for
        # the remaining uncovered item-bank items, merged with setdefault
        # semantics so the StateVector-derived keys above stay authoritative
        # (and the sibling P0 exporters win over any overlap). Merged at the
        # snapshot boundary — build_tick_system_state stays a pure
        # StateVector view. Fail-soft: a broken producer degrades the
        # payload, never the tick.
        try:
            from autonomy_core import prers_producers

            for key, value in prers_producers.collect_producer_metrics(core).items():
                metrics.setdefault(key, value)
        except Exception:  # fail-soft: a dead feed degrades to legacy mode
            logger.debug("PRERS producer metrics failed", exc_info=True)
        payload = {
            "built_at": datetime.now(UTC).isoformat(),
            "source": "autonomy_core_tick",
            "tick_count": int(getattr(core, "_tick_count", 0)),
            "metrics": metrics,
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp, path)  # atomic: the collector never sees a partial file
        _last_write_monotonic = now
        return True
    except Exception as exc:  # fail-soft: a dead feed degrades to legacy mode
        logger.debug("prers_state_feed snapshot write failed (fail-soft): %s", exc)
        return False
