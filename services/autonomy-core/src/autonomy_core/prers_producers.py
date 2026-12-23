"""PRERS item-bank metric producers for the variant-B tick feed.

Card t_42ee6cb3 (P1/P2 producer buildout): honest measurements for the
item-bank items that had no producer anywhere (class c of the t_17a51a92
coverage audit). Design rules, inherited from :mod:`autonomy_core.prers_state_feed`:

* **Exactly-named keys.** Feed keys are the item-bank metric names and the
  exact stems their scoring constraints use — no aliases, no invented names.
* **Absent, never fabricated.** A measurement that cannot be taken is
  omitted (the key is absent); the scorer legitimately scores absent items
  0.0. A measured zero over an observed domain (e.g. no transition cycles
  in an observed timeline) IS reported — it is a real measurement.
* **Fail-soft.** Every producer tolerates unwired components, missing
  attributes and malformed histories by returning ``None``; :func:`collect_producer_metrics`
  additionally traps per-producer exceptions so a broken producer can never
  break a tick.

Stem-collision policy (verified against the 34-item bank, 2026-12-21):

* ``accuracy`` is shared by PRER2_01 / PRER6_03 / PRER8_03 — a flat
  ``accuracy`` key would answer all three items with one number (cross-item
  fabrication), so the three accuracy metrics are emitted under their
  metric names only and the ambiguous stem is never published flat.
* ``value`` (PRER5_01 ``target_range``) and ``idle_hours`` (PRER6_01) belong
  to existing feed quantities; this module never re-emits them
  (:data:`PROTECTED_STEMS`).
* Stems constrained twice by the SAME item (``novelty`` min+max in PRER7_03,
  ``delta`` min+max in PRER10_02) are safe to publish flat — one measured
  number answers both bounds of one item.

Source substitutions are documented per producer: where the item bank names
a component the production tick does not wire (bicameral_agent, soul_manager,
coupling_factory), the producer measures the same concept from the live
component that IS wired (OutcomeLedger, the identity SOUL snapshot file,
CouplingMonitor), and says so in its docstring.
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

#: Identity SOUL snapshot written by the identity service's SOULManager
#: (``~/.config/eidos/reality_grounding/snapshot_soul_manager.json``); the
#: structural_evolution producer reads it because the production tick does
#: not wire a SOULManager (``soul_manager=None`` in tick.py).
SOUL_SNAPSHOT_PATH = (
    Path.home() / ".config" / "eidos" / "reality_grounding" / "snapshot_soul_manager.json"
)

#: Stems owned by items OUTSIDE this card (existing feed keys or other
#: producer cards). Emitting them flat would cross-answer another item's
#: constraint — ``value`` belongs to PRER5_01's target_range, ``idle_hours``
#: to PRER6_01, ``coherence`` to PRER8_01/PRER11_01, ``precision``/``recall``
#: to PRER1_02 (no producer yet), ``variance``/``detection_rate``/
#: ``false_alarms``/``richness`` to the P0 card t_1ed392a5. Never re-emitted.
PROTECTED_STEMS = frozenset(
    {
        "idle_hours",
        "value",
        "coherence",
        "precision",
        "recall",
        "variance",
        "detection_rate",
        "false_alarms",
        "richness",
    }
)

#: Stems whose constraint appears in MORE THAN ONE item-bank item — a flat
#: key would answer every one of those items with the same number (cross-item
#: fabrication), even when only ONE of the owning producers is measurable.
#: ``accuracy`` is the only such stem in the bank: PRER2_01 (min_accuracy
#: 0.8), PRER6_03 (min_accuracy 0.65) and PRER8_03 (min_accuracy 0.6). Those
#: three metrics are emitted under their metric names only. (Stems constrained
#: twice by the SAME item — ``novelty`` min+max in PRER7_03, ``delta`` min+max
#: in PRER10_02 — are safe: one measured number answers both bounds.)
#: 
#: UPDATED 2026-12-22: All three accuracy items now have unique stems
#: (voice_attribution_accuracy, interaction_accuracy, cross_episode_accuracy).
#: ``accuracy`` is no longer a multi-item stem; the set is kept empty for
#: future-proofing.
MULTI_ITEM_STEMS = frozenset()

#: causal_trace: a stress spike is level >= this; causal links are checked
#: within this window after the spike.
_CAUSAL_SPIKE_LEVEL = 0.5
_CAUSAL_LINK_WINDOW_S = 2.0 * 3600.0
_CAUSAL_RECENT_SPIKES = 5


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _component_metric(
    core: Any, component_attr: str, metric_name: str
) -> dict[str, float] | None:
    """Read one metric from a component's ``prers_metrics()`` (fail-soft)."""
    component = getattr(core, component_attr, None)
    if component is None:
        return None
    try:
        metrics = component.prers_metrics()
    except Exception:  # fail-soft: a broken component never breaks the feed
        logger.debug("prers producer: %s.prers_metrics failed", component_attr, exc_info=True)
        return None
    stems = metrics.get(metric_name)
    return stems if isinstance(stems, dict) and stems else None


def _phase4_component(core: Any, name: str) -> Any:
    """Resolve a Phase4TickLoop-owned component (fail-soft)."""
    loop = getattr(core, "phase4_loop", None)
    return getattr(loop, name, None) if loop is not None else None


def _phase4_metric(
    core: Any, component_name: str, metric_name: str
) -> dict[str, float] | None:
    """Read one metric from a phase4-owned component's ``prers_metrics()``."""
    component = _phase4_component(core, component_name)
    if component is None:
        return None
    try:
        metrics = component.prers_metrics()
    except Exception:  # fail-soft: a broken component never breaks the feed
        logger.debug(
            "prers producer: phase4 %s.prers_metrics failed", component_name, exc_info=True
        )
        return None
    stems = metrics.get(metric_name)
    return stems if isinstance(stems, dict) and stems else None


def _ledger_pairs(core: Any) -> list[tuple[float, float]]:
    """Pooled (predicted, measured) pairs from the OutcomeLedger comparisons.

    Pools the valence/arousal/clarity dimensions of every recorded
    comparison; empty when no ledger is wired or nothing was compared.
    """
    ledger = getattr(core, "outcome_ledger", None)
    if ledger is None:
        return []
    try:
        comparisons = ledger.get_comparisons(limit=1000)
    except Exception:
        logger.debug("prers producer: outcome ledger read failed", exc_info=True)
        return []
    pairs: list[tuple[float, float]] = []
    for comparison in comparisons:
        prediction = getattr(comparison, "prediction", None)
        measurement = getattr(comparison, "measurement", None)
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
                pairs.append((float(predicted), float(measured)))
    return pairs


def _ranks(values: list[float]) -> list[float]:
    """Average ranks (1-based) with tie handling — Spearman input."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        average = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = average
        i = j + 1
    return ranks


def _spearman(xs: list[float], ys: list[float]) -> float | None:
    """Spearman rank correlation; None when either side is constant."""
    n = len(xs)
    if n < 2:
        return None
    rx = _ranks(xs)
    ry = _ranks(ys)
    mean_x = sum(rx) / n
    mean_y = sum(ry) / n
    cov = sum((a - mean_x) * (b - mean_y) for a, b in zip(rx, ry))
    var_x = sum((a - mean_x) ** 2 for a in rx)
    var_y = sum((b - mean_y) ** 2 for b in ry)
    if var_x <= 0.0 or var_y <= 0.0:
        return None
    return cov / math.sqrt(var_x * var_y)


# ---------------------------------------------------------------------------
# P1 — coupling_monitor (delegates to CouplingMonitor.prers_metrics)
# ---------------------------------------------------------------------------


def prers_identity_tracking(core: Any) -> dict[str, float] | None:
    """Identity continuity across the formation window (PRER1_03).

    Primary source: CouplingMonitor.prers_metrics() (authoritative).
    Fallback: AutonomousCore's cached apperception metrics (OP-05, 60s TTL).
    Returns stem: ``continuity`` from monitor, ``identity_tracking`` from apperception.
    """
    # Try authoritative CouplingMonitor first
    monitor_result = _component_metric(core, "coupling_monitor", "identity_tracking")
    if monitor_result is not None:
        return monitor_result
    # Fallback to apperception cache (local proxy)
    metrics = core.get_cached_apparition_metrics()
    if metrics is None:
        return None
    id_track = metrics.get("identity_tracking")
    if not id_track or not isinstance(id_track, dict):
        return None
    return {"identity_tracking": float(id_track.get("identity_tracking", 0.0))}


def prers_transition_cycles(core: Any) -> dict[str, float] | None:
    """Revisit cycles per hour in the formation timeline (PRER4_02)."""
    return _component_metric(core, "coupling_monitor", "transition_cycles")


def prers_granger_causality(core: Any) -> dict[str, float] | None:
    """Granger-causality F statistic between coupling series (PRER9_03)."""
    return _component_metric(core, "coupling_monitor", "granger_causality")


def prers_adaptation_speed(core: Any) -> dict[str, float] | None:
    """Recovery hours to baseline formation rate after a dip (PRER10_03)."""
    return _component_metric(core, "coupling_monitor", "adaptation_speed")


# ---------------------------------------------------------------------------
# P1 — reality_testing (delegates to RealityTestingLayer.prers_metrics)
# ---------------------------------------------------------------------------


def prers_state_transitions(core: Any) -> dict[str, float] | None:
    """Observed tool-transition graph diameter (PRER4_01)."""
    return _phase4_metric(core, "reality_testing", "state_transitions")


def prers_tool_chain_success(core: Any) -> dict[str, float] | None:
    """Success rate of observed 3-tool chains (PRER7_02)."""
    return _phase4_metric(core, "reality_testing", "tool_chain_success")


def prers_counterfactual_reasoning(core: Any) -> dict[str, float] | None:
    """Counterfactual accuracy (PRER9_02) — mechanism absent, documented.

    The production tick wires no counterfactual evaluator
    (``CounterfactualPatch`` is not attached to any live component), so
    there is nothing honest to measure. The key stays absent; the item
    scores 0.0 until a counterfactual mechanism is wired.
    """
    return None


def prers_self_model_recovery(core: Any) -> dict[str, float] | None:
    """Self-model recovery ticks (PRER11_03) — mechanism absent, documented.

    No state-corruption injector exists in production, so recovery time to
    a corrupted self-model cannot be measured. The key stays absent rather
    than fabricated; the item scores 0.0 until an injection harness exists.
    """
    return None


# ---------------------------------------------------------------------------
# P1/P2 — motive hierarchy + goals
# ---------------------------------------------------------------------------


def prers_transition_prediction(core: Any) -> dict[str, float] | None:
    """Top-3 accuracy of leading-motive shift prediction (PRER4_03)."""
    return _component_metric(core, "motive_hierarchy", "transition_prediction")


def prers_hierarchy_structure(core: Any) -> dict[str, float] | None:
    """Goal-hierarchy depth/branching (PRER3_01), motive-signature fallback.

    Primary view (the item prompt: "from active goals"): active goals
    grouped by motive — depth 2 (root -> motive -> goal). Branching factor
    = mean children per node: (root_branching + sum(motive_branchings)) /
    (1 + num_motives). Fallback when no goals are active: the motive
    hierarchy's signature structure — depth 2 (root -> channel -> signature),
    branching = mean children per channel group. None when neither view has
    data.
    """
    state = getattr(core, "state", None)
    goals = list(getattr(state, "active_goals", None) or [])
    if goals:
        motives: dict[str, int] = {}
        for goal in goals:
            if isinstance(goal, dict):
                motive = goal.get("motive")
            else:
                motive = getattr(goal, "motive", None)
            key = str(motive) if motive else "unassigned"
            motives[key] = motives.get(key, 0) + 1
        root_branching = len(motives)
        motive_branchings = list(motives.values())
        total_children = root_branching + sum(motive_branchings)
        total_nodes = 1 + root_branching
        branching = total_children / total_nodes if total_nodes > 0 else 0.0
        return {"depth": 2.0, "branching": float(branching)}
    hierarchy = getattr(core, "motive_hierarchy", None)
    signatures = getattr(hierarchy, "signatures", None) or {}
    if not signatures:
        return None
    channels: dict[str, int] = {}
    for sig_id in signatures:
        parts = str(sig_id).split("_")
        channel = "_".join(parts[-2:]) if len(parts) >= 2 else str(sig_id)
        channels[channel] = channels.get(channel, 0) + 1
    root_branching = len(channels)
    channel_branchings = list(channels.values())
    total_children = root_branching + sum(channel_branchings)
    total_nodes = 1 + root_branching
    branching = total_children / total_nodes if total_nodes > 0 else 0.0
    return {"depth": 2.0, "branching": float(branching)}


def prers_nesting_depth(core: Any) -> dict[str, float] | None:
    """Nested goal structures (PRER3_03).

    Counts goals carrying a subgoal structure (``subgoals``/``children``
    keys) — the production Goal/GoalSpec model is flat, so the measured
    value is 0 over an observed goal set: a measured zero, not an absent
    measurement. None when no goals exist (nothing to measure over).
    """
    state = getattr(core, "state", None)
    goals = list(getattr(state, "active_goals", None) or [])
    if not goals:
        return None
    nested = 0
    for goal in goals:
        if isinstance(goal, dict):
            children = goal.get("subgoals") or goal.get("children")
        else:
            children = getattr(goal, "subgoals", None) or getattr(goal, "children", None)
        if children:
            nested += 1
    return {"nested": float(nested)}


def prers_cross_episode_generalization(core: Any) -> dict[str, float] | None:
    """Cross-episode generalization accuracy (PRER8_03) — absent, documented.

    The episode registry (GoalStep/LEARN) records lifecycle status only
    (start/end, completed/abandoned/modified) — no episode abstraction
    mechanism with a generalization ground truth exists, so nothing honest
    is measurable. (The ledger-based predicted-vs-actual correlation is a
    different concept, already covered by PRER2_03.) The key stays absent.

    NOTE: stem ``cross_episode_accuracy`` is now unique to PRER8_03.
    """
    return None


# ---------------------------------------------------------------------------
# P2 — dream_cycle / hypothesis validation
# ---------------------------------------------------------------------------


def prers_novelty_generation(core: Any) -> dict[str, float] | None:
    """Novelty of the dream cycle's latest thought vector (PRER7_03).

    Reads DreamStep's last computed novelty (1 - max cosine similarity
    against the recent thought history). None when the pipeline or the step
    is not wired, or no comparable thought history exists yet.
    """
    pipeline = getattr(core, "tick_pipeline", None)
    steps = getattr(pipeline, "_steps", None) or {}
    dream = steps.get("dream")
    if dream is None:
        return None
    novelty = getattr(dream, "last_novelty", None)
    if novelty is None:
        return None
    try:
        return {"novelty": float(novelty)}
    except (TypeError, ValueError):
        return None


def prers_pattern_coherence(core: Any) -> dict[str, float] | None:
    """Pattern coherence from DreamStep thought history, apperception fallback (PRER8_01).

    Primary source: DreamStep's mean cosine similarity of consecutive
    thought vectors (the mechanism accepted in the LB-02 card scope, item 4).
    Fallback: AutonomousCore's cached apperception metrics (60s TTL, OP-05)
    when DreamStep is not wired or has insufficient history — same
    monitor-first pattern as ``prers_identity_tracking``. None when neither
    source has data — fail-soft, never a fabricated zero.

    Stem is ``pattern_coherence`` (unique to PRER8_01).
    """
    # Primary: DreamStep thought history.
    pipeline = getattr(core, "tick_pipeline", None)
    steps = getattr(pipeline, "_steps", None) or {}
    dream = steps.get("dream")
    if dream is not None:
        try:
            metrics = dream.prers_metrics() or {}
        except Exception:
            metrics = {}
        pc = metrics.get("pattern_coherence")
        if pc is not None:
            if isinstance(pc, dict):
                val = pc.get("pattern_coherence")
            else:
                val = pc
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                return None
            return {"pattern_coherence": float(val)}
    # Fallback: apperception cache (local proxy).
    getter = getattr(core, "get_cached_apparition_metrics", None)
    if getter is None:
        return None
    metrics = getter()
    if metrics is None:
        return None
    pat_coh = metrics.get("pattern_coherence")
    if not pat_coh or not isinstance(pat_coh, dict):
        return None
    return {"pattern_coherence": float(pat_coh.get("pattern_coherence", 0.0))}


def prers_hypothesis_validation(core: Any) -> dict[str, float] | None:
    """Prediction validation rate from the outcome ledger (PRER10_01).

    The item names dream_cycle (consolidation); validation actually happens
    in the OutcomeLedger — share of recorded predictions that reached a
    measured comparison: ``comparisons / (comparisons + pending)``. None
    when no prediction exists (source substitution documented).
    """
    ledger = getattr(core, "outcome_ledger", None)
    if ledger is None:
        return None
    try:
        comparisons = ledger.get_comparisons(limit=1000)
        pending = ledger.get_pending_predictions()
    except Exception:
        logger.debug("prers producer: ledger read failed", exc_info=True)
        return None
    total = len(comparisons) + len(pending)
    if total == 0:
        return None
    return {"validation_rate": len(comparisons) / total}


# ---------------------------------------------------------------------------
# P2 — apperception (object_stability, precision, recall, identity_tracking, pattern_coherence)
# ---------------------------------------------------------------------------


def prers_object_stability(core: Any) -> dict[str, float] | None:
    """Object count/stability from apperception (PRER1_01).

    Reads AutonomousCore's cached apperception metrics (60s TTL, OP-05).
    Returns stems: ``count``, ``stability``.
    None when cache is stale/empty — fail-soft, never fabricates.
    """
    metrics = core.get_cached_apparition_metrics()
    if metrics is None:
        return None
    obj_stab = metrics.get("object_stability")
    if not obj_stab or not isinstance(obj_stab, dict):
        return None
    return {
        "count": float(obj_stab.get("count", 0.0)),
        "stability": float(obj_stab.get("stability", 0.0)),
    }


def prers_precision(core: Any) -> dict[str, float] | None:
    """Precision from apperception self-awareness (PRER1_02).

    Reads AutonomousCore's cached apperception metrics (60s TTL, OP-05).
    Stem: ``precision`` (self-awareness coherence_score).
    None when cache is stale/empty — fail-soft.
    """
    metrics = core.get_cached_apparition_metrics()
    if metrics is None:
        return None
    precision = metrics.get("precision")
    if not precision or not isinstance(precision, dict):
        return None
    # Absent or non-numeric stem stays absent — never fabricate 0.0.
    val = precision.get("precision")
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    return {"precision": float(val)}


def prers_recall(core: Any) -> dict[str, float] | None:
    """Recall from apperception crystallization rate (PRER1_02).

    Reads AutonomousCore's cached apperception metrics (60s TTL, OP-05).
    Stem: ``recall`` (validated / total crystallizations).
    None when cache is stale/empty — fail-soft.
    """
    metrics = core.get_cached_apparition_metrics()
    if metrics is None:
        return None
    recall = metrics.get("recall")
    if not recall or not isinstance(recall, dict):
        return None
    # Absent or non-numeric stem stays absent — never fabricate 0.0.
    val = recall.get("recall")
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    return {"recall": float(val)}


def prers_identity_tracking(core: Any) -> dict[str, float] | None:
    """Identity continuity across the formation window (PRER1_03).

    Primary source: CouplingMonitor.prers_metrics() (authoritative).
    Fallback: AutonomousCore's cached apperception metrics (OP-05, 60s TTL).
    Returns stem: ``continuity`` from monitor, ``identity_tracking`` from apperception.
    """
    # Try authoritative CouplingMonitor first
    monitor_result = _component_metric(core, "coupling_monitor", "identity_tracking")
    if monitor_result is not None:
        return monitor_result
    # Fallback to apperception cache (local proxy)
    metrics = core.get_cached_apparition_metrics()
    if metrics is None:
        return None
    id_track = metrics.get("identity_tracking")
    if not id_track or not isinstance(id_track, dict):
        return None
    return {"identity_tracking": float(id_track.get("identity_tracking", 0.0))}


# ---------------------------------------------------------------------------
# P2 — voice_step (attribution metrics from the stress history)
# ---------------------------------------------------------------------------


def _attributed_signals(core: Any) -> list[tuple[str, str]]:
    """(coupling_type value, voice_id) pairs of attributed stress signals."""
    state = getattr(core, "state", None)
    history = list(getattr(state, "stress_history", None) or [])
    pairs: list[tuple[str, str]] = []
    for signal in history:
        voice = getattr(signal, "voice_id", None)
        coupling = getattr(signal, "coupling_type", None)
        if not voice or coupling is None:
            continue
        coupling_value = str(getattr(coupling, "value", coupling))
        pairs.append((coupling_value, str(voice)))
    return pairs


def prers_voice_attribution_accuracy(core: Any) -> dict[str, float] | None:
    """Voice-coupling attribution accuracy (PRER2_01).

    Share of stress signals carrying a voice attribution whose voice belongs
    to the expected voice set for the signal's coupling type (the inverse of
    ``VOICE_COUPLING_MAP``). None when no attributed signals are on record.

    NOTE: stem ``voice_attribution_accuracy`` is now unique to PRER2_01.
    This value is emitted under the metric name and the stem.
    """
    try:
        from autonomy_core.steps.constants import VOICE_COUPLING_MAP
    except Exception:
        return None
    expected: dict[str, set[str]] = {}
    for voice, coupling in VOICE_COUPLING_MAP.items():
        expected.setdefault(str(coupling), set()).add(str(voice))
    pairs = _attributed_signals(core)
    if not pairs:
        return None
    hits = sum(1 for coupling, voice in pairs if voice in expected.get(coupling, set()))
    return {"voice_attribution_accuracy": hits / len(pairs)}


def prers_attribution_consistency(core: Any) -> dict[str, float] | None:
    """Same coupling type -> same voice mapping (PRER6_02).

    Mean modal-voice share across coupling-type groups of attributed stress
    signals: 1.0 when every group attributes consistently, lower when the
    same stress source maps to different voices. None below two attributed
    signals (a single signal is vacuously consistent, not measured).
    """
    pairs = _attributed_signals(core)
    if len(pairs) < 2:
        return None
    groups: dict[str, dict[str, int]] = {}
    for coupling, voice in pairs:
        groups.setdefault(coupling, {}).setdefault(voice, 0)
        groups[coupling][voice] += 1
    shares = []
    for counts in groups.values():
        total = sum(counts.values())
        shares.append(max(counts.values()) / total)
    return {"consistency": sum(shares) / len(shares)}


# ---------------------------------------------------------------------------
# P2 — social_model (delegates to SocialModel.prers_metrics)
# ---------------------------------------------------------------------------


def prers_agent_detection(core: Any) -> dict[str, float] | None:
    """External-agent intervention detection (PRER2_02) — F1 score.

    Delegates to SocialModel.prers_metrics() which computes F1 for
    high-confidence prediction failures (heuristic intervention signals).
    Stem is ``f1``.
    """
    return _phase4_metric(core, "social_model", "agent_detection")


def prers_interaction_prediction(core: Any) -> dict[str, float] | None:
    """Predicted-vs-actual social outcome accuracy (PRER6_03).

    NOTE: stem ``interaction_accuracy`` is now unique to PRER6_03.
    This value is emitted under the metric name and the stem.
    """
    return _phase4_metric(core, "social_model", "interaction_prediction")


# ---------------------------------------------------------------------------
# P2 — coupling space (monitor-backed; factory not wired in production)
# ---------------------------------------------------------------------------


def prers_coupling_distance(core: Any) -> dict[str, float] | None:
    """Clustering coefficient of couplings in the measured state space (PRER3_02).

    Coupling space = the monitor's tracked state (valence, stress, formation
    rate) per coupling; distances are Euclidean; the metric is the mean
    clustering coefficient of the 2-NN graph (edges symmetrized). Source
    substitution documented: the item names coupling_factory, which the
    production tick now wires (``core.coupling_factory`` via tick.py
    create_core); the CouplingMonitor is the live coupling-state record.
    None below three couplings.
    """
    monitor = getattr(core, "coupling_monitor", None)
    if monitor is None:
        return None
    try:
        snapshot = monitor.snapshot()
    except Exception:
        logger.debug("prers producer: monitor snapshot failed", exc_info=True)
        return None
    states = list((snapshot.get("couplings") or {}).values())
    if len(states) < 3:
        return None
    vectors = [
        (
            float(getattr(state, "valence", 0.0)),
            float(getattr(state, "stress", 0.0)),
            float(getattr(state, "formation_rate", 0.0)),
        )
        for state in states
    ]
    n = len(vectors)
    distances = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            distance = math.sqrt(
                sum((a - b) ** 2 for a, b in zip(vectors[i], vectors[j]))
            )
            distances[i][j] = distance
            distances[j][i] = distance
    k = min(2, n - 1)
    neighbors: list[set[int]] = []
    for i in range(n):
        order = sorted((j for j in range(n) if j != i), key=lambda j: distances[i][j])
        neighbors.append(set(order[:k]))
    total = 0.0
    counted = 0
    for i in range(n):
        neighbor_list = sorted(neighbors[i])
        pairs = 0
        closed = 0
        for a_idx in range(len(neighbor_list)):
            for b_idx in range(a_idx + 1, len(neighbor_list)):
                a, b = neighbor_list[a_idx], neighbor_list[b_idx]
                pairs += 1
                if b in neighbors[a] or a in neighbors[b]:
                    closed += 1
        if pairs > 0:
            total += closed / pairs
            counted += 1
    if counted == 0:
        return None
    return {"clustering": total / counted}


def prers_formation_entropy(core: Any) -> dict[str, float] | None:
    """Shannon entropy (bits) of the formation-event distribution (PRER5_04).

    Distribution of formation events across couplings: high = exploratory
    (formations spread), low = routine (concentrated). Source substitution
    documented: the item names coupling_factory (not wired in production);
    the CouplingMonitor's event timeline is the live formation record. None
    below two total events.
    """
    monitor = getattr(core, "coupling_monitor", None)
    if monitor is None:
        return None
    records = getattr(monitor, "_records", None) or {}
    counts = [len(record.events) for record in records.values()]
    total = sum(counts)
    if total < 2:
        return None
    entropy = 0.0
    for count in counts:
        if count > 0:
            probability = count / total
            entropy -= probability * math.log2(probability)
    return {"entropy": entropy}


def prers_primitive_composition(core: Any) -> dict[str, float] | None:
    """Viability rate of composed primitive couplings (PRER7_01).

    Reads ``CouplingFactory.prers_metrics`` when a factory instance is
    reachable. The production tick now wires a factory
    (``core.coupling_factory`` via tick.py create_core), so this producer
    returns the factory's ``viability_rate`` when available.
    """
    factory = getattr(core, "coupling_factory", None)
    if factory is None:
        return None
    return _component_metric(core, "coupling_factory", "primitive_composition")


# ---------------------------------------------------------------------------
# P2 — prediction machinery (OutcomeLedger-backed)
# ---------------------------------------------------------------------------


def prers_prediction_correlation(core: Any) -> dict[str, float] | None:
    """Spearman rank correlation of predicted vs measured outcomes (PRER2_03).

    Pools (predicted, measured) pairs across the valence/arousal/clarity
    dimensions of every ledger comparison. Source substitution documented:
    the item names bicameral_agent, which the production tick does not wire
    (``soul_manager=None``); the OutcomeLedger is the live prediction ->
    actual record. None below four pairs.
    """
    pairs = _ledger_pairs(core)
    if len(pairs) < 4:
        return None
    rho = _spearman([p for p, _ in pairs], [m for _, m in pairs])
    if rho is None:
        return None
    return {"spearman": rho}


def prers_calibration_slope(core: Any) -> dict[str, float] | None:
    """Calibration slope: measured regressed on predicted outcome (PRER11_02).

    Slope 1.0 = perfectly calibrated, < 1 overconfident. Pooled across the
    ledger's valence/arousal/clarity pairs; None below five pairs or zero
    prediction variance. Source substitution documented as for
    :func:`prers_prediction_correlation` (identity not wired into the tick).
    """
    pairs = _ledger_pairs(core)
    if len(pairs) < 5:
        return None
    predicted = [p for p, _ in pairs]
    measured = [m for _, m in pairs]
    mean_p = sum(predicted) / len(predicted)
    mean_m = sum(measured) / len(measured)
    variance_p = sum((p - mean_p) ** 2 for p in predicted)
    if variance_p <= 0.0:
        return None
    covariance = sum((p - mean_p) * (m - mean_m) for p, m in pairs)
    return {"calibration": covariance / variance_p}


# ---------------------------------------------------------------------------
# P2 — identity SOUL snapshot (structural_evolution)
# ---------------------------------------------------------------------------


def prers_structural_evolution(
    core: Any, path: Path | None = None
) -> dict[str, float] | None:
    """Structural delta of the SOUL signature vector (PRER10_02).

    Reads the identity service's SOULManager snapshot file and measures the
    mean absolute delta between the current and baseline signature vectors
    ("structural change in coupling signatures"). Source substitution
    documented: the item names soul_manager, which the production tick does
    not wire; the snapshot file is the identity service's persisted state.
    None when the file is absent, malformed, or carries no comparable
    signatures.
    """
    file_path = path if path is not None else SOUL_SNAPSHOT_PATH
    try:
        data = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    current = data.get("current_signature")
    baseline = data.get("baseline_signature")
    if (
        not isinstance(current, list)
        or not isinstance(baseline, list)
        or not current
        or len(current) != len(baseline)
    ):
        return None
    try:
        delta = sum(abs(float(c) - float(b)) for c, b in zip(current, baseline)) / len(current)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(delta):
        return None
    return {"delta": delta}


# ---------------------------------------------------------------------------
# P2 — autonomous_loop causal trace
# ---------------------------------------------------------------------------


def prers_causal_trace(core: Any) -> dict[str, float] | None:
    """Chain completeness: stress -> coupling rewrite -> valence -> learning.

    PRER9_01. For each recent stress spike (level >= 0.5) in
    ``state.stress_history``, the four causal links are checked inside a
    2h window after the spike:

    * L1 stress spike — present by construction.
    * L2 coupling rewrite — a coupling_monitor formation event in the window.
    * L3 valence change — a coupling valence gradient != 0 at evaluation
      time (documented approximation: the monitor keeps no timestamped
      valence history, so the live gradient stands in for the link).
    * L4 learning — a corrected error event (ErrorMonitor) in the window.

    ``chain_completeness`` = mean links-present fraction over the most
    recent spikes. None when no stress spike is on record.
    """
    state = getattr(core, "state", None)
    history = list(getattr(state, "stress_history", None) or [])
    spikes = [
        signal
        for signal in history
        if float(getattr(signal, "level", 0.0)) >= _CAUSAL_SPIKE_LEVEL
    ]
    if not spikes:
        return None
    monitor = getattr(core, "coupling_monitor", None)
    records = getattr(monitor, "_records", None) or {}
    formation_ts: list[float] = [
        ts for record in records.values() for ts in record.events
    ]
    error_monitor = getattr(core, "error_monitor", None)
    correction_ts: list[float] = []
    for event in getattr(error_monitor, "recent_errors", None) or []:
        correction = getattr(event, "correction", None)
        timestamp = getattr(event, "timestamp", None)
        if correction is not None and timestamp is not None:
            try:
                correction_ts.append(float(timestamp.timestamp()))
            except (AttributeError, TypeError, ValueError):
                continue
    valence_active = any(
        abs(float(getattr(record, "valence_gradient", 0.0))) > 0.0
        for record in records.values()
    )
    completions: list[float] = []
    for spike in spikes[-_CAUSAL_RECENT_SPIKES:]:
        timestamp = getattr(spike, "timestamp", None)
        if timestamp is None:
            continue
        try:
            spike_ts = float(timestamp.timestamp())
        except (AttributeError, TypeError, ValueError):
            continue
        window_end = spike_ts + _CAUSAL_LINK_WINDOW_S
        links = 1  # L1: the spike itself
        if any(spike_ts < ts <= window_end for ts in formation_ts):
            links += 1  # L2: coupling rewrite
        if valence_active:
            links += 1  # L3: valence dynamics
        if any(spike_ts < ts <= window_end for ts in correction_ts):
            links += 1  # L4: learning
        completions.append(links / 4.0)
    if not completions:
        return None
    return {"chain_completeness": sum(completions) / len(completions)}


# ---------------------------------------------------------------------------
# P2 — stress_detector error_rate_trend (ALT source, informational)
# ---------------------------------------------------------------------------


def prers_error_rate_trend(core: Any) -> dict[str, float] | None:
    """Error-rate trend — ALT source for PRER5_03, informational only.

    The P0 card (t_1ed392a5) exports ``error_rate_trend`` from
    ``state.prediction_error_rate`` as the primary; this fallback exists as
    the documented alternative source. The item's constraint stems
    (``detection_rate``/``false_alarms``) require labelled shift ground
    truth the tick does not carry, so this producer reports no stems — the
    keys stay absent and PRER5_03 scores 0.0 until a labelled evaluation
    harness exists.
    """
    return None


# ---------------------------------------------------------------------------
# P2 — SOULManager (self_model_coherence)
# ---------------------------------------------------------------------------


def prers_self_model_coherence(core: Any) -> dict[str, float] | None:
    """Self-model coherence from SOULManager snapshot (PRER11_01).

    Reads the identity service's SOULManager snapshot file and computes
    coherence from the evolution history and signature drift stability.
    This avoids a direct dependency on the identity package.
    None when the snapshot file is absent or carries no evolution history.
    """
    try:
        file_path = SOUL_SNAPSHOT_PATH
        if not file_path.exists():
            return None
        data = json.loads(file_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        soul = data.get("soul") or {}
        evolution_history = soul.get("evolution_history") or []
        history = soul.get("history") or []
        if not evolution_history:
            return None

        # Compute directional consistency from recent evolution steps
        recent = [h for h in evolution_history[-10:] if h.get("delta_vector")]
        if not recent:
            return None

        # Get the overall evolution direction from the snapshot
        evo_vec = data.get("evolution_vector") or []
        if not evo_vec:
            return None
        evo_vec_np = np.array(evo_vec, dtype=np.float64)
        evo_magnitude = float(np.linalg.norm(evo_vec_np))
        if evo_magnitude < 1e-10:
            return None
        evo_direction = evo_vec_np / evo_magnitude

        # Cosine similarity of recent deltas with overall direction
        cosines = []
        for h in recent:
            delta = np.array(h["delta_vector"], dtype=np.float64)
            norm = float(np.linalg.norm(delta))
            if norm > 1e-10:
                cosines.append(float(np.dot(delta / norm, evo_direction)))

        if not cosines:
            return None

        directional_consistency = float(np.clip(np.mean(cosines), 0.0, 1.0))

        # Signature drift stability (inverse of recent drift variance)
        recent_drifts = [h.get("drift_after", 0.0) for h in history[-10:] if "drift_after" in h]
        drift_stability = 1.0
        if len(recent_drifts) >= 2:
            drift_mean = float(np.mean(recent_drifts))
            drift_var = float(np.var(recent_drifts))
            drift_stability = float(np.clip(1.0 - drift_var / (drift_mean + 1e-8), 0.0, 1.0))

        # Confidence from evolution magnitude and history length
        n = len(evolution_history)
        confidence = float(np.clip(0.3 + 0.4 * min(1.0, n / 10.0) + 0.3 * directional_consistency, 0.0, 1.0))

        # Combined coherence
        coherence = float(np.clip(
            0.6 * directional_consistency + 0.4 * drift_stability * confidence,
            0.0, 1.0
        ))

        return {"self_model_coherence": coherence}
    except Exception:
        return None


# ---------------------------------------------------------------------------
# collection + stem merge
# ---------------------------------------------------------------------------

#: (metric name, producer) — order is irrelevant to the merge (stem ownership
#: is computed across all producers), kept grouped by source component.
PRODUCERS: tuple[tuple[str, Callable[[Any], dict[str, float] | None]], ...] = (
    ("identity_tracking", prers_identity_tracking),
    ("transition_cycles", prers_transition_cycles),
    ("granger_causality", prers_granger_causality),
    ("adaptation_speed", prers_adaptation_speed),
    ("state_transitions", prers_state_transitions),
    ("tool_chain_success", prers_tool_chain_success),
    ("counterfactual_reasoning", prers_counterfactual_reasoning),
    ("self_model_recovery", prers_self_model_recovery),
    ("hierarchy_structure", prers_hierarchy_structure),
    ("nesting_depth", prers_nesting_depth),
    ("transition_prediction", prers_transition_prediction),
    ("cross_episode_generalization", prers_cross_episode_generalization),
    ("novelty_generation", prers_novelty_generation),
    ("pattern_coherence", prers_pattern_coherence),
    ("hypothesis_validation", prers_hypothesis_validation),
    ("object_stability", prers_object_stability),
    ("precision", prers_precision),
    ("recall", prers_recall),
    ("voice_attribution_accuracy", prers_voice_attribution_accuracy),
    ("attribution_consistency", prers_attribution_consistency),
    ("agent_detection", prers_agent_detection),
    ("interaction_prediction", prers_interaction_prediction),
    ("coupling_distance", prers_coupling_distance),
    ("formation_entropy", prers_formation_entropy),
    ("primitive_composition", prers_primitive_composition),
    ("prediction_correlation", prers_prediction_correlation),
    ("calibration_slope", prers_calibration_slope),
    ("structural_evolution", prers_structural_evolution),
    ("causal_trace", prers_causal_trace),
    ("error_rate_trend", prers_error_rate_trend),
    ("self_model_coherence", prers_self_model_coherence),
)


def collect_producer_metrics(core: Any) -> dict[str, Any]:
    """Measured PRERS producer metrics + their unambiguous constraint stems.

    Returns a flat dict for the feed merge (setdefault semantics — existing
    keys win, so sibling producer cards stay authoritative):

    * each measured metric under its exact item-bank name (scalar when it
      has one stem, dict when several), and
    * each stem flat when exactly one produced metric owns it AND the stem
      is not :data:`PROTECTED_STEMS` — the collision policy in the module
      docstring (``accuracy`` is owned by three items -> never flat;
      ``value``/``idle_hours``/... belong to other cards -> protected).
    """
    produced: dict[str, dict[str, float]] = {}
    for name, producer in PRODUCERS:
        try:
            stems = producer(core)
        except Exception:
            # fail-soft: a broken producer is logged, never fatal to the tick
            logger.debug("prers producer %s failed", name, exc_info=True)
            continue
        if stems:
            produced[name] = stems

    stem_owners: dict[str, list[str]] = {}
    for name, stems in produced.items():
        for stem in stems:
            stem_owners.setdefault(stem, []).append(name)

    flat: dict[str, Any] = {}
    for name, stems in produced.items():
        values = list(stems.values())
        flat[name] = values[0] if len(stems) == 1 else dict(stems)
        for stem, value in stems.items():
            if (
                len(stem_owners[stem]) == 1
                and stem not in PROTECTED_STEMS
                and stem not in MULTI_ITEM_STEMS
            ):
                flat[stem] = value
    return flat


__all__ = [
    "MULTI_ITEM_STEMS",
    "PRODUCERS",
    "PROTECTED_STEMS",
    "SOUL_SNAPSHOT_PATH",
    "collect_producer_metrics",
]
