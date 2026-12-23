"""LB-02 integration tests — tick -> prers_system_state.json boundary (t_171ad5ed).

The production tick hook (:func:`autonomy_core.tick._tick_loop`) runs this
sequence each tick:

    apperception_client.refresh_prers_metrics()      # OP-05 cache fill
    core.fetch_apparition_metrics()                 # background loop
    prers_state_feed.write_snapshot(core, coherence=...)

These tests drive that boundary against tmp files (the live snapshot path
is never touched) with a REAL AutonomousCore where practical, and assert
that every LB-02 stem lands in the payload — and that unmeasured stems
stay absent.

Three-Filter verification:
  * Carroll — the stem set below is the item-bank contract (items.jsonl),
    not an imagined one; every stem maps to a declared PRER item.
  * Sheckley-1 — absent measurements must stay absent in the payload;
    the tests assert both presence (measured) and absence (unmeasured),
    so a literal "emit everything, default 0.0" implementation fails.
  * Sheckley-2 — the tick is only the carrier; all values come from the
    owning components' metrics (apperception layer, SOUL snapshot,
    OutcomeLedger ground truth).
"""

from __future__ import annotations

import json
import statistics
import time
from types import SimpleNamespace

import pytest

from autonomy_core import prers_producers
from autonomy_core import prers_state_feed as feed
from autonomy_core.mcp_client import ApperceptionClient

FULL_CACHE = {
    "object_stability": {"count": 12.0, "stability": 0.8},
    "precision": {"precision": 0.7},
    "recall": {"recall": 0.6},
    "identity_tracking": {"identity_tracking": 0.8},
    "pattern_coherence": {"pattern_coherence": 0.4},
}

SOUL_PAYLOAD = {
    "evolution_vector": [0.0] * 10 + [3.0],
    "soul": {
        "evolution_history": [{"delta_vector": [0.0] * 10 + [1.0]} for _ in range(3)],
        "history": [{"drift_after": 0.1} for _ in range(3)],
    },
}


@pytest.fixture(autouse=True)
def _isolate_feed_state(tmp_path, monkeypatch):
    """Feed globals + SOUL snapshot path point at inert tmp state."""
    feed._reset_labelled_cusum()
    feed._labelled_ground_truth.clear()
    feed._labelled_decisions.clear()
    monkeypatch.setattr(
        "autonomy_core.prers_producers.SOUL_SNAPSHOT_PATH",
        tmp_path / "absent-soul-snapshot.json",
    )
    yield
    feed._reset_labelled_cusum()
    feed._labelled_ground_truth.clear()
    feed._labelled_decisions.clear()


def _cmp(pred: float, meas: float) -> SimpleNamespace:
    """OutcomeLedger comparison shape (predicted_*/measured_* attributes)."""
    return SimpleNamespace(
        prediction=SimpleNamespace(
            predicted_valence=pred, predicted_arousal=None, predicted_clarity=None
        ),
        measurement=SimpleNamespace(
            measured_valence=meas, measured_arousal=None, measured_clarity=None
        ),
    )


def _stable_core(cache=None, with_ledger=False, rate=0.1):
    """Fake core wired like a live tick mid-formation."""
    state = SimpleNamespace(coupling_formation_rate=0.4)
    if rate is not None:
        state.prediction_error_rate = rate
    core = SimpleNamespace(state=state, _tick_count=7)
    core.get_cached_apparition_metrics = lambda: cache
    if with_ledger:
        # Two comparisons with small errors -> ground truth label 0.0.
        core.outcome_ledger = SimpleNamespace(
            get_comparisons=lambda limit=None: [
                _cmp(0.1, 0.12),
                _cmp(0.1, 0.13),
            ]
        )
    return core


def _soul_snapshot(monkeypatch, tmp_path, payload=SOUL_PAYLOAD):
    path = tmp_path / "snapshot_soul_manager.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr("autonomy_core.prers_producers.SOUL_SNAPSHOT_PATH", path)


def test_snapshot_contains_all_lbs02_stems(tmp_path, monkeypatch):
    """One snapshot carries every LB-02 stem, measured, under its own name."""
    _soul_snapshot(monkeypatch, tmp_path)
    core = _stable_core(cache=FULL_CACHE, with_ledger=True)
    # Advance the labelled detector to 9 labels; the snapshot write itself
    # is the 10th detector call that completes the reporting window.
    for _ in range(9):
        feed.compute_labelled_shift_metrics(core)

    path = tmp_path / "prers_system_state.json"
    assert feed.write_snapshot(core, path=path, min_interval_s=0.0) is True
    payload = json.loads(path.read_text(encoding="utf-8"))

    assert payload["source"] == "autonomy_core_tick"
    assert payload["tick_count"] == 7
    metrics = payload["metrics"]

    # StateVector-derived legacy stems stay authoritative.
    assert metrics["formation_rate"] == 0.4
    assert metrics["value"] == 0.4
    # LB-02 apperception stems (flat single-stem metrics).
    assert metrics["precision"] == 0.7
    assert metrics["recall"] == 0.6
    assert metrics["identity_tracking"] == 0.8
    assert metrics["pattern_coherence"] == 0.4
    # Multi-stem metric stays a dict.
    assert metrics["object_stability"] == {"count": 12.0, "stability": 0.8}
    # SOUL-snapshot self-model coherence (0.6*1.0 + 0.4*1.0*0.72).
    assert metrics["self_model_coherence"] == pytest.approx(0.888, abs=1e-9)
    # Labelled shift detector (PRER5_03): stable window -> 0 TPR, 1 FA.
    assert metrics["detection_rate"] == 0.0
    assert metrics["false_alarms"] == 0.1


def test_unmeasured_stems_stay_absent_from_snapshot(tmp_path):
    """A cold core must not gain fabricated zeros in the snapshot."""
    core = _stable_core(cache=None, rate=None)  # no cache, no ledger, no rate
    path = tmp_path / "prers_system_state.json"
    assert feed.write_snapshot(core, path=path, min_interval_s=0.0) is True
    metrics = json.loads(path.read_text(encoding="utf-8"))["metrics"]

    for stem in (
        "precision",
        "recall",
        "identity_tracking",
        "pattern_coherence",
        "object_stability",
        "self_model_coherence",
        "detection_rate",
        "false_alarms",
    ):
        assert stem not in metrics, f"{stem} fabricated on a cold core"


@pytest.mark.asyncio
async def test_tick_hook_chain_fills_core_cache_then_snapshots():
    """End-to-end: real client tool call -> core cache -> snapshot stems.

    Mirrors the production chain: the tick hook refreshes the client cache
    (``refresh_prers_metrics``), the background fetch copies it into the
    core's OP-05 cache (``fetch_apparition_metrics`` -> ``prers_metrics``
    alias), and the snapshot-boundary merge reads that cache. Uses a REAL
    AutonomousCore (conftest isolates teleological storage); only the MCP
    transport is faked.
    """
    from autonomy_core.config import AutonomyConfig
    from autonomy_core.tick import create_core

    payload = {
        "object_stability": {"count": 5.0, "stability": 0.9},
        "precision": {"precision": 0.75},
        "recall": {"recall": 0.6},
        "identity_tracking": {"identity_tracking": 0.8},
        "pattern_coherence": {"pattern_coherence": 0.4},
    }

    async def fake_call_tool(name, params):
        if name == "prers_metrics":  # the tool the apperception server registers
            return payload
        return {}  # health checks and other probes stay inert

    config = AutonomyConfig(
        tick_interval=1,
        governance_enabled=True,
        desire_cycle_interval_hours=1,
        dream_cycle_interval_hours=1,
    )
    core = await create_core(config)
    core.apperception_client._call_tool = fake_call_tool
    # 1. Tick hook: refresh the client cache (fail-soft).
    refreshed = await core.apperception_client.refresh_prers_metrics()
    assert refreshed == payload
    # 2. Background fetch loop: core cache <- client prers_metrics().
    await core.fetch_apparition_metrics()
    cached = core.get_cached_apparition_metrics()
    assert cached is not None and cached["precision"] == {"precision": 0.75}
    # 3. Snapshot boundary: producers read the core cache.
    collected = prers_producers.collect_producer_metrics(core)
    assert collected["precision"] == 0.75
    assert collected["recall"] == 0.6
    assert collected["identity_tracking"] == 0.8
    assert collected["pattern_coherence"] == 0.4
    assert collected["object_stability"] == {"count": 5.0, "stability": 0.9}


def test_producer_merge_latency_under_5ms_budget():
    """LB-02 DoD: the PRERS producer merge must not add >5ms to a tick.

    Measured on the integration machine; the median keeps a wide margin
    (observed ~0.05ms for the full 31-producer sweep). End-to-end tick
    latency is verified operationally by the audit task (t_b74e142a).
    """
    core = _stable_core(cache=FULL_CACHE)
    for _ in range(50):  # warmup
        prers_producers.collect_producer_metrics(core)
    samples = []
    for _ in range(200):
        t0 = time.perf_counter()
        prers_producers.collect_producer_metrics(core)
        samples.append((time.perf_counter() - t0) * 1000.0)
    median = statistics.median(samples)
    assert median < 5.0, f"producer merge overhead {median:.3f}ms exceeds 5ms budget"