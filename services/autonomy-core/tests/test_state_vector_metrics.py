"""StateVector field gauges (t_4625213d — t_34fd1fdf "Must show" gap).

The observability dashboard mandates showing the State Vector fields; until
now NO service exported them as Prometheus metrics. These tests cover:

- all 9 ``eidos_state_vector_*`` gauges registered on the autonomy-core
  registry with non-empty help text documenting the field's producer and
  freshness (producer audit 2026-12-23)
- ``update_state_vector_gauges`` exports the REAL measured field values
  (distinctive values — proves no constant substitution)
- anti-fabrication: missing / non-numeric / non-finite fields are skipped,
  never replaced by a constant
- the tick-end hook in ``tick._tick_loop`` updates the gauges from the live
  ``core.state``, and seeds them once at startup so a fresh restart exposes
  the series before the first tick completes
"""

from __future__ import annotations

import math
from types import SimpleNamespace

import pytest

from autonomy_core import metrics as m
from autonomy_core.state import StateVector


REQUIRED_FIELDS = [
    "valence",
    "arousal",
    "clarity",
    "stress_level",
    "prediction_error_rate",
    "coupling_formation_rate",
    "prer11_activation",
]
OPTIONAL_FIELDS = ["ethical_A_O_idle_hours", "strategic_A_W_idle_hours"]
ALL_FIELDS = REQUIRED_FIELDS + OPTIONAL_FIELDS

# Distinctive values — none equals a StateVector default (0.0 / 0.5 / 1.0),
# so a gauge showing a default where one of these is expected proves
# constant substitution.
DISTINCTIVE = {
    "valence": 0.37,
    "arousal": 0.83,
    "clarity": 0.11,
    "stress_level": 0.64,
    "prediction_error_rate": 0.29,
    "coupling_formation_rate": 1.7,
    "prer11_activation": 0.42,
    "ethical_A_O_idle_hours": 12.5,
    "strategic_A_W_idle_hours": 3.25,
}

# Fields the canonical pipeline tick refreshes on core.state every tick
# (producer audit 2026-12-23); the rest hold last-persisted values.
FRESH_FIELDS = {"prer11_activation", "ethical_A_O_idle_hours", "strategic_A_W_idle_hours"}
STALE_FIELDS = set(ALL_FIELDS) - FRESH_FIELDS


def _state_with_distinctive_values() -> StateVector:
    sv = StateVector()
    for field, value in DISTINCTIVE.items():
        setattr(sv, field, value)
    return sv


def _scrape_values() -> dict[str, float]:
    """metric name -> float value from the registry's /metrics body."""
    body = m.generate_latest(m.REGISTRY).decode("utf-8")
    out: dict[str, float] = {}
    for line in body.splitlines():
        if line.startswith("#"):
            continue
        name, _, value = line.rpartition(" ")
        out[name] = float(value)
    return out


def _scrape_help() -> dict[str, str]:
    """metric name -> HELP text from the registry's /metrics body."""
    body = m.generate_latest(m.REGISTRY).decode("utf-8")
    out: dict[str, str] = {}
    for line in body.splitlines():
        if line.startswith("# HELP "):
            name, _, text = line[len("# HELP ") :].partition(" ")
            out[name] = text
    return out


def _sentinel_gauges(value: float = -999.0) -> None:
    """Poison every gauge so a test can prove it was really (re)set."""
    for gauge in m.STATE_VECTOR_GAUGES.values():
        gauge.set(value)


# ============================================================================
# REGISTRATION + HELP TEXT CONTRACT
# ============================================================================


class TestStateVectorGaugeRegistration:
    def test_all_required_and_optional_gauges_registered(self):
        # Materialize samples so every family renders on the wire.
        m.update_state_vector_gauges(_state_with_distinctive_values())
        values = _scrape_values()
        for field in ALL_FIELDS:
            assert f"eidos_state_vector_{field}" in values, (
                f"eidos_state_vector_{field} missing from /metrics"
            )

    def test_help_text_present_and_documents_producer(self):
        m.update_state_vector_gauges(_state_with_distinctive_values())
        helps = _scrape_help()
        for field in ALL_FIELDS:
            text = helps.get(f"eidos_state_vector_{field}", "")
            assert text, f"eidos_state_vector_{field} has no HELP line"
            assert "Producer" in text, (
                f"help text for {field} must name the producing component"
            )

    def test_help_text_freshness_honest(self):
        """Stale fields must say so; fresh fields must say 'every tick'."""
        m.update_state_vector_gauges(_state_with_distinctive_values())
        helps = _scrape_help()
        for field in STALE_FIELDS:
            text = helps[f"eidos_state_vector_{field}"]
            assert "persisted" in text.lower(), (
                f"{field} is not refreshed by the canonical tick — its help "
                "text must disclose that the value is last-persisted"
            )
        for field in FRESH_FIELDS:
            text = helps[f"eidos_state_vector_{field}"]
            assert "every tick" in text.lower(), (
                f"{field} IS refreshed every tick — help text must say so"
            )


# ============================================================================
# UPDATE HELPER — REAL VALUES, NO CONSTANT SUBSTITUTION
# ============================================================================


class TestUpdateStateVectorGauges:
    def test_values_match_state_vector_exactly(self):
        sv = _state_with_distinctive_values()
        _sentinel_gauges()
        set_count = m.update_state_vector_gauges(sv)
        assert set_count == len(ALL_FIELDS)
        values = _scrape_values()
        for field in ALL_FIELDS:
            exposed = values[f"eidos_state_vector_{field}"]
            assert exposed == pytest.approx(DISTINCTIVE[field], abs=1e-9), (
                f"eidos_state_vector_{field}={exposed} != StateVector.{field}"
                f"={DISTINCTIVE[field]} (constant substitution?)"
            )

    def test_gauges_track_changes_not_constants(self):
        """A second update with different values must overwrite — the gauge
        reflects the live StateVector, not a one-time constant."""
        sv = _state_with_distinctive_values()
        m.update_state_vector_gauges(sv)
        sv.valence = -0.75
        sv.prer11_activation = 0.05
        m.update_state_vector_gauges(sv)
        values = _scrape_values()
        assert values["eidos_state_vector_valence"] == pytest.approx(-0.75, abs=1e-9)
        assert values["eidos_state_vector_prer11_activation"] == pytest.approx(0.05, abs=1e-9)

    def test_default_state_vector_exports_real_defaults(self):
        """A fresh StateVector (all defaults) exports its real values — the
        producer-absent case must show 0.0/defaults, never fabricated ones."""
        _sentinel_gauges()
        set_count = m.update_state_vector_gauges(StateVector())
        assert set_count == len(ALL_FIELDS)
        values = _scrape_values()
        assert values["eidos_state_vector_valence"] == 0.0
        assert values["eidos_state_vector_prer11_activation"] == 1.0
        assert values["eidos_state_vector_prediction_error_rate"] == 0.0

    def test_missing_fields_skipped_never_fabricated(self):
        class Partial:
            valence = 0.42

        _sentinel_gauges(-999.0)
        set_count = m.update_state_vector_gauges(Partial())
        assert set_count == 1  # only `valence` exists on the double
        values = _scrape_values()
        assert values["eidos_state_vector_valence"] == pytest.approx(0.42, abs=1e-9)
        # Skipped fields keep their previous value — never a fabricated one.
        assert values["eidos_state_vector_arousal"] == -999.0

    @pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), "not-a-number", None])
    def test_non_finite_or_non_numeric_skipped(self, bad):
        sv = _state_with_distinctive_values()
        sv.valence = bad  # type: ignore[assignment]
        _sentinel_gauges(-999.0)
        set_count = m.update_state_vector_gauges(sv)
        assert set_count == len(ALL_FIELDS) - 1
        values = _scrape_values()
        assert values["eidos_state_vector_valence"] == -999.0  # untouched
        assert values["eidos_state_vector_arousal"] == pytest.approx(0.83, abs=1e-9)

    def test_none_state_is_noop(self):
        assert m.update_state_vector_gauges(None) == 0


# ============================================================================
# TICK-END HOOK (tick._tick_loop)
# ============================================================================


class _FakeTickResult:
    """Minimal TickResult surface consumed by _tick_loop's metric block."""

    stress_signal = None
    coherence = None
    desire_cycle_run = False
    dream_cycle_triggered = False
    dream_cycle_completed = False
    tick_count = 1
    goals_generated = 0
    top_action = None
    curiosity_cycle_run = False


class _CountingStopEvent:
    """is_set() returns False for the first `iterations` calls, then True."""

    def __init__(self, iterations: int = 1):
        self._iterations = iterations
        self._calls = 0

    def is_set(self) -> bool:
        self._calls += 1
        return self._calls > self._iterations

    async def wait(self):  # pragma: no cover — sleep_time is 0 in tests
        return None


def _make_fake_core(state) -> SimpleNamespace:
    return SimpleNamespace(
        state=state,
        effect_gateway=None,
        phase4_loop=None,
        apperception_client=None,
        agenda=SimpleNamespace(),  # no active_goals attr → len() skipped
        tick_count=0,
    )


def _run_tick_loop(monkeypatch, core, iterations: int = 1) -> None:
    """Run _tick_loop for `iterations` ticks with run_tick stubbed out."""
    import asyncio

    from autonomy_core import tick as tick_mod

    async def fake_run_tick(_core):
        return _FakeTickResult()

    monkeypatch.setattr(tick_mod, "run_tick", fake_run_tick)
    # The prers_state_feed hook would write real files — stub it out.
    import autonomy_core.prers_state_feed as feed_mod

    monkeypatch.setattr(feed_mod, "write_snapshot", lambda *a, **k: None)

    config = SimpleNamespace(tick_interval=0.0)
    asyncio.run(tick_mod._tick_loop(core, config, _CountingStopEvent(iterations)))


class TestTickEndHook:
    def test_seed_exposes_gauges_before_first_tick(self, monkeypatch):
        """A restart must expose the series immediately: _tick_loop seeds the
        gauges from the persisted StateVector before entering the loop
        (iterations=0 → loop body never runs, seed still does)."""
        _sentinel_gauges(-999.0)
        core = _make_fake_core(_state_with_distinctive_values())
        _run_tick_loop(monkeypatch, core, iterations=0)
        values = _scrape_values()
        for field in ALL_FIELDS:
            assert values[f"eidos_state_vector_{field}"] == pytest.approx(
                DISTINCTIVE[field], abs=1e-9
            ), f"seed did not export eidos_state_vector_{field}"

    def test_tick_end_updates_gauges_from_live_state(self, monkeypatch):
        """After one tick, the gauges reflect the live core.state."""
        _sentinel_gauges(-999.0)
        sv = _state_with_distinctive_values()
        core = _make_fake_core(sv)
        _run_tick_loop(monkeypatch, core, iterations=1)
        values = _scrape_values()
        for field in ALL_FIELDS:
            assert values[f"eidos_state_vector_{field}"] == pytest.approx(
                DISTINCTIVE[field], abs=1e-9
            ), f"tick end did not export eidos_state_vector_{field}"

    def test_gauge_follows_state_changed_between_ticks(self, monkeypatch):
        """Second tick with mutated state → gauges move (live tracking)."""
        sv = _state_with_distinctive_values()
        core = _make_fake_core(sv)
        _run_tick_loop(monkeypatch, core, iterations=1)
        sv.stress_level = 0.99
        sv.coupling_formation_rate = 2.5
        _run_tick_loop(monkeypatch, core, iterations=1)
        values = _scrape_values()
        assert values["eidos_state_vector_stress_level"] == pytest.approx(0.99, abs=1e-9)
        assert values["eidos_state_vector_coupling_formation_rate"] == pytest.approx(2.5, abs=1e-9)

    def test_hook_failsoft_without_state_attr(self, monkeypatch):
        """A core without a usable `state` must not break the tick loop."""
        _sentinel_gauges(-999.0)
        core = _make_fake_core(StateVector())
        del core.state  # no StateVector to read
        _run_tick_loop(monkeypatch, core, iterations=1)  # must not raise
        # Gauges keep their previous values — nothing fabricated.
        values = _scrape_values()
        assert values["eidos_state_vector_valence"] == -999.0
        assert values["eidos_state_vector_prer11_activation"] == -999.0