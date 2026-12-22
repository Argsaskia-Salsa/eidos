"""P1/P2 PRERS producers — card t_42ee6cb3.

Covers the honest producers for the 28 previously-uncovered item-bank
items: component-level metric methods (CouplingMonitor, RealityTestingLayer,
MotiveHierarchy, CouplingFactory, SocialModel, DreamStep), the producer
module (:mod:`autonomy_core.prers_producers`) including the stem-collision
policy, and the snapshot-boundary merge in :func:`write_snapshot`.

Design promises under test: absent measurements stay absent (never a
fabricated zero), measured zeros over observed domains ARE reported, the
multi-item ``accuracy`` stem is never published flat, protected stems
(other cards' items) are never re-emitted, and every producer is fail-soft.
"""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from eidos_shared.types import IntentType

from autonomy_core import prers_state_feed as feed
from autonomy_core.coupling_factory import CouplingFactory
from autonomy_core.coupling_monitor import CouplingMonitor
from autonomy_core.motive import MotiveHierarchy
from autonomy_core.prers_producers import (
    collect_producer_metrics,
    prers_agent_detection,
    prers_attribution_consistency,
    prers_calibration_slope,
    prers_causal_trace,
    prers_counterfactual_reasoning,
    prers_coupling_distance,
    prers_cross_episode_generalization,
    prers_error_rate_trend,
    prers_formation_entropy,
    prers_hierarchy_structure,
    prers_hypothesis_validation,
    prers_identity_tracking,
    prers_nesting_depth,
    prers_novelty_generation,
    prers_object_stability,
    prers_pattern_coherence,
    prers_precision,
    prers_recall,
    prers_prediction_correlation,
    prers_self_model_recovery,
    prers_structural_evolution,
    prers_voice_attribution_accuracy,
)
from autonomy_core.reality_testing import RealityTestingLayer
from autonomy_core.social_model import SocialModel
from autonomy_core.steps.dream_step import DreamResult, DreamStep

HOUR = 3600.0


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _empty_core() -> SimpleNamespace:
    """A bare core with no wired components — every producer must stay absent."""
    core = SimpleNamespace(state=SimpleNamespace())
    core.get_cached_apparition_metrics = lambda: None
    return core


@pytest.fixture(autouse=True)
def _isolate_soul_snapshot(tmp_path, monkeypatch):
    """Keep the structural_evolution producer hermetic in tests."""
    monkeypatch.setattr(
        "autonomy_core.prers_producers.SOUL_SNAPSHOT_PATH",
        tmp_path / "absent-soul-snapshot.json",
    )


def _monitor(window_hours: float = 24.0) -> CouplingMonitor:
    return CouplingMonitor(config=None, window_hours=window_hours, clock=lambda: 0.0)


def _reality_layer() -> RealityTestingLayer:
    return RealityTestingLayer(alpha=0.1, state_dir=None)


def _sig(coupling: str, voice: str | None) -> SimpleNamespace:
    return SimpleNamespace(
        level=0.7,
        timestamp=datetime.now(UTC),
        coupling_type=SimpleNamespace(value=coupling),
        voice_id=voice,
    )


def _cmp(pred: float, meas: float) -> SimpleNamespace:
    return SimpleNamespace(
        prediction=SimpleNamespace(
            predicted_valence=pred, predicted_arousal=None, predicted_clarity=None
        ),
        measurement=SimpleNamespace(
            measured_valence=meas, measured_arousal=None, measured_clarity=None
        ),
    )


def _ledger(comparisons: list, pending: list | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        get_comparisons=lambda limit=None: comparisons,
        get_pending_predictions=lambda: pending or [],
    )


# ---------------------------------------------------------------------------
# CouplingMonitor.prers_metrics (P1)
# ---------------------------------------------------------------------------


def test_monitor_prers_metrics_empty_all_none():
    metrics = _monitor().prers_metrics()
    assert metrics == {
        "identity_tracking": None,
        "transition_cycles": None,
        "granger_causality": None,
        "adaptation_speed": None,
    }


def test_identity_tracking_continuity_share():
    # The producer's "now" is the monitor clock — keep it in sync with the
    # injected event timestamps (both Unix seconds).
    monitor = CouplingMonitor(
        config=None, window_hours=24.0, clock=lambda: 100_000.0
    )
    now = 100_000.0
    # "a": both formations inside the window — identity did not need continuity.
    monitor.record_formation("a", 0.1, timestamp=now - 2 * HOUR)
    monitor.record_formation("a", 0.2, timestamp=now - HOUR)
    # "b": one formation long before the window + one inside — continued.
    monitor.record_formation("b", 0.3, timestamp=now - 48 * HOUR)
    monitor.record_formation("b", 0.4, timestamp=now - 3 * HOUR)
    stems = monitor.prers_metrics()["identity_tracking"]
    assert stems == {"continuity": 0.5}


def test_transition_cycles_revisit_after_other_formation():
    monitor = _monitor()
    monitor.record_formation("a", 0.1, timestamp=0.0)
    monitor.record_formation("b", 0.1, timestamp=HOUR)
    monitor.record_formation("a", 0.1, timestamp=2 * HOUR)
    # One revisit cycle over a 2h span -> 0.5 cycles/hour.
    assert monitor.prers_metrics()["transition_cycles"] == {"cycles_per_hour": 0.5}


def test_transition_cycles_measured_zero_is_reported():
    monitor = _monitor()
    # No revisit-after-other-formation: measured zero, NOT absent.
    monitor.record_formation("a", 0.1, timestamp=0.0)
    monitor.record_formation("a", 0.1, timestamp=HOUR)
    monitor.record_formation("b", 0.1, timestamp=2 * HOUR)
    monitor.record_formation("b", 0.1, timestamp=3 * HOUR)
    assert monitor.prers_metrics()["transition_cycles"] == {"cycles_per_hour": 0.0}


def test_granger_causality_finite_for_structured_pair():
    monitor = _monitor()
    # "x" forms early, "y" forms late — a structured, testable pair.
    for i in range(8):
        monitor.record_formation("x", 0.1, timestamp=float(i) * 0.5)
    for i in range(8):
        monitor.record_formation("y", 0.1, timestamp=5.0 + float(i) * 0.5)
    stems = monitor.prers_metrics()["granger_causality"]
    assert stems is not None
    f_stat = stems["f_statistic"]
    assert f_stat >= 0.0 and f_stat == f_stat  # finite


def test_granger_causality_none_for_single_coupling():
    monitor = _monitor()
    for i in range(8):
        monitor.record_formation("x", 0.1, timestamp=float(i))
    assert monitor.prers_metrics()["granger_causality"] is None


def test_adaptation_speed_recovery_hours():
    monitor = _monitor()
    # 6h span, 1h sub-windows (timestamps are Unix seconds): steady rate,
    # one empty sub-window (the dip), then steady recovery. Recovery runs
    # from dip start to the end of the first sub-window back at baseline.
    for _ in range(12):
        monitor.record_formation("c", 0.1, timestamp=0.0)
    for hour in (2.0, 3.0, 4.0, 5.0):
        for _ in range(12):
            monitor.record_formation("c", 0.1, timestamp=hour * HOUR)
    monitor.record_formation("c", 0.1, timestamp=6.0 * HOUR)  # last bin
    stems = monitor.prers_metrics()["adaptation_speed"]
    assert stems is not None
    assert stems["recovery_hours"] == pytest.approx(3.0)


def test_adaptation_speed_none_without_dip():
    monitor = _monitor()
    for hour in range(6):
        for _ in range(12):
            monitor.record_formation("c", 0.1, timestamp=hour * HOUR)
    assert monitor.prers_metrics()["adaptation_speed"] is None


# ---------------------------------------------------------------------------
# RealityTestingLayer.prers_metrics (P1)
# ---------------------------------------------------------------------------


def test_reality_testing_empty_all_none():
    metrics = _reality_layer().prers_metrics()
    assert metrics == {
        "state_transitions": None,
        "tool_chain_success": None,
        "counterfactual_reasoning": None,
        "self_model_recovery": None,
    }


def test_state_transitions_path_length():
    layer = _reality_layer()
    layer.execute_and_measure("a", None, True)
    layer.execute_and_measure("b", None, True)
    layer.execute_and_measure("a", None, False)
    layer.execute_and_measure("c", None, True)
    # Edges a-b, b-a, a-c: worst-case transition distance b->c is 2.
    stems = layer.prers_metrics()["state_transitions"]
    assert stems == {"path_length": 2.0}


def test_state_transitions_none_below_two_tools():
    layer = _reality_layer()
    layer.execute_and_measure("a", None, True)
    assert layer.prers_metrics()["state_transitions"] is None


def test_tool_chain_success_rate():
    layer = _reality_layer()
    layer.execute_and_measure("a", None, True)
    layer.execute_and_measure("b", None, True)
    layer.execute_and_measure("c", None, True)
    assert layer.prers_metrics()["tool_chain_success"] == {"success_rate": 1.0}
    layer.execute_and_measure("a", None, True)
    layer.execute_and_measure("b", None, False)
    layer.execute_and_measure("c", None, True)
    # Two valid distinct-tool windows, one fully successful -> 0.5.
    assert layer.prers_metrics()["tool_chain_success"] == {"success_rate": 0.5}


def test_reality_testing_absent_mechanisms_stay_none():
    metrics = _reality_layer().prers_metrics()
    assert metrics["counterfactual_reasoning"] is None
    assert metrics["self_model_recovery"] is None


# ---------------------------------------------------------------------------
# MotiveHierarchy.prers_metrics (P1)
# ---------------------------------------------------------------------------


def test_motive_transition_prediction_none_then_measured():
    hierarchy = MotiveHierarchy(soul_manager=None, coupling_monitor=None, auto_load=False)
    assert hierarchy.prers_metrics() == {"transition_prediction": None}
    # Private-state injection: the select_leading hook records these during
    # real shift events; here we pin the accuracy computation directly.
    hierarchy._last_ranking = ["s1", "s2", "s3"]
    hierarchy._shift_predictions.extend([True, False])
    assert hierarchy.prers_metrics() == {
        "transition_prediction": {"top3_accuracy": 0.5}
    }


# ---------------------------------------------------------------------------
# CouplingFactory (P2) — compose + viability
# ---------------------------------------------------------------------------


def test_factory_create_registers_coupling():
    factory = CouplingFactory(config=None, clock=lambda: 1000.0)
    first = factory.create("tool")
    second = factory.create("social")
    assert len(factory._created) == 2
    assert first.coupling_id in {c.coupling_id for c in factory._created}
    assert second.coupling_id in {c.coupling_id for c in factory._created}


def test_factory_compose_viability_and_metric():
    factory = CouplingFactory(config=None, clock=lambda: 1000.0)
    tool = factory.create("tool")  # precision 1.0, entropy 0.5, priority 1
    social = factory.create("social")  # precision 2.0, entropy 0.3, priority 2
    assert factory.prers_metrics() == {"primitive_composition": None}

    merged = factory.compose(tool, social)
    assert merged.metadata["composition_viable"] is True
    assert merged.metadata["composed_of"] == [tool.coupling_id, social.coupling_id]
    # Merged config: channel from the first primitive, precision averaged,
    # entropy raised to max, priority lowered to min.
    assert merged.channel == tool.channel
    assert merged.precision == pytest.approx(1.5)
    assert merged.entropy_baseline == pytest.approx(0.5)
    assert merged.priority == 1
    # The composite is a viability experiment, not a formation.
    assert len(factory._created) == 2
    assert factory.prers_metrics() == {
        "primitive_composition": {"viability_rate": 1.0}
    }


def test_factory_compose_error_paths():
    factory = CouplingFactory(config=None, clock=lambda: 1000.0)
    tool = factory.create("tool")
    with pytest.raises(ValueError):
        factory.compose(tool, tool)
    with pytest.raises(KeyError):
        factory.compose("nonexistent-coupling-id", tool)


# ---------------------------------------------------------------------------
# SocialModel.prers_metrics (P2)
# ---------------------------------------------------------------------------


def test_social_interaction_prediction_threshold_and_value():
    model = SocialModel(alpha=0.1)
    metrics = model.prers_metrics()
    assert metrics["interaction_prediction"] is None  # no pairs yet
    assert metrics["agent_detection"] is None

    # Two observations: below the 3-pair floor.
    model.observe_outcome(IntentType.REQUEST, True)
    model.observe_outcome(IntentType.REQUEST, False)
    assert model.prers_metrics()["interaction_prediction"] is None

    # Pin the accuracy computation with known pairs (private injection):
    # (0.8, 1.0) match, (0.3, 0.0) match, (0.9, 0.0) mismatch -> 2/3.
    model._prediction_pairs.clear()
    model._prediction_pairs.extend([(0.8, 1.0), (0.3, 0.0), (0.9, 0.0)])
    stems = model.prers_metrics()["interaction_prediction"]
    assert stems == {"interaction_accuracy": pytest.approx(2.0 / 3.0)}


def test_social_agent_detection_never_fabricated():
    model = SocialModel(alpha=0.1)
    model.observe_outcome(IntentType.REQUEST, True)
    model.observe_outcome(IntentType.REQUEST, True)
    model.observe_outcome(IntentType.REQUEST, True)
    assert model.prers_metrics()["agent_detection"] is None


# ---------------------------------------------------------------------------
# DreamStep novelty (P2)
# ---------------------------------------------------------------------------


def test_dream_novelty_none_without_history():
    step = DreamStep(logs_dir=None)
    assert step._compute_novelty([1.0, 0.0]) is None
    assert step._compute_novelty(None) is None
    assert step._compute_novelty([0.0, 0.0]) is None


def test_dream_novelty_values():
    step = DreamStep(logs_dir=None)
    step._thought_history.append([1.0, 0.0])
    assert step._compute_novelty([1.0, 0.0]) == pytest.approx(0.0)  # identical
    assert step._compute_novelty([0.0, 1.0]) == pytest.approx(1.0)  # orthogonal
    assert step._compute_novelty([-1.0, 0.0]) == pytest.approx(1.0)  # opposite


def test_dream_result_novelty_defaults_none():
    assert DreamResult(recorded=True).novelty is None


# ---------------------------------------------------------------------------
# prers_producers module — collection + stem-collision policy
# ---------------------------------------------------------------------------


def test_collect_empty_core_yields_nothing():
    assert collect_producer_metrics(_empty_core()) == {}


def test_collect_stem_collision_policy():
    class _FakeMonitor:
        def prers_metrics(self):
            return {
                "identity_tracking": {
                    "voice_attribution_accuracy": 0.9,
                    "novelty": 0.5,
                    "value": 2.0,
                }
            }

    class _FakeCore:
        def __init__(self):
            self.coupling_monitor = _FakeMonitor()
            self.state = SimpleNamespace()
        
        def get_cached_apparition_metrics(self):
            return {
                "identity_tracking": {"identity_tracking": 0.8},
                "precision": {"precision": 0.7},
                "recall": {"recall": 0.6},
                "pattern_coherence": {"pattern_coherence": 0.4},
            }

    core = _FakeCore()
    flat = collect_producer_metrics(core)
    # CouplingMonitor is authoritative for identity_tracking -> its stems win.
    assert flat["identity_tracking"] == {
        "voice_attribution_accuracy": 0.9,
        "novelty": 0.5,
        "value": 2.0,
    }
    # Apperception metrics for precision, recall, pattern_coherence.
    # Single-stem metrics are emitted as scalar values (the stem value).
    assert flat["precision"] == 0.7
    assert flat["recall"] == 0.6
    assert flat["pattern_coherence"] == 0.4
    # Unique, unambiguous, unowned-elsewhere stems -> flat (same as metric name for single-stem).
    assert flat["novelty"] == 0.5
    assert flat["voice_attribution_accuracy"] == 0.9
    # Stem owned by another card's item (PRER5_01 target_range) -> protected.
    assert "value" not in flat


def test_collect_broken_producer_is_fail_soft():
    class _BrokenMonitor:
        def prers_metrics(self):
            raise RuntimeError("boom")

    core = _empty_core()
    core.coupling_monitor = _BrokenMonitor()
    # A raising producer degrades to absent — never fatal, never fabricated.
    assert collect_producer_metrics(core) == {}


def test_structural_evolution_measured_and_fail_closed(tmp_path):
    path = tmp_path / "soul.json"
    path.write_text(
        json.dumps(
            {
                "current_signature": [0.5, 0.5],
                "baseline_signature": [0.3, 0.7],
            }
        ),
        encoding="utf-8",
    )
    stems = prers_structural_evolution(_empty_core(), path=path)
    assert stems == {"delta": pytest.approx(0.2)}

    # Malformed / missing / mismatched-length files -> absent, never fabricated.
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"current_signature": [0.5]}), encoding="utf-8")
    assert prers_structural_evolution(_empty_core(), path=bad) is None
    assert prers_structural_evolution(_empty_core(), path=tmp_path / "missing.json") is None


def test_causal_trace_full_chain():
    now = datetime.now(UTC)
    signal = SimpleNamespace(
        level=0.7,
        timestamp=now,
        coupling_type=SimpleNamespace(value="tool"),
        voice_id=None,
    )
    monitor = SimpleNamespace(
        _records={
            "c": SimpleNamespace(
                events=[now.timestamp() + 60.0], valence_gradient=0.1
            )
        }
    )
    error_monitor = SimpleNamespace(
        recent_errors=[
            SimpleNamespace(correction="fixed", timestamp=now + timedelta(seconds=120))
        ]
    )
    core = SimpleNamespace(
        state=SimpleNamespace(stress_history=[signal]),
        coupling_monitor=monitor,
        error_monitor=error_monitor,
    )
    assert prers_causal_trace(core) == {"chain_completeness": 1.0}


def test_causal_trace_no_spikes_is_none():
    core = SimpleNamespace(state=SimpleNamespace(stress_history=[]))
    assert prers_causal_trace(core) is None


def test_voice_attribution_and_consistency():
    core = SimpleNamespace(
        state=SimpleNamespace(
            stress_history=[
                _sig("strategic_A_W", "tatsuya"),
                _sig("strategic_A_W", "tatsuya"),
                _sig("ethical_A_O", "pixie"),  # pixie belongs to exploratory_A_W
            ]
        )
    )
    # 2 of 3 attributions match VOICE_COUPLING_MAP; both coupling groups are
    # internally consistent -> mean modal share 1.0.
    assert prers_voice_attribution_accuracy(core) == {
        "voice_attribution_accuracy": pytest.approx(2.0 / 3.0)
    }
    assert prers_attribution_consistency(core) == {"consistency": 1.0}

    # Below two attributed signals -> absent (single signal is vacuous).
    single = SimpleNamespace(state=SimpleNamespace(stress_history=[_sig("tool", "v")]))
    assert prers_attribution_consistency(single) is None


def test_ledger_prediction_metrics():
    # Calibration slope needs >= 5 pairs; Spearman needs >= 4.
    comparisons = [
        _cmp(0.1, 0.2),
        _cmp(0.2, 0.3),
        _cmp(0.3, 0.4),
        _cmp(0.4, 0.5),
        _cmp(0.5, 0.6),
    ]
    core = SimpleNamespace(outcome_ledger=_ledger(comparisons))
    # Perfectly monotonic -> spearman 1.0, calibration slope 1.0.
    assert prers_prediction_correlation(core) == {"spearman": pytest.approx(1.0)}
    assert prers_calibration_slope(core) == {"calibration": pytest.approx(1.0)}
    # Validation: 5 compared + 2 pending -> 5/7.
    core.outcome_ledger = _ledger(comparisons, pending=[object(), object()])
    assert prers_hypothesis_validation(core) == {
        "validation_rate": pytest.approx(5.0 / 7.0)
    }


def test_ledger_metrics_fail_closed_below_floors():
    comparisons = [_cmp(0.1, 0.2), _cmp(0.2, 0.3)]
    core = SimpleNamespace(outcome_ledger=_ledger(comparisons))
    assert prers_prediction_correlation(core) is None  # < 4 pairs
    assert prers_calibration_slope(core) is None  # < 5 pairs
    assert prers_hypothesis_validation(core) == {"validation_rate": 1.0}  # 2/2


def test_coupling_distance_and_entropy():
    def _state(v: float, s: float, r: float) -> SimpleNamespace:
        return SimpleNamespace(valence=v, stress=s, formation_rate=r)

    monitor = SimpleNamespace(
        snapshot=lambda: {
            "couplings": {
                "a": _state(0.0, 0.0, 0.0),
                "b": _state(1.0, 0.0, 0.0),
                "c": _state(0.0, 1.0, 0.0),
                "d": _state(1.0, 1.0, 0.0),
            }
        },
        _records={
            "a": SimpleNamespace(events=[1.0, 2.0]),
            "b": SimpleNamespace(events=[3.0]),
        },
    )
    core = SimpleNamespace(coupling_monitor=monitor)
    clustering = prers_coupling_distance(core)
    assert clustering is not None and 0.0 <= clustering["clustering"] <= 1.0
    # 3 events over 2 couplings: -(2/3 log2 2/3 + 1/3 log2 1/3) bits.
    expected_entropy = -(
        (2 / 3) * math.log2(2 / 3) + (1 / 3) * math.log2(1 / 3)
    )
    assert prers_formation_entropy(core) == {"entropy": pytest.approx(expected_entropy)}

    # Fewer than three couplings / fewer than two events -> absent.
    few = SimpleNamespace(
        coupling_monitor=SimpleNamespace(
            snapshot=lambda: {"couplings": {"a": _state(0.0, 0.0, 0.0)}},
            _records={"a": SimpleNamespace(events=[1.0])},
        )
    )
    assert prers_coupling_distance(few) is None
    assert prers_formation_entropy(few) is None


def test_novelty_generation_from_pipeline():
    core = _empty_core()
    assert prers_novelty_generation(core) is None  # no pipeline
    core.tick_pipeline = SimpleNamespace(_steps={"dream": SimpleNamespace(last_novelty=None)})
    assert prers_novelty_generation(core) is None  # no novelty yet
    core.tick_pipeline = SimpleNamespace(_steps={"dream": SimpleNamespace(last_novelty=0.4)})
    assert prers_novelty_generation(core) == {"novelty": 0.4}


def test_hierarchy_structure_goal_and_motive_views():
    # Goal view: 2 motives, largest motive holds 2 goals -> branching 2.
    # Root has 2 children (motives A, B), motive A has 2 goals, motive B has 1 goal.
    # Mean branching = (2 + 2 + 1) / (1 + 2) = 5/3 ≈ 1.667
    core = SimpleNamespace(
        state=SimpleNamespace(
            active_goals=[{"motive": "A"}, {"motive": "A"}, {"motive": "B"}]
        )
    )
    result = prers_hierarchy_structure(core)
    assert result is not None
    assert result["depth"] == 2.0
    assert result["branching"] == pytest.approx(5.0 / 3.0)

    # Motive-signature fallback (no goals): channels A_W / A_O -> branching 2.
    # Root has 2 children, each channel has 1 signature.
    # Mean branching = (2 + 1 + 1) / (1 + 2) = 4/3 ≈ 1.333
    core = SimpleNamespace(
        state=SimpleNamespace(),
        motive_hierarchy=SimpleNamespace(
            signatures={"strategic_A_W": None, "ethical_A_O": None}
        ),
    )
    result = prers_hierarchy_structure(core)
    assert result is not None
    assert result["depth"] == 2.0
    assert result["branching"] == pytest.approx(4.0 / 3.0)

    # Neither view has data -> absent.
    assert prers_hierarchy_structure(_empty_core()) is None


def test_nesting_depth_measured_zero_is_not_absent():
    # Flat production goal model -> measured zero over an observed goal set.
    core = SimpleNamespace(state=SimpleNamespace(active_goals=[{"id": 1}, {"id": 2}]))
    assert prers_nesting_depth(core) == {"nested": 0.0}
    nested = SimpleNamespace(
        state=SimpleNamespace(active_goals=[{"subgoals": [{"id": 9}]}])
    )
    assert prers_nesting_depth(nested) == {"nested": 1.0}
    # No goals -> nothing to measure over.
    assert prers_nesting_depth(_empty_core()) is None


def test_absent_mechanism_producers_return_none():
    core = _empty_core()
    assert prers_counterfactual_reasoning(core) is None
    assert prers_self_model_recovery(core) is None
    assert prers_object_stability(core) is None
    assert prers_precision(core) is None
    assert prers_recall(core) is None
    assert prers_identity_tracking(core) is None
    assert prers_pattern_coherence(core) is None
    assert prers_agent_detection(core) is None
    assert prers_cross_episode_generalization(core) is None
    assert prers_error_rate_trend(core) is None


# ---------------------------------------------------------------------------
# snapshot-boundary merge (write_snapshot)
# ---------------------------------------------------------------------------


def test_write_snapshot_merges_producers_at_boundary(tmp_path):
    class _FakeMonitor:
        def prers_metrics(self):
            return {"identity_tracking": {"continuity": 0.9}}

    class _FakeCore:
        def __init__(self):
            self.coupling_monitor = _FakeMonitor()
            self.state = SimpleNamespace(coupling_formation_rate=0.4)
            self._tick_count = 3
        
        def get_cached_apparition_metrics(self):
            return {
                "identity_tracking": {"identity_tracking": 0.8},
                "precision": {"precision": 0.7},
                "recall": {"recall": 0.6},
                "pattern_coherence": {"pattern_coherence": 0.4},
            }

    core = _FakeCore()
    path = tmp_path / "feed.json"
    assert feed.write_snapshot(core, path=path, min_interval_s=0.0) is True
    payload = json.loads(path.read_text(encoding="utf-8"))
    metrics = payload["metrics"]
    # Legacy StateVector-derived key wins (setdefault semantics).
    assert metrics["formation_rate"] == 0.4
    # CouplingMonitor is authoritative for identity_tracking.
    # Single stem -> scalar value emitted under metric name.
    assert metrics["identity_tracking"] == 0.9
    # Apperception metrics merged under their exact item-bank names.
    # Single-stem metrics emitted as scalars.
    assert metrics["precision"] == 0.7
    assert metrics["recall"] == 0.6
    assert metrics["pattern_coherence"] == 0.4
    # Unique stems emitted flat (same as metric name for single-stem).
    assert metrics["continuity"] == 0.9


def test_builder_stays_statevector_only():
    """The producer merge lives at the snapshot boundary, not in the builder."""

    class _FakeMonitor:
        def prers_metrics(self):
            return {"identity_tracking": {"novelty": 0.5}}

    core = SimpleNamespace(
        state=SimpleNamespace(coupling_formation_rate=0.4),
        _tick_count=1,
        coupling_monitor=_FakeMonitor(),
    )
    metrics = feed.build_tick_system_state(core)
    # Canonical name + its constraint-stem alias (t_9525f097): both derive
    # from the same StateVector field — still statevector-only sourcing.
    assert metrics == {"formation_rate": 0.4, "value": 0.4}
    assert "identity_tracking" not in metrics


def test_write_snapshot_fail_soft_on_broken_producer(tmp_path):
    class _BrokenMonitor:
        def prers_metrics(self):
            raise RuntimeError("boom")

    core = SimpleNamespace(
        state=SimpleNamespace(coupling_formation_rate=0.4),
        _tick_count=1,
        coupling_monitor=_BrokenMonitor(),
    )
    path = tmp_path / "feed.json"
    assert feed.write_snapshot(core, path=path, min_interval_s=0.0) is True
    payload = json.loads(path.read_text(encoding="utf-8"))
    # Legacy keys survive (incl. the stem alias); the broken producer
    # degrades to absent.
    assert payload["metrics"] == {"formation_rate": 0.4, "value": 0.4}
