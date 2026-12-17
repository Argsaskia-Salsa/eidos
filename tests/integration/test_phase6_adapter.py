"""Phase 6.11 — PRERSAdapter integration tests (G5 gate).

The adapter is the thin autonomy-core facade over the real prers-service
stack: every test runs against a real ``DashboardService`` on an isolated
tmp_path config (no mocks). The counting wrapper verifies the per-tick
cache contract — one assessment per tick, however many consumers read.

Run under plain pytest from the repo root (asyncio_mode=auto).
"""

from __future__ import annotations

import pytest

from autonomy_core.prers_service.adapter import PRERSAdapter
from eidos_shared.types import PRERS_DIMENSIONS
from prers_service.config import PRERSConfig
from prers_service.dashboard import DashboardService

#: A state with a couple of known metric stems (fail-closed: absent metrics
#: score 0 — the vector stays valid, nothing is fabricated).
_STATE = {"objects": 8, "stability": 0.9, "response": True}


def _config(tmp_path) -> PRERSConfig:
    return PRERSConfig(
        data_dir=tmp_path / "data",
        item_bank_path=tmp_path / "data" / "items.jsonl",
        calibration_path=tmp_path / "data" / "calibration.json",
        reliability_path=tmp_path / "data" / "reliability.json",
        normative_db_path=tmp_path / "data" / "norms.jsonl",
        test_battery_path=tmp_path / "data" / "sessions.jsonl",
    )


class _CountingService:
    """Real DashboardService + assessment call counter (cache oracle)."""

    def __init__(self, inner: DashboardService) -> None:
        self._inner = inner
        self.calls = 0

    def assess_agent(  # noqa: ANN202 — duck-typed service protocol
        self,
        agent_id: str,
        system_state=None,
        coupling_state=None,
        **kwargs,
    ):
        self.calls += 1
        return self._inner.assess_agent(
            agent_id, system_state, coupling_state, **kwargs
        )


# ---------------------------------------------------------------------------
# 6.11.1 — core facade: scores, composite, liveness, per-tick cache
# ---------------------------------------------------------------------------


def test_adapter_dimension_vector_and_per_tick_cache(tmp_path):
    svc = _CountingService(DashboardService(_config(tmp_path)))
    adapter = PRERSAdapter(service=svc, agent_id="agent-x")

    profile = adapter.tick(system_state=_STATE)
    assert svc.calls == 1
    assert profile["agent_id"] == "agent-x"

    vector = adapter.get_prers_vector()
    assert set(vector) == set(PRERS_DIMENSIONS)
    assert all(0.0 <= value <= 1.0 for value in vector.values())

    # Consumer reads come from the tick cache — no re-assessment.
    assert adapter.get_dimension_score("PRER-1") == vector["PRER-1"]
    assert adapter.get_composite_score() >= 0.0
    assert adapter.get_liveness_index() >= 0.0
    assert svc.calls == 1

    # The next tick refreshes the cache with a fresh assessment.
    adapter.tick(system_state=_STATE)
    assert svc.calls == 2


def test_adapter_lazy_first_access_assesses_once(tmp_path):
    svc = _CountingService(DashboardService(_config(tmp_path)))
    adapter = PRERSAdapter(service=svc, agent_id="agent-x")
    assert svc.calls == 0

    adapter.get_dimension_score("PRER-3")  # lazy tick on first access
    assert svc.calls == 1
    adapter.get_stress_profile()  # cached afterwards
    assert svc.calls == 1


def test_adapter_unknown_dimension_raises(tmp_path):
    adapter = PRERSAdapter(
        service=DashboardService(_config(tmp_path)), agent_id="agent-x"
    )
    with pytest.raises(ValueError, match="PRER"):
        adapter.get_dimension_score("PRER-99")


def test_adapter_flagged_dimensions_subset(tmp_path):
    adapter = PRERSAdapter(
        service=DashboardService(_config(tmp_path)), agent_id="agent-x"
    )
    adapter.tick(system_state=_STATE)
    flagged = adapter.get_flagged_dimensions()
    assert isinstance(flagged, list)
    assert set(flagged) <= set(PRERS_DIMENSIONS)


# ---------------------------------------------------------------------------
# 6.11.2 / 6.11.3 — stress profile + voice attribution
# ---------------------------------------------------------------------------


def test_adapter_stress_profile_maps_canonical_dimensions(tmp_path):
    adapter = PRERSAdapter(
        service=DashboardService(_config(tmp_path)), agent_id="agent-x"
    )
    adapter.tick(system_state=_STATE)

    profile = adapter.get_stress_profile()
    assert set(profile) == {"A_W", "A_O", "A_A"}
    vector = adapter.get_prers_vector()
    # Card mapping: PRER-5 → A_W, PRER-6 → A_O, PRER-11 → A_A.
    assert profile["A_W"] == vector["PRER-5"]
    assert profile["A_O"] == vector["PRER-6"]
    assert profile["A_A"] == vector["PRER-11"]


def test_adapter_voice_prers_profile_attributes_voice(tmp_path):
    adapter = PRERSAdapter(
        service=DashboardService(_config(tmp_path)), agent_id="agent-x"
    )
    adapter.tick(system_state=_STATE)

    voice_profile = adapter.get_voice_prers_profile("mayumi")
    assert voice_profile["voice_id"] == "mayumi"
    assert voice_profile["agent_id"] == "agent-x"
    assert voice_profile["prers"] == adapter.get_prers_vector()


# ---------------------------------------------------------------------------
# 6.11.4..6.11.7 — consumer item sets
# ---------------------------------------------------------------------------


def _dims(items: list[dict]) -> set[str]:
    return {str(item["dimension"]) for item in items}


def test_adapter_consumer_item_sets(tmp_path):
    adapter = PRERSAdapter(
        service=DashboardService(_config(tmp_path)), agent_id="agent-x"
    )

    apperception = adapter.get_apperception_prers_items()
    assert _dims(apperception) == {"PRER-1", "PRER-3", "PRER-4"}

    reality = adapter.get_reality_testing_prers_items()
    assert _dims(reality) == {"PRER-1", "PRER-3", "PRER-4", "PRER-5"}

    social = adapter.get_social_model_prers_items()
    assert _dims(social) == {"PRER-2", "PRER-6"}

    dream = adapter.get_dream_cycle_prers_items()
    assert _dims(dream) == {f"PRER-{i}" for i in range(7, 12)}

    # Items carry bank metadata (id + dimension) and cover every item of
    # their dimensions — the consumers can administer sub-batteries.
    from prers_service.items import get_item_bank

    bank_dims: dict[str, int] = {}
    for item in get_item_bank():
        bank_dims[str(item.dimension)] = bank_dims.get(str(item.dimension), 0) + 1
    for items in (apperception, reality, social, dream):
        assert items
        counts: dict[str, int] = {}
        for item in items:
            assert item["id"]
            counts[str(item["dimension"])] = (
                counts.get(str(item["dimension"]), 0) + 1
            )
        for dim, count in counts.items():
            assert count == bank_dims[dim]