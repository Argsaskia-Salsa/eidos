"""OP-05 (t_1ed384e7) — Apperception PRERS integration: async bridge tests.

Covers the async bridge between the Apperception service and the tick
pipeline (card OP-05 / parent t_e558a059):

* the background fetch loop (initial fetch + 60s interval, fail-soft),
* ``ApperceptionClient.prers_metrics()`` / ``refresh_prers_metrics()`` /
  ``get_prers_metrics()`` (correct MCP tool name, cache semantics),
* ``AutonomousCore.fetch_apparition_metrics()`` /
  ``get_cached_apparition_metrics()`` TTL cache (60s),
* fail-soft: stale cache -> absent measurement (never fabricated 0.0),
* snapshot integration: apperception stems in prers_system_state.json,
* latency: the async bridge adds < 5ms to the tick path.

Service-side endpoint unit tests live in
services/apperception/tests/test_prers_metrics_endpoint.py.
"""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import pytest

from autonomy_core.core import AutonomousCore
from autonomy_core.mcp_client import ApperceptionClient
from autonomy_core.prers_producers import (
    prers_identity_tracking,
    prers_object_stability,
    prers_pattern_coherence,
    prers_precision,
    prers_recall,
)
from autonomy_core.prers_state_feed import write_snapshot
from autonomy_core.tick import apperception_metrics_fetch_loop


# Full PRERS payload as produced by the apperception service endpoint
# (services/apperception/src/apperception/layer.py::prers_metrics).
_FULL_METRICS = {
    "object_stability": {"count": 12.0, "stability": 0.85},
    "precision": {"precision": 0.72},
    "recall": {"recall": 0.55},
    "identity_tracking": {"identity_tracking": 0.91},
    "pattern_coherence": {"pattern_coherence": 0.64},
}

_APPERCEPTION_PRODUCERS = (
    prers_object_stability,
    prers_precision,
    prers_recall,
    prers_identity_tracking,
    prers_pattern_coherence,
)


class _RecordingCore:
    """Core double recording ``fetch_apparition_metrics`` calls."""

    def __init__(self, error: Exception | None = None):
        self.calls: list[float] = []
        self._error = error

    async def fetch_apparition_metrics(self):
        self.calls.append(time.monotonic())
        if self._error is not None:
            raise self._error
        return {}


async def _wait_for_calls(core: _RecordingCore, n: int, timeout_s: float = 2.0) -> None:
    deadline = time.monotonic() + timeout_s
    while len(core.calls) < n and time.monotonic() < deadline:
        await asyncio.sleep(0.01)


# ---------------------------------------------------------------------------
# background fetch loop (tick.run_service closure, extracted for testability)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_background_loop_fetches_immediately_then_on_interval():
    """Initial fetch fires at once; further fetches follow the interval."""
    core = _RecordingCore()
    stop = asyncio.Event()
    task = asyncio.create_task(
        apperception_metrics_fetch_loop(core, stop, fetch_interval=0.05)
    )
    try:
        await _wait_for_calls(core, 3)
    finally:
        stop.set()
        await asyncio.wait_for(task, timeout=2.0)
    assert len(core.calls) >= 3


@pytest.mark.asyncio
async def test_background_loop_fetches_are_spaced_by_interval():
    """Consecutive fetches respect the configured interval (>= interval*0.8)."""
    core = _RecordingCore()
    stop = asyncio.Event()
    task = asyncio.create_task(
        apperception_metrics_fetch_loop(core, stop, fetch_interval=0.1)
    )
    try:
        await _wait_for_calls(core, 3)
    finally:
        stop.set()
        await asyncio.wait_for(task, timeout=2.0)
    gaps = [b - a for a, b in zip(core.calls, core.calls[1:])]
    assert all(gap >= 0.1 * 0.8 for gap in gaps), f"gaps too short: {gaps}"


@pytest.mark.asyncio
async def test_background_loop_survives_fetch_errors_failsoft():
    """A failing fetch is logged and retried next interval — never fatal."""
    core = _RecordingCore(error=RuntimeError("service down"))
    stop = asyncio.Event()
    task = asyncio.create_task(
        apperception_metrics_fetch_loop(core, stop, fetch_interval=0.05)
    )
    try:
        await _wait_for_calls(core, 3)
    finally:
        stop.set()
        # must complete without raising despite every fetch failing
        await asyncio.wait_for(task, timeout=2.0)
    assert len(core.calls) >= 3


@pytest.mark.asyncio
async def test_background_loop_exits_when_stop_event_set():
    """Setting the stop event terminates the loop (task completes)."""
    core = _RecordingCore()
    stop = asyncio.Event()
    task = asyncio.create_task(
        apperception_metrics_fetch_loop(core, stop, fetch_interval=0.05)
    )
    await _wait_for_calls(core, 2)
    stop.set()
    await asyncio.wait_for(task, timeout=2.0)  # no hang, no exception
    assert len(core.calls) >= 1


# ---------------------------------------------------------------------------
# helpers for the client / core / producer / snapshot cycles
# ---------------------------------------------------------------------------


class _StubApperceptionClient:
    """Client double serving canned ``prers_metrics()`` results."""

    def __init__(self, metrics: dict | None = None, error: Exception | None = None):
        self._metrics = dict(metrics or {})
        self._error = error
        self.calls = 0

    async def prers_metrics(self) -> dict:
        self.calls += 1
        if self._error is not None:
            raise self._error
        return dict(self._metrics)


def _make_bridge_core(client=None, *, ttl: float = 60.0) -> AutonomousCore:
    """Real AutonomousCore with only the bridge attributes set.

    Bypasses the heavy ``__init__`` (no config, no services) and exercises
    the REAL ``fetch_apparition_metrics`` / ``get_cached_apparition_metrics``
    bodies against the same attributes ``__init__`` creates (core.py:188-190).
    """
    core = AutonomousCore.__new__(AutonomousCore)
    core.apperception_client = client if client is not None else _StubApperceptionClient()
    core._apperception_metrics_cache = None
    core._apperception_metrics_cache_ts = 0.0
    core._apperception_cache_ttl_s = ttl
    core._tick_count = 7
    core.state = SimpleNamespace(
        ethical_A_O_idle_hours=2.5,
        coupling_formation_rate=0.4,
    )
    return core


def _make_client() -> ApperceptionClient:
    """Real ApperceptionClient (no I/O at construction); caller overrides
    ``_call_tool`` and must ``await client.close()`` afterwards."""
    return ApperceptionClient(base_url="http://127.0.0.1:1")


@pytest.fixture(autouse=True)
def _reset_snapshot_throttle():
    """write_snapshot throttles via a module global — reset per test."""
    import autonomy_core.prers_state_feed as feed

    feed._last_write_monotonic = 0.0
    yield
    feed._last_write_monotonic = 0.0


# ---------------------------------------------------------------------------
# ApperceptionClient PRERS bridge (unit)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_refresh_prers_metrics_calls_mcp_tool_prers_metrics():
    """Regression guard: the MCP tool is ``prers_metrics`` (parent fix —
    it used to call the non-existent ``get_prers_metrics`` tool)."""
    client = _make_client()
    recorded: list[str] = []

    async def _rec_call_tool(tool: str, params: dict):
        recorded.append(tool)
        return dict(_FULL_METRICS)

    client._call_tool = _rec_call_tool
    try:
        result = await client.refresh_prers_metrics()
    finally:
        await client.close()
    assert recorded == ["prers_metrics"]
    assert result == _FULL_METRICS


@pytest.mark.asyncio
async def test_prers_metrics_alias_fetches_and_caches():
    """The ``prers_metrics()`` alias fetches and updates the cache."""
    client = _make_client()

    async def _ok_call_tool(tool: str, params: dict):
        return dict(_FULL_METRICS)

    client._call_tool = _ok_call_tool
    try:
        result = await client.prers_metrics()
        assert result == _FULL_METRICS
        assert client.get_prers_metrics() == _FULL_METRICS
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_get_prers_metrics_returns_independent_copy():
    """Mutating the sync accessor's result must not corrupt the cache."""
    client = _make_client()

    async def _ok_call_tool(tool: str, params: dict):
        return dict(_FULL_METRICS)

    client._call_tool = _ok_call_tool
    try:
        await client.refresh_prers_metrics()
        snapshot = client.get_prers_metrics()
        snapshot["injected"] = 1.0
        assert client.get_prers_metrics() == _FULL_METRICS
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_refresh_failsoft_clears_cache_on_error():
    """Transport failure -> {} returned AND cache cleared (fail-soft)."""
    client = _make_client()
    state = {"fail": False}

    async def _flaky_call_tool(tool: str, params: dict):
        if state["fail"]:
            raise RuntimeError("service down")
        return dict(_FULL_METRICS)

    client._call_tool = _flaky_call_tool
    try:
        await client.refresh_prers_metrics()
        assert client.get_prers_metrics() == _FULL_METRICS
        state["fail"] = True
        result = await client.refresh_prers_metrics()
        assert result == {}
        assert client.get_prers_metrics() == {}
    finally:
        await client.close()


# ---------------------------------------------------------------------------
# AutonomousCore TTL cache (60s) — fetch / staleness
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_updates_cache_and_timestamp():
    """A successful fetch populates the cache and its monotonic timestamp."""
    core = _make_bridge_core(_StubApperceptionClient(dict(_FULL_METRICS)))
    result = await core.fetch_apparition_metrics()
    assert result == _FULL_METRICS
    assert core.get_cached_apparition_metrics() == _FULL_METRICS
    assert core._apperception_metrics_cache_ts > 0.0


@pytest.mark.asyncio
async def test_get_cached_returns_none_before_first_fetch():
    """No fetch yet -> absent measurement (None), never an empty 0.0 dict."""
    core = _make_bridge_core()
    assert core.get_cached_apparition_metrics() is None


@pytest.mark.asyncio
async def test_cache_beyond_ttl_returns_none():
    """Cache older than the 60s TTL is reported stale (None)."""
    core = _make_bridge_core(_StubApperceptionClient(dict(_FULL_METRICS)))
    await core.fetch_apparition_metrics()
    core._apperception_metrics_cache_ts = time.monotonic() - 61.0
    assert core.get_cached_apparition_metrics() is None


@pytest.mark.asyncio
async def test_fetch_failure_without_cache_returns_none():
    core = _make_bridge_core(_StubApperceptionClient(error=RuntimeError("down")))
    assert await core.fetch_apparition_metrics() is None
    assert core.get_cached_apparition_metrics() is None


@pytest.mark.asyncio
async def test_fetch_failure_within_ttl_returns_stale_cache():
    """Failure with a cache inside the TTL keeps serving the stale value."""
    client = _StubApperceptionClient(dict(_FULL_METRICS))
    core = _make_bridge_core(client)
    await core.fetch_apparition_metrics()
    client._error = RuntimeError("down")
    core._apperception_metrics_cache_ts = time.monotonic() - 5.0  # inside TTL
    assert await core.fetch_apparition_metrics() == _FULL_METRICS


# ---------------------------------------------------------------------------
# producers: fail-soft semantics on the real TTL cache
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_stale_cache_makes_all_apperception_producers_return_none():
    """Stale (>60s) cache -> every apperception producer returns None."""
    core = _make_bridge_core(_StubApperceptionClient(dict(_FULL_METRICS)))
    await core.fetch_apparition_metrics()
    core._apperception_metrics_cache_ts = time.monotonic() - 61.0
    for producer in _APPERCEPTION_PRODUCERS:
        assert producer(core) is None, f"{producer.__name__} must be None when stale"


@pytest.mark.asyncio
async def test_empty_cache_makes_producers_return_none_not_zeros():
    """Service returned {} (no measurements) -> absent, never fabricated 0.0."""
    core = _make_bridge_core(_StubApperceptionClient({}))
    await core.fetch_apparition_metrics()
    assert core.get_cached_apparition_metrics() == {}
    for producer in _APPERCEPTION_PRODUCERS:
        assert producer(core) is None, f"{producer.__name__} must be None on empty cache"


@pytest.mark.asyncio
async def test_fresh_cache_producers_return_measured_stems():
    """Fresh cache -> producers return the exact measured stems."""
    core = _make_bridge_core(_StubApperceptionClient(dict(_FULL_METRICS)))
    await core.fetch_apparition_metrics()
    assert prers_object_stability(core) == {"count": 12.0, "stability": 0.85}
    assert prers_precision(core) == {"precision": 0.72}
    assert prers_recall(core) == {"recall": 0.55}
    assert prers_identity_tracking(core) == {"identity_tracking": 0.91}
    assert prers_pattern_coherence(core) == {"pattern_coherence": 0.64}


# ---------------------------------------------------------------------------
# snapshot integration: prers_system_state.json
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_snapshot_contains_apperception_stems_when_fresh(tmp_path):
    """Fresh cache -> apperception stems appear in the snapshot payload."""
    core = _make_bridge_core(_StubApperceptionClient(dict(_FULL_METRICS)))
    await core.fetch_apparition_metrics()
    path = tmp_path / "prers_system_state.json"
    assert write_snapshot(core, path=path, min_interval_s=0.0) is True
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["source"] == "autonomy_core_tick"
    m = payload["metrics"]
    assert m["object_stability"] == {"count": 12.0, "stability": 0.85}
    assert m["precision"] == 0.72
    assert m["recall"] == 0.55
    assert m["identity_tracking"] == 0.91
    assert m["pattern_coherence"] == 0.64


@pytest.mark.asyncio
async def test_snapshot_omits_apperception_stems_when_stale(tmp_path):
    """Stale cache -> apperception stems absent from the snapshot (not 0.0)."""
    core = _make_bridge_core(_StubApperceptionClient(dict(_FULL_METRICS)))
    await core.fetch_apparition_metrics()
    core._apperception_metrics_cache_ts = time.monotonic() - 61.0
    path = tmp_path / "prers_system_state.json"
    assert write_snapshot(core, path=path, min_interval_s=0.0) is True
    m = json.loads(path.read_text(encoding="utf-8"))["metrics"]
    for key in (
        "object_stability",
        "precision",
        "recall",
        "identity_tracking",
        "pattern_coherence",
    ):
        assert key not in m, f"{key} must be absent when the cache is stale"


# ---------------------------------------------------------------------------
# latency: the async bridge must add < 5ms to the tick path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_async_bridge_overhead_below_5ms():
    """Mean overhead of fetch + cache read stays under 5ms per call.

    Measures the bridge mechanism itself (MCP call stubbed to return
    instantly, as a healthy local service does) — the card's latency
    budget applies to the async bridge, not to network variance.
    """
    client = _make_client()

    async def _instant_call_tool(tool: str, params: dict):
        return dict(_FULL_METRICS)

    client._call_tool = _instant_call_tool
    core = _make_bridge_core(client)
    iterations = 300
    try:
        start = time.perf_counter()
        for _ in range(iterations):
            await core.fetch_apparition_metrics()
            core.get_cached_apparition_metrics()
        elapsed_s = time.perf_counter() - start
    finally:
        await client.close()
    mean_ms = elapsed_s / iterations * 1000.0
    assert mean_ms < 5.0, f"mean bridge overhead {mean_ms:.3f}ms >= 5ms budget"